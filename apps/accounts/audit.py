from apps.core.middleware import get_client_ip, get_current_request


def log_action(action, module, obj=None, details=None, niveau='info', user=None):
    """Journalise une opération (Lot 14 — traçabilité)."""
    from .models import AuditLog
    request = get_current_request()
    if user is None and request is not None and getattr(request, 'user', None) and request.user.is_authenticated:
        user = request.user
    try:
        AuditLog.objects.create(
            user=user or None,  # user=False : action du système (pas d'attribution à la requête)
            action=action,
            module=module,
            objet_type=obj.__class__.__name__ if obj is not None else '',
            objet_id=str(getattr(obj, 'pk', '') or '') if obj is not None else '',
            objet_repr=str(obj)[:255] if obj is not None else '',
            details=_safe(details or {}),
            niveau=niveau,
            ip=get_client_ip(request),
            magasin_id=getattr(user, 'magasin_id', None) if user else None,
        )
    except Exception:  # la journalisation ne doit jamais bloquer une opération
        pass


def _safe(value):
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)
