"""Notifications adressées aux responsables (cloche web et mobile, actualisée en continu)."""
# Droits (du rôle) qui font d'un utilisateur un destinataire des alertes sensibles de caisse :
# responsables / superviseurs, directeur, comptable, administrateur.
DROITS_DESTINATAIRES = {'*', 'ventes.autoriser', 'ventes.annuler', 'caisse.valider_cloture', 'comptabilite.voir',
                        'audit.voir'}


def destinataires(magasin_id=None, exclure=None):
    from .models import User
    out = []
    for u in User.objects.filter(is_active=True).select_related('role'):
        if exclure and u.pk in exclure:
            continue
        if magasin_id and u.magasin_id not in (None, magasin_id) and not u.has_perm_code('multi_magasin'):
            continue
        # Seuls les droits du rôle comptent : une caissière autorisée individuellement n'est pas « responsable »
        if u.is_superuser or DROITS_DESTINATAIRES & set(u.permissions_role):
            out.append(u)
    return out


def notifier_responsables(titre, message, *, categorie='', niveau='warning', lien='', obj=None, magasin_id=None,
                          exclure=None):
    """Crée une notification pour chaque responsable concerné. Ne bloque jamais l'opération métier."""
    from .models import Notification
    try:
        users = destinataires(magasin_id, exclure)
        Notification.objects.bulk_create([Notification(
            user=u, titre=titre[:150], message=message[:500], niveau=niveau, categorie=categorie, lien=lien[:255],
            objet_type=obj.__class__.__name__ if obj is not None else '',
            objet_id=str(getattr(obj, 'pk', '') or '') if obj is not None else '') for u in users])
        return len(users)
    except Exception:  # noqa: BLE001 — la notification ne doit jamais empêcher l'annulation
        return 0
