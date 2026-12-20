"""
Market360 — SuperMarket Pro
Configuration Django (MySQL, sans Docker).
"""
import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')


def env(key, default=None):
    return os.environ.get(key, default)


def env_bool(key, default=False):
    return str(env(key, default)).lower() in ('1', 'true', 'yes', 'on')


SECRET_KEY = env('SECRET_KEY', 'dev-insecure-change-me-market360')
DEBUG = env_bool('DEBUG', True)
ALLOWED_HOSTS = [h.strip() for h in env('ALLOWED_HOSTS', '*').split(',')]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    # Tiers
    'rest_framework',
    'rest_framework_simplejwt',
    'rest_framework_simplejwt.token_blacklist',
    'corsheaders',
    'django_filters',
    # Applications métier (1 app = 1 lot fonctionnel)
    'apps.core',
    'apps.accounts',        # Lot 1 & 14 — utilisateurs, rôles, sécurité, audit
    'apps.organisation',    # Lot 1 — établissements, caisses, taxes, paramètres
    'apps.catalogue',       # Lot 2 — produits & codes-barres
    'apps.achats',          # Lot 3 — fournisseurs & achats
    'apps.stocks',          # Lot 4 — stocks & inventaires
    'apps.ventes',          # Lot 5 — caisse & ventes (POS)
    'apps.paiements',       # Lot 6 — Mobile Money & rapprochement
    'apps.clients',         # Lot 7 — clients & fidélité
    'apps.promotions',      # Lot 8 — prix & promotions
    'apps.tresorerie',      # Lot 9 — trésorerie
    'apps.comptabilite',    # Lot 10 — comptabilité SYSCOHADA
    'apps.rh',              # Lot 11 — ressources humaines
    'apps.logistique',      # Lot 12 — logistique
    'apps.reporting',       # Lot 13 & 15 — BI, assistant, prévisions
    'apps.ecommerce',       # Lot 15 — commerce électronique
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'apps.core.middleware.RequestContextMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [{
    'BACKEND': 'django.template.backends.django.DjangoTemplates',
    'DIRS': [],
    'APP_DIRS': True,
    'OPTIONS': {'context_processors': [
        'django.template.context_processors.request',
        'django.contrib.auth.context_processors.auth',
        'django.contrib.messages.context_processors.messages',
    ]},
}]

WSGI_APPLICATION = 'config.wsgi.application'

# ─── Base de données : MySQL ──────────────────────────────────────────────────
# DB_ENGINE=sqlite n'est prévu que pour les tests automatisés rapides.
if env('DB_ENGINE', 'mysql') == 'sqlite':
    DATABASES = {'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'test.sqlite3',
    }}
else:
    DATABASES = {'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': env('DB_NAME', 'market360'),
        'USER': env('DB_USER', 'root'),
        'PASSWORD': env('DB_PASSWORD', ''),
        'HOST': env('DB_HOST', '127.0.0.1'),
        'PORT': env('DB_PORT', '3306'),
        'OPTIONS': {
            'charset': 'utf8mb4',
            'init_command': "SET sql_mode='STRICT_TRANS_TABLES'",
        },
        'TEST': {'CHARSET': 'utf8mb4', 'COLLATION': 'utf8mb4_unicode_ci'},
        # Fuseau de la connexion = fuseau de l'application : Django n'utilise plus CONVERT_TZ(),
        # qui renvoie NULL quand les tables de fuseaux MySQL ne sont pas chargées (cas par défaut
        # sous Windows) et casse tous les filtres « par jour ». Abidjan = UTC+0 sans heure d'été :
        # les données déjà enregistrées restent identiques.
        'TIME_ZONE': env('DB_TIME_ZONE', 'Africa/Abidjan'),
    }}

AUTH_USER_MODEL = 'accounts.User'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
]

LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'Africa/Abidjan'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ─── API ──────────────────────────────────────────────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': ('rest_framework_simplejwt.authentication.JWTAuthentication',),
    'DEFAULT_PERMISSION_CLASSES': ('rest_framework.permissions.IsAuthenticated',),
    'DEFAULT_PAGINATION_CLASS': 'apps.core.pagination.StandardPagination',
    'PAGE_SIZE': 25,
    'DEFAULT_FILTER_BACKENDS': (
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ),
    'EXCEPTION_HANDLER': 'apps.core.exceptions.api_exception_handler',
    'DATETIME_FORMAT': '%Y-%m-%dT%H:%M:%S%z',
    'COERCE_DECIMAL_TO_STRING': False,
}

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=int(env('JWT_ACCESS_MINUTES', 60))),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=int(env('JWT_REFRESH_DAYS', 7))),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': True,
    'AUTH_HEADER_TYPES': ('Bearer',),
}

CORS_ALLOWED_ORIGINS = [o.strip() for o in env(
    'CORS_ALLOWED_ORIGINS', 'http://localhost:5173,https://localhost:5173,http://127.0.0.1:5173').split(',')]
CORS_ALLOW_ALL_ORIGINS = DEBUG

# Production derrière Nginx (HTTPS terminé par Nginx)
CSRF_TRUSTED_ORIGINS = [o.strip() for o in env('CSRF_TRUSTED_ORIGINS', '').split(',') if o.strip()]
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True
if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# ─── Métier ───────────────────────────────────────────────────────────────────
MARKET360 = {
    # Mobile Money : "sandbox" (simulation intégrée) ou "live" (API opérateurs)
    'MOMO_MODE': env('MOMO_MODE', 'sandbox'),
    'MOMO_WEBHOOK_SECRET': env('MOMO_WEBHOOK_SECRET', 'change-me-webhook-secret'),
    'MOMO_TRANSACTION_TIMEOUT_MIN': int(env('MOMO_TRANSACTION_TIMEOUT_MIN', 15)),
    'MTN_MOMO_BASE_URL': env('MTN_MOMO_BASE_URL', 'https://sandbox.momodeveloper.mtn.com'),
    'MTN_MOMO_SUBSCRIPTION_KEY': env('MTN_MOMO_SUBSCRIPTION_KEY', ''),
    'MTN_MOMO_API_USER': env('MTN_MOMO_API_USER', ''),
    'MTN_MOMO_API_KEY': env('MTN_MOMO_API_KEY', ''),
    'MTN_MOMO_TARGET_ENV': env('MTN_MOMO_TARGET_ENV', 'sandbox'),
    'ORANGE_MONEY_BASE_URL': env('ORANGE_MONEY_BASE_URL', 'https://api.orange.com'),
    'ORANGE_MONEY_CLIENT_ID': env('ORANGE_MONEY_CLIENT_ID', ''),
    'ORANGE_MONEY_CLIENT_SECRET': env('ORANGE_MONEY_CLIENT_SECRET', ''),
    'ORANGE_MONEY_MERCHANT_KEY': env('ORANGE_MONEY_MERCHANT_KEY', ''),
    'WAVE_API_BASE_URL': env('WAVE_API_BASE_URL', 'https://api.wave.com'),
    'WAVE_API_KEY': env('WAVE_API_KEY', ''),
    'MOOV_API_BASE_URL': env('MOOV_API_BASE_URL', ''),
    'MOOV_API_KEY': env('MOOV_API_KEY', ''),
    'PUBLIC_BASE_URL': env('PUBLIC_BASE_URL', 'http://localhost:8000'),
    'FRAIS_LIVRAISON': int(env('FRAIS_LIVRAISON', '1000')),
    # Sauvegardes
    'BACKUP_DIR': env('BACKUP_DIR', str(BASE_DIR / 'backups')),
    'BACKUP_EXTERNAL_DIR': env('BACKUP_EXTERNAL_DIR', ''),
    'MYSQLDUMP_PATH': env('MYSQLDUMP_PATH', 'mysqldump'),
    'MYSQL_PATH': env('MYSQL_PATH', 'mysql'),
}

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {'console': {'class': 'logging.StreamHandler'}},
    'root': {'handlers': ['console'], 'level': 'INFO'},
}
