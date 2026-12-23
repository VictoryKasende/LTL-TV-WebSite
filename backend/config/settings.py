"""Django settings for the LTL TV project."""
from __future__ import annotations

from pathlib import Path
from datetime import timedelta

import dj_database_url
from decouple import config, Csv

BASE_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Security
# ---------------------------------------------------------------------------
SECRET_KEY = config('SECRET_KEY', default='change-me-in-production')
DEBUG = config('DEBUG', default=False, cast=bool)
ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='localhost,127.0.0.1', cast=Csv())
# The frontend's SSR fetches hit the backend over the internal Docker network
# using the service name below (see frontend `INTERNAL_API_URL` /
# `NEXT_PUBLIC_API_URL`) — that Host header must be allowed regardless of what
# public domains are configured via ALLOWED_HOSTS, or every server-rendered
# page silently loses its data (DisallowedHost -> 400 -> apiGet() -> None).
if 'backend' not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append('backend')

# Hard fail if we boot in production with the placeholder secret.
if not DEBUG and SECRET_KEY == 'change-me-in-production':
    raise RuntimeError(
        'SECRET_KEY is still the placeholder — refusing to boot in production.',
    )

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
DJANGO_APPS = [
    # Unfold MUST come before django.contrib.admin to override its templates.
    'unfold',
    'unfold.contrib.filters',
    'unfold.contrib.forms',
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
]

THIRD_PARTY_APPS = [
    'rest_framework',
    # Only for LTL Plan: its migration 0013 moved the old app logins out of
    # authtoken's table. Nothing else uses it.
    'rest_framework.authtoken',
    'rest_framework_simplejwt',
    'corsheaders',
    'cloudinary',
    'cloudinary_storage',
    'django_filters',
    'drf_spectacular',
    'simple_history',
    'taggit',
    'django_ckeditor_5',
]

LOCAL_APPS = [
    'apps.common',
    'apps.accounts',
    'apps.emissions',
    'apps.banners',
    'apps.programmes',
    'apps.temoignages',
    'apps.articles',
    'apps.contacts',
    'apps.notifications',
    'apps.about',
    'apps.dashboard',
    'apps.announcements',
    'apps.events',
    # LTL Plan, the team's planning app: its own API under /v1 and
    # calendars under /calendar (see apps/planning/api.py).
    'apps.planning',
    # Push notifications for LTL Plan: each bell notification of the app is
    # also pushed to the member's browsers (apps/planning_push, /v1/push/…).
    'apps.planning_push',
]

INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# ---------------------------------------------------------------------------
# Middleware
# ---------------------------------------------------------------------------
MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'simple_history.middleware.HistoryRequestMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'
ASGI_APPLICATION = 'config.asgi.application'

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
DATABASES = {
    'default': dj_database_url.config(
        default=config('DATABASE_URL', default='sqlite:///db.sqlite3'),
        conn_max_age=600,
    )
}

# ---------------------------------------------------------------------------
# Cache & Celery (Redis)
# ---------------------------------------------------------------------------
REDIS_URL = config('REDIS_URL', default='redis://redis:6379/0')

CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': REDIS_URL,
    }
}

# Tests never touch Redis — swap to in-memory. Also disables DRF
# throttling side-effects during the suite.
import sys as _sys  # noqa: E402
if 'test' in _sys.argv:
    CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}

CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = 'UTC'
# Every minute: send push notifications whose time has come or whose dispatch
# failed (apps/notifications/tasks.py). Beat runs inside the worker (-B).
CELERY_BEAT_SCHEDULE = {
    'dispatch-due-push-campaigns': {
        'task': 'apps.notifications.tasks.dispatch_due_campaigns',
        'schedule': 60.0,
    },
    # LTL Plan: push the app's new bell notifications (apps/planning_push).
    'push-ltl-plan-notifications': {
        'task': 'apps.planning_push.tasks.push_new_notifications',
        'schedule': 30.0,
    },
}

# Run tasks synchronously in tests (no broker needed).
import sys as _sys2  # noqa: E402
if 'test' in _sys2.argv:
    CELERY_TASK_ALWAYS_EAGER = True
    CELERY_TASK_EAGER_PROPAGATES = True

# ---------------------------------------------------------------------------
# Password validation
# ---------------------------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
     'OPTIONS': {'min_length': 10}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

AUTH_USER_MODEL = 'accounts.User'

# ---------------------------------------------------------------------------
# I18N
# ---------------------------------------------------------------------------
LANGUAGE_CODE = 'fr-fr'
# Heure de Lubumbashi / RDC Est (UTC+2, sans heure d'été) : l'admin affiche et
# saisit les dates dans ce fuseau. La base, elle, stocke toujours en UTC.
TIME_ZONE = 'Africa/Lubumbashi'
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static & media
# ---------------------------------------------------------------------------
STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ---------------------------------------------------------------------------
# Cloudinary
# ---------------------------------------------------------------------------
CLOUDINARY_URL = config('CLOUDINARY_URL', default='')
if CLOUDINARY_URL:
    DEFAULT_FILE_STORAGE = 'cloudinary_storage.storage.MediaCloudinaryStorage'

# ---------------------------------------------------------------------------
# REST Framework
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticatedOrReadOnly',
    ),
    'DEFAULT_PAGINATION_CLASS': 'apps.common.pagination.StandardPagination',
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ],
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
        'rest_framework.throttling.ScopedRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': '60/min',
        'user': '2000/day',
        'auth': '10/min',
        'contact': '5/hour',
        'testimonial': '3/hour',
        'event_registration': '5/hour',
        'episode_like': '30/min',
        'episode_comment': '5/hour',
        'article_like': '30/min',
        # LTL Plan sign-in (apps.planning.views.LoginThrottle).
        'login': '10/min',
    },
    'EXCEPTION_HANDLER': 'apps.common.exceptions.custom_exception_handler',
    # Exactly one reverse proxy (nginx) sits in front of Django. Without this,
    # DRF keys throttles on the whole client-supplied X-Forwarded-For header,
    # so any client can dodge every rate limit by sending a random value.
    'NUM_PROXIES': config('NUM_PROXIES', default=1, cast=int),
}

# Self-service sign-up via /api/v1/accounts/register/. Off by default: the
# public site has no account area and staff accounts are created in the admin.
ALLOW_PUBLIC_REGISTRATION = config('ALLOW_PUBLIC_REGISTRATION', default=False, cast=bool)

SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=60),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'AUTH_HEADER_TYPES': ('Bearer',),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': False,   # add token blacklist app if we want revocation
}

# ---------------------------------------------------------------------------
# drf-spectacular (OpenAPI)
# ---------------------------------------------------------------------------
SPECTACULAR_SETTINGS = {
    'TITLE': 'LTL TV — API',
    'DESCRIPTION': (
        'API publique et d\'administration de LTL TV. '
        'Voir `/api/docs/` (Swagger UI) et `/api/redoc/` (ReDoc).'
    ),
    'VERSION': '1.0.0',
    'SERVE_INCLUDE_SCHEMA': False,
    'CONTACT': {'email': 'contact@ltltv.com'},
    'LICENSE': {'name': 'Proprietary'},
    'COMPONENT_SPLIT_REQUEST': True,
    'SCHEMA_PATH_PREFIX': r'/api/v[0-9]',
    'ENUM_NAME_OVERRIDES': {},
    'TAGS': [
        {'name': 'Auth',        'description': 'Login, refresh, register.'},
        {'name': 'Accounts',    'description': 'Profil utilisateur.'},
        {'name': 'Programmes',  'description': 'Programmes hebdomadaires.'},
        {'name': 'Émissions',   'description': 'Shows YouTube & épisodes.'},
        {'name': 'Témoignages', 'description': 'Soumission et lecture.'},
        {'name': 'Articles',    'description': 'Articles et catégories.'},
        {'name': 'Contacts',    'description': 'Messages de contact.'},
        {'name': 'Bannières',   'description': 'Carousel dynamique.'},
    ],
}

# ---------------------------------------------------------------------------
# CORS / CSRF
# ---------------------------------------------------------------------------
CORS_ALLOWED_ORIGINS = config(
    'CORS_ALLOWED_ORIGINS',
    default='http://localhost:3000,https://ltltv.com,https://www.ltltv.com',
    cast=Csv(),
)
CORS_ALLOW_CREDENTIALS = True

CSRF_TRUSTED_ORIGINS = config(
    'CSRF_TRUSTED_ORIGINS',
    default='http://localhost:3000,https://ltltv.com,https://www.ltltv.com',
    cast=Csv(),
)

# ---------------------------------------------------------------------------
# Behind a reverse proxy (nginx) that terminates TLS
# ---------------------------------------------------------------------------
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = False
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'

# ---------------------------------------------------------------------------
# Logging (JSON in prod, human-friendly in dev)
# ---------------------------------------------------------------------------
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'json': {'()': 'apps.common.logging.JsonFormatter'},
        'plain': {
            'format': '{levelname:<8} {asctime} {name} — {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'plain' if DEBUG else 'json',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': 'INFO',
    },
    'loggers': {
        'django': {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
        'django.request': {'handlers': ['console'], 'level': 'WARNING', 'propagate': False},
        'django.security': {'handlers': ['console'], 'level': 'WARNING', 'propagate': False},
        'apps':  {'handlers': ['console'], 'level': 'INFO', 'propagate': False},
    },
}

# ---------------------------------------------------------------------------
# Sentry (activated only if SENTRY_DSN is set)
# ---------------------------------------------------------------------------
SENTRY_DSN = config('SENTRY_DSN', default='')
if SENTRY_DSN:
    import sentry_sdk
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration

    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=[
            DjangoIntegration(),
            CeleryIntegration(),
            LoggingIntegration(level=None, event_level=None),  # capture via handlers only
        ],
        traces_sample_rate=config('SENTRY_TRACES_SAMPLE_RATE', default=0.05, cast=float),
        send_default_pii=False,
        environment=config('SENTRY_ENV', default='development' if DEBUG else 'production'),
        release=config('SENTRY_RELEASE', default=''),
    )

# ---------------------------------------------------------------------------
# Email (SMTP — mailbox hosted at Hostinger)
# ---------------------------------------------------------------------------
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = config('EMAIL_HOST', default='smtp.hostinger.com')
EMAIL_PORT = config('EMAIL_PORT', default=465, cast=int)
EMAIL_USE_SSL = config('EMAIL_USE_SSL', default=True, cast=bool)
EMAIL_USE_TLS = config('EMAIL_USE_TLS', default=False, cast=bool)
EMAIL_HOST_USER = config('EMAIL_HOST_USER', default='info@ltltv.com')
EMAIL_HOST_PASSWORD = config('EMAIL_HOST_PASSWORD', default='')
DEFAULT_FROM_EMAIL = config('DEFAULT_FROM_EMAIL', default=f'LTL·TV <{EMAIL_HOST_USER}>')
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Print emails to the console instead of sending them for local dev when no
# SMTP password is configured, so `runserver`/tests never hang on a real
# SMTP handshake or silently fail against Hostinger.
if DEBUG and not EMAIL_HOST_PASSWORD:
    EMAIL_BACKEND = 'django.core.mail.backends.console.EmailBackend'

# Tests never touch a real SMTP server — collect sent messages in memory instead.
if 'test' in _sys.argv:
    EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'

# Absolute base URL of the public site, used to build links inside emails
# (Django has no request context in a Celery task).
FRONTEND_URL = config('FRONTEND_URL', default='https://ltltv.com')

# ---------------------------------------------------------------------------
# Web Push (VAPID)
# ---------------------------------------------------------------------------
# Generate a key pair with `manage.py generate_vapid_keys` then paste
# the three lines into backend/.env on the VPS.
# The private key is stored base64-encoded in the env var; we decode
# it here so pywebpush gets the original PEM.
_vapid_private_b64 = config('VAPID_PRIVATE_KEY', default='')
if _vapid_private_b64:
    import base64 as _b64
    try:
        _vapid_pem = _b64.b64decode(_vapid_private_b64).decode('ascii')
        # pywebpush's Vapid.from_string() expects the DER form, base64url-encoded
        # without padding — not PEM armor. Convert here so generate_vapid_keys'
        # PEM output (human-transportable) still works at runtime.
        from cryptography.hazmat.primitives import serialization as _ser
        _vapid_key = _ser.load_pem_private_key(_vapid_pem.encode(), password=None)
        _vapid_der = _vapid_key.private_bytes(
            encoding=_ser.Encoding.DER,
            format=_ser.PrivateFormat.PKCS8,
            encryption_algorithm=_ser.NoEncryption(),
        )
        VAPID_PRIVATE_KEY = _b64.urlsafe_b64encode(_vapid_der).rstrip(b'=').decode('ascii')
    except Exception:
        # Assume the value is already usable as-is (test fixtures, etc.)
        VAPID_PRIVATE_KEY = _vapid_private_b64
else:
    VAPID_PRIVATE_KEY = ''
VAPID_PUBLIC_KEY = config('VAPID_PUBLIC_KEY', default='')
VAPID_EMAIL = config('VAPID_EMAIL', default='contact@ltltv.com')

# ---------------------------------------------------------------------------
# LTL Plan (apps.planning)
# ---------------------------------------------------------------------------
# Public address of the planning API — the images in its e-mails point there.
# E-mails go out through the site SMTP account above (Hostinger); event e-mails
# are queued in Celery (apps/planning/tasks.py). EMAIL_FROM, EMAIL_ENABLED and
# REMINDERS_SECRET are read straight from the environment (backend/.env) by
# apps/planning/emails.py and views.py.
PUBLIC_URL = config('PUBLIC_URL', default='https://plan-api.ltltv.com').rstrip('/')

# ---------------------------------------------------------------------------
# Unfold admin theme
# ---------------------------------------------------------------------------
from django.templatetags.static import static  # noqa: E402
from django.urls import reverse_lazy  # noqa: E402
from django.utils.translation import gettext_lazy as _  # noqa: E402

UNFOLD = {
    'SITE_TITLE': 'LTL TV — Administration',
    'SITE_HEADER': 'LTL·TV',
    'SITE_SUBHEADER': 'Administration éditoriale',
    'SITE_URL': '/',
    'SITE_SYMBOL': 'live_tv',
    'SITE_ICON': {
        'light': lambda request: static('logo-ltl-blue.svg'),
        'dark':  lambda request: static('logo-ltl-white.svg'),
    },
    'SITE_LOGO': {
        'light': lambda request: static('logo-ltl-blue.svg'),
        'dark':  lambda request: static('logo-ltl-white.svg'),
    },
    'SHOW_HISTORY': True,
    'SHOW_VIEW_ON_SITE': True,
    'SHOW_BACK_BUTTON': True,
    'BORDER_RADIUS': '8px',
    'COLORS': {
        'base': {
            '50':  '250 250 250',
            '100': '244 244 245',
            '200': '228 228 231',
            '300': '212 212 216',
            '400': '161 161 170',
            '500': '113 113 122',
            '600': '82 82 91',
            '700': '61 62 73',
            '800': '44 44 40',
            '900': '36 36 40',
            '950': '15 17 20',
        },
        'primary': {
            '50':  '238 240 255',
            '100': '216 221 255',
            '200': '176 186 255',
            '300': '132 146 255',
            '400': '92 110 245',
            '500': '61 83 234',
            '600': '45 64 208',
            '700': '33 40 112',
            '800': '27 32 88',
            '900': '20 22 64',
            '950': '15 16 45',
        },
        'font': {
            'subtle-light': '113 113 122',
            'subtle-dark': '156 163 175',
            'default-light': '44 44 44',
            'default-dark': '244 244 245',
            'important-light': '33 40 112',
            'important-dark': '255 255 255',
        },
    },
    'EXTENSIONS': {
        'modeltranslation': {'flags': {}},
    },
    'DASHBOARD_CALLBACK': 'apps.dashboard.callbacks.dashboard_callback',
    'SIDEBAR': {
        'show_search': True,
        'show_all_applications': False,
        'navigation': [
            {
                'title': _('Vue d\'ensemble'),
                'separator': True,
                'items': [
                    {'title': _('Tableau de bord'), 'icon': 'dashboard',
                     'link': reverse_lazy('admin:index')},
                    {'title': _('Utilisateurs'), 'icon': 'group',
                     'link': reverse_lazy('admin:accounts_user_changelist'),
                     'permission': lambda r: r.user.has_perm('accounts.view_user')},
                    {'title': _('Guide de l\'administration'), 'icon': 'menu_book',
                     'link': reverse_lazy('admin-guide'),
                     'permission': lambda r: r.user.is_superuser or r.user.groups.filter(
                         name__in=(
                             'Admin', 'Comptes & À propos',
                             'Émissions — Émissions, séries & épisodes',
                             'Articles', 'Programmes & bannières',
                             'Témoignages & contact',
                         )
                     ).exists()},
                ],
            },
            {
                'title': _('Contenu'),
                'separator': True,
                'items': [
                    {'title': _('Émissions'), 'icon': 'live_tv',
                     'link': reverse_lazy('admin:emissions_show_changelist'),
                     'permission': lambda r: r.user.has_perm('emissions.view_show')},
                    {'title': _('Séries d\'enseignement'), 'icon': 'video_stable',
                     'link': reverse_lazy('admin:emissions_series_changelist'),
                     'permission': lambda r: r.user.has_perm('emissions.view_series')},
                    {'title': _('Épisodes'), 'icon': 'video_library',
                     'link': reverse_lazy('admin:emissions_episode_changelist'),
                     'permission': lambda r: r.user.has_perm('emissions.view_episode')},
                    {'title': _('Catégories émissions'), 'icon': 'category',
                     'link': reverse_lazy('admin:emissions_category_changelist'),
                     'permission': lambda r: r.user.has_perm('emissions.view_category')},
                    {'title': _('Articles'), 'icon': 'article',
                     'link': reverse_lazy('admin:articles_article_changelist'),
                     'permission': lambda r: r.user.has_perm('articles.view_article')},
                    {'title': _('Catégories articles'), 'icon': 'bookmark',
                     'link': reverse_lazy('admin:articles_category_changelist'),
                     'permission': lambda r: r.user.has_perm('articles.view_category')},
                ],
            },
            {
                'title': _('Diffusion'),
                'separator': True,
                'items': [
                    {'title': _('Programmes hebdo'), 'icon': 'calendar_month',
                     'link': reverse_lazy('admin:programmes_weeklyprogram_changelist'),
                     'permission': lambda r: r.user.has_perm('programmes.view_weeklyprogram')},
                    {'title': _('Types de programme'), 'icon': 'label',
                     'link': reverse_lazy('admin:programmes_programtype_changelist'),
                     'permission': lambda r: r.user.has_perm('programmes.view_programtype')},
                    {'title': _('Bannières carousel'), 'icon': 'view_carousel',
                     'link': reverse_lazy('admin:banners_banner_changelist'),
                     'permission': lambda r: r.user.has_perm('banners.view_banner')},
                ],
            },
            {
                'title': _('Événements & annonces'),
                'separator': True,
                'items': [
                    {'title': _('Événements'), 'icon': 'event',
                     'link': reverse_lazy('admin:events_event_changelist'),
                     'permission': lambda r: r.user.has_perm('events.view_event')},
                    {'title': _('Inscriptions'), 'icon': 'how_to_reg',
                     'link': reverse_lazy('admin:events_eventregistration_changelist'),
                     'permission': lambda r: r.user.has_perm('events.view_eventregistration')},
                    {'title': _('Bande d\'annonce'), 'icon': 'campaign',
                     'link': reverse_lazy('admin:announcements_announcement_changelist'),
                     'permission': lambda r: r.user.has_perm('announcements.view_announcement')},
                ],
            },
            {
                'title': _('Modération'),
                'separator': True,
                'items': [
                    {'title': _('Témoignages'), 'icon': 'reviews',
                     'link': reverse_lazy('admin:temoignages_testimonial_changelist'),
                     'permission': lambda r: r.user.has_perm('temoignages.view_testimonial')},
                    {'title': _('Messages de contact'), 'icon': 'mail',
                     'link': reverse_lazy('admin:contacts_contactmessage_changelist'),
                     'permission': lambda r: r.user.has_perm('contacts.view_contactmessage')},
                    {'title': _('Réponses aux contacts'), 'icon': 'reply',
                     'link': reverse_lazy('admin:contacts_contactreply_changelist'),
                     'permission': lambda r: r.user.has_perm('contacts.view_contactreply')},
                ],
            },
            {
                'title': _('Notifications push'),
                'separator': True,
                'items': [
                    {'title': _('Campagnes'), 'icon': 'campaign',
                     'link': reverse_lazy('admin:notifications_pushcampaign_changelist'),
                     'permission': lambda r: r.user.has_perm('notifications.view_pushcampaign')},
                    {'title': _('Abonnés'), 'icon': 'notifications_active',
                     'link': reverse_lazy('admin:notifications_pushsubscription_changelist'),
                     'permission': lambda r: r.user.has_perm('notifications.view_pushsubscription')},
                ],
            },
            {
                'title': _('À propos'),
                'separator': True,
                'items': [
                    {'title': _('Page « À propos »'), 'icon': 'info',
                     'link': reverse_lazy('admin:about_aboutpage_changelist'),
                     'permission': lambda r: r.user.has_perm('about.view_aboutpage')},
                    {'title': _('Valeurs'), 'icon': 'diversity_3',
                     'link': reverse_lazy('admin:about_corevalue_changelist'),
                     'permission': lambda r: r.user.has_perm('about.view_corevalue')},
                    {'title': _('Équipe'), 'icon': 'groups',
                     'link': reverse_lazy('admin:about_teammember_changelist'),
                     'permission': lambda r: r.user.has_perm('about.view_teammember')},
                ],
            },
            {
                'title': _('LTL Plan — planning'),
                'separator': True,
                'items': [
                    {'title': _('Émissions du planning'), 'icon': 'live_tv',
                     'link': reverse_lazy('admin:planning_program_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_program')},
                    {'title': _('Diffusions'), 'icon': 'calendar_month',
                     'link': reverse_lazy('admin:planning_broadcast_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_broadcast')},
                    {'title': _('Événements du planning'), 'icon': 'event',
                     'link': reverse_lazy('admin:planning_event_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_event')},
                    {'title': _('Thèmes du mois'), 'icon': 'label',
                     'link': reverse_lazy('admin:planning_monthlytheme_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_monthlytheme')},
                    {'title': _('Orateurs'), 'icon': 'record_voice_over',
                     'link': reverse_lazy('admin:planning_speaker_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_speaker')},
                    {'title': _('Modèles de tâches'), 'icon': 'checklist',
                     'link': reverse_lazy('admin:planning_tasktemplate_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_tasktemplate')},
                    {'title': _('Membres et droits'), 'icon': 'manage_accounts',
                     'link': reverse_lazy('admin:planning_teammember_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_teammember')},
                    {'title': _('Départements'), 'icon': 'workspaces',
                     'link': reverse_lazy('admin:planning_department_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_department')},
                    {'title': _('Connexions à l\'app'), 'icon': 'devices',
                     'link': reverse_lazy('admin:planning_devicetoken_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_devicetoken')},
                    {'title': _('Notifications push de l\'app'), 'icon': 'notifications',
                     'link': reverse_lazy('admin:planning_push_planpushsubscription_changelist'),
                     'permission': lambda r: r.user.has_perm('planning_push.view_planpushsubscription')},
                    {'title': _('Réglages des rappels'), 'icon': 'alarm',
                     'link': reverse_lazy('admin:planning_remindersettings_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_remindersettings')},
                    {'title': _('Rappels automatiques'), 'icon': 'notifications_active',
                     'link': reverse_lazy('admin:planning_reminderrule_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_reminderrule')},
                    {'title': _('Modèles d\'e-mail'), 'icon': 'mail',
                     'link': reverse_lazy('admin:planning_emailtemplate_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_emailtemplate')},
                    {'title': _('Rappels envoyés'), 'icon': 'outgoing_mail',
                     'link': reverse_lazy('admin:planning_sentreminder_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_sentreminder')},
                    {'title': _('Historique du planning'), 'icon': 'history',
                     'link': reverse_lazy('admin:planning_activity_changelist'),
                     'permission': lambda r: r.user.has_perm('planning.view_activity')},
                ],
            },
        ],
    },
}

# ---------------------------------------------------------------------------
# CKEditor 5 — éditeur des articles (barre d'outils complète, façon Word)
# ---------------------------------------------------------------------------
# Couleurs de la charte proposées en premier dans les palettes.
_CK_BRAND_COLORS = [
    {'color': '#212870', 'label': 'Bleu LTL'},
    {'color': '#3D53EA', 'label': 'Bleu vif'},
    {'color': '#1E8F82', 'label': 'Vert signal'},
    {'color': '#E85521', 'label': 'Orange'},
    {'color': '#E23737', 'label': 'Rouge'},
    {'color': '#F5C24E', 'label': 'Jaune'},
    {'color': '#2C2C2C', 'label': 'Noir'},
    {'color': '#707070', 'label': 'Gris'},
    {'color': '#E4E4E8', 'label': 'Gris clair'},
    {'color': '#FFFFFF', 'label': 'Blanc', 'hasBorder': True},
]

CKEDITOR_5_CONFIGS = {
    'article': {
        'language': 'fr',
        # The bundled build also ships these: Markdown would make the editor
        # save Markdown instead of HTML, FullPage would add <html>/<head>.
        'removePlugins': ['Markdown', 'FullPage', 'Mention', 'Autosave'],
        'toolbar': {
            'items': [
                'undo', 'redo', '|',
                'findAndReplace', 'selectAll', '|',
                'heading', '|',
                'fontFamily', 'fontSize', 'fontColor', 'fontBackgroundColor', 'highlight', '|',
                'bold', 'italic', 'underline', 'strikethrough',
                'subscript', 'superscript', 'code', 'removeFormat', '|',
                'alignment', 'outdent', 'indent', '|',
                'bulletedList', 'numberedList', 'todoList', '|',
                'link', 'insertImage', 'mediaEmbed', 'insertTable',
                'blockQuote', 'codeBlock', 'horizontalLine', 'pageBreak', 'specialCharacters', '|',
                'showBlocks', 'sourceEditing',
            ],
            # Every tool visible, wrapped onto several rows — like Word's ribbon.
            'shouldNotGroupWhenFull': True,
        },
        'heading': {
            'options': [
                {'model': 'paragraph', 'title': 'Paragraphe', 'class': 'ck-heading_paragraph'},
                {'model': 'heading2', 'view': 'h2', 'title': 'Titre 1', 'class': 'ck-heading_heading2'},
                {'model': 'heading3', 'view': 'h3', 'title': 'Titre 2', 'class': 'ck-heading_heading3'},
                {'model': 'heading4', 'view': 'h4', 'title': 'Titre 3', 'class': 'ck-heading_heading4'},
            ],
        },
        'fontFamily': {
            'options': [
                'default',
                'Arial, Helvetica, sans-serif',
                'Georgia, serif',
                'Times New Roman, Times, serif',
                'Trebuchet MS, Helvetica, sans-serif',
                'Verdana, Geneva, sans-serif',
                'Courier New, Courier, monospace',
            ],
            'supportAllValues': True,
        },
        'fontSize': {
            'options': [10, 12, 14, 'default', 18, 20, 24, 28, 32, 36],
            'supportAllValues': True,
        },
        'fontColor': {'colors': _CK_BRAND_COLORS, 'columns': 5},
        'fontBackgroundColor': {'colors': _CK_BRAND_COLORS, 'columns': 5},
        'alignment': {'options': ['left', 'center', 'right', 'justify']},
        'list': {
            'properties': {'styles': True, 'startIndex': True, 'reversed': True},
        },
        'link': {
            'addTargetToExternalLinks': True,
            'defaultProtocol': 'https://',
        },
        'image': {
            'toolbar': [
                'imageTextAlternative', 'toggleImageCaption', '|',
                'imageStyle:inline', 'imageStyle:alignLeft', 'imageStyle:alignCenter',
                'imageStyle:alignRight', 'imageStyle:side', '|',
                'resizeImage', 'linkImage',
            ],
            'styles': {
                'options': ['inline', 'alignLeft', 'alignCenter', 'alignRight', 'side', 'block'],
            },
        },
        'table': {
            'contentToolbar': [
                'tableColumn', 'tableRow', 'mergeTableCells',
                'tableProperties', 'tableCellProperties', 'toggleTableCaption',
            ],
        },
        # Store the real <iframe> player (YouTube, Vimeo…) so the public site
        # shows it as is; see apps.articles.sanitize for the allowed hosts.
        'mediaEmbed': {'previewsInData': True},
        'codeBlock': {
            'languages': [
                {'language': 'plaintext', 'label': 'Texte brut'},
                {'language': 'html', 'label': 'HTML'},
                {'language': 'css', 'label': 'CSS'},
                {'language': 'javascript', 'label': 'JavaScript'},
                {'language': 'python', 'label': 'Python'},
            ],
        },
    },
}
CKEDITOR_5_FILE_UPLOAD_PERMISSION = 'staff'
CKEDITOR_5_UPLOAD_FILE_TYPES = ['jpeg', 'jpg', 'png', 'gif', 'webp']
CKEDITOR_5_MAX_FILE_SIZE = 8  # Mo
CKEDITOR_5_CUSTOM_CSS = 'articles/admin/ckeditor.css'
