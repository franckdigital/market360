"""Restauration d'une sauvegarde MySQL. Opération destructive : confirmation obligatoire.

Usage : python manage.py restauration backups/market360_20260101_020000.sql.gz --confirmer
"""
import gzip
import os
import subprocess

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Restaure une sauvegarde de la base de données (écrase les données actuelles)'

    def add_arguments(self, parser):
        parser.add_argument('fichier')
        parser.add_argument('--confirmer', action='store_true', help='Confirme l\'écrasement des données')

    def handle(self, *args, **opts):
        f = opts['fichier']
        if not os.path.isfile(f):
            raise CommandError(f'Fichier introuvable : {f}')
        if not opts['confirmer']:
            raise CommandError('Ajoutez --confirmer : toutes les données actuelles seront remplacées.')
        db = settings.DATABASES['default']
        if 'mysql' not in db['ENGINE']:
            raise CommandError('Restauration SQL disponible uniquement avec MySQL (utilisez loaddata sinon).')
        data = gzip.open(f, 'rb').read() if f.endswith('.gz') else open(f, 'rb').read()
        cmd = [settings.MARKET360['MYSQL_PATH'], f"--host={db.get('HOST') or 'localhost'}",
               f"--port={db.get('PORT') or 3306}", f"--user={db['USER']}", '--default-character-set=utf8mb4', db['NAME']]
        env = dict(os.environ, MYSQL_PWD=db.get('PASSWORD') or '')
        try:
            subprocess.run(cmd, input=data, env=env, check=True, capture_output=True)
        except FileNotFoundError:
            raise CommandError('Client mysql introuvable : renseignez MYSQL_PATH dans le fichier .env')
        except subprocess.CalledProcessError as exc:
            raise CommandError(exc.stderr.decode(errors='ignore')[:500])
        from apps.accounts.audit import log_action
        log_action('restauration', 'securite', details={'fichier': os.path.basename(f)}, niveau='critique')
        self.stdout.write(self.style.SUCCESS('Restauration terminée.'))
