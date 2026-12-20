"""
Alimente une base vide (production) avec le même contenu que la base locale.

Le seed est généré en local avec :
    python -X utf8 manage.py dumpdata --natural-foreign --exclude contenttypes --exclude auth.permission \
        --exclude token_blacklist --exclude sessions --exclude admin.logentry --indent 1 \
        --output seed/market360.json
et les images produits sont copiées dans seed/media/.

En production :
    python manage.py migrate
    python manage.py seed_market360            # refuse si la base contient déjà des données
    python manage.py seed_market360 --force    # VIDE la base puis recharge le seed
"""
import shutil
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

SEED_DIR = Path(settings.BASE_DIR) / 'seed'


class Command(BaseCommand):
    help = "Charge le seed Market360 (copie de la base locale) et les images produits."

    def add_arguments(self, parser):
        parser.add_argument('--fichier', default=str(SEED_DIR / 'market360.json'),
                            help="Fixture JSON à charger (défaut : seed/market360.json).")
        parser.add_argument('--force', action='store_true',
                            help="Vide TOUTE la base avant de charger le seed.")
        parser.add_argument('--sans-media', action='store_true',
                            help="Ne copie pas les images de seed/media vers MEDIA_ROOT.")

    def handle(self, *args, **opts):
        fixture = Path(opts['fichier'])
        if not fixture.exists():
            raise CommandError(f"Seed introuvable : {fixture}")

        User = get_user_model()
        if User.objects.exists():
            if not opts['force']:
                raise CommandError(
                    "La base contient déjà des données. Relancez avec --force pour la VIDER "
                    "puis recharger le seed (action irréversible).")
            self.stdout.write(self.style.WARNING("Vidage de la base…"))
            call_command('flush', interactive=False, verbosity=0)

        self.stdout.write(f"Chargement de {fixture.name}…")
        with transaction.atomic():
            call_command('loaddata', str(fixture), verbosity=1)

        if not opts['sans_media']:
            self._copier_media()

        self.stdout.write(self.style.SUCCESS(
            f"Seed chargé : {User.objects.count()} utilisateurs. "
            "Mot de passe des comptes de démonstration : celui de la base locale."))

    def _copier_media(self):
        src = SEED_DIR / 'media'
        if not src.is_dir():
            self.stdout.write("Pas de dossier seed/media : images non copiées.")
            return
        dst = Path(settings.MEDIA_ROOT)
        n = 0
        for f in src.rglob('*'):
            if f.is_file():
                cible = dst / f.relative_to(src)
                cible.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, cible)
                n += 1
        self.stdout.write(f"{n} fichiers média copiés vers {dst}.")
