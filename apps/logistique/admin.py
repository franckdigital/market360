from django.contrib import admin

from .models import Emplacement, LigneRetourFournisseur, Livraison, Perte, RetourFournisseur, Transporteur

for m in (Emplacement, Transporteur, Livraison, Perte, RetourFournisseur, LigneRetourFournisseur):
    admin.site.register(m)
