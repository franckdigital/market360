import secrets
from datetime import timedelta

import pyotp
from django.contrib.auth import authenticate
from django.core import signing
from django.db.models import Count
from django.utils import timezone
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action, api_view, permission_classes, authentication_classes
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

from apps.core.middleware import get_client_ip
from apps.core.mixins import BaseViewSet
from apps.core.permissions import Can, ModulePermission

from .audit import log_action
from .models import AuditLog, LoginHistory, Role, User
from .permissions_catalog import CATALOG, SENSITIVE_ROLES
from .serializers import (AuditLogSerializer, LoginHistorySerializer, ProfileSerializer, RoleSerializer,
                          UserSerializer)
from .services import authorize_supervisor, find_user

MAX_ATTEMPTS = 5
LOCK_MINUTES = 15


def _tokens(user, request):
    refresh = RefreshToken.for_user(user)
    refresh['role'] = user.role.code if user.role else None
    user.last_login = timezone.now()
    user.failed_attempts = 0
    user.locked_until = None
    user.save(update_fields=['last_login', 'failed_attempts', 'locked_until'])
    LoginHistory.objects.create(user=user, identifiant=user.username, succes=True, ip=get_client_ip(request),
                                user_agent=request.META.get('HTTP_USER_AGENT', '')[:255])
    return {'access': str(refresh.access_token), 'refresh': str(refresh),
            'user': UserSerializer(user, context={'request': request}).data}


def _fail(request, login, user, motif):
    LoginHistory.objects.create(user=user, identifiant=login[:150], succes=False, motif=motif,
                                ip=get_client_ip(request), user_agent=request.META.get('HTTP_USER_AGENT', '')[:255])


@api_view(['POST'])
@permission_classes([AllowAny])
@authentication_classes([])  # endpoint public : un jeton périmé ne doit jamais bloquer
def login_view(request):
    login = (request.data.get('login') or request.data.get('username') or request.data.get('email') or '').strip()
    password = request.data.get('password') or ''
    user = find_user(login) if login else None
    if user and user.locked_until and user.locked_until > timezone.now():
        _fail(request, login, user, 'compte verrouillé')
        mins = int((user.locked_until - timezone.now()).total_seconds() // 60) + 1
        return Response({'detail': f'Compte temporairement verrouillé. Réessayez dans {mins} min.'}, status=423)
    auth_user = authenticate(username=user.username, password=password) if user else None
    if auth_user is None:
        if user:
            user.failed_attempts += 1
            if user.failed_attempts >= MAX_ATTEMPTS:
                user.locked_until = timezone.now() + timedelta(minutes=LOCK_MINUTES)
                log_action('verrouillage_compte', 'securite', user, niveau='critique', user=user,
                           details={'tentatives': user.failed_attempts})
            user.save(update_fields=['failed_attempts', 'locked_until'])
        _fail(request, login, user, 'identifiants invalides')
        return Response({'detail': 'Identifiants incorrects. Veuillez réessayer.'}, status=401)
    if not auth_user.is_active:
        _fail(request, login, auth_user, 'compte désactivé')
        return Response({'detail': 'Ce compte est désactivé.'}, status=403)
    if auth_user.mfa_enabled:
        token = signing.dumps({'uid': auth_user.pk}, salt='mfa')
        return Response({'mfa_required': True, 'mfa_token': token, 'user_id': auth_user.pk, 'mfa_method': 'totp'})
    return Response(_tokens(auth_user, request))


@api_view(['POST'])
@permission_classes([AllowAny])
@authentication_classes([])  # endpoint public : un jeton périmé ne doit jamais bloquer
def mfa_verify_view(request):
    try:
        data = signing.loads(request.data.get('mfa_token', ''), salt='mfa', max_age=300)
    except signing.BadSignature:
        return Response({'detail': 'Session expirée, reconnectez-vous.'}, status=401)
    user = User.objects.filter(pk=data['uid'], is_active=True).first()
    code = str(request.data.get('code', '')).replace(' ', '')
    if not user or not user.mfa_secret or not pyotp.TOTP(user.mfa_secret).verify(code, valid_window=1):
        if user:
            _fail(request, user.username, user, 'code MFA invalide')
        return Response({'detail': 'Code de vérification invalide.'}, status=401)
    return Response(_tokens(user, request))


@api_view(['POST'])
def logout_view(request):
    try:
        RefreshToken(request.data.get('refresh')).blacklist()
    except (TokenError, Exception):
        pass
    log_action('deconnexion', 'securite')
    return Response(status=status.HTTP_205_RESET_CONTENT)


@api_view(['GET', 'PATCH'])
def me_view(request):
    if request.method == 'PATCH':
        s = ProfileSerializer(request.user, data=request.data, partial=True)
        s.is_valid(raise_exception=True)
        s.save()
    data = UserSerializer(request.user).data
    data['mfa_recommande'] = bool(request.user.role and request.user.role.code in SENSITIVE_ROLES)
    return Response(data)


@api_view(['POST'])
def change_password_view(request):
    from django.contrib.auth.password_validation import validate_password
    user = request.user
    if not user.check_password(request.data.get('old_password', '')):
        return Response({'detail': 'Mot de passe actuel incorrect.'}, status=400)
    new = request.data.get('new_password', '')
    validate_password(new, user)
    user.set_password(new)
    user.must_change_password = False
    user.save()
    log_action('changement_mot_de_passe', 'securite', user)
    return Response({'detail': 'Mot de passe modifié.'})


@api_view(['POST'])
def set_pin_view(request):
    pin = str(request.data.get('pin', ''))
    if not pin.isdigit() or not 4 <= len(pin) <= 8:
        return Response({'detail': 'Le code PIN doit comporter 4 à 8 chiffres.'}, status=400)
    if not request.user.check_password(request.data.get('password', '')):
        return Response({'detail': 'Mot de passe incorrect.'}, status=400)
    request.user.set_pin(pin)
    request.user.save(update_fields=['pin_hash'])
    log_action('definition_pin', 'securite', request.user)
    return Response({'detail': 'Code PIN enregistré.'})


@api_view(['POST'])
def mfa_setup_view(request):
    secret = pyotp.random_base32()
    request.user.mfa_secret = secret
    request.user.mfa_enabled = False
    request.user.save(update_fields=['mfa_secret', 'mfa_enabled'])
    uri = pyotp.TOTP(secret).provisioning_uri(name=request.user.email, issuer_name='Market360')
    return Response({'secret': secret, 'otpauth_uri': uri})


@api_view(['POST'])
def mfa_enable_view(request):
    code = str(request.data.get('code', '')).replace(' ', '')
    if not request.user.mfa_secret or not pyotp.TOTP(request.user.mfa_secret).verify(code, valid_window=1):
        return Response({'detail': 'Code invalide.'}, status=400)
    request.user.mfa_enabled = True
    request.user.save(update_fields=['mfa_enabled'])
    log_action('activation_mfa', 'securite', request.user, niveau='warning')
    return Response({'detail': 'Double authentification activée.'})


@api_view(['POST'])
def mfa_disable_view(request):
    if not request.user.check_password(request.data.get('password', '')):
        return Response({'detail': 'Mot de passe incorrect.'}, status=400)
    request.user.mfa_enabled = False
    request.user.mfa_secret = ''
    request.user.save(update_fields=['mfa_enabled', 'mfa_secret'])
    log_action('desactivation_mfa', 'securite', request.user, niveau='warning')
    return Response({'detail': 'Double authentification désactivée.'})


@api_view(['POST'])
def supervisor_verify_view(request):
    """Vérifie une autorisation responsable (ex. remise exceptionnelle) sans effectuer d'opération."""
    sup = authorize_supervisor(request.data, request.data.get('permission', 'ventes.autoriser'),
                               request.data.get('motif', 'verification'))
    return Response({'ok': True, 'superviseur': {'id': sup.id, 'nom': str(sup)}})


@api_view(['GET'])
def responsables_view(request):
    """
    Responsables habilités pour une autorisation (liste déroulante des formulaires d'annulation, de remise…).
    ?permission=ventes.annuler (défaut) · seuls les comptes actifs du magasin, avec indication du code PIN.
    """
    perm = request.query_params.get('permission') or 'ventes.annuler'
    if perm not in {'ventes.annuler', 'ventes.autoriser', 'ventes.rembourser', 'paiements.validation_manuelle',
                    'caisse.ouvrir'}:
        perm = 'ventes.annuler'
    u = request.user
    mag = None if u.has_perm_code('multi_magasin') else u.magasin_id
    out = []
    for r in User.objects.filter(is_active=True).select_related('role'):
        if r.pk == u.pk or not r.has_perm_code(perm):
            continue
        if mag and r.magasin_id not in (None, mag) and not r.has_perm_code('multi_magasin'):
            continue
        out.append({'id': r.pk, 'username': r.username, 'nom': str(r), 'role': r.role.nom if r.role else
                    ('Administrateur' if r.is_superuser else ''), 'has_pin': bool(r.pin_hash)})
    return Response(sorted(out, key=lambda x: (not x['has_pin'], x['nom'])))


# Droits de caisse qu'un administrateur peut accorder individuellement (Paramètres › Autorisations de caisse)
DROITS_CAISSE = [
    ('ventes.annuler', 'Annuler une vente sans responsable'),
    ('ventes.autoriser', 'Autoriser remises et annulations des autres (responsable de caisse)'),
    ('ventes.rembourser', 'Faire un retour / remboursement'),
    ('ventes.remise', 'Accorder des remises'),
    ('caisse.valider_cloture', 'Reprendre une caisse et valider les clôtures'),
]


@api_view(['GET', 'POST'])
@permission_classes([Can.code('admin.utilisateurs', 'admin.parametres')])
def autorisations_caisse_view(request):
    """
    GET  : personnel de caisse et droits accordés individuellement.
    POST : {user, permission, accorde: true|false} — tracé dans le journal d'audit.
    """
    codes = dict(DROITS_CAISSE)
    if request.method == 'POST':
        user = User.objects.filter(pk=request.data.get('user')).first()
        code = request.data.get('permission')
        if not user or code not in codes:
            from apps.core.exceptions import BusinessError
            raise BusinessError('Utilisateur ou autorisation invalide.')
        extra = [c for c in (user.permissions_supplementaires or []) if c != code]
        if request.data.get('accorde'):
            extra.append(code)
        user.permissions_supplementaires = extra
        user.save(update_fields=['permissions_supplementaires'])
        log_action('autorisation_individuelle_' + ('accordee' if request.data.get('accorde') else 'retiree'),
                   'administration', user, niveau='warning', details={'permission': code, 'libelle': codes[code]})
    gens = [u for u in User.objects.filter(is_active=True).select_related('role', 'magasin')
            if u.has_perm_code('ventes.vendre') and not u.is_superuser]
    return Response({
        'droits': [{'code': c, 'libelle': l} for c, l in DROITS_CAISSE],
        'utilisateurs': [{
            'id': u.pk, 'nom': str(u), 'username': u.username, 'role': u.role.nom if u.role else '',
            'magasin': u.magasin.nom if u.magasin else '', 'has_pin': bool(u.pin_hash),
            'par_role': [c for c in codes if c in u.permissions_role or '*' in u.permissions_role],
            'accordes': [c for c in (u.permissions_supplementaires or []) if c in codes],
        } for u in gens]})


@api_view(['GET'])
def permissions_catalog_view(request):
    return Response([{'groupe': g, 'permissions': [{'code': c, 'label': l} for c, l in perms]}
                     for g, perms in CATALOG])


class RoleViewSet(BaseViewSet):
    queryset = Role.objects.all()
    serializer_class = RoleSerializer
    audit_module = 'administration'
    perm_read = 'admin.roles'
    perm_write = 'admin.roles'
    search_fields = ['nom', 'code']

    def perform_destroy(self, instance):
        from apps.core.exceptions import BusinessError
        if instance.is_system:
            raise BusinessError('Un rôle système ne peut pas être supprimé.')
        if instance.users.exists():
            raise BusinessError('Ce rôle est attribué à des utilisateurs.')
        super().perform_destroy(instance)


class UserViewSet(BaseViewSet):
    queryset = User.objects.select_related('role', 'magasin').all()
    serializer_class = UserSerializer
    audit_module = 'administration'
    perm_read = 'admin.utilisateurs'
    perm_write = 'admin.utilisateurs'
    filterset_fields = ['role', 'magasin', 'is_active']
    search_fields = ['username', 'email', 'first_name', 'last_name', 'telephone']
    ordering_fields = ['first_name', 'last_login', 'date_joined']
    export_fields = [('username', 'Identifiant'), ('get_full_name', 'Nom'), ('email', 'Email'),
                     ('role.nom', 'Rôle'), ('magasin.nom', 'Magasin'), ('is_active', 'Actif'),
                     ('last_login', 'Dernière connexion')]
    export_title = 'Utilisateurs'

    def perform_destroy(self, instance):
        from apps.core.exceptions import BusinessError
        if instance == self.request.user:
            raise BusinessError('Vous ne pouvez pas supprimer votre propre compte.')
        # On désactive plutôt que de supprimer (traçabilité)
        instance.is_active = False
        instance.save(update_fields=['is_active'])
        log_action('desactivation', 'administration', instance, niveau='warning')

    @action(detail=True, methods=['post'])
    def activer(self, request, pk=None):
        u = self.get_object()
        u.is_active = True
        u.failed_attempts = 0
        u.locked_until = None
        u.save()
        log_action('activation', 'administration', u)
        return Response(UserSerializer(u).data)

    @action(detail=True, methods=['post'])
    def desactiver(self, request, pk=None):
        u = self.get_object()
        if u == request.user:
            return Response({'detail': 'Impossible de désactiver votre propre compte.'}, status=400)
        u.is_active = False
        u.save(update_fields=['is_active'])
        log_action('desactivation', 'administration', u, niveau='warning')
        return Response(UserSerializer(u).data)

    @action(detail=True, methods=['post'])
    def reinitialiser_mot_de_passe(self, request, pk=None):
        u = self.get_object()
        temp = 'M360-' + secrets.token_urlsafe(6)
        u.set_password(temp)
        u.must_change_password = True
        u.failed_attempts = 0
        u.locked_until = None
        u.save()
        log_action('reinitialisation_mot_de_passe', 'administration', u, niveau='warning')
        return Response({'mot_de_passe_temporaire': temp})

    @action(detail=True, methods=['post'])
    def reinitialiser_mfa(self, request, pk=None):
        u = self.get_object()
        u.mfa_enabled = False
        u.mfa_secret = ''
        u.save(update_fields=['mfa_enabled', 'mfa_secret'])
        log_action('reinitialisation_mfa', 'administration', u, niveau='warning')
        return Response(UserSerializer(u).data)


class LoginHistoryViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    queryset = LoginHistory.objects.select_related('user')
    serializer_class = LoginHistorySerializer
    permission_classes = [Can.code('audit.voir', 'admin.utilisateurs')]
    filterset_fields = ['user', 'succes']
    search_fields = ['identifiant', 'ip']


class AuditLogViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    queryset = AuditLog.objects.select_related('user')
    serializer_class = AuditLogSerializer
    permission_classes = [Can.code('audit.voir')]
    filterset_fields = {'module': ['exact'], 'action': ['exact'], 'niveau': ['exact'], 'user': ['exact'],
                        'created_at': ['gte', 'lte', 'date']}
    search_fields = ['objet_repr', 'action', 'module']

    @action(detail=False)
    def stats(self, request):
        since = timezone.now() - timedelta(days=7)
        qs = AuditLog.objects.filter(created_at__gte=since)
        return Response({
            'total_7j': qs.count(),
            'critiques_7j': qs.filter(niveau='critique').count(),
            'avertissements_7j': qs.filter(niveau='warning').count(),
            'par_module': list(qs.values('module').annotate(n=Count('id')).order_by('-n')[:10]),
            'connexions_echouees_7j': LoginHistory.objects.filter(created_at__gte=since, succes=False).count(),
            'connexions_7j': LoginHistory.objects.filter(created_at__gte=since, succes=True).count(),
            'comptes_verrouilles': User.objects.filter(locked_until__gt=timezone.now()).count(),
            'utilisateurs_sans_mfa_sensibles': User.objects.filter(
                is_active=True, role__code__in=SENSITIVE_ROLES, mfa_enabled=False).count(),
        })
