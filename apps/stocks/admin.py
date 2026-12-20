from django.contrib import admin

from .models import Inventaire, Lot, MouvementStock, Stock, Transfert

for m in (Stock, Lot, MouvementStock, Transfert, Inventaire):
    admin.site.register(m)
