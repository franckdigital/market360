from datetime import timedelta

from django.db import transaction
from django.db.models import Q, Sum
from django.db.models.functions import TruncDate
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
from apps.core.utils import dec

from .models import CompteTresorerie, Depense, MouvementTresorerie
from .services import enregistrer_mouvement, transfert_fonds


class CompteSerializer(serializers.ModelSerializer):
    solde = serializers.DecimalField(max_digits=16, decimal_places=2, read_only=True)
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True, default=None)

    class Meta:
        model = CompteTresorerie
        fields = '__all__'
        read_only_fields = ['created_by']


class MouvementSerializer(serializers.ModelSerializer):
    compte_nom = serializers.CharField(source='compte.nom', read_only=True)
    categorie_display = serializers.CharField(source='get_categorie_display', read_only=True)
    created_by_nom = NomField(source='created_by', default=None)

    class Meta:
        model = MouvementTresorerie
        fields = '__all__'
        read_only_fields = ['reference', 'statut', 'rapproche', 'date_rapprochement', 'created_by', 'session_caisse',
                            'mouvement_lie']


class DepenseSerializer(serializers.ModelSerializer):
    categorie_display = serializers.CharField(source='get_categorie_display', read_only=True)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    compte_nom = serializers.CharField(source='compte.nom', read_only=True, default=None)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True, default=None)
    approuvee_par_nom = NomField(source='approuvee_par', default=None)

    class Meta:
        model = Depense
        fields = '__all__'
        read_only_fields = ['reference', 'statut', 'approuvee_par', 'mouvement', 'created_by']


class CompteTresorerieViewSet(BaseViewSet):
    queryset = CompteTresorerie.objects.select_related('magasin')
    serializer_class = CompteSerializer
    audit_module = 'tresorerie'
    perm_read = ['tresorerie.voir', 'tresorerie.gerer', 'paiements.rapprochement']
    perm_write = 'tresorerie.gerer'
    filterset_fields = ['type', 'magasin', 'actif', 'operateur']
    search_fields = ['nom', 'code', 'numero']
    pagination_class = None

    def perform_destroy(self, instance):
        if instance.mouvements.exists():
            raise BusinessError('Ce compte a des mouvements : désactivez-le plutôt.')
        super().perform_destroy(instance)

    @action(detail=True)
    def releve(self, request, pk=None):
        compte = self.get_object()
        d1 = request.query_params.get('du') or (timezone.localdate() - timedelta(days=30)).isoformat()
        d2 = request.query_params.get('au') or timezone.localdate().isoformat()
        avant = compte.mouvements.filter(statut='valide', date__lt=d1).aggregate(
            e=Sum('montant', filter=Q(type='entree')), s=Sum('montant', filter=Q(type='sortie')))
        solde_ouverture = compte.solde_initial + (avant['e'] or 0) - (avant['s'] or 0)
        mvts = compte.mouvements.filter(statut='valide', date__gte=d1, date__lte=d2).order_by('date', 'id')
        solde = solde_ouverture
        lignes = []
        for m in mvts:
            solde += m.montant if m.type == 'entree' else -m.montant
            d = MouvementSerializer(m).data
            d['solde'] = float(solde)
            lignes.append(d)
        return Response({'compte': CompteSerializer(compte).data, 'solde_ouverture': float(solde_ouverture),
                         'solde_cloture': float(solde), 'mouvements': lignes})


class MouvementTresorerieViewSet(BaseViewSet):
    queryset = MouvementTresorerie.objects.select_related('compte', 'created_by')
    serializer_class = MouvementSerializer
    audit_module = 'tresorerie'
    perm_read = 'tresorerie.voir'
    perm_write = 'tresorerie.gerer'
    perm_actions = {'annuler': 'tresorerie.gerer', 'rapprocher': ['tresorerie.gerer', 'paiements.rapprochement'],
                    'transfert': 'tresorerie.gerer'}
    filterset_fields = {'compte': ['exact'], 'type': ['exact'], 'categorie': ['exact'], 'statut': ['exact'],
                        'rapproche': ['exact'], 'date': ['gte', 'lte']}
    search_fields = ['reference', 'libelle', 'tiers', 'reference_source']
    export_fields = [('date', 'Date'), ('reference', 'Référence'), ('compte.nom', 'Compte'), ('type', 'Type'),
                     ('categorie', 'Catégorie'), ('libelle', 'Libellé'), ('tiers', 'Tiers'), ('montant', 'Montant'),
                     ('rapproche', 'Rapproché'), ('statut', 'Statut')]
    export_title = 'Mouvements de tresorerie'
    http_method_names = ['get', 'post', 'head', 'options']

    def perform_create(self, serializer):
        vd = serializer.validated_data
        if vd['categorie'] in ('recette_ventes', 'paiement_fournisseur', 'reversement_momo'):
            raise BusinessError('Cette catégorie est alimentée automatiquement (clôtures, règlements, reversements).')
        serializer.save(reference=next_reference('MT', daily=True), created_by=self.request.user)
        m = serializer.instance
        from apps.comptabilite.services import ecriture_mouvement_tresorerie, safe_ecriture
        safe_ecriture(ecriture_mouvement_tresorerie, m)
        log_action('creation', 'tresorerie', m, details={'montant': str(m.montant), 'type': m.type})

    @action(detail=True, methods=['post'])
    def annuler(self, request, pk=None):
        m = self.get_object()
        if m.reference_source or m.session_caisse_id:
            raise BusinessError('Mouvement généré automatiquement : annulez le document source.')
        if m.rapproche:
            raise BusinessError('Mouvement déjà rapproché.')
        m.statut = 'annule'
        m.save(update_fields=['statut'])
        log_action('annulation', 'tresorerie', m, niveau='warning', details={'motif': request.data.get('motif', '')})
        return Response(MouvementSerializer(m).data)

    @action(detail=False, methods=['post'])
    def rapprocher(self, request):
        ids = request.data.get('ids') or []
        valeur = bool(request.data.get('rapproche', True))
        n = MouvementTresorerie.objects.filter(pk__in=ids, statut='valide').update(
            rapproche=valeur, date_rapprochement=timezone.localdate() if valeur else None)
        log_action('rapprochement', 'tresorerie', details={'nb': n, 'rapproche': valeur})
        return Response({'mis_a_jour': n})

    @action(detail=False, methods=['post'])
    def transfert(self, request):
        """Dépôt en banque, retrait, transfert interne entre deux comptes."""
        src = CompteTresorerie.objects.filter(pk=request.data.get('source')).first()
        dst = CompteTresorerie.objects.filter(pk=request.data.get('destination')).first()
        montant = dec(request.data.get('montant') or 0)
        if not src or not dst or montant <= 0:
            raise BusinessError('Comptes et montant obligatoires.')
        if src.type != 'mobile_money' and montant > src.solde:
            raise BusinessError(f'Solde insuffisant sur {src.nom} ({src.solde:.0f}).')
        cat = request.data.get('categorie') or ('depot_banque' if dst.type == 'banque' and src.type == 'caisse'
                                                 else 'retrait' if src.type == 'banque' and dst.type == 'caisse'
                                                 else 'transfert')
        libelle = request.data.get('libelle') or f'{dict(MouvementTresorerie.CATEGORIES)[cat]} : {src} → {dst}'
        ref = next_reference('TF', width=6)
        sortie, entree = transfert_fonds(src, dst, montant, libelle, request.user, categorie=cat,
                                         date=request.data.get('date'), reference_source=ref)
        from apps.comptabilite.services import ecriture_transfert, safe_ecriture
        safe_ecriture(ecriture_transfert, sortie, entree, dec(0))
        log_action('transfert_fonds', 'tresorerie', sortie, details={'source': src.nom, 'destination': dst.nom,
                                                                       'montant': str(montant)})
        return Response({'sortie': MouvementSerializer(sortie).data, 'entree': MouvementSerializer(entree).data},
                        status=201)


class DepenseViewSet(ScopedViewSet):
    queryset = Depense.objects.select_related('compte', 'magasin', 'approuvee_par')
    serializer_class = DepenseSerializer
    audit_module = 'tresorerie'
    perm_read = 'tresorerie.voir'
    perm_write = 'tresorerie.gerer'
    perm_actions = {'valider': 'depenses.valider', 'rejeter': 'depenses.valider', 'payer': 'tresorerie.gerer'}
    filterset_fields = {'statut': ['exact'], 'categorie': ['exact'], 'magasin': ['exact'], 'date': ['gte', 'lte']}
    search_fields = ['reference', 'libelle', 'beneficiaire']
    export_fields = [('date', 'Date'), ('reference', 'Référence'), ('categorie', 'Catégorie'), ('libelle', 'Libellé'),
                     ('beneficiaire', 'Bénéficiaire'), ('montant', 'Montant'), ('statut', 'Statut'),
                     ('approuvee_par', 'Approuvée par')]
    export_title = 'Depenses'

    def scope_queryset(self, qs):
        u = self.request.user
        if not u.has_perm_code('multi_magasin') and u.magasin_id:
            qs = qs.filter(Q(magasin_id=u.magasin_id) | Q(magasin__isnull=True))
        return qs

    def perform_create(self, serializer):
        serializer.save(reference=next_reference('DEP', width=6), created_by=self.request.user)
        log_action('creation', 'tresorerie', serializer.instance)

    def perform_update(self, serializer):
        if serializer.instance.statut not in ('brouillon', 'rejetee'):
            raise BusinessError('Dépense déjà validée : modification impossible.')
        super().perform_update(serializer)

    def perform_destroy(self, instance):
        if instance.statut == 'payee':
            raise BusinessError('Dépense payée : suppression impossible.')
        super().perform_destroy(instance)

    @action(detail=True, methods=['post'])
    def valider(self, request, pk=None):
        d = self.get_object()
        if d.statut != 'brouillon':
            raise BusinessError('Dépense déjà traitée.')
        d.statut = 'validee'
        d.approuvee_par = request.user
        d.save(update_fields=['statut', 'approuvee_par'])
        log_action('validation_depense', 'tresorerie', d)
        return Response(DepenseSerializer(d).data)

    @action(detail=True, methods=['post'])
    def rejeter(self, request, pk=None):
        d = self.get_object()
        if d.statut != 'brouillon':
            raise BusinessError('Dépense déjà traitée.')
        d.statut = 'rejetee'
        d.approuvee_par = request.user
        d.save(update_fields=['statut', 'approuvee_par'])
        log_action('rejet_depense', 'tresorerie', d, niveau='warning', details={'motif': request.data.get('motif')})
        return Response(DepenseSerializer(d).data)

    @action(detail=True, methods=['post'])
    def payer(self, request, pk=None):
        with transaction.atomic():
            d = Depense.objects.select_for_update().get(pk=self.get_object().pk)
            if d.statut != 'validee':
                raise BusinessError('La dépense doit être validée avant paiement.')
            compte = CompteTresorerie.objects.filter(pk=request.data.get('compte') or d.compte_id).first()
            if not compte:
                raise BusinessError('Compte de paiement obligatoire.')
            if compte.type == 'caisse' and d.montant > compte.solde:
                raise BusinessError(f'Solde insuffisant sur {compte.nom}.')
            m = enregistrer_mouvement(compte, 'sortie', 'depense', d.montant, f'{d.get_categorie_display()} — {d.libelle}',
                                      request.user, tiers=d.beneficiaire, reference_source=d.reference)
            d.compte = compte
            d.mouvement = m
            d.statut = 'payee'
            d.save()
        from apps.comptabilite.services import ecriture_depense, safe_ecriture
        safe_ecriture(ecriture_depense, d)
        log_action('paiement_depense', 'tresorerie', d, details={'compte': compte.nom, 'montant': str(d.montant)})
        return Response(DepenseSerializer(d).data)


@api_view(['GET'])
def tableau_bord_tresorerie(request):
    if not user_can(request.user, 'tresorerie.voir'):
        return Response({'detail': 'Droits insuffisants.'}, status=403)
    comptes = CompteTresorerie.objects.filter(actif=True)
    soldes = [{'id': c.id, 'nom': c.nom, 'type': c.type, 'solde': float(c.solde), 'operateur': c.operateur}
              for c in comptes]
    today = timezone.localdate()
    d1 = today - timedelta(days=29)
    flux = (MouvementTresorerie.objects.filter(statut='valide', date__gte=d1)
            .exclude(categorie__in=['transfert', 'depot_banque', 'retrait', 'reversement_momo'])
            .values('date').annotate(entrees=Sum('montant', filter=Q(type='entree')),
                                     sorties=Sum('montant', filter=Q(type='sortie'))).order_by('date'))
    return Response({
        'soldes': soldes,
        'total': sum(s['solde'] for s in soldes),
        'par_type': {t: sum(s['solde'] for s in soldes if s['type'] == t) for t in ('caisse', 'banque', 'mobile_money')},
        'flux_30j': [{'date': f['date'].isoformat(), 'entrees': float(f['entrees'] or 0),
                      'sorties': float(f['sorties'] or 0)} for f in flux],
        'depenses_a_valider': Depense.objects.filter(statut='brouillon').count(),
        'depenses_a_payer': Depense.objects.filter(statut='validee').count(),
    })


@api_view(['GET'])
def prevision_tresorerie(request):
    """Prévision à 30 jours : recettes moyennes vs échéances fournisseurs et dépenses validées."""
    if not user_can(request.user, 'tresorerie.voir'):
        return Response({'detail': 'Droits insuffisants.'}, status=403)
    from apps.achats.models import FactureFournisseur
    today = timezone.localdate()
    horizon = int(request.query_params.get('jours') or 30)
    recettes = (MouvementTresorerie.objects.filter(statut='valide', type='entree', categorie='recette_ventes',
                                                   date__gte=today - timedelta(days=28))
                .aggregate(t=Sum('montant'))['t'] or 0)
    moy_jour = float(recettes) / 28
    depenses = (MouvementTresorerie.objects.filter(statut='valide', type='sortie', categorie='depense',
                                                   date__gte=today - timedelta(days=28))
                .aggregate(t=Sum('montant'))['t'] or 0)
    dep_jour = float(depenses) / 28
    solde = float(sum(c.solde for c in CompteTresorerie.objects.filter(actif=True)))
    echeances = {}
    for f in FactureFournisseur.objects.filter(statut__in=['non_payee', 'partielle'],
                                               date_echeance__lte=today + timedelta(days=horizon)):
        d = max(f.date_echeance, today)
        echeances[d] = echeances.get(d, 0) + float(f.reste_a_payer)
    serie = []
    for i in range(horizon + 1):
        d = today + timedelta(days=i)
        if i:
            solde += moy_jour - dep_jour - echeances.get(d, 0)
        else:
            solde -= echeances.get(d, 0)
        serie.append({'date': d.isoformat(), 'solde_prevu': round(solde), 'echeances': echeances.get(d, 0)})
    return Response({'recette_moyenne_jour': round(moy_jour), 'depense_moyenne_jour': round(dep_jour),
                     'total_echeances': sum(echeances.values()), 'serie': serie,
                     'alerte': min(s['solde_prevu'] for s in serie) < 0})
