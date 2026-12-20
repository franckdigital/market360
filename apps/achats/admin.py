from django.contrib import admin

from .models import BonCommande, FactureFournisseur, Fournisseur, Reception, ReglementFournisseur

for m in (Fournisseur, BonCommande, Reception, FactureFournisseur, ReglementFournisseur):
    admin.site.register(m)
