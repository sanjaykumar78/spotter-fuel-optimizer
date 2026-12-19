import hashlib
import logging
import threading
import time
from decimal import Decimal, InvalidOperation
from typing import Any

import requests
from django.conf import settings
from django.core.cache import cache

from routing.services.contracts import GeoPoint
from routing.services.errors import (
    ExternalServiceError,
    LocationNotFoundError,
    ServiceConfigurationError,
)

logger = logging.getLogger(__name__)
_rate_limit_lock = threading.Lock()
_last_nominatim_request_at = 0.0


class NominatimGeocodingService:
    """Geocode US locations using Nominatim's search endpoint."""

    cache_ttl_seconds = 60 * 60 * 24

    def geocode(self, location: str) -> GeoPoint:
        user_agent = settings.NOMINATIM_USER_AGENT
        if not user_agent:
            raise ServiceConfigurationError(
                "Set NOMINATIM_USER_AGENT to an application name and contact address."
            )

        normalized_location = location.strip()
        cache_key = self._cache_key(normalized_location)
        cached_point = cache.get(cache_key)
        if cached_point is not None:
            return cached_point

        self._wait_for_rate_limit()
        try:
            response = requests.get(
                f"{settings.NOMINATIM_BASE_URL}/search",
                params={
                    "q": normalized_location,
                    "format": "jsonv2",
                    "limit": 1,
                    "countrycodes": "us",
                    "addressdetails": 1,
                },
                headers={"User-Agent": user_agent},
                timeout=float(settings.EXTERNAL_API_TIMEOUT_SECONDS),
            )
            response.raise_for_status()
            results: Any = response.json()
        except requests.RequestException as exc:
            logger.warning("Nominatim request failed: %s", type(exc).__name__)
            raise ExternalServiceError("The geocoding service could not be reached.") from exc
        except ValueError as exc:
            raise ExternalServiceError(
                "The geocoding service returned an invalid response."
            ) from exc

        if not isinstance(results, list):
            raise ExternalServiceError(
                "The geocoding service returned an invalid response."
            )
        if not results:
            raise LocationNotFoundError(
                f"No US location could be found for '{normalized_location}'."
            )

        result = results[0]
        if not isinstance(result, dict):
            raise ExternalServiceError(
                "The geocoding service returned an invalid location."
            )
        address = result.get("address")
        if not isinstance(address, dict) or not isinstance(
            address.get("country_code"), str
        ):
            raise ExternalServiceError(
                "The geocoding service did not provide a verifiable country."
            )
        if address["country_code"].casefold() != "us":
            raise LocationNotFoundError("Only locations in the United States are supported.")

        try:
            point = GeoPoint(
                latitude=Decimal(str(result["lat"])),
                longitude=Decimal(str(result["lon"])),
            )
        except (KeyError, InvalidOperation, TypeError) as exc:
            raise ExternalServiceError(
                "The geocoding service returned invalid coordinates."
            ) from exc
        if (
            not point.latitude.is_finite()
            or not point.longitude.is_finite()
            or not Decimal("-90") <= point.latitude <= Decimal("90")
            or not Decimal("-180") <= point.longitude <= Decimal("180")
        ):
            raise ExternalServiceError(
                "The geocoding service returned out-of-range coordinates."
            )

        cache.set(cache_key, point, timeout=self.cache_ttl_seconds)
        return point

    @staticmethod
    def _cache_key(location: str) -> str:
        normalized = " ".join(location.casefold().split())
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        return f"spotter:geocode:{digest}"

    @staticmethod
    def _wait_for_rate_limit() -> None:
        global _last_nominatim_request_at
        with _rate_limit_lock:
            interval = float(settings.NOMINATIM_MIN_INTERVAL_SECONDS)
            elapsed = time.monotonic() - _last_nominatim_request_at
            if elapsed < interval:
                time.sleep(interval - elapsed)
            _last_nominatim_request_at = time.monotonic()
