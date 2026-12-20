from datetime import timedelta

from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.audit import log_action
from apps.catalogue.services import find_by_code
from apps.core.exceptions import BusinessError
from apps.core.exports import build_document_pdf, pdf_response
from apps.core.mixins import BaseViewSet, ScopedViewSet
from apps.core.models import next_reference
from apps.core.utils import D0, dec, money

from .models import (BonCommande, FactureFournisseur, Fournisseur, LigneCommande, LigneReception, Reception,
                     ReglementFournisseur)
from .serializers import (BonCommandeSerializer, FactureSerializer, FournisseurSerializer, LigneReceptionSerializer,
                          ReceptionSerializer, ReglementSerializer)


class FournisseurViewSet(BaseViewSet):
    queryset = Fournisseur.objects.all()
    serializer_class = FournisseurSerializer
    audit_module = 'achats'
    perm_read = ['achats.voir', 'produits.voir', 'receptions.effectuer', 'tresorerie.voir']
    perm_write = 'achats.gerer'
    filterset_fields = ['actif', 'ville']
    search_fields = ['raison_sociale', 'code', 'contact_nom', 'telephone', 'ncc']
    export_fields = [('code', 'Code'), ('raison_sociale', 'Raison sociale'), ('ncc', 'NCC'),
                     ('contact_nom', 'Contact'), ('telephone', 'Téléphone'), ('email', 'Email'),
                     ('conditions_paiement', 'Conditions'), ('delai_livraison_jours', 'Délai livraison (j)'),
                     ('solde', 'Solde dû')]
    export_title = 'Fournisseurs'

    @action(detail=True)
    def historique(self, request, pk=None):
        f = self.get_object()
        return Response({
            'commandes': BonCommandeSerializer(f.commandes.prefetch_related('lignes__produit')[:30], many=True).data,
            'factures': FactureSerializer(f.factures.all()[:30], many=True).data,
            'reglements': ReglementSerializer(ReglementFournisseur.objects.filter(facture__fournisseur=f)[:30],
                                              many=True).data,
            'solde': f.solde,
        })


class BonCommandeViewSet(ScopedViewSet):
    queryset = BonCommande.objects.select_related('fournisseur', 'magasin', 'valide_par', 'created_by') \
        .prefetch_related('lignes__produit')
    serializer_class = BonCommandeSerializer
    audit_module = 'achats'
    perm_read = ['achats.voir', 'receptions.effectuer']
    perm_write = 'achats.gerer'
    perm_actions = {'valider': 'achats.valider', 'rejeter': 'achats.valider', 'annuler': 'achats.annuler',
                    'soumettre': 'achats.gerer', 'envoyer': 'achats.gerer', 'pdf': ['achats.voir', 'receptions.effectuer'],
                    'receptionner': 'receptions.effectuer', 'suggestions': ['achats.voir', 'achats.gerer', 'stocks.voir']}
    filterset_fields = ['statut', 'fournisseur', 'magasin']
    search_fields = ['reference', 'fournisseur__raison_sociale']
    export_fields = [('reference', 'Référence'), ('fournisseur.raison_sociale', 'Fournisseur'),
                     ('magasin.nom', 'Magasin'), ('statut', 'Statut'), ('date_commande', 'Date'),
                     ('date_livraison_prevue', 'Livraison prévue'), ('montant_ht', 'Montant HT'),
                     ('taux_reception', '% reçu')]
    export_title = 'Bons de commande'

    def perform_destroy(self, instance):
        if instance.statut not in ('brouillon', 'rejete'):
            raise BusinessError('Seule une demande non validée peut être supprimée. Utilisez « Annuler ».')
        super().perform_destroy(instance)

    def _transition(self, bc, allowed, new, **extra):
        if bc.statut not in allowed:
            raise BusinessError(f'Opération impossible au statut « {bc.get_statut_display()} ».')
        bc.statut = new
        for k, v in extra.items():
            setattr(bc, k, v)
        bc.save()
        log_action(new, 'achats', bc, niveau='warning' if new in ('annule', 'rejete') else 'info', details=extra)
        return Response(BonCommandeSerializer(bc).data)

    @action(detail=True, methods=['post'])
    def soumettre(self, request, pk=None):
        return self._transition(self.get_object(), ['brouillon', 'rejete'], 'a_valider')

    @action(detail=True, methods=['post'])
    def valider(self, request, pk=None):
        return self._transition(self.get_object(), ['a_valider', 'brouillon'], 'valide', valide_par=request.user,
                                date_validation=timezone.now())

    @action(detail=True, methods=['post'])
    def rejeter(self, request, pk=None):
        return self._transition(self.get_object(), ['a_valider'], 'rejete',
                                motif_annulation=(request.data.get('motif') or '')[:255])

    @action(detail=True, methods=['post'])
    def envoyer(self, request, pk=None):
        bc = self.get_object()
        return self._transition(bc, ['valide'], 'envoye', date_commande=bc.date_commande or timezone.localdate())

    @action(detail=True, methods=['post'])
    def annuler(self, request, pk=None):
        bc = self.get_object()
        if bc.receptions.filter(statut='validee').exists():
            raise BusinessError('Des réceptions ont déjà été validées : la commande ne peut plus être annulée.')
        motif = (request.data.get('motif') or '').strip()
        if not motif:
            raise BusinessError("Le motif d'annulation est obligatoire.")
        return self._transition(bc, ['brouillon', 'a_valider', 'valide', 'envoye'], 'annule', motif_annulation=motif)

    @action(detail=True)
    def pdf(self, request, pk=None):
        bc = self.get_object()
        rows = [[l.produit.code, l.produit.designation, float(l.quantite), float(l.prix_unitaire),
                 float(l.quantite * l.prix_unitaire)] for l in bc.lignes.all()]
        content = build_document_pdf(
            'BON DE COMMANDE', bc.reference,
            [('Fournisseur', bc.fournisseur.raison_sociale), ('Magasin', bc.magasin.nom),
             ('Date', bc.date_commande or timezone.localdate()), ('Livraison prévue', bc.date_livraison_prevue),
             ('Contact', bc.fournisseur.contact_nom), ('Téléphone', bc.fournisseur.telephone),
             ('Statut', bc.get_statut_display()), ('Validé par', bc.valide_par)],
            ['Code', 'Désignation', 'Quantité', 'Prix unitaire', 'Montant'], rows,
            [('Total HT', float(bc.montant_ht))], bc.observations)
        return pdf_response(content, f'{bc.reference}.pdf')

    @action(detail=True, methods=['post'])
    def receptionner(self, request, pk=None):
        """Crée (ou reprend) une réception pré-remplie avec les reliquats de la commande."""
        bc = self.get_object()
        if bc.statut not in ('valide', 'envoye', 'partiel'):
            raise BusinessError('La commande doit être validée avant réception.')
        rec = bc.receptions.filter(statut='brouillon').first()
        if not rec:
            with transaction.atomic():
                rec = Reception.objects.create(reference=next_reference('BR', daily=True), commande=bc,
                                               fournisseur=bc.fournisseur, magasin=bc.magasin, created_by=request.user)
                for l in bc.lignes.select_related('produit'):
                    if l.reliquat > 0:
                        LigneReception.objects.create(reception=rec, ligne_commande=l, produit=l.produit,
                                                      quantite_commandee=l.reliquat, quantite_recue=0,
                                                      prix_unitaire=l.prix_unitaire)
            log_action('creation', 'achats', rec)
        return Response(ReceptionSerializer(rec).data, status=201)

    @action(detail=False)
    def suggestions(self, request):
        """Suggestions de réapprovisionnement (prévision intelligente des stocks)."""
        from apps.reporting.forecast import suggestions_reappro
        mag = request.query_params.get('magasin') or request.user.magasin_id
        return Response(suggestions_reappro(mag, fournisseur_id=request.query_params.get('fournisseur')))


class ReceptionViewSet(ScopedViewSet):
    queryset = Reception.objects.select_related('fournisseur', 'magasin', 'commande', 'created_by') \
        .prefetch_related('lignes__produit__codes_barres')
    serializer_class = ReceptionSerializer
    audit_module = 'achats'
    perm_read = ['achats.voir', 'receptions.effectuer']
    perm_write = 'receptions.effectuer'
    perm_actions = {'valider': 'receptions.valider', 'scan': 'receptions.effectuer', 'ligne': 'receptions.effectuer',
                    'pdf': ['achats.voir', 'receptions.effectuer'], 'generer_facture': 'achats.gerer',
                    'annuler': 'receptions.valider'}
    filterset_fields = ['statut', 'fournisseur', 'magasin', 'commande']
    search_fields = ['reference', 'numero_bl', 'fournisseur__raison_sociale']
    export_fields = [('reference', 'Référence'), ('commande.reference', 'Commande'),
                     ('fournisseur.raison_sociale', 'Fournisseur'), ('magasin.nom', 'Magasin'),
                     ('numero_bl', 'N° BL'), ('statut', 'Statut'), ('date_reception', 'Date'),
                     ('montant_ht', 'Montant HT')]
    export_title = 'Receptions'

    def perform_create(self, serializer):
        serializer.save(reference=next_reference('BR', daily=True), created_by=self.request.user)
        log_action('creation', 'achats', serializer.instance)

    @staticmethod
    def _editable(rec):
        if rec.statut != 'brouillon':
            raise BusinessError('Cette réception est clôturée.')

    @action(detail=True, methods=['post'])
    def scan(self, request, pk=None):
        """Scan d'un produit au téléphone : incrémente la quantité reçue (ou ajoute un produit supplémentaire)."""
        rec = self.get_object()
        self._editable(rec)
        produit, qte_scan = find_by_code(request.data.get('code'))
        if not produit and request.data.get('produit'):
            from apps.catalogue.models import Produit
            produit, qte_scan = Produit.objects.filter(pk=request.data['produit']).first(), 1
        if not produit:
            raise BusinessError(f"Produit inconnu : {request.data.get('code')}", code='produit_inconnu',
                                status_code=404)
        qte = dec(request.data.get('quantite') or 1) * dec(qte_scan)
        mode = request.data.get('mode', 'incrementer')
        ligne = rec.lignes.filter(produit=produit).first()
        if not ligne:
            ligne = LigneReception(reception=rec, produit=produit, quantite_commandee=0,
                                   prix_unitaire=produit.prix_achat)
        ligne.quantite_recue = qte if mode == 'definir' else ligne.quantite_recue + qte
        for f in ('numero_lot', 'date_peremption'):
            if request.data.get(f):
                setattr(ligne, f, request.data[f])
        if request.data.get('quantite_endommagee') is not None:
            ligne.quantite_endommagee = dec(request.data['quantite_endommagee'])
        ligne.save()
        ligne.refresh_from_db()
        return Response(LigneReceptionSerializer(ligne).data)

    @action(detail=True, methods=['patch'], url_path=r'ligne/(?P<ligne_id>\d+)')
    def ligne(self, request, pk=None, ligne_id=None):
        rec = self.get_object()
        self._editable(rec)
        ligne = rec.lignes.get(pk=ligne_id)
        s = LigneReceptionSerializer(ligne, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        return Response(s.data)

    @action(detail=True, methods=['post'])
    def valider(self, request, pk=None):
        from apps.stocks.services import entree
        with transaction.atomic():
            rec = Reception.objects.select_for_update().get(pk=self.get_object().pk)
            self._editable(rec)
            lignes = list(rec.lignes.select_related('produit', 'ligne_commande'))
            if not any(l.quantite_recue > 0 for l in lignes):
                raise BusinessError('Aucune quantité reçue saisie.')
            for l in lignes:
                if l.quantite_endommagee > l.quantite_recue:
                    raise BusinessError(f'Quantité endommagée supérieure à la quantité reçue ({l.produit}).')
                if l.produit.gere_peremption and l.quantite_recue > 0 and not l.date_peremption:
                    raise BusinessError(f'Date de péremption obligatoire pour « {l.produit} ».')
                bonne = l.quantite_recue - l.quantite_endommagee
                if bonne > 0:
                    entree(l.produit, rec.magasin, bonne, 'reception', user=request.user, cout=l.prix_unitaire,
                           reference=rec.reference, motif=f'Réception {rec.fournisseur}', numero_lot=l.numero_lot,
                           date_peremption=l.date_peremption, reception=rec)
                    if l.prix_unitaire and l.prix_unitaire != l.produit.prix_achat:
                        l.produit._motif_prix = f"Dernier prix d'achat ({rec.reference})"
                        l.produit.prix_achat = l.prix_unitaire
                        l.produit.save()
                if l.ligne_commande_id:
                    LigneCommande.objects.filter(pk=l.ligne_commande_id).update(
                        quantite_recue=F('quantite_recue') + l.quantite_recue - l.quantite_endommagee)
            rec.statut = 'validee'
            rec.valide_par = request.user
            rec.date_reception = timezone.now()
            rec.save()
            if rec.commande_id:
                bc = BonCommande.objects.get(pk=rec.commande_id)
                complet = all(lc.quantite_recue >= lc.quantite for lc in bc.lignes.all())
                bc.statut = 'recu' if complet else 'partiel'
                bc.save(update_fields=['statut'])
        manquants = [l.produit.designation for l in lignes if l.etat == 'manquant']
        endommages = [l.produit.designation for l in lignes if l.quantite_endommagee > 0]
        log_action('validation_reception', 'achats', rec, details={'manquants': manquants, 'endommages': endommages})
        return Response(ReceptionSerializer(Reception.objects.get(pk=rec.pk)).data)

    @action(detail=True, methods=['post'])
    def annuler(self, request, pk=None):
        rec = self.get_object()
        self._editable(rec)
        rec.statut = 'annulee'
        rec.save(update_fields=['statut'])
        log_action('annulation', 'achats', rec, niveau='warning')
        return Response(ReceptionSerializer(rec).data)

    @action(detail=True, methods=['post'])
    def generer_facture(self, request, pk=None):
        rec = self.get_object()
        if rec.statut != 'validee':
            raise BusinessError('La réception doit être validée.')
        if rec.factures.exclude(statut='annulee').exists():
            raise BusinessError('Une facture existe déjà pour cette réception.')
        ht, tva = D0, D0
        for l in rec.lignes.select_related('produit__taxe'):
            montant = (l.quantite_recue - l.quantite_endommagee) * l.prix_unitaire
            ht += montant
            tva += montant * dec(l.produit.taux_tva) / 100
        f = FactureFournisseur.objects.create(
            reference=next_reference('FF', width=6), numero_fournisseur=request.data.get('numero_fournisseur', ''),
            fournisseur=rec.fournisseur, reception=rec, magasin=rec.magasin, date_facture=timezone.localdate(),
            date_echeance=timezone.localdate() + timedelta(days=rec.fournisseur.delai_paiement_jours),
            montant_ht=money(ht), montant_tva=money(tva), montant_ttc=money(ht + tva), created_by=request.user)
        from apps.comptabilite.services import ecriture_facture_fournisseur, safe_ecriture
        safe_ecriture(ecriture_facture_fournisseur, f)
        log_action('creation', 'achats', f)
        return Response(FactureSerializer(f).data, status=201)

    @action(detail=True)
    def pdf(self, request, pk=None):
        rec = self.get_object()
        rows = [[l.produit.designation, float(l.quantite_commandee), float(l.quantite_recue),
                 float(l.quantite_endommagee), l.numero_lot or '',
                 l.date_peremption.strftime('%d/%m/%Y') if l.date_peremption else '', l.etat.capitalize()]
                for l in rec.lignes.select_related('produit')]
        content = build_document_pdf(
            'BON DE RÉCEPTION', rec.reference,
            [('Fournisseur', rec.fournisseur.raison_sociale), ('Magasin', rec.magasin.nom),
             ('Commande', rec.commande.reference if rec.commande else '—'), ('N° BL', rec.numero_bl),
             ('Date', timezone.localtime(rec.date_reception).strftime('%d/%m/%Y %H:%M') if rec.date_reception else '—'),
             ('Statut', rec.get_statut_display()), ('Réceptionnaire', rec.created_by), ('Validé par', rec.valide_par)],
            ['Produit', 'Commandé', 'Reçu', 'Endommagé', 'Lot', 'Péremption', 'État'], rows,
            [('Montant HT reçu', float(rec.montant_ht))], rec.observations)
        return pdf_response(content, f'{rec.reference}.pdf')


class FactureFournisseurViewSet(ScopedViewSet):
    queryset = FactureFournisseur.objects.select_related('fournisseur', 'reception').prefetch_related('reglements')
    serializer_class = FactureSerializer
    audit_module = 'achats'
    perm_read = ['achats.voir', 'comptabilite.voir', 'tresorerie.voir']
    perm_write = ['achats.gerer', 'comptabilite.gerer']
    perm_actions = {'regler': 'tresorerie.gerer', 'echeancier': ['achats.voir', 'tresorerie.voir']}
    filterset_fields = ['statut', 'fournisseur']
    search_fields = ['reference', 'numero_fournisseur', 'fournisseur__raison_sociale']
    export_fields = [('reference', 'Référence'), ('numero_fournisseur', 'N° fournisseur'),
                     ('fournisseur.raison_sociale', 'Fournisseur'), ('date_facture', 'Date'),
                     ('date_echeance', 'Échéance'), ('montant_ht', 'HT'), ('montant_tva', 'TVA'),
                     ('montant_ttc', 'TTC'), ('montant_paye', 'Payé'), ('reste_a_payer', 'Reste'),
                     ('statut', 'Statut')]
    export_title = 'Factures fournisseurs'

    def scope_queryset(self, qs):
        # Les factures sans magasin restent visibles (factures de siège)
        user = self.request.user
        if not user.has_perm_code('multi_magasin') and user.magasin_id:
            from django.db.models import Q
            qs = qs.filter(Q(magasin_id=user.magasin_id) | Q(magasin__isnull=True))
        return qs

    def perform_create(self, serializer):
        obj = super().perform_create(serializer)
        from apps.comptabilite.services import ecriture_facture_fournisseur, safe_ecriture
        safe_ecriture(ecriture_facture_fournisseur, obj)

    def perform_destroy(self, instance):
        if instance.montant_paye > 0:
            raise BusinessError('Facture déjà réglée (partiellement) : suppression impossible.')
        instance.statut = 'annulee'
        instance.save(update_fields=['statut'])
        log_action('annulation', 'achats', instance, niveau='warning')

    @action(detail=True, methods=['post'])
    def regler(self, request, pk=None):
        from apps.tresorerie.models import CompteTresorerie
        from apps.tresorerie.services import enregistrer_mouvement
        with transaction.atomic():
            f = FactureFournisseur.objects.select_for_update().get(pk=self.get_object().pk)
            montant = money(request.data.get('montant') or 0)
            if montant <= 0 or montant > f.reste_a_payer:
                raise BusinessError(f'Montant invalide (reste à payer : {f.reste_a_payer:.0f}).')
            compte = CompteTresorerie.objects.filter(pk=request.data.get('compte')).first()
            if not compte:
                raise BusinessError('Compte de trésorerie obligatoire.')
            r = ReglementFournisseur.objects.create(
                reference=next_reference('RF', width=6), facture=f, montant=montant,
                date=request.data.get('date') or timezone.localdate(), mode=request.data.get('mode', 'virement'),
                compte=compte, reference_paiement=request.data.get('reference_paiement', ''), created_by=request.user)
            f.montant_paye += montant
            f.statut = 'payee' if f.montant_paye >= f.montant_ttc else 'partielle'
            f.save(update_fields=['montant_paye', 'statut'])
            enregistrer_mouvement(compte, 'sortie', 'paiement_fournisseur', montant,
                                  f'Règlement {f.reference} — {f.fournisseur}', request.user, tiers=str(f.fournisseur),
                                  reference_source=r.reference)
        from apps.comptabilite.services import ecriture_reglement_fournisseur, safe_ecriture
        safe_ecriture(ecriture_reglement_fournisseur, r)
        log_action('reglement_fournisseur', 'achats', f, details={'montant': str(montant), 'compte': compte.nom})
        return Response(FactureSerializer(f).data)

    @action(detail=False)
    def echeancier(self, request):
        today = timezone.localdate()
        qs = self.get_queryset().filter(statut__in=['non_payee', 'partielle'])

        def total(q):
            agg = q.aggregate(t=Sum('montant_ttc'), p=Sum('montant_paye'))
            return float((agg['t'] or 0) - (agg['p'] or 0))
        return Response({
            'echues': total(qs.filter(date_echeance__lt=today)),
            'sous_7j': total(qs.filter(date_echeance__gte=today, date_echeance__lte=today + timedelta(days=7))),
            'sous_30j': total(qs.filter(date_echeance__gt=today + timedelta(days=7),
                                        date_echeance__lte=today + timedelta(days=30))),
            'total_du': total(qs),
        })
