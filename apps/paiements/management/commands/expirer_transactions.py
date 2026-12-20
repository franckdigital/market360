"""Expire les transactions Mobile Money sans confirmation et revérifie celles en attente (à planifier toutes les 5 min)."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Expire / revérifie les transactions Mobile Money en attente'

    def handle(self, *args, **opts):
        from apps.paiements.services import expirer_transactions
        n = expirer_transactions()
        self.stdout.write(self.style.SUCCESS(f'{n or 0} transaction(s) expirée(s).'))
