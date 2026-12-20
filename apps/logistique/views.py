from datetime import timedelta

from django.db import transaction
from django.db.models import Count, F, Sum
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import action, api_view
from rest_framework.response import Response
from apps.core.fields import NomField

from apps.accounts.audit import log_action
from apps.core.exceptions import BusinessError
from apps.core.mixins import BaseViewSet, ScopedViewSet
from apps.core.models import next_reference
from apps.core.permissions import user_can
from apps.core.utils import D0, money

from .models import Emplacement, LigneRetourFournisseur, Livraison, Perte, RetourFournisseur, Transporteur


# ─── Serializers ──────────────────────────────────────────────────────────────
class EmplacementSerializer(serializers.ModelSerializer):
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    type_display = serializers.CharField(source='get_type_display', read_only=True)

    class Meta:
        model = Emplacement
        fields = '__all__'


class TransporteurSerializer(serializers.ModelSerializer):
    nb_livraisons = serializers.IntegerField(source='livraisons.count', read_only=True)

    class Meta:
        model = Transporteur
        fields = '__all__'


class LivraisonSerializer(serializers.ModelSerializer):
    transporteur_nom = serializers.CharField(source='transporteur.nom', read_only=True, default=None)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    commande_numero = serializers.CharField(source='commande.numero', read_only=True, default=None)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    reference = serializers.CharField(read_only=True)

    class Meta:
        model = Livraison
        fields = '__all__'
        read_only_fields = ['created_by', 'date_livraison']


class PerteSerializer(serializers.ModelSerializer):
    produit_designation = serializers.CharField(source='produit.designation', read_only=True)
    produit_code = serializers.CharField(source='produit.code', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    motif_display = serializers.CharField(source='get_motif_display', read_only=True)
    lot_numero = serializers.CharField(source='lot.numero_lot', read_only=True, default=None)
    valide_par_nom = NomField(source='valide_par', default=None)
    declare_par = NomField(source='created_by', default=None)
    valeur = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    reference = serializers.CharField(read_only=True)

    class Meta:
        model = Perte
        fields = '__all__'
        read_only_fields = ['statut', 'valide_par', 'valide_at', 'cout_unitaire', 'created_by']
        extra_kwargs = {'magasin': {'required': False}}

    def validate_quantite(self, v):
        if v <= 0:
            raise serializers.ValidationError('Quantité invalide.')
        return v


class LigneRetourFournisseurSerializer(serializers.ModelSerializer):
    produit_designation = serializers.CharField(source='produit.designation', read_only=True)
    montant = serializers.SerializerMethodField()

    class Meta:
        model = LigneRetourFournisseur
        exclude = ['retour']

    def get_montant(self, obj):
        return float(obj.quantite * obj.prix_unitaire)


class RetourFournisseurSerializer(serializers.ModelSerializer):
    lignes = LigneRetourFournisseurSerializer(many=True, required=False)
    fournisseur_nom = serializers.CharField(source='fournisseur.raison_sociale', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    reference = serializers.CharField(read_only=True)

    class Meta:
        model = RetourFournisseur
        fields = '__all__'
        read_only_fields = ['statut', 'montant_total', 'created_by']

    def _save_lignes(self, retour, lignes):
        retour.lignes.all().delete()
        total = D0
        for l in lignes:
            prix = l.get('prix_unitaire') or l['produit'].prix_achat
            LigneRetourFournisseur.objects.create(retour=retour, produit=l['produit'], lot=l.get('lot'),
                                                  quantite=l['quantite'], prix_unitaire=prix)
            total += l['quantite'] * prix
        retour.montant_total = money(total)
        retour.save(update_fields=['montant_total'])

    def create(self, validated):
        lignes = validated.pop('lignes', [])
        validated['reference'] = next_reference('RTF', daily=True)
        r = super().create(validated)
        self._save_lignes(r, lignes)
        return r

    def update(self, instance, validated):
        if instance.statut != 'brouillon':
            raise BusinessError('Seul un retour brouillon peut être modifié.')
        lignes = validated.pop('lignes', None)
        r = super().update(instance, validated)
        if lignes is not None:
            self._save_lignes(r, lignes)
        return r


# ─── ViewSets ─────────────────────────────────────────────────────────────────
class EmplacementViewSet(ScopedViewSet):
    queryset = Emplacement.objects.select_related('magasin')
    serializer_class = EmplacementSerializer
    audit_module = 'logistique'
    perm_read = 'logistique.voir'
    perm_write = 'logistique.gerer'
    filterset_fields = ['magasin', 'type', 'zone', 'actif']
    search_fields = ['code', 'libelle', 'zone']

    @action(detail=True, methods=['get'])
    def produits(self, request, pk=None):
        from apps.catalogue.models import Produit
        e = self.get_object()
        qs = Produit.objects.filter(emplacement__iexact=e.code, actif=True).values('id', 'code', 'designation')
        return Response(list(qs))


class TransporteurViewSet(BaseViewSet):
    queryset = Transporteur.objects.all()
    serializer_class = TransporteurSerializer
    audit_module = 'logistique'
    perm_read = 'logistique.voir'
    perm_write = 'logistique.gerer'
    search_fields = ['nom', 'chauffeur', 'immatriculation']
    filterset_fields = ['type', 'actif']


class LivraisonViewSet(ScopedViewSet):
    queryset = Livraison.objects.select_related('transporteur', 'magasin', 'commande')
    serializer_class = LivraisonSerializer
    audit_module = 'logistique'
    perm_read = 'logistique.voir'
    perm_write = 'logistique.gerer'
    filterset_fields = {'statut': ['exact', 'in'], 'type': ['exact'], 'transporteur': ['exact'],
                        'date_prevue': ['date', 'date__gte', 'date__lte']}
    search_fields = ['reference', 'destinataire', 'adresse', 'telephone']
    export_fields = [('reference', 'Référence'), ('get_type_display', 'Type'), ('destinataire', 'Destinataire'),
                     ('adresse', 'Adresse'), ('transporteur.nom', 'Transporteur'), ('date_prevue', 'Prévue'),
                     ('get_statut_display', 'Statut'), ('cout', 'Coût')]
    export_title = 'Livraisons'

    def perform_create(self, serializer):
        obj = serializer.save(reference=next_reference('LIV', daily=True), created_by=self.request.user)
        log_action('creation', 'logistique', obj)

    @action(detail=True, methods=['post'])
    def statut(self, request, pk=None):
        liv = self.get_object()
        statut = request.data.get('statut')
        allowed = {'planifiee': ['en_cours', 'annulee'], 'en_cours': ['livree', 'echec'], 'echec': ['planifiee']}
        if statut not in allowed.get(liv.statut, []):
            raise BusinessError('Changement de statut impossible.')
        liv.statut = statut
        if statut == 'livree':
            liv.date_livraison = timezone.now()
        if request.data.get('observations'):
            liv.observations = (liv.observations + '\n' + request.data['observations']).strip()
        liv.save()
        if statut == 'livree' and liv.commande_id and liv.commande.statut != 'livree':
            from apps.ecommerce.services import changer_statut
            changer_statut(liv.commande, 'livree', request.user)
        log_action(f'livraison_{statut}', 'logistique', liv)
        return Response(LivraisonSerializer(liv).data)


class PerteViewSet(ScopedViewSet):
    queryset = Perte.objects.select_related('produit', 'magasin', 'lot', 'valide_par', 'created_by')
    serializer_class = PerteSerializer
    audit_module = 'logistique'
    perm_read = 'logistique.voir'
    perm_write = ['logistique.gerer', 'stocks.ajuster', 'inventaires.effectuer']
    perm_actions = {'valider': 'pertes.valider', 'rejeter': 'pertes.valider'}
    filterset_fields = {'statut': ['exact'], 'motif': ['exact'], 'produit': ['exact'],
                        'created_at': ['date__gte', 'date__lte']}
    search_fields = ['reference', 'produit__designation', 'produit__code']
    export_fields = [('reference', 'Référence'), ('created_at', 'Date'), ('produit.designation', 'Produit'),
                     ('quantite', 'Quantité'), ('get_motif_display', 'Motif'), ('valeur', 'Valeur'),
                     ('get_statut_display', 'Statut')]
    export_title = 'Pertes et casse'

    def perform_create(self, serializer):
        p = serializer.validated_data['produit']
        mag = serializer.validated_data.get('magasin') or self.request.user.magasin
        if not mag:
            raise BusinessError('Précisez le magasin.')
        obj = serializer.save(reference=next_reference('PRT', daily=True), cout_unitaire=p.prix_achat,
                              magasin=mag, created_by=self.request.user)
        log_action('declaration_perte', 'logistique', obj, details={'valeur': str(obj.valeur)})

    def perform_update(self, serializer):
        if serializer.instance.statut != 'declaree':
            raise BusinessError('Une perte traitée ne peut plus être modifiée.')
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        if instance.statut != 'declaree':
            raise BusinessError('Une perte validée ne peut pas être supprimée.')
        super().perform_destroy(instance)

    @action(detail=True, methods=['post'])
    def valider(self, request, pk=None):
        from apps.comptabilite.services import ecriture_perte, safe_ecriture
        from apps.stocks.services import sortie
        with transaction.atomic():
            p = Perte.objects.select_for_update().get(pk=self.get_object().pk)
            if p.statut != 'declaree':
                raise BusinessError('Perte déjà traitée.')
            type_mvt = 'peremption' if p.motif == 'peremption' else 'perte'
            sortie(p.produit, p.magasin, p.quantite, type_mvt, user=request.user, reference=p.reference,
                   motif=f'{p.get_motif_display()} — {p.description}', lot=p.lot, controle_negatif=False)
            p.statut = 'validee'
            p.valide_par = request.user
            p.valide_at = timezone.now()
            p.save()
            safe_ecriture(ecriture_perte, p)
        log_action('validation_perte', 'logistique', p, niveau='warning', details={'valeur': str(p.valeur)})
        return Response(PerteSerializer(p).data)

    @action(detail=True, methods=['post'])
    def rejeter(self, request, pk=None):
        p = self.get_object()
        if p.statut != 'declaree':
            raise BusinessError('Perte déjà traitée.')
        p.statut = 'rejetee'
        p.valide_par = request.user
        p.valide_at = timezone.now()
        p.save()
        log_action('rejet_perte', 'logistique', p)
        return Response(PerteSerializer(p).data)

    @action(detail=False, methods=['get'])
    def statistiques(self, request):
        qs = self.filter_queryset(self.get_queryset()).filter(statut='validee')
        val = F('quantite') * F('cout_unitaire')
        return Response({
            'valeur_totale': float(qs.aggregate(t=Sum(val))['t'] or 0),
            'nb': qs.count(),
            'en_attente': self.get_queryset().filter(statut='declaree').count(),
            'par_motif': [{'motif': r['motif'], 'valeur': float(r['v'] or 0), 'nb': r['n']}
                          for r in qs.values('motif').annotate(v=Sum(val), n=Count('id')).order_by('-v')],
            'top_produits': [{'produit': r['produit__designation'], 'valeur': float(r['v'] or 0)}
                             for r in qs.values('produit__designation').annotate(v=Sum(val)).order_by('-v')[:10]],
        })


class RetourFournisseurViewSet(ScopedViewSet):
    queryset = RetourFournisseur.objects.select_related('fournisseur', 'magasin').prefetch_related('lignes__produit')
    serializer_class = RetourFournisseurSerializer
    audit_module = 'logistique'
    perm_read = ['logistique.voir', 'achats.voir']
    perm_write = ['logistique.gerer', 'achats.gerer']
    filterset_fields = ['fournisseur', 'statut']
    search_fields = ['reference', 'fournisseur__raison_sociale', 'motif']

    @action(detail=True, methods=['post'])
    def valider(self, request, pk=None):
        from apps.stocks.services import sortie
        with transaction.atomic():
            r = RetourFournisseur.objects.select_for_update().get(pk=self.get_object().pk)
            if r.statut != 'brouillon':
                raise BusinessError('Retour déjà validé.')
            if not r.lignes.exists():
                raise BusinessError('Ajoutez au moins un produit.')
            for l in r.lignes.select_related('produit', 'lot'):
                sortie(l.produit, r.magasin, l.quantite, 'retour_fournisseur', user=request.user,
                       reference=r.reference, motif=f'Retour {r.fournisseur} : {r.motif}', lot=l.lot)
            r.statut = 'valide'
            r.save(update_fields=['statut', 'updated_at'])
        log_action('validation_retour_fournisseur', 'logistique', r)
        return Response(RetourFournisseurSerializer(r).data)

    @action(detail=True, methods=['post'])
    def avoir(self, request, pk=None):
        from apps.comptabilite.services import ecriture_retour_fournisseur, safe_ecriture
        r = self.get_object()
        if r.statut != 'valide':
            raise BusinessError("Le retour doit être validé avant l'enregistrement de l'avoir.")
        r.numero_avoir = (request.data.get('numero_avoir') or '')[:60]
        r.statut = 'avoir_recu'
        r.save(update_fields=['numero_avoir', 'statut', 'updated_at'])
        safe_ecriture(ecriture_retour_fournisseur, r)
        log_action('avoir_fournisseur', 'logistique', r)
        return Response(RetourFournisseurSerializer(r).data)

    @action(detail=True, methods=['post'])
    def annuler(self, request, pk=None):
        r = self.get_object()
        if r.statut != 'brouillon':
            raise BusinessError('Seul un brouillon peut être annulé.')
        r.statut = 'annule'
        r.save(update_fields=['statut', 'updated_at'])
        return Response(RetourFournisseurSerializer(r).data)


@api_view(['GET'])
def tableau_bord_logistique(request):
    if not user_can(request.user, 'logistique.voir'):
        return Response({'detail': 'Droits insuffisants.'}, status=403)
    from apps.stocks.models import Lot, Transfert
    today = timezone.localdate()
    mag = None if request.user.has_perm_code('multi_magasin') else request.user.magasin_id
    f = {'magasin_id': mag} if mag else {}
    liv = Livraison.objects.filter(**f)
    pertes = Perte.objects.filter(**f, statut='validee', valide_at__date__gte=today.replace(day=1))
    return Response({
        'livraisons_jour': liv.filter(date_prevue__date=today).count(),
        'livraisons_en_cours': liv.filter(statut='en_cours').count(),
        'livraisons_echec': liv.filter(statut='echec').count(),
        'transferts_en_cours': Transfert.objects.filter(statut='expedie').count(),
        'pertes_mois': float(pertes.aggregate(t=Sum(F('quantite') * F('cout_unitaire')))['t'] or 0),
        'pertes_a_valider': Perte.objects.filter(**f, statut='declaree').count(),
        'lots_perimant_7j': Lot.objects.filter(**f, statut='actif', quantite_restante__gt=0,
                                               date_peremption__lte=today + timedelta(days=7)).count(),
        'retours_fournisseurs_ouverts': RetourFournisseur.objects.filter(**f, statut__in=['brouillon', 'valide']).count(),
        'prochaines_livraisons': LivraisonSerializer(liv.filter(statut__in=['planifiee', 'en_cours'])
                                                     .order_by('date_prevue')[:8], many=True).data,
    })
