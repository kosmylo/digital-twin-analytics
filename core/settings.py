# -*- encoding: utf-8 -*-

# Libraries
import os
from decouple import config as env_config  # reads .env consistently for every setting
from datetime import timedelta
from unipath import Path
from .utils import get_config, to_list


# Build paths inside the project like this:
# BASE_DIR.parent to dive in
# BASE_DIR.child to reach one level above
BASE_DIR = Path(__file__).parent.parent
CORE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = get_config('SECRET_KEY', 'DEFAULT_SECRET_KEY')

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = get_config('DEBUG', 'True', cast=bool)

# Format of allowed hosts --> at least '127.0.0.1, .localhost' in .env file
# add additional hosts as comma separated in the same string
# load  settings from production server from .env
ALLOWED_HOSTS = get_config(
    'ALLOWED_HOSTS', '127.0.0.1, .localhost',
    cast=to_list()
)

# Set cronjobs here
CRONJOBS = [
    (
        '0 1 * * *', 'card_feed.utils.day_ahead_total_load_forecast'
    ),
    (
        '0 1 * * *', 'card_feed.utils.day_ahead_n1_security_classification'
    ),    
]

# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django_filters',
    'rest_framework',
    'rest_framework.authtoken',
    'rest_framework_simplejwt.token_blacklist',
    'drf_spectacular',
    'corsheaders',
    'django_crontab',
    'authentication',
    'data_analytics',
    'scenario_simulation',
    'card_feed',
    'agent_gateway',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'core.urls'
LOGIN_REDIRECT_URL = "home"   # Route defined in app/urls.py
LOGOUT_REDIRECT_URL = "home"  # Route defined in app/urls.py
TEMPLATE_DIR = os.path.join(
    CORE_DIR, "core/templates")  # ROOT dir for templates

# Comma separated list, override in .env for deployments
CORS_ALLOWED_ORIGINS = get_config(
    'CORS_ALLOWED_ORIGINS', 'http://localhost:4200, http://127.0.0.1:8000',
    cast=to_list()
)

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [TEMPLATE_DIR],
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

WSGI_APPLICATION = 'core.wsgi.application'

AUTH_USER_MODEL = 'authentication.User'

# Logging Configuration
# https://docs.djangoproject.com/en/3.1/topics/logging/#configuring-logging

# get all installed app names (including Django and main project's app)
APP_NAMES = [app.split('.')[0]
             for app in INSTALLED_APPS if not app.startswith('django.')]
APP_NAMES.append('django')
APP_NAMES.append(WSGI_APPLICATION.split('.')[0])

# set a logger configuration for each app installed
LOGGERS = {}
for app in APP_NAMES:
    LOGGERS[app] = {
        'handlers': ['console', 'file'],
        'level': 'DEBUG',
        'propagate': True,
    }

# set higher log level for the 'django' app to exclude noisy logs
LOGGERS['django']['level'] = 'WARNING'

_LOG_FILE = BASE_DIR.child('logs').child('app.log')
os.makedirs(os.path.dirname(str(_LOG_FILE)) or '.', exist_ok=True)  # the log directory is created at startup

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'simple': {
            'format': '[%(asctime)s] %(levelname)s | %(funcName)s | %(name)s | %(message)s',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
    },
    'handlers': {
        'console': {
            'level': 'DEBUG',
            'class': 'logging.StreamHandler',
            'formatter': 'simple'
        },
        'file': {
            'level': 'DEBUG',
            'class': 'logging.handlers.RotatingFileHandler',
            'maxBytes': 1024 * 1024 * 25,  # 25MB
            'backupCount': 10,
            'formatter': 'simple',
            'filename': _LOG_FILE,
        },
    },
    'loggers': LOGGERS
}


# Database
# https://docs.djangoproject.com/en/3.1/ref/settings/#databases
# TO DO: it needs to be changed for production cases
# Approval tokens and evaluation fixtures live in the cache. It must be shared
# across worker processes; the database cache is the dependency-free default.
# Create its table once: python manage.py createcachetable
CACHES = {
    "default": {
        "BACKEND": env_config("CACHE_BACKEND", default="django.core.cache.backends.db.DatabaseCache"),
        "LOCATION": env_config("CACHE_LOCATION", default="agent_shared_cache"),
    }
}

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql_psycopg2',
        'NAME': env_config('DB_NAME', default='tsdb'),          # Main database name
        'USER': env_config('DB_USER', default='postgres'),      # Main database user
        'PASSWORD': env_config('DB_PASSWORD', default='postgres'),  # Main database password
        'HOST': env_config('DB_HOST', default='timescaledb'),   # Main database service
        'PORT': env_config('DB_PORT', default='5432'),          # Main database port
    },
    'backend_db': {
        'ENGINE': 'django.db.backends.postgresql_psycopg2',
        'NAME': env_config('BACKEND_DB_NAME', default='backend_database'),  # Backend DB name
        'USER': env_config('BACKEND_DB_USER', default='postgres'),      # Backend DB user
        'PASSWORD': env_config('BACKEND_DB_PASSWORD', default='postgres'),  # Backend DB password
        'HOST': env_config('BACKEND_DB_HOST', default='backend_db'),        # Backend DB service name
        'PORT': env_config('BACKEND_DB_PORT', default='5432'),              # Backend DB port
    }
}

DATABASE_ROUTERS = ['routers.db_router.BackendDatabaseRouter']

# Password validation
# https://docs.djangoproject.com/en/3.0/ref/settings/#auth-password-validators

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },

]

# JWT Configuration
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=15),
    'REFRESH_TOKEN_LIFETIME': timedelta(minutes=30),
}

# Internationalization
# https://docs.djangoproject.com/en/3.0/topics/i18n/

LANGUAGE_CODE = 'en-us'

TIME_ZONE = 'UTC'

USE_I18N = True

USE_L10N = True

USE_TZ = True

#############################################################
# SRC: https://devcenter.heroku.com/articles/django-assets

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/1.9/howto/static-files/
STATIC_ROOT = os.path.join(CORE_DIR, 'staticfiles')
STATIC_URL = '/static/'

MEDIA_URL = "/media/"
MEDIA_ROOT = env_config("MEDIA_ROOT", default="/media")

# Extra places for collectstatic to find static files.
STATICFILES_DIRS = (
    os.path.join(CORE_DIR, 'core/static'),
)
#############################################################
#############################################################
REST_FRAMEWORK = {
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend'
    ],
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ],
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
    'DEFAULT_PERMISSION_CLASSES': ('rest_framework.permissions.IsAuthenticated',),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "System Operator Dashboard API",
    "DESCRIPTION": "Backend API documentation",
    "VERSION": "1.0.0",
    # Helps spectacular understand your JWT auth scheme name in the UI
    "COMPONENT_SPLIT_REQUEST": True,
}

INTERNAL_API_BASE = get_config("INTERNAL_API_BASE", "http://127.0.0.1:5005", cast=str)

# Public role-bearing registration is disabled unless explicitly enabled for an isolated local installation.
ALLOW_PUBLIC_REGISTRATION = env_config("ALLOW_PUBLIC_REGISTRATION", default="0") == "1"

# Primary-key type of the committed migrations.
DEFAULT_AUTO_FIELD = 'django.db.models.AutoField'
