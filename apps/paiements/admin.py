from django.contrib import admin

from .models import LigneReleve, OperateurMobileMoney, ReleveOperateur, Reversement, TransactionMobileMoney

for m in (OperateurMobileMoney, TransactionMobileMoney, Reversement, ReleveOperateur, LigneReleve):
    admin.site.register(m)
