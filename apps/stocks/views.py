from datetime import timedelta

from django.db import transaction
from django.db.models import DecimalField, ExpressionWrapper, F, Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import mixins, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.audit import log_action
from apps.catalogue.models import Produit
from apps.catalogue.services import find_by_code
from apps.core.exceptions import BusinessError
from apps.core.exports import build_document_pdf, pdf_response
from apps.core.mixins import ExportMixin, MagasinScopedMixin, ScopedViewSet
from apps.core.models import next_reference
from apps.core.permissions import ModulePermission
from apps.core.utils import dec

from . import services
from .models import Inventaire, LigneInventaire, Lot, MouvementStock, Stock, Transfert
from .serializers import (InventaireSerializer, LigneInventaireSerializer, LotSerializer, MouvementStockSerializer,
                          StockSerializer, TransfertSerializer)


class StockViewSet(MagasinScopedMixin, ExportMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                   viewsets.GenericViewSet):
    queryset = Stock.objects.select_related('produit', 'produit__categorie', 'magasin') \
        .prefetch_related('produit__codes_barres').filter(produit__actif=True).order_by('produit__designation', 'magasin__nom')
    serializer_class = StockSerializer
    permission_classes = [ModulePermission]
    audit_module = 'stocks'
    perm_read = ['stocks.voir', 'inventaires.effectuer']
    perm_actions = {'ajuster': 'stocks.ajuster', 'entree_rapide': 'stocks.ajuster', 'alertes': 'stocks.voir',
                    'valorisation': 'stocks.voir'}
    filterset_fields = ['magasin', 'produit', 'produit__categorie']
    search_fields = ['produit__designation', 'produit__code', 'produit__codes_barres__code']
    ordering_fields = ['quantite', 'produit__designation', 'updated_at']
    export_fields = [('produit.code', 'Code'), ('produit.designation', 'Produit'), ('produit.categorie.nom', 'Catégorie'),
                     ('magasin.nom', 'Magasin'), ('quantite', 'Quantité'), ('quantite_reservee', 'Réservé'),
                     ('produit.stock_min', 'Stock min'), ('produit.prix_achat', 'Coût unitaire')]
    export_title = 'Etat des stocks'

    def get_queryset(self):
        qs = super().get_queryset().distinct()
        etat = self.request.query_params.get('etat')
        if etat == 'rupture':
            qs = qs.filter(quantite__lte=0)
        elif etat == 'faible':
            qs = qs.filter(quantite__gt=0, quantite__lte=F('produit__stock_min'))
        elif etat == 'surstock':
            qs = qs.filter(produit__stock_max__gt=0, quantite__gt=F('produit__stock_max'))
        return qs

    @action(detail=False, methods=['post'])
    def ajuster(self, request):
        """Ajustement de stock autorisé (motif obligatoire, tracé)."""
        from apps.organisation.models import Magasin
        produit = Produit.objects.filter(pk=request.data.get('produit')).first()
        magasin = Magasin.objects.filter(pk=request.data.get('magasin') or request.user.magasin_id).first()
        motif = (request.data.get('motif') or '').strip()
        if not produit or not magasin:
            raise BusinessError('Produit et magasin obligatoires.')
        if not motif:
            raise BusinessError("Le motif de l'ajustement est obligatoire.")
        actuel = services.stock_disponible(produit, magasin.id)
        if request.data.get('quantite_reelle') not in (None, ''):
            delta = dec(request.data['quantite_reelle']) - actuel
        else:
            delta = dec(request.data.get('delta') or 0)
        if delta == 0:
            raise BusinessError('Aucune variation à enregistrer.')
        m = services.mouvement(produit, magasin, delta, 'ajustement_plus' if delta > 0 else 'ajustement_moins',
                               user=request.user, reference=next_reference('AJ', width=6), motif=motif,
                               controle_negatif=False)
        log_action('ajustement_stock', 'stocks', produit, niveau='warning',
                   details={'magasin': magasin.nom, 'delta': str(delta), 'motif': motif})
        return Response(MouvementStockSerializer(m).data, status=201)

    @action(detail=False, methods=['post'])
    def entree_rapide(self, request):
        """
        Entrée de stock par scan (application mobile), sans réception fournisseur.
        - code connu : ajoute `quantite` au stock du magasin ;
        - code inconnu + `produit` {designation, prix_vente…} : crée le produit avec ce code-barres puis l'entrée ;
        - code inconnu sans `produit` : 404 avec `inconnu: true` (l'application propose alors la création).
        `quantite` est exprimée en unités du code scanné (un code de carton de 6 multiplie par 6).
        `quantite` = 0 est permis lors d'une création ou d'une association : le code est enregistré sans entrée.
        `produit.quantite_par_scan` > 1 : le code scanné à la création est celui d'un carton.
        """
        from apps.catalogue.serializers import ProduitSerializer
        from apps.organisation.models import Magasin
        code = str(request.data.get('code') or '').strip()
        if not code:
            raise BusinessError('Code-barres obligatoire.')
        magasin_id = request.data.get('magasin') or request.user.magasin_id
        magasin = Magasin.objects.filter(pk=magasin_id).first() if magasin_id else None
        if magasin is None and Magasin.objects.count() == 1:
            magasin = Magasin.objects.first()
        if magasin is None:
            raise BusinessError("Aucun magasin rattaché à votre compte : précisez le magasin.")
        quantite = dec(request.data.get('quantite') or 0)
        if quantite < 0:
            raise BusinessError('La quantité ne peut pas être négative.')
        from apps.catalogue.models import CodeBarre

        with transaction.atomic():
            produit, par_scan = find_by_code(code)
            cree = False
            associe = False
            if produit is None and request.data.get('associer'):
                # Code inconnu (ex. carton) rattaché à un produit existant, avec sa quantité par scan
                if not request.user.has_perm_code('produits.gerer'):
                    raise BusinessError("Vous n'êtes pas autorisé à modifier les codes-barres.", status_code=403)
                assoc = request.data['associer']
                produit = Produit.objects.filter(pk=assoc.get('produit'), actif=True).first()
                if produit is None:
                    raise BusinessError('Produit à associer introuvable ou désactivé.')
                par_carton = dec(assoc.get('quantite_par_scan') or 1)
                if par_carton <= 0:
                    raise BusinessError('Le nombre d\'unités par carton doit être supérieur à zéro.')
                from apps.catalogue.barcodes import detect_type
                unitaire = par_carton == 1
                if unitaire:  # code de l'unité : il devient le code principal (étiquettes, caisse)
                    produit.codes_barres.update(principal=False)
                CodeBarre.objects.create(produit=produit, code=code, type=detect_type(code), principal=unitaire,
                                         quantite=par_carton,
                                         libelle=(assoc.get('libelle') or ('' if unitaire else 'Carton'))[:80])
                associe = True
                log_action('ajout_code_barre', 'produits', produit,
                           details={'code': code, 'quantite_par_scan': str(par_carton), 'source': 'entree_rapide'})
                produit, par_scan = find_by_code(code)
            if produit is None:
                infos = request.data.get('produit')
                if not infos:
                    return Response({'detail': 'Produit inconnu', 'code': code, 'inconnu': True}, status=404)
                if not request.user.has_perm_code('produits.gerer'):
                    raise BusinessError("Vous n'êtes pas autorisé à créer des produits.", status_code=403)
                infos = dict(infos)
                par_carton = dec(infos.pop('quantite_par_scan', None) or 1)
                if par_carton <= 0:
                    raise BusinessError('Le nombre d\'unités par carton doit être supérieur à zéro.')
                ser = ProduitSerializer(data={**infos, 'code_barre': code, 'generer_code_barre': False},
                                        context={'request': request})
                ser.is_valid(raise_exception=True)
                produit = ser.save()
                if par_carton != 1:  # le code scanné est celui du carton
                    CodeBarre.objects.filter(produit=produit, code=code).update(quantite=par_carton, libelle='Carton')
                par_scan, cree = par_carton, True
                log_action('creation', 'produits', produit, details={'source': 'entree_rapide', 'code_barre': code})
            elif not produit.actif:
                raise BusinessError(f'« {produit} » est désactivé : réactivez-le avant de l\'approvisionner.')

            if quantite == 0 and not (cree or associe):
                raise BusinessError('La quantité doit être supérieure à zéro.')
            total = quantite * dec(par_scan or 1)
            prix_achat = request.data.get('prix_achat')
            m = None if total == 0 else services.entree(
                produit, magasin, total, 'stock_initial' if cree else 'entree_directe', user=request.user,
                cout=dec(prix_achat) if prix_achat not in (None, '') else None,
                reference=next_reference('ED', width=6),
                motif=(request.data.get('motif') or 'Entrée par scan mobile').strip(),
                numero_lot=(request.data.get('numero_lot') or '').strip(),
                date_peremption=parse_date(str(request.data.get('date_peremption') or '')) or None,
            )
        actuel = services.stock_disponible(produit, magasin.id)
        if m is not None:
            log_action('entree_stock', 'stocks', produit, details={'magasin': magasin.nom, 'quantite': str(total),
                                                                   'reference': m.reference, 'cree': cree,
                                                                   'associe': associe})
        return Response({
            'cree': cree,
            'associe': associe,
            'produit': {'id': produit.id, 'designation': produit.designation, 'code': produit.code,
                        'prix_vente': float(produit.prix_vente), 'unite_code': getattr(produit.unite, 'code', None)},
            'magasin': magasin.nom,
            'quantite': float(total),
            'par_scan': float(par_scan or 1),
            'stock_avant': float(m.quantite_avant if m else actuel),
            'stock_apres': float(m.quantite_apres if m else actuel),
            'reference': m.reference if m else None,
        }, status=201)

    @action(detail=False)
    def alertes(self, request):
        from apps.organisation.models import Parametres
        qs = self.get_queryset()
        jours = Parametres.get().alerte_peremption_jours
        today = timezone.localdate()
        lots = MagasinScopedMixin.scope_queryset(self, Lot.objects.select_related('produit', 'magasin')
                                                 .filter(statut='actif', quantite_restante__gt=0,
                                                         date_peremption__isnull=False))
        return Response({
            'ruptures': StockSerializer(qs.filter(quantite__lte=0)[:50], many=True).data,
            'faibles': StockSerializer(qs.filter(quantite__gt=0, quantite__lte=F('produit__stock_min'))[:50],
                                       many=True).data,
            'peremption_proche': LotSerializer(lots.filter(date_peremption__gte=today,
                                                           date_peremption__lte=today + timedelta(days=jours))[:50],
                                               many=True).data,
            'perimes': LotSerializer(lots.filter(date_peremption__lt=today)[:50], many=True).data,
        })

    @action(detail=False)
    def valorisation(self, request):
        qs = self.get_queryset().filter(quantite__gt=0)
        expr = ExpressionWrapper(F('quantite') * F('produit__prix_achat'), output_field=DecimalField(max_digits=18,
                                                                                                        decimal_places=2))
        expr_vente = ExpressionWrapper(F('quantite') * F('produit__prix_vente'),
                                       output_field=DecimalField(max_digits=18, decimal_places=2))
        total = qs.aggregate(v=Sum(expr), vv=Sum(expr_vente), q=Sum('quantite'))
        par_cat = (qs.values('produit__categorie__nom').annotate(valeur=Sum(expr), quantite=Sum('quantite'))
                   .order_by('-valeur'))
        par_mag = qs.values('magasin__nom').annotate(valeur=Sum(expr)).order_by('-valeur')
        return Response({
            'valeur_achat': float(total['v'] or 0),
            'valeur_vente': float(total['vv'] or 0),
            'quantite_totale': float(total['q'] or 0),
            'nb_references': qs.values('produit').distinct().count(),
            'par_categorie': [{'categorie': c['produit__categorie__nom'] or 'Sans catégorie',
                               'valeur': float(c['valeur'] or 0), 'quantite': float(c['quantite'] or 0)} for c in par_cat],
            'par_magasin': [{'magasin': m['magasin__nom'], 'valeur': float(m['valeur'] or 0)} for m in par_mag],
        })


class MouvementStockViewSet(MagasinScopedMixin, ExportMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = MouvementStock.objects.select_related('produit', 'magasin', 'user', 'lot')
    serializer_class = MouvementStockSerializer
    permission_classes = [ModulePermission]
    audit_module = 'stocks'
    perm_read = 'stocks.voir'
    filterset_fields = {'magasin': ['exact'], 'produit': ['exact'], 'type': ['exact', 'in'],
                        'created_at': ['date__gte', 'date__lte'], 'lot': ['exact'], 'reference': ['exact']}
    search_fields = ['produit__designation', 'reference', 'motif']
    export_fields = [('created_at', 'Date'), ('produit.designation', 'Produit'), ('magasin.nom', 'Magasin'),
                     ('type', 'Type'), ('quantite', 'Quantité'), ('quantite_avant', 'Avant'),
                     ('quantite_apres', 'Après'), ('reference', 'Référence'), ('motif', 'Motif'),
                     ('user', 'Utilisateur')]
    export_title = 'Fiche de stock'


class LotViewSet(MagasinScopedMixin, ExportMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                 viewsets.GenericViewSet):
    queryset = Lot.objects.select_related('produit', 'magasin')
    serializer_class = LotSerializer
    permission_classes = [ModulePermission]
    audit_module = 'stocks'
    perm_read = ['stocks.voir', 'logistique.voir']
    perm_actions = {'retirer': 'stocks.ajuster', 'tracabilite': ['stocks.voir', 'logistique.voir']}
    filterset_fields = ['magasin', 'produit', 'statut']
    search_fields = ['numero_lot', 'produit__designation']
    ordering_fields = ['date_peremption', 'created_at']
    export_fields = [('produit.designation', 'Produit'), ('numero_lot', 'Lot'), ('magasin.nom', 'Magasin'),
                     ('date_peremption', 'Péremption'), ('quantite_initiale', 'Qté initiale'),
                     ('quantite_restante', 'Qté restante'), ('statut', 'Statut')]
    export_title = 'Lots et peremptions'

    def get_queryset(self):
        qs = super().get_queryset()
        today = timezone.localdate()
        filtre = self.request.query_params.get('peremption')
        if filtre:
            from apps.organisation.models import Parametres
            jours = int(self.request.query_params.get('jours') or Parametres.get().alerte_peremption_jours)
            qs = qs.filter(statut='actif', quantite_restante__gt=0, date_peremption__isnull=False)
            if filtre == 'proche':
                qs = qs.filter(date_peremption__gte=today, date_peremption__lte=today + timedelta(days=jours))
            elif filtre == 'perime':
                qs = qs.filter(date_peremption__lt=today)
        return qs

    @action(detail=True, methods=['post'])
    def retirer(self, request, pk=None):
        """Retrait de rayon d'un lot (périmé ou non conforme) : sortie de stock tracée."""
        lot = self.get_object()
        if lot.statut != 'actif' or lot.quantite_restante <= 0:
            raise BusinessError('Ce lot n’est plus en rayon.')
        motif = request.data.get('motif') or 'Retrait de rayon — péremption'
        qte = lot.quantite_restante
        with transaction.atomic():
            services.sortie(lot.produit, lot.magasin, qte, 'peremption', user=request.user,
                            reference=next_reference('RET', width=6), motif=motif, lot=lot, controle_negatif=False)
            lot.refresh_from_db()
            lot.statut = 'retire'
            lot.save(update_fields=['statut'])
        log_action('retrait_rayon', 'stocks', lot, niveau='warning', details={'quantite': str(qte), 'motif': motif})
        return Response(LotSerializer(lot).data)

    @action(detail=True)
    def tracabilite(self, request, pk=None):
        lot = self.get_object()
        return Response({'lot': LotSerializer(lot).data,
                         'mouvements': MouvementStockSerializer(lot.mouvements.select_related('produit', 'magasin',
                                                                                               'user'), many=True).data})


class TransfertViewSet(ScopedViewSet):
    queryset = Transfert.objects.select_related('magasin_source', 'magasin_destination', 'created_by') \
        .prefetch_related('lignes__produit')
    serializer_class = TransfertSerializer
    audit_module = 'stocks'
    magasin_field = None
    perm_read = ['stocks.voir', 'logistique.voir']
    perm_write = 'stocks.transferer'
    perm_actions = {'expedier': 'stocks.transferer', 'recevoir': ['stocks.transferer', 'receptions.effectuer'],
                    'annuler': 'stocks.transferer', 'scan': 'stocks.transferer'}
    filterset_fields = ['statut', 'magasin_source', 'magasin_destination']
    search_fields = ['reference']
    export_fields = [('reference', 'Référence'), ('magasin_source.nom', 'Source'),
                     ('magasin_destination.nom', 'Destination'), ('statut', 'Statut'),
                     ('date_expedition', 'Expédition'), ('date_reception', 'Réception')]
    export_title = 'Transferts'

    def get_queryset(self):
        qs = super().get_queryset()
        u = self.request.user
        if not u.has_perm_code('multi_magasin') and u.magasin_id:
            qs = qs.filter(Q(magasin_source_id=u.magasin_id) | Q(magasin_destination_id=u.magasin_id))
        return qs

    @action(detail=True, methods=['post'])
    def scan(self, request, pk=None):
        t = self.get_object()
        if t.statut != 'brouillon':
            raise BusinessError('Transfert déjà expédié.')
        produit, q = find_by_code(request.data.get('code'))
        if not produit:
            raise BusinessError('Produit inconnu.', status_code=404)
        ligne = t.lignes.filter(produit=produit).first()
        qte = dec(request.data.get('quantite') or 1) * dec(q)
        if ligne:
            ligne.quantite += qte
            ligne.save()
        else:
            t.lignes.create(produit=produit, quantite=qte)
        return Response(TransfertSerializer(t).data)

    @action(detail=True, methods=['post'])
    def expedier(self, request, pk=None):
        with transaction.atomic():
            t = Transfert.objects.select_for_update().get(pk=self.get_object().pk)
            if t.statut != 'brouillon':
                raise BusinessError('Transfert déjà expédié.')
            for l in t.lignes.select_related('produit'):
                services.sortie(l.produit, t.magasin_source, l.quantite, 'transfert_sortie', user=request.user,
                                reference=t.reference, motif=f'Transfert vers {t.magasin_destination}')
            t.statut = 'expedie'
            t.date_expedition = timezone.now()
            t.save()
        log_action('expedition_transfert', 'stocks', t)
        return Response(TransfertSerializer(t).data)

    @action(detail=True, methods=['post'])
    def recevoir(self, request, pk=None):
        recues = {int(k): dec(v) for k, v in (request.data.get('quantites') or {}).items()}
        with transaction.atomic():
            t = Transfert.objects.select_for_update().get(pk=self.get_object().pk)
            if t.statut != 'expedie':
                raise BusinessError("Le transfert doit être expédié avant d'être reçu.")
            ecarts = []
            for l in t.lignes.select_related('produit'):
                q = recues.get(l.id, l.quantite)
                l.quantite_recue = q
                l.save()
                if q > 0:
                    services.entree(l.produit, t.magasin_destination, q, 'transfert_entree', user=request.user,
                                    reference=t.reference, motif=f'Transfert depuis {t.magasin_source}')
                if q != l.quantite:
                    ecarts.append({'produit': str(l.produit), 'expedie': str(l.quantite), 'recu': str(q)})
            t.statut = 'recu'
            t.date_reception = timezone.now()
            t.recu_par = request.user
            t.save()
        log_action('reception_transfert', 'stocks', t, niveau='warning' if ecarts else 'info',
                   details={'ecarts': ecarts})
        return Response(TransfertSerializer(t).data)

    @action(detail=True, methods=['post'])
    def annuler(self, request, pk=None):
        t = self.get_object()
        if t.statut != 'brouillon':
            raise BusinessError('Seul un transfert non expédié peut être annulé.')
        t.statut = 'annule'
        t.save(update_fields=['statut'])
        log_action('annulation', 'stocks', t, niveau='warning')
        return Response(TransfertSerializer(t).data)


class InventaireViewSet(ScopedViewSet):
    queryset = Inventaire.objects.select_related('magasin', 'categorie', 'created_by', 'valide_par') \
        .prefetch_related('lignes')
    serializer_class = InventaireSerializer
    audit_module = 'stocks'
    perm_read = ['stocks.voir', 'inventaires.effectuer']
    perm_write = 'inventaires.effectuer'
    perm_actions = {'scan': 'inventaires.effectuer', 'lignes': ['stocks.voir', 'inventaires.effectuer'],
                    'soumettre': 'inventaires.effectuer', 'valider': 'inventaires.valider',
                    'annuler': 'inventaires.valider', 'rapport': ['stocks.voir', 'inventaires.effectuer'],
                    'initialiser': 'inventaires.effectuer', 'ligne': 'inventaires.effectuer'}
    filterset_fields = ['statut', 'magasin']
    search_fields = ['reference', 'zone']
    export_fields = [('reference', 'Référence'), ('magasin.nom', 'Magasin'), ('zone', 'Zone'),
                     ('statut', 'Statut'), ('created_at', 'Ouvert le'), ('date_validation', 'Validé le')]
    export_title = 'Inventaires'

    def perform_create(self, serializer):
        serializer.save(reference=next_reference('INV', daily=True), created_by=self.request.user)
        log_action('ouverture_inventaire', 'stocks', serializer.instance)

    def _ouvert(self, inv):
        if inv.statut not in ('en_cours', 'a_valider'):
            raise BusinessError('Inventaire clôturé.')

    @action(detail=True, methods=['post'])
    def scan(self, request, pk=None):
        """Comptage par scan : incrémente (par défaut) ou définit la quantité comptée."""
        inv = self.get_object()
        if inv.statut != 'en_cours':
            raise BusinessError("L'inventaire n'est plus en phase de comptage.")
        produit, q = find_by_code(request.data.get('code'))
        if not produit and request.data.get('produit'):
            produit, q = Produit.objects.filter(pk=request.data['produit']).first(), 1
        if not produit:
            raise BusinessError(f"Produit inconnu : {request.data.get('code')}", code='produit_inconnu',
                                status_code=404)
        qte = dec(request.data.get('quantite') if request.data.get('quantite') not in (None, '') else 1) * dec(q)
        mode = request.data.get('mode', 'incrementer')
        with transaction.atomic():
            ligne, created = LigneInventaire.objects.select_for_update().get_or_create(
                inventaire=inv, produit=produit,
                defaults={'stock_theorique': services.stock_disponible(produit, inv.magasin_id),
                          'cout_unitaire': produit.prix_achat})
            ligne.quantite_comptee = qte if mode == 'definir' else ligne.quantite_comptee + qte
            ligne.compte_par = request.user
            ligne.save()
        return Response(LigneInventaireSerializer(ligne).data)

    @action(detail=True, methods=['patch', 'delete'], url_path=r'ligne/(?P<ligne_id>\d+)')
    def ligne(self, request, pk=None, ligne_id=None):
        inv = self.get_object()
        if inv.statut != 'en_cours':
            raise BusinessError("L'inventaire n'est plus modifiable.")
        ligne = inv.lignes.get(pk=ligne_id)
        if request.method == 'DELETE':
            ligne.delete()
            return Response(status=204)
        ligne.quantite_comptee = dec(request.data.get('quantite_comptee', ligne.quantite_comptee))
        ligne.compte_par = request.user
        ligne.save()
        return Response(LigneInventaireSerializer(ligne).data)

    @action(detail=True, methods=['post'])
    def initialiser(self, request, pk=None):
        """Ajoute tous les produits de la zone/catégorie (quantité comptée 0) pour un inventaire exhaustif."""
        inv = self.get_object()
        if inv.statut != 'en_cours':
            raise BusinessError('Inventaire clôturé.')
        produits = Produit.objects.filter(actif=True)
        if inv.categorie_id:
            produits = produits.filter(Q(categorie_id=inv.categorie_id) | Q(categorie__parent_id=inv.categorie_id))
        existants = set(inv.lignes.values_list('produit_id', flat=True))
        stocks = dict(Stock.objects.filter(magasin=inv.magasin).values_list('produit_id', 'quantite'))
        nouveaux = [LigneInventaire(inventaire=inv, produit=p, stock_theorique=stocks.get(p.id, 0),
                                    cout_unitaire=p.prix_achat) for p in produits if p.id not in existants]
        LigneInventaire.objects.bulk_create(nouveaux)
        return Response({'ajoutes': len(nouveaux)})

    @action(detail=True)
    def lignes(self, request, pk=None):
        inv = self.get_object()
        qs = inv.lignes.select_related('produit', 'compte_par').prefetch_related('produit__codes_barres')
        if request.query_params.get('ecarts') == '1':
            qs = [l for l in qs if l.ecart != 0]
        return Response(LigneInventaireSerializer(qs, many=True).data)

    @action(detail=True, methods=['post'])
    def soumettre(self, request, pk=None):
        inv = self.get_object()
        if inv.statut != 'en_cours':
            raise BusinessError('Inventaire déjà soumis.')
        if not inv.lignes.exists():
            raise BusinessError('Aucun produit compté.')
        inv.statut = 'a_valider'
        inv.save(update_fields=['statut'])
        log_action('soumission_inventaire', 'stocks', inv)
        return Response(InventaireSerializer(inv).data)

    @action(detail=True, methods=['post'])
    def valider(self, request, pk=None):
        """Validation par le responsable : régularisation des écarts (stock = stock + écart)."""
        with transaction.atomic():
            inv = Inventaire.objects.select_for_update().get(pk=self.get_object().pk)
            if inv.statut not in ('en_cours', 'a_valider'):
                raise BusinessError('Inventaire déjà clôturé.')
            nb = 0
            for l in inv.lignes.select_related('produit'):
                if l.ecart != 0:
                    services.mouvement(l.produit, inv.magasin, l.ecart, 'inventaire', user=request.user,
                                       reference=inv.reference, motif=f'Inventaire {inv.zone or ""}'.strip(),
                                       controle_negatif=False)
                    nb += 1
            inv.statut = 'valide'
            inv.valide_par = request.user
            inv.date_validation = timezone.now()
            inv.save()
        log_action('validation_inventaire', 'stocks', inv, niveau='warning',
                   details={'regularisations': nb, **InventaireSerializer(inv).data['resume']})
        return Response(InventaireSerializer(inv).data)

    @action(detail=True, methods=['post'])
    def annuler(self, request, pk=None):
        inv = self.get_object()
        self._ouvert(inv)
        inv.statut = 'annule'
        inv.save(update_fields=['statut'])
        log_action('annulation', 'stocks', inv, niveau='warning')
        return Response(InventaireSerializer(inv).data)

    @action(detail=True)
    def rapport(self, request, pk=None):
        inv = self.get_object()
        lignes = inv.lignes.select_related('produit').order_by('produit__designation')
        rows = [[l.produit.code, l.produit.designation, float(l.stock_theorique), float(l.quantite_comptee),
                 float(l.ecart), float(l.valeur_ecart)] for l in lignes]
        r = InventaireSerializer(inv).data['resume']
        content = build_document_pdf(
            "RAPPORT D'INVENTAIRE", inv.reference,
            [('Magasin', inv.magasin.nom), ('Zone', inv.zone or 'Tout le magasin'), ('Statut', inv.get_statut_display()),
             ('Ouvert par', inv.created_by), ('Validé par', inv.valide_par),
             ('Date validation', timezone.localtime(inv.date_validation).strftime('%d/%m/%Y %H:%M')
              if inv.date_validation else '—')],
            ['Code', 'Produit', 'Théorique', 'Compté', 'Écart', 'Valeur écart'], rows,
            [('Produits comptés', r['nb_lignes']), ('Écarts', r['nb_ecarts']),
             ('Valeur des écarts', r['valeur_ecart'])], inv.observations)
        return pdf_response(content, f'{inv.reference}.pdf')
