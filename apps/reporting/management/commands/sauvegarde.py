"""Sauvegarde de la base MySQL (mysqldump) + médias, avec copie externe et rotation.

Usage : python manage.py sauvegarde [--garder 30]
Planification Windows : Planificateur de tâches → python manage.py sauvegarde (quotidien).
"""
import gzip
import os
import shutil
import subprocess
import zipfile

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone


class Command(BaseCommand):
    help = 'Sauvegarde complète de la base de données et des fichiers médias'

    def add_arguments(self, parser):
        parser.add_argument('--garder', type=int, default=30, help='Nombre de sauvegardes conservées')

    def handle(self, *args, **opts):
        conf = settings.MARKET360
        dossier = conf['BACKUP_DIR']
        os.makedirs(dossier, exist_ok=True)
        stamp = timezone.localtime().strftime('%Y%m%d_%H%M%S')
        db = settings.DATABASES['default']
        if 'mysql' in db['ENGINE']:
            cible = os.path.join(dossier, f'market360_{stamp}.sql.gz')
            cmd = [conf['MYSQLDUMP_PATH'], f"--host={db.get('HOST') or 'localhost'}", f"--port={db.get('PORT') or 3306}",
                   f"--user={db['USER']}", '--single-transaction', '--routines', '--default-character-set=utf8mb4',
                   db['NAME']]
            env = dict(os.environ, MYSQL_PWD=db.get('PASSWORD') or '')
            try:
                proc = subprocess.run(cmd, capture_output=True, env=env, check=True)
            except FileNotFoundError:
                raise CommandError('mysqldump introuvable : renseignez MYSQLDUMP_PATH dans le fichier .env')
            except subprocess.CalledProcessError as exc:
                raise CommandError(exc.stderr.decode(errors='ignore')[:500])
            with gzip.open(cible, 'wb') as f:
                f.write(proc.stdout)
        else:
            cible = os.path.join(dossier, f'market360_{stamp}.json.gz')
            tmp = cible[:-3]
            call_command('dumpdata', '--natural-foreign', '--exclude=contenttypes', '--exclude=auth.permission',
                         '--exclude=sessions', output=tmp)
            with open(tmp, 'rb') as src, gzip.open(cible, 'wb') as dst:
                shutil.copyfileobj(src, dst)
            os.remove(tmp)
        media = str(settings.MEDIA_ROOT)
        if os.path.isdir(media) and os.listdir(media):
            with zipfile.ZipFile(os.path.join(dossier, f'medias_{stamp}.zip'), 'w', zipfile.ZIP_DEFLATED) as z:
                for root, _, files in os.walk(media):
                    for fn in files:
                        p = os.path.join(root, fn)
                        z.write(p, os.path.relpath(p, media))
        ext = conf.get('BACKUP_EXTERNAL_DIR')
        if ext:
            try:
                os.makedirs(ext, exist_ok=True)
                shutil.copy2(cible, ext)
                self.stdout.write(f'Copie externe : {ext}')
            except OSError as exc:
                self.stderr.write(f'Copie externe impossible : {exc}')
        fichiers = sorted([f for f in os.listdir(dossier) if f.startswith('market360_')], reverse=True)
        for old in fichiers[opts['garder']:]:
            os.remove(os.path.join(dossier, old))
        self.stdout.write(self.style.SUCCESS(f'Sauvegarde créée : {cible}'))
