from django.contrib import admin

from .models import CompteTresorerie, Depense, MouvementTresorerie

for m in (CompteTresorerie, MouvementTresorerie, Depense):
    admin.site.register(m)
