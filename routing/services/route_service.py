import hashlib
import json
import logging
from decimal import Decimal, InvalidOperation
from typing import Any

import requests
from django.conf import settings
from django.core.cache import cache

from routing.services.contracts import GeoPoint, RouteResult
from routing.services.errors import (
    ExternalServiceError,
    ServiceConfigurationError,
)

logger = logging.getLogger(__name__)


class OpenRouteService:
    """Calculate one driving route between two already-geocoded points."""

    def calculate_route(self, start: GeoPoint, destination: GeoPoint) -> RouteResult:
        api_key = settings.ORS_API_KEY
        if not api_key:
            raise ServiceConfigurationError(
                "Set ORS_API_KEY before requesting route optimization."
            )

        cache_key = self._cache_key(start, destination)
        cached_route = cache.get(cache_key)
        if isinstance(cached_route, RouteResult):
            return cached_route

        endpoint = (
            f"{settings.ORS_BASE_URL}"
            "/v2/directions/driving-car/geojson"
        )
        try:
            response = requests.post(
                endpoint,
                json={
                    "coordinates": [
                        [float(start.longitude), float(start.latitude)],
                        [float(destination.longitude), float(destination.latitude)],
                    ]
                },
                headers={"Authorization": api_key},
                timeout=float(settings.EXTERNAL_API_TIMEOUT_SECONDS),
            )
            response.raise_for_status()
            payload: Any = response.json()
        except requests.RequestException as exc:
            logger.warning("OpenRouteService request failed: %s", type(exc).__name__)
            raise ExternalServiceError(
                "The route calculation service could not be reached."
            ) from exc
        except ValueError as exc:
            raise ExternalServiceError(
                "The route calculation service returned an invalid response."
            ) from exc

        try:
            feature = payload["features"][0]
            summary = feature["properties"]["summary"]
            geometry = feature["geometry"]
            distance_meters = Decimal(str(summary["distance"]))
            duration_seconds = Decimal(str(summary["duration"]))
        except (KeyError, IndexError, TypeError, InvalidOperation) as exc:
            raise ExternalServiceError(
                "The route calculation service returned incomplete route data."
            ) from exc

        if (
            not isinstance(geometry, dict)
            or not geometry.get("coordinates")
            or not distance_meters.is_finite()
            or not duration_seconds.is_finite()
            or distance_meters <= 0
            or duration_seconds < 0
        ):
            raise ExternalServiceError(
                "The route calculation service returned invalid route data."
            )

        route = RouteResult(
            distance_meters=distance_meters,
            duration_seconds=duration_seconds,
            geometry=geometry,
        )
        cache.set(
            cache_key,
            route,
            timeout=settings.ROUTE_RESULT_CACHE_SECONDS,
        )
        return route

    @staticmethod
    def _cache_key(start: GeoPoint, destination: GeoPoint) -> str:
        coordinates = [
            str(start.latitude),
            str(start.longitude),
            str(destination.latitude),
            str(destination.longitude),
        ]
        digest = hashlib.sha256(
            json.dumps(coordinates, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        return f"spotter:route:{digest}"
