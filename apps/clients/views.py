from django.db.models import Count, Q, Sum
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.accounts.audit import log_action
from apps.core.exceptions import BusinessError
from apps.core.mixins import BaseViewSet

from .models import Client
from .serializers import ClientSerializer, MouvementPointsSerializer
from .services import mouvement_points


class ClientViewSet(BaseViewSet):
    queryset = Client.objects.all()
    serializer_class = ClientSerializer
    audit_module = 'clients'
    perm_read = ['clients.voir', 'ventes.vendre']
    perm_write = ['clients.gerer', 'ventes.vendre']
    perm_delete = 'clients.gerer'
    perm_actions = {'identifier': ['clients.voir', 'ventes.vendre'], 'ajuster_points': 'clients.gerer',
                    'historique': ['clients.voir'], 'statistiques': 'clients.voir'}
    filterset_fields = ['niveau', 'actif', 'magasin_inscription']
    search_fields = ['nom', 'prenoms', 'telephone', 'email', 'code', 'carte_fidelite']
    ordering_fields = ['nom', 'total_achats', 'points', 'derniere_visite', 'created_at']
    export_fields = [('code', 'Code'), ('nom', 'Nom'), ('prenoms', 'Prénoms'), ('telephone', 'Téléphone'),
                     ('email', 'Email'), ('niveau', 'Niveau'), ('points', 'Points'),
                     ('total_achats', 'Total achats'), ('nb_visites', 'Visites'), ('derniere_visite', 'Dernière visite')]
    export_title = 'Clients'

    @action(detail=False)
    def identifier(self, request):
        """Identification par QR de carte fidélité, téléphone ou code client (caisse)."""
        q = (request.query_params.get('q') or '').strip()
        c = Client.objects.filter(Q(carte_fidelite__iexact=q) | Q(telephone=q) | Q(code__iexact=q), actif=True).first()
        if not c:
            return Response({'detail': 'Client introuvable'}, status=404)
        return Response(ClientSerializer(c).data)

    @action(detail=True)
    def historique(self, request, pk=None):
        from apps.ventes.models import Vente
        from apps.ventes.serializers import VenteListSerializer
        c = self.get_object()
        ventes = Vente.objects.filter(client=c, statut='validee').select_related('caissier', 'magasin')[:50]
        return Response({
            'ventes': VenteListSerializer(ventes, many=True).data,
            'points': MouvementPointsSerializer(c.mouvements_points.select_related('vente')[:50], many=True).data,
        })

    @action(detail=True, methods=['post'])
    def ajuster_points(self, request, pk=None):
        c = self.get_object()
        try:
            pts = int(request.data.get('points'))
        except (TypeError, ValueError):
            raise BusinessError('Nombre de points invalide.')
        motif = request.data.get('motif') or 'Ajustement manuel'
        mouvement_points(c, pts, 'ajustement', motif)
        log_action('ajustement_points', 'clients', c, niveau='warning', details={'points': pts, 'motif': motif})
        c.refresh_from_db()
        return Response(ClientSerializer(c).data)

    @action(detail=False)
    def statistiques(self, request):
        qs = Client.objects.filter(actif=True)
        return Response({
            'total': qs.count(),
            'par_niveau': list(qs.values('niveau').annotate(n=Count('id'))),
            'points_en_circulation': qs.aggregate(p=Sum('points'))['p'] or 0,
            'top_clients': ClientSerializer(qs.order_by('-total_achats')[:10], many=True).data,
        })
