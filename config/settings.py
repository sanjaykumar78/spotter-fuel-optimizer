
import os
from decimal import Decimal, InvalidOperation
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


# Environment and security

DEBUG = os.getenv("DJANGO_DEBUG", "true").strip().lower() in {
    "1", "true", "yes"
}

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "").strip()

if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "local-development-only-insecure-key"
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY must be configured in production."
        )

ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv(
        "DJANGO_ALLOWED_HOSTS",
        "localhost,127.0.0.1,testserver"
    ).split(",")
    if host.strip()
]

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "DJANGO_CSRF_TRUSTED_ORIGINS", ""
    ).split(",")
    if origin.strip()
]


# Numeric environment setting helper

def _decimal_setting(name, default, allow_zero=False):
    try:
        value = Decimal(os.getenv(name, default))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ImproperlyConfigured(
            f"{name} must be a valid decimal number."
        ) from exc

    if not value.is_finite() or (
        value < 0 if allow_zero else value <= 0
    ):
        requirement = (
            "non-negative" if allow_zero else "greater than zero"
        )
        raise ImproperlyConfigured(
            f"{name} must be {requirement}."
        )

    return value


# Applications

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "routing",
]


# Middleware

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


# Project configuration

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"


# Database configuration
# SQLite locally; PostgreSQL in production.

DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

if DEBUG:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }
    }
elif DATABASE_URL.startswith(("postgres://", "postgresql://")):
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,
            ssl_require=True,
        )
    }
else:
    raise ImproperlyConfigured(
        "A valid PostgreSQL DATABASE_URL is required in production."
    )


# Password validation

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"
    },
]


# Internationalization

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True


# Static files

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}


# Default primary key

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# Django REST Framework

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
    ],
}


# OpenRouteService

ORS_API_KEY = os.getenv(
    "ORS_API_KEY",
    os.getenv("OPENROUTESERVICE_API_KEY", ""),
).strip()

ORS_BASE_URL = os.getenv(
    "ORS_BASE_URL",
    os.getenv(
        "OPENROUTESERVICE_BASE_URL",
        "https://api.openrouteservice.org",
    ),
).rstrip("/")

OPENROUTESERVICE_API_KEY = ORS_API_KEY
OPENROUTESERVICE_BASE_URL = ORS_BASE_URL


# Nominatim

NOMINATIM_BASE_URL = os.getenv(
    "NOMINATIM_BASE_URL",
    "https://nominatim.openstreetmap.org",
).rstrip("/")

NOMINATIM_USER_AGENT = os.getenv(
    "NOMINATIM_USER_AGENT", ""
).strip()

GEOAPIFY_API_KEY = os.getenv("GEOAPIFY_API_KEY", "").strip()
GEOAPIFY_BASE_URL = os.getenv(
    "GEOAPIFY_BASE_URL",
    "https://api.geoapify.com/v1/geocode/search",
).strip()


# External API configuration

EXTERNAL_API_TIMEOUT_SECONDS = _decimal_setting(
    "EXTERNAL_API_TIMEOUT_SECONDS", "10"
)

GEOAPIFY_MIN_INTERVAL_SECONDS = _decimal_setting(
    "GEOAPIFY_MIN_INTERVAL_SECONDS", "0.25"
)

if GEOAPIFY_MIN_INTERVAL_SECONDS < Decimal("0.2"):
    raise ImproperlyConfigured(
        "GEOAPIFY_MIN_INTERVAL_SECONDS must be at least 0.2 seconds "
        "to stay within the Geoapify free-plan limit of five requests per second."
    )

NOMINATIM_MIN_INTERVAL_SECONDS = _decimal_setting(
    "NOMINATIM_MIN_INTERVAL_SECONDS", "1"
)

if NOMINATIM_MIN_INTERVAL_SECONDS < Decimal("1"):
    raise ImproperlyConfigured(
        "NOMINATIM_MIN_INTERVAL_SECONDS must be at least one second."
    )


# Vehicle configuration

VEHICLE_MAXIMUM_RANGE_MILES = _decimal_setting(
    "VEHICLE_MAXIMUM_RANGE_MILES", "500"
)

VEHICLE_MILEAGE_MPG = _decimal_setting(
    "VEHICLE_MILEAGE_MPG", "10"
)

VEHICLE_TANK_CAPACITY_GALLONS = _decimal_setting(
    "VEHICLE_TANK_CAPACITY_GALLONS", "50"
)

VEHICLE_INITIAL_FUEL_GALLONS = _decimal_setting(
    "VEHICLE_INITIAL_FUEL_GALLONS",
    "50",
    allow_zero=True,
)

FUEL_STATION_ROUTE_BUFFER_MILES = _decimal_setting(
    "FUEL_STATION_ROUTE_BUFFER_MILES", "5"
)


# Cache

ROUTE_RESULT_CACHE_SECONDS = 15 * 60

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "spotter-geocoding-cache",
        "TIMEOUT": 60 * 60 * 24,
    }
}


# Logging

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": os.getenv("DJANGO_LOG_LEVEL", "INFO").upper(),
    },
}


# Production security

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = (
        "HTTP_X_FORWARDED_PROTO",
        "https",
    )
