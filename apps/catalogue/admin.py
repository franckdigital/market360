from django.contrib import admin

from .models import Categorie, CodeBarre, HistoriquePrix, Marque, PrixMagasin, Produit, Unite


class CodeBarreInline(admin.TabularInline):
    model = CodeBarre
    extra = 0


@admin.register(Produit)
class ProduitAdmin(admin.ModelAdmin):
    list_display = ('code', 'designation', 'categorie', 'prix_vente', 'actif')
    search_fields = ('designation', 'code', 'codes_barres__code')
    inlines = [CodeBarreInline]


for m in (Categorie, Marque, Unite, PrixMagasin, HistoriquePrix):
    admin.site.register(m)
