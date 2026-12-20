from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.models import AbstractUser
from django.db import models


class Role(models.Model):
    code = models.SlugField(max_length=40, unique=True)
    nom = models.CharField(max_length=100)
    description = models.CharField(max_length=255, blank=True)
    permissions = models.JSONField(default=list, blank=True)
    is_system = models.BooleanField(default=False)
    couleur = models.CharField(max_length=9, default='#059669')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['nom']

    def __str__(self):
        return self.nom


class User(AbstractUser):
    email = models.EmailField(unique=True)
    telephone = models.CharField(max_length=30, blank=True)
    role = models.ForeignKey(Role, null=True, blank=True, on_delete=models.SET_NULL, related_name='users')
    magasin = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL,
                                related_name='utilisateurs')
    poste = models.CharField(max_length=100, blank=True)
    pin_hash = models.CharField(max_length=128, blank=True)
    mfa_enabled = models.BooleanField(default=False)
    mfa_secret = models.CharField(max_length=64, blank=True)
    must_change_password = models.BooleanField(default=False)
    failed_attempts = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    permissions_supplementaires = models.JSONField(
        default=list, blank=True, help_text='Droits accordés individuellement, en plus de ceux du rôle')

    class Meta:
        ordering = ['first_name', 'last_name']

    def __str__(self):
        return self.get_full_name() or self.username

    # ── Autorisations ──
    @property
    def permission_codes(self):
        if self.is_superuser:
            return ['*']
        perms = list(self.role.permissions) if self.role else []
        return perms + [p for p in (self.permissions_supplementaires or []) if p not in perms]

    @property
    def permissions_role(self):
        """Droits du seul rôle (sans les autorisations individuelles)."""
        if self.is_superuser:
            return ['*']
        return list(self.role.permissions) if self.role else []

    def has_perm_code(self, code):
        if not self.is_active:
            return False
        if self.is_superuser:
            return True
        perms = self.permission_codes
        if '*' in perms or code in perms:
            return True
        module = code.split('.')[0]
        return f'{module}.*' in perms

    # ── Code PIN (autorisation responsable en caisse) ──
    def set_pin(self, pin):
        self.pin_hash = make_password(pin) if pin else ''

    def check_pin(self, pin):
        return bool(self.pin_hash) and check_password(pin, self.pin_hash)


class LoginHistory(models.Model):
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='connexions')
    identifiant = models.CharField(max_length=150)
    succes = models.BooleanField(default=False)
    motif = models.CharField(max_length=120, blank=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class AuditLog(models.Model):
    NIVEAUX = [('info', 'Information'), ('warning', 'Attention'), ('critique', 'Critique')]
    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name='audits')
    action = models.CharField(max_length=60)
    module = models.CharField(max_length=60)
    objet_type = models.CharField(max_length=80, blank=True)
    objet_id = models.CharField(max_length=40, blank=True)
    objet_repr = models.CharField(max_length=255, blank=True)
    details = models.JSONField(default=dict, blank=True)
    niveau = models.CharField(max_length=10, choices=NIVEAUX, default='info')
    ip = models.GenericIPAddressField(null=True, blank=True)
    magasin = models.ForeignKey('organisation.Magasin', null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['module', 'action'])]

    def __str__(self):
        return f'{self.created_at:%d/%m/%Y %H:%M} {self.action} {self.objet_repr}'


class Notification(models.Model):
    """Notification adressée à un utilisateur (annulation de vente, reprise de caisse…), affichée par la cloche."""
    NIVEAUX = [('info', 'Information'), ('warning', 'Attention'), ('critique', 'Critique')]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    titre = models.CharField(max_length=150)
    message = models.CharField(max_length=500)
    niveau = models.CharField(max_length=10, choices=NIVEAUX, default='info')
    categorie = models.CharField(max_length=40, blank=True, help_text='ex. annulation_vente, reprise_caisse')
    lien = models.CharField(max_length=255, blank=True)
    objet_type = models.CharField(max_length=80, blank=True)
    objet_id = models.CharField(max_length=40, blank=True)
    lue_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['user', 'lue_at'])]

    def __str__(self):
        return f'{self.user} · {self.titre}'
