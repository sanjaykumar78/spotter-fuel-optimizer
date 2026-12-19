"""Django settings for the Spotter fuel optimization API."""

import os
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _decimal_setting(name: str, default: str, *, allow_zero: bool = False) -> Decimal:
    try:
        value = Decimal(os.getenv(name, default))
    except InvalidOperation as exc:
        raise ImproperlyConfigured(f"{name} must be a valid decimal number.") from exc
    if not value.is_finite() or (value < 0 if allow_zero else value <= 0):
        requirement = "non-negative" if allow_zero else "greater than zero"
        raise ImproperlyConfigured(f"{name} must be {requirement}.")
    return value


SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "development-only-change-before-deploy")
DEBUG = os.getenv("DJANGO_DEBUG", "true").strip().lower() in {"1", "true", "yes"}
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",")
    if host.strip()
]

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

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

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

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
}

ORS_API_KEY = os.getenv(
    "ORS_API_KEY",
    os.getenv("OPENROUTESERVICE_API_KEY", ""),
).strip()
ORS_BASE_URL = os.getenv(
    "ORS_BASE_URL",
    os.getenv("OPENROUTESERVICE_BASE_URL", "https://api.openrouteservice.org"),
).rstrip("/")
# Keep the previous Django setting names available for downstream integrations.
OPENROUTESERVICE_API_KEY = ORS_API_KEY
OPENROUTESERVICE_BASE_URL = ORS_BASE_URL
NOMINATIM_BASE_URL = os.getenv(
    "NOMINATIM_BASE_URL", "https://nominatim.openstreetmap.org"
).rstrip("/")
NOMINATIM_USER_AGENT = os.getenv("NOMINATIM_USER_AGENT", "").strip()
EXTERNAL_API_TIMEOUT_SECONDS = _decimal_setting(
    "EXTERNAL_API_TIMEOUT_SECONDS", "10"
)
NOMINATIM_MIN_INTERVAL_SECONDS = _decimal_setting(
    "NOMINATIM_MIN_INTERVAL_SECONDS", "1"
)
if NOMINATIM_MIN_INTERVAL_SECONDS < Decimal("1"):
    raise ImproperlyConfigured(
        "NOMINATIM_MIN_INTERVAL_SECONDS must be at least one second."
    )

VEHICLE_MAXIMUM_RANGE_MILES = _decimal_setting(
    "VEHICLE_MAXIMUM_RANGE_MILES", "500"
)
VEHICLE_MILEAGE_MPG = _decimal_setting("VEHICLE_MILEAGE_MPG", "10")
VEHICLE_TANK_CAPACITY_GALLONS = _decimal_setting(
    "VEHICLE_TANK_CAPACITY_GALLONS", "50"
)
VEHICLE_INITIAL_FUEL_GALLONS = _decimal_setting(
    "VEHICLE_INITIAL_FUEL_GALLONS", "50", allow_zero=True
)
FUEL_STATION_ROUTE_BUFFER_MILES = _decimal_setting(
    "FUEL_STATION_ROUTE_BUFFER_MILES", "5"
)
ROUTE_RESULT_CACHE_SECONDS = 15 * 60

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "spotter-geocoding-cache",
        "TIMEOUT": 60 * 60 * 24,
    }
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {
        "handlers": ["console"],
        "level": os.getenv("DJANGO_LOG_LEVEL", "INFO").upper(),
    },
}
