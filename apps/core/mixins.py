from django.http import HttpResponse
from rest_framework import viewsets
from rest_framework.decorators import action

from .exports import build_pdf, build_xlsx, resolve
from .permissions import ModulePermission


def _log(*args, **kwargs):
    from apps.accounts.audit import log_action
    log_action(*args, **kwargs)


class MagasinScopedMixin:
    """
    Restreint les données au magasin de l'utilisateur, sauf s'il dispose
    de la permission « multi_magasin ». Le paramètre ?magasin=<id> filtre.
    """
    magasin_field = 'magasin'

    def scope_queryset(self, qs):
        user = self.request.user
        field = self.magasin_field
        if not field:
            return qs
        if not user.has_perm_code('multi_magasin') and user.magasin_id:
            qs = qs.filter(**{field: user.magasin_id})
        mag = self.request.query_params.get('magasin')
        if mag:
            qs = qs.filter(**{field: mag})
        return qs

    def get_queryset(self):
        return self.scope_queryset(super().get_queryset())


class ExportMixin:
    """Ajoute /export/?format=xlsx|pdf à une vue liste (documents PDF & Excel)."""
    export_fields = None        # [('champ.pointe', 'Libellé'), ...]
    export_title = None

    @action(detail=False, methods=['get'])
    def export(self, request):
        fields = self.export_fields or [('id', 'ID'), ('__str__', 'Libellé')]
        qs = self.filter_queryset(self.get_queryset())[:5000]
        headers = [label for _, label in fields]
        rows = [[resolve(obj, path) for path, _ in fields] for obj in qs]
        title = self.export_title or self.__class__.__name__.replace('ViewSet', '')
        fmt = request.query_params.get('format_export') or request.query_params.get('fmt') or 'xlsx'
        if fmt == 'pdf':
            content = build_pdf(title, headers, rows)
            resp = HttpResponse(content, content_type='application/pdf')
            resp['Content-Disposition'] = f'attachment; filename="{title}.pdf"'
        else:
            content = build_xlsx(title, headers, rows)
            resp = HttpResponse(content, content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            resp['Content-Disposition'] = f'attachment; filename="{title}.xlsx"'
        _log('export', self.audit_module, details={'format': fmt, 'lignes': len(rows), 'titre': title})
        return resp


class BaseViewSet(ExportMixin, viewsets.ModelViewSet):
    """ViewSet standard : permissions par rôle, audit, export, created_by."""
    permission_classes = [ModulePermission]
    audit_module = 'general'
    perm_read = None
    perm_write = None
    perm_delete = None
    perm_actions = {}

    def perform_create(self, serializer):
        model = serializer.Meta.model
        extra = {}
        if any(f.name == 'created_by' for f in model._meta.get_fields()):
            extra['created_by'] = self.request.user
        obj = serializer.save(**extra)
        _log('creation', self.audit_module, obj)
        return obj

    def perform_update(self, serializer):
        before = {k: serializer.instance.__dict__.get(k) for k in serializer.validated_data.keys()}
        obj = serializer.save()
        changes = {k: {'avant': str(before.get(k)), 'apres': str(getattr(obj, k, ''))}
                   for k in serializer.validated_data.keys()
                   if str(before.get(k)) != str(getattr(obj, k, '')) and not k.endswith('photo')}
        _log('modification', self.audit_module, obj, details={'changements': changes})
        return obj

    def perform_destroy(self, instance):
        _log('suppression', self.audit_module, instance, niveau='warning')
        instance.delete()


class ScopedViewSet(MagasinScopedMixin, BaseViewSet):
    pass
