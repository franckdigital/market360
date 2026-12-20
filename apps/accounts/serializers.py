from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers
from apps.core.fields import NomField

from .models import AuditLog, LoginHistory, Role, User


class RoleSerializer(serializers.ModelSerializer):
    nb_utilisateurs = serializers.IntegerField(source='users.count', read_only=True)

    class Meta:
        model = Role
        fields = ['id', 'code', 'nom', 'description', 'permissions', 'is_system', 'couleur', 'nb_utilisateurs']
        read_only_fields = ['is_system']


class UserSerializer(serializers.ModelSerializer):
    role_nom = serializers.CharField(source='role.nom', read_only=True)
    role_code = serializers.CharField(source='role.code', read_only=True)
    magasin_nom = serializers.CharField(source='magasin.nom', read_only=True)
    permissions = serializers.ListField(source='permission_codes', read_only=True)
    password = serializers.CharField(write_only=True, required=False, allow_blank=True)
    full_name = serializers.CharField(source='get_full_name', read_only=True)
    has_pin = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = ['id', 'username', 'email', 'first_name', 'last_name', 'full_name', 'telephone', 'role', 'role_nom',
                  'role_code', 'magasin', 'magasin_nom', 'poste', 'is_active', 'is_superuser', 'mfa_enabled',
                  'must_change_password', 'last_login', 'date_joined', 'permissions', 'password', 'has_pin']
        read_only_fields = ['is_superuser', 'mfa_enabled', 'last_login', 'date_joined']

    def get_has_pin(self, obj):
        return bool(obj.pin_hash)

    def validate_password(self, value):
        if value:
            validate_password(value)
        return value

    def create(self, validated):
        pwd = validated.pop('password', None)
        user = User(**validated)
        if pwd:
            user.set_password(pwd)
        else:
            user.set_unusable_password()
        user.must_change_password = True
        user.save()
        return user

    def update(self, instance, validated):
        pwd = validated.pop('password', None)
        for k, v in validated.items():
            setattr(instance, k, v)
        if pwd:
            instance.set_password(pwd)
        instance.save()
        return instance


class ProfileSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = ['first_name', 'last_name', 'email', 'telephone']


class LoginHistorySerializer(serializers.ModelSerializer):
    user_nom = NomField(source='user')

    class Meta:
        model = LoginHistory
        fields = '__all__'


class AuditLogSerializer(serializers.ModelSerializer):
    user_nom = NomField(source='user', default='Système')

    class Meta:
        model = AuditLog
        fields = '__all__'
