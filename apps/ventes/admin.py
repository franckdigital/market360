from django.contrib import admin

from .models import LigneVente, Paiement, Retour, ScanSession, SessionCaisse, Vente


class LigneInline(admin.TabularInline):
    model = LigneVente
    extra = 0


class PaiementInline(admin.TabularInline):
    model = Paiement
    extra = 0


@admin.register(Vente)
class VenteAdmin(admin.ModelAdmin):
    list_display = ('numero', 'magasin', 'caissier', 'total_ttc', 'statut', 'created_at')
    list_filter = ('statut', 'magasin')
    search_fields = ('numero',)
    inlines = [LigneInline, PaiementInline]


for m in (SessionCaisse, Retour, ScanSession):
    admin.site.register(m)
