"""Ferme automatiquement les caisses restées ouvertes après l'heure de fermeture (23h59 par défaut).

Planification : chaque jour à 23h59 (ou toutes les 15 min) — Planificateur de tâches Windows / cron.
"""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Ferme les sessions de caisse oubliées après l\'heure de fermeture automatique'

    def handle(self, *args, **opts):
        from apps.ventes.services import fermer_sessions_expirees
        fermees = fermer_sessions_expirees()
        for s in fermees:
            self.stdout.write(f'  {s.reference} ({s.caisse.nom} — {s.caissier}) fermée automatiquement')
        self.stdout.write(self.style.SUCCESS(f'{len(fermees)} caisse(s) fermée(s) automatiquement'))
