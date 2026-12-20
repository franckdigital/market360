from django.contrib.auth import authenticate
from django.db.models import Q

from apps.core.exceptions import BusinessError

from .audit import log_action
from .models import User


def find_user(login):
    return User.objects.filter(Q(username__iexact=login) | Q(email__iexact=login)).first()


def verify_credentials(payload, motif_action='identification', obj=None):
    """Vérifie l'identité d'un utilisateur présent au poste (login + code PIN ou mot de passe), sans exiger de droit."""
    if not payload or not payload.get('login'):
        raise BusinessError('Identifiant obligatoire.', code='identification_requise')
    user = find_user(payload['login'])
    ok = False
    if user and user.is_active:
        if payload.get('pin'):
            ok = user.check_pin(str(payload['pin']))
        elif payload.get('password'):
            ok = authenticate(username=user.username, password=payload['password']) is not None
    if not ok:
        log_action('identification_refusee', 'securite', obj, details={'login': payload.get('login'), 'action': motif_action},
                   niveau='warning')
        raise BusinessError('Identifiant, code PIN ou mot de passe incorrect.', code='identification_invalide',
                            status_code=403)
    return user


def authorize_supervisor(payload, perm, motif_action='autorisation', obj=None):
    """
    Vérifie l'autorisation d'un responsable habilité (login + mot de passe ou code PIN).
    payload = {'login': ..., 'password': ...} ou {'login': ..., 'pin': ...}
    """
    if not payload or not payload.get('login'):
        raise BusinessError("Autorisation d'un responsable habilité requise.", code='autorisation_requise', status_code=403)
    user = find_user(payload['login'])
    ok = False
    if user and user.is_active:
        if payload.get('pin'):
            ok = user.check_pin(str(payload['pin']))
        elif payload.get('password'):
            ok = authenticate(username=user.username, password=payload['password']) is not None
    if not ok:
        log_action('autorisation_refusee', 'securite', obj, details={'login': payload.get('login'), 'action': motif_action},
                   niveau='warning')
        raise BusinessError('Identifiants du responsable invalides.', code='autorisation_invalide', status_code=403)
    if not user.has_perm_code(perm):
        log_action('autorisation_refusee', 'securite', obj, details={'login': user.username, 'action': motif_action,
                                                                    'raison': 'droits insuffisants'}, niveau='warning')
        raise BusinessError("Ce responsable n'est pas habilité pour cette opération.", code='autorisation_insuffisante',
                            status_code=403)
    log_action('autorisation_accordee', 'securite', obj, details={'superviseur': user.username, 'action': motif_action},
               niveau='warning')
    return user
