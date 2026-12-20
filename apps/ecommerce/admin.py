from django.contrib import admin

from .models import CommandeClient, LigneCommandeClient


class LigneInline(admin.TabularInline):
    model = LigneCommandeClient
    extra = 0


@admin.register(CommandeClient)
class CommandeAdmin(admin.ModelAdmin):
    list_display = ['numero', 'nom_client', 'telephone', 'statut', 'total_ttc', 'paye', 'created_at']
    list_filter = ['statut', 'mode_paiement', 'paye']
    inlines = [LigneInline]
