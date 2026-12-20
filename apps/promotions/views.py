from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.mixins import BaseViewSet

from .models import Promotion
from .serializers import PromotionSerializer


class PromotionViewSet(BaseViewSet):
    queryset = Promotion.objects.prefetch_related('produits', 'categories', 'magasins').all()
    serializer_class = PromotionSerializer
    audit_module = 'promotions'
    perm_read = 'promotions.voir'
    perm_write = 'promotions.gerer'
    filterset_fields = ['type', 'actif', 'portee', 'cible']
    search_fields = ['nom', 'code']
    export_fields = [('code', 'Code'), ('nom', 'Nom'), ('type', 'Type'), ('valeur', 'Valeur'),
                     ('date_debut', 'Début'), ('date_fin', 'Fin'), ('statut', 'Statut')]
    export_title = 'Promotions'

    def get_queryset(self):
        qs = super().get_queryset()
        statut = self.request.query_params.get('statut')
        today = timezone.localdate()
        if statut == 'en_cours':
            qs = qs.filter(actif=True, date_debut__lte=today, date_fin__gte=today)
        elif statut == 'programmee':
            qs = qs.filter(actif=True, date_debut__gt=today)
        elif statut == 'terminee':
            qs = qs.filter(date_fin__lt=today)
        return qs

    @action(detail=False)
    def resume(self, request):
        today = timezone.localdate()
        qs = Promotion.objects.all()
        return Response({
            'en_cours': qs.filter(actif=True, date_debut__lte=today, date_fin__gte=today).count(),
            'programmees': qs.filter(actif=True, date_debut__gt=today).count(),
            'terminees': qs.filter(date_fin__lt=today).count(),
            'total': qs.count(),
        })
