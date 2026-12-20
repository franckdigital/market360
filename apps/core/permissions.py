from rest_framework.permissions import BasePermission, SAFE_METHODS

READ_ACTIONS = {'list', 'retrieve', 'export', 'metadata'}


def user_can(user, code):
    if not user or not user.is_authenticated:
        return False
    return user.has_perm_code(code)


class ModulePermission(BasePermission):
    """
    Contrôle d'accès par rôle. La vue déclare :
      perm_read   = 'produits.voir'
      perm_write  = 'produits.gerer'
      perm_delete = 'produits.supprimer'   (défaut : perm_write)
      perm_actions = {'annuler': 'ventes.annuler', ...}
    """
    message = "Vous n'avez pas les droits nécessaires pour cette opération."

    def has_permission(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return False
        action = getattr(view, 'action', None)
        actions = getattr(view, 'perm_actions', {}) or {}
        if action in actions:
            code = actions[action]
        elif action in READ_ACTIONS or (action is None and request.method in SAFE_METHODS):
            code = getattr(view, 'perm_read', None)
        elif action == 'destroy':
            code = getattr(view, 'perm_delete', None) or getattr(view, 'perm_write', None)
        else:
            code = getattr(view, 'perm_write', None)
        if code is None:
            return True
        codes = code if isinstance(code, (list, tuple)) else [code]
        return any(request.user.has_perm_code(c) for c in codes)


class Can(BasePermission):
    """Usage : permission_classes = [Can.code('bi.voir')]"""
    required = None

    @classmethod
    def code(cls, *codes):
        return type(f'Can_{"_".join(c.replace(".", "_") for c in codes)}', (cls,), {'required': codes})

    def has_permission(self, request, view):
        return any(user_can(request.user, c) for c in (self.required or []))
