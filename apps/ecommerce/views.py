from django.conf import settings
from django.db.models import Count, Q, Sum
from django.utils import timezone
from rest_framework import serializers
from rest_framework.decorators import action, api_view, permission_classes, throttle_classes, authentication_classes
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle

from apps.core.exceptions import BusinessError
from apps.core.mixins import ScopedViewSet

from . import services
from .models import CommandeClient, LigneCommandeClient


class LigneCommandeSerializer(serializers.ModelSerializer):
    produit_code = serializers.CharField(source='produit.code', read_only=True)
    emplacement = serializers.CharField(source='produit.emplacement', read_only=True, default='')

    class Meta:
        model = LigneCommandeClient
        exclude = ['commande']


class CommandeSerializer(serializers.ModelSerializer):
    lignes = LigneCommandeSerializer(many=True, read_only=True)
    statut_display = serializers.CharField(source='get_statut_display', read_only=True)
    mode_paiement_display = serializers.CharField(source='get_mode_paiement_display', read_only=True)
    mode_livraison_display = serializers.CharField(source='get_mode_livraison_display', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    vente_numero = serializers.CharField(source='vente.numero', read_only=True, default=None)
    total_a_payer = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)
    nb_articles = serializers.SerializerMethodField()
    transaction = serializers.SerializerMethodField()

    class Meta:
        model = CommandeClient
        fields = '__all__'

    def get_nb_articles(self, obj):
        return sum(float(l.quantite) for l in obj.lignes.all())

    def get_transaction(self, obj):
        tx = obj.transactions_momo.order_by('-id').first()
        if not tx:
            return None
        return {'id': tx.id, 'reference': tx.reference, 'statut': tx.statut, 'montant': float(tx.montant),
                'qr_payload': tx.qr_payload, 'url_paiement': tx.url_paiement, 'instructions': tx.instructions,
                'operateur': tx.operateur.nom}


class CommandeViewSet(ScopedViewSet):
    queryset = CommandeClient.objects.select_related('magasin', 'vente').prefetch_related('lignes__produit')
    serializer_class = CommandeSerializer
    audit_module = 'ecommerce'
    perm_read = 'ecommerce.voir'
    perm_write = 'ecommerce.gerer'
    http_method_names = ['get', 'post', 'head', 'options']
    filterset_fields = {'statut': ['exact', 'in'], 'mode_livraison': ['exact'], 'mode_paiement': ['exact'],
                        'paye': ['exact'], 'created_at': ['date__gte', 'date__lte']}
    search_fields = ['numero', 'nom_client', 'telephone']
    export_fields = [('numero', 'N°'), ('created_at', 'Date'), ('nom_client', 'Client'), ('telephone', 'Téléphone'),
                     ('get_mode_livraison_display', 'Livraison'), ('get_mode_paiement_display', 'Paiement'),
                     ('total_a_payer', 'Montant'), ('get_statut_display', 'Statut')]
    export_title = 'Commandes en ligne'

    def create(self, request, *args, **kwargs):
        from apps.organisation.models import Magasin
        mag = Magasin.objects.filter(pk=request.data.get('magasin') or request.user.magasin_id).first()
        if not mag:
            raise BusinessError('Magasin requis.')
        cmd = services.creer_commande(request.data, mag, request.user)
        return Response(CommandeSerializer(cmd).data, status=201)

    @action(detail=True, methods=['post'])
    def statut(self, request, pk=None):
        cmd = services.changer_statut(self.get_object(), request.data.get('statut'), request.user,
                                      request.data.get('motif', ''))
        return Response(CommandeSerializer(cmd).data)

    @action(detail=True, methods=['post'])
    def preparer_ligne(self, request, pk=None):
        cmd = self.get_object()
        ligne = cmd.lignes.filter(pk=request.data.get('ligne')).first()
        if not ligne:
            raise BusinessError('Ligne introuvable.')
        ligne.preparee = bool(request.data.get('preparee', True))
        ligne.save(update_fields=['preparee'])
        return Response(CommandeSerializer(cmd).data)

    @action(detail=False, methods=['get'])
    def statistiques(self, request):
        qs = self.get_queryset()
        today = timezone.localdate()
        return Response({
            'a_traiter': qs.filter(statut__in=['nouvelle', 'confirmee']).count(),
            'en_preparation': qs.filter(statut='en_preparation').count(),
            'pretes': qs.filter(statut='prete').count(),
            'en_livraison': qs.filter(statut='en_livraison').count(),
            'livrees_jour': qs.filter(statut='livree', livree_at__date=today).count(),
            'ca_jour': float(qs.filter(statut='livree', livree_at__date=today)
                             .aggregate(t=Sum('total_ttc'))['t'] or 0),
            'par_statut': list(qs.values('statut').annotate(n=Count('id'))),
        })


# ═══════════════════════════════ API PUBLIQUE (boutique en ligne) ═══════════════════════════════
class PublicThrottle(AnonRateThrottle):
    rate = '60/min'


def _magasin(request):
    from apps.organisation.models import Magasin
    mid = request.query_params.get('magasin') or (request.data.get('magasin') if request.method == 'POST' else None)
    qs = Magasin.objects.filter(actif=True).exclude(type='entrepot')
    return (qs.filter(pk=mid).first() if mid else None) or qs.first()


@api_view(['GET'])
@permission_classes([AllowAny])
@authentication_classes([])  # endpoint public : un jeton périmé ne doit jamais bloquer
@throttle_classes([PublicThrottle])
def boutique(request):
    """Catalogue public : produits visibles en ligne, prix (promotions incluses) et disponibilité."""
    from apps.catalogue.models import Categorie, Produit
    from apps.organisation.models import Magasin, Parametres
    from apps.promotions.engine import prix_base, prix_promo_affiche, promotions_actives
    from apps.stocks.models import Stock
    mag = _magasin(request)
    if not mag:
        return Response({'produits': [], 'categories': [], 'magasins': []})
    qs = Produit.objects.filter(actif=True, visible_en_ligne=True).select_related('categorie', 'taxe', 'unite')
    if request.query_params.get('categorie'):
        qs = qs.filter(categorie_id=request.query_params['categorie'])
    if request.query_params.get('q'):
        q = request.query_params['q']
        qs = qs.filter(Q(designation__icontains=q) | Q(codes_barres__code=q)).distinct()
    qs = list(qs[:500])  # liste matérialisée : MySQL refuse LIMIT dans une sous-requête IN
    stocks = {s.produit_id: s.disponible for s in Stock.objects.filter(magasin=mag, produit_id__in=[p.id for p in qs])}
    promos = promotions_actives(mag.id)
    produits = []
    for p in qs:
        prix_promo, promo = prix_promo_affiche(p, mag.id, promos)
        dispo = float(stocks.get(p.id, 0))
        produits.append({
            'id': p.id, 'designation': p.designation, 'description': p.description,
            'photo': p.photo.url if p.photo else None,
            'categorie': p.categorie_id, 'categorie_nom': p.categorie.nom if p.categorie else None,
            'prix': float(prix_base(p, mag.id)), 'prix_promo': float(prix_promo) if prix_promo else None,
            'promotion': promo.nom if promo else None, 'unite': p.unite.code if p.unite else '',
            'vendu_au_poids': p.vendu_au_poids, 'disponible': dispo > 0, 'stock': max(dispo, 0),
        })
    if request.query_params.get('promo'):
        produits = [p for p in produits if p['prix_promo']]
    par = Parametres.get()
    return Response({
        'enseigne': par.nom_enseigne, 'slogan': par.slogan,
        'magasin': {'id': mag.id, 'nom': mag.nom, 'adresse': mag.adresse, 'telephone': mag.telephone},
        'magasins': [{'id': m.id, 'nom': m.nom, 'commune': m.commune} for m in
                     Magasin.objects.filter(actif=True).exclude(type='entrepot')],
        'categories': [{'id': c.id, 'nom': c.nom} for c in Categorie.objects.filter(produits__visible_en_ligne=True)
                       .distinct()],
        'produits': produits,
    })


@api_view(['POST'])
@permission_classes([AllowAny])
@authentication_classes([])  # endpoint public : un jeton périmé ne doit jamais bloquer
@throttle_classes([PublicThrottle])
def commander(request):
    mag = _magasin(request)
    if not mag:
        raise BusinessError('Aucun magasin disponible.')
    data = dict(request.data)
    data.pop('frais_livraison', None)  # fixés côté serveur
    if data.get('mode_livraison') == 'livraison':
        data['frais_livraison'] = getattr(settings, 'MARKET360', {}).get('FRAIS_LIVRAISON', 1000)
    cmd = services.creer_commande(data, mag)
    tx = None
    if cmd.mode_paiement != 'a_la_livraison':
        tx = services.initier_paiement(cmd, request.data.get('telephone_paiement', ''))
    out = CommandeSerializer(cmd).data
    out['transaction'] = CommandeSerializer().get_transaction(cmd) if tx else None
    return Response(out, status=201)


@api_view(['GET'])
@permission_classes([AllowAny])
@authentication_classes([])  # endpoint public : un jeton périmé ne doit jamais bloquer
@throttle_classes([PublicThrottle])
def suivi(request, numero):
    """Suivi d'une commande : numéro + téléphone requis (aucune donnée sans les deux)."""
    cmd = CommandeClient.objects.filter(numero=numero, telephone=request.query_params.get('telephone', '')).first()
    if not cmd:
        return Response({'detail': 'Commande introuvable.'}, status=404)
    return Response(CommandeSerializer(cmd).data)


@api_view(['POST'])
@permission_classes([AllowAny])
@authentication_classes([])  # endpoint public : un jeton périmé ne doit jamais bloquer
@throttle_classes([PublicThrottle])
def simuler_paiement(request, numero):
    """Sandbox : simule la confirmation opérateur pour une commande en ligne."""
    from apps.paiements.services import confirmer_transaction
    if settings.MARKET360['MOMO_MODE'] != 'sandbox':
        raise BusinessError('Simulation désactivée.', status_code=403)
    cmd = CommandeClient.objects.filter(numero=numero, telephone=request.data.get('telephone', '')).first()
    if not cmd:
        return Response({'detail': 'Commande introuvable.'}, status=404)
    tx = cmd.transactions_momo.filter(statut='en_attente').first()
    if not tx:
        raise BusinessError('Aucun paiement en attente.')
    confirmer_transaction(tx, f'SBXWEB{timezone.now():%H%M%S}{tx.id}', 'simulation', {'simulation': True})
    cmd.refresh_from_db()
    return Response(CommandeSerializer(cmd).data)
