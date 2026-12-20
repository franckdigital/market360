from django.contrib import admin

from .models import Caisse, Magasin, Parametres, Taxe

for m in (Parametres, Magasin, Taxe, Caisse):
    admin.site.register(m)
