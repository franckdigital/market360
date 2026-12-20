from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import AuditLog, LoginHistory, Role, User

admin.site.register(Role)
admin.site.register(LoginHistory)
admin.site.register(AuditLog)


@admin.register(User)
class MarketUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (('Market360', {'fields': ('role', 'magasin', 'telephone', 'poste', 'mfa_enabled')}),)
    list_display = ('username', 'email', 'first_name', 'last_name', 'role', 'magasin', 'is_active')
