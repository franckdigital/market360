from rest_framework.decorators import api_view
from rest_framework.response import Response

from apps.accounts.audit import log_action
from apps.core.mixins import BaseViewSet, MagasinScopedMixin

from .models import Caisse, Magasin, Parametres, Taxe
from .serializers import CaisseSerializer, MagasinSerializer, ParametresSerializer, TaxeSerializer


@api_view(['GET', 'PATCH'])
def parametres_view(request):
    obj = Parametres.get()
    if request.method == 'PATCH':
        if not request.user.has_perm_code('admin.parametres'):
            return Response({'detail': "Droits insuffisants."}, status=403)
        s = ParametresSerializer(obj, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
        log_action('modification', 'parametres', obj, details={'champs': list(request.data.keys())})
        return Response(s.data)
    return Response(ParametresSerializer(obj).data)


class MagasinViewSet(BaseViewSet):
    queryset = Magasin.objects.select_related('responsable').all()
    serializer_class = MagasinSerializer
    audit_module = 'administration'
    perm_read = None  # liste consultable par tout utilisateur connecté (sélecteurs)
    perm_write = 'admin.etablissements'
    filterset_fields = ['type', 'actif', 'ville']
    search_fields = ['nom', 'code', 'ville', 'commune']
    export_fields = [('code', 'Code'), ('nom', 'Nom'), ('type', 'Type'), ('ville', 'Ville'), ('commune', 'Commune'),
                     ('telephone', 'Téléphone'), ('responsable', 'Responsable'), ('actif', 'Actif')]
    export_title = 'Etablissements'


class TaxeViewSet(BaseViewSet):
    queryset = Taxe.objects.all()
    serializer_class = TaxeSerializer
    audit_module = 'administration'
    perm_write = 'admin.etablissements'
    pagination_class = None

    def perform_create(self, serializer):
        obj = super().perform_create(serializer)
        if obj.par_defaut:
            Taxe.objects.exclude(pk=obj.pk).update(par_defaut=False)

    def perform_update(self, serializer):
        obj = super().perform_update(serializer)
        if obj.par_defaut:
            Taxe.objects.exclude(pk=obj.pk).update(par_defaut=False)


class CaisseViewSet(MagasinScopedMixin, BaseViewSet):
    queryset = Caisse.objects.select_related('magasin', 'caissier_attitre').all()
    serializer_class = CaisseSerializer
    audit_module = 'administration'
    perm_write = 'admin.etablissements'
    filterset_fields = ['magasin', 'type', 'actif']
    search_fields = ['nom', 'code']
