from django.contrib import admin

from .models import CompteComptable, Ecriture, Exercice, Journal, LigneEcriture

for m in (CompteComptable, Journal, Exercice, Ecriture, LigneEcriture):
    admin.site.register(m)
