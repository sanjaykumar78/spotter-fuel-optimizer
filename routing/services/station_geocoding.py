import hashlib
import logging
import re
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone as datetime_timezone
from decimal import Decimal, InvalidOperation
from email.utils import parsedate_to_datetime
from typing import Any

import requests
from django.conf import settings
from django.core.cache import cache

from routing.models import FuelStation
from routing.services.errors import (
    ExternalServiceError,
    ServiceConfigurationError,
)

logger = logging.getLogger(__name__)
_rate_limit_lock = threading.Lock()
_last_request_at = 0.0
CONFIDENCE_THRESHOLD = Decimal("0.800")
CACHE_TTL_SECONDS = 60 * 60 * 24
COORDINATE_SOURCE = "Geoapify Geocoding API"
MAX_REQUEST_ATTEMPTS = 3
MAX_RETRY_AFTER_SECONDS = 30
US_STATE_CODES = {
    "alabama": "al",
    "alaska": "ak",
    "arizona": "az",
    "arkansas": "ar",
    "california": "ca",
    "colorado": "co",
    "connecticut": "ct",
    "delaware": "de",
    "district of columbia": "dc",
    "florida": "fl",
    "georgia": "ga",
    "hawaii": "hi",
    "idaho": "id",
    "illinois": "il",
    "indiana": "in",
    "iowa": "ia",
    "kansas": "ks",
    "kentucky": "ky",
    "louisiana": "la",
    "maine": "me",
    "maryland": "md",
    "massachusetts": "ma",
    "michigan": "mi",
    "minnesota": "mn",
    "mississippi": "ms",
    "missouri": "mo",
    "montana": "mt",
    "nebraska": "ne",
    "nevada": "nv",
    "new hampshire": "nh",
    "new jersey": "nj",
    "new mexico": "nm",
    "new york": "ny",
    "north carolina": "nc",
    "north dakota": "nd",
    "ohio": "oh",
    "oklahoma": "ok",
    "oregon": "or",
    "pennsylvania": "pa",
    "rhode island": "ri",
    "south carolina": "sc",
    "south dakota": "sd",
    "tennessee": "tn",
    "texas": "tx",
    "utah": "ut",
    "vermont": "vt",
    "virginia": "va",
    "washington": "wa",
    "west virginia": "wv",
    "wisconsin": "wi",
    "wyoming": "wy",
}


@dataclass(frozen=True)
class StationGeocodingResult:
    status: str
    latitude: Decimal | None = None
    longitude: Decimal | None = None
    place_id: str = ""
    formatted_address: str = ""
    source: str = ""
    attribution: str = ""
    confidence: Decimal | None = None
    matched_name: str = ""
    match_type: str = ""
    result_type: str = ""
    reason: str = ""


class GeoapifyStationGeocodingService:
    """Geocode station street addresses with conservative result verification."""

    def geocode_station(
        self,
        station: FuelStation,
        *,
        force_refresh: bool = False,
    ) -> StationGeocodingResult:
        api_key = settings.GEOAPIFY_API_KEY
        if not api_key:
            raise ServiceConfigurationError(
                "Set GEOAPIFY_API_KEY before geocoding fuel stations."
            )

        query = ", ".join(
            self._normalize_address_part(part)
            for part in (
                station.truckstop_name,
                station.address,
                station.city,
                station.state,
                "USA",
            )
            if part.strip()
        )
        cache_key = self._cache_key(query)
        if not force_refresh:
            cached_result = cache.get(cache_key)
            if isinstance(cached_result, StationGeocodingResult):
                return cached_result

        payload = self._request_payload(query, api_key)

        result = self._parse_result(payload, station)
        cache.set(cache_key, result, timeout=CACHE_TTL_SECONDS)
        return result

    def _request_payload(self, query: str, api_key: str) -> Any:
        params = {
            "text": query,
            "filter": "countrycode:us",
            "limit": 5,
            "format": "json",
            "apiKey": api_key,
        }
        for attempt in range(1, MAX_REQUEST_ATTEMPTS + 1):
            self._wait_for_rate_limit()
            try:
                response = requests.get(
                    settings.GEOAPIFY_BASE_URL,
                    params=params,
                    timeout=float(settings.EXTERNAL_API_TIMEOUT_SECONDS),
                )
            except requests.Timeout as exc:
                if attempt == MAX_REQUEST_ATTEMPTS:
                    raise ExternalServiceError(
                        f"Geoapify request timed out after {attempt} attempts."
                    ) from exc
                logger.warning(
                    "Geoapify request timed out; retrying attempt %s of %s.",
                    attempt + 1,
                    MAX_REQUEST_ATTEMPTS,
                )
                self._sleep_before_retry(attempt)
                continue
            except requests.ConnectionError as exc:
                if attempt == MAX_REQUEST_ATTEMPTS:
                    raise ExternalServiceError(
                        "Geoapify connection failed after "
                        f"{attempt} attempts."
                    ) from exc
                logger.warning(
                    "Geoapify connection failed; retrying attempt %s of %s.",
                    attempt + 1,
                    MAX_REQUEST_ATTEMPTS,
                )
                self._sleep_before_retry(attempt)
                continue
            except requests.RequestException as exc:
                if attempt == MAX_REQUEST_ATTEMPTS:
                    raise ExternalServiceError(
                        "Geoapify request failed after "
                        f"{attempt} attempts."
                    ) from exc
                logger.warning(
                    "Geoapify request failed; retrying attempt %s of %s.",
                    attempt + 1,
                    MAX_REQUEST_ATTEMPTS,
                )
                self._sleep_before_retry(attempt)
                continue

            try:
                response.raise_for_status()
            except requests.HTTPError as exc:
                status_code = response.status_code
                retryable = status_code in (408, 429) or (
                    isinstance(status_code, int) and 500 <= status_code <= 599
                )
                if not retryable:
                    raise ExternalServiceError(
                        f"Geoapify rejected the request with HTTP {status_code}."
                    ) from exc
                if attempt == MAX_REQUEST_ATTEMPTS:
                    raise ExternalServiceError(
                        f"Geoapify returned HTTP {status_code} "
                        f"after {attempt} attempts."
                    ) from exc
                logger.warning(
                    "Geoapify returned HTTP %s; retrying attempt %s of %s.",
                    status_code,
                    attempt + 1,
                    MAX_REQUEST_ATTEMPTS,
                )
                self._sleep_before_retry(
                    attempt,
                    response.headers.get("Retry-After"),
                )
                continue
            except requests.RequestException as exc:
                if attempt == MAX_REQUEST_ATTEMPTS:
                    raise ExternalServiceError(
                        "Geoapify response handling failed after "
                        f"{attempt} attempts."
                    ) from exc
                logger.warning(
                    "Geoapify response handling failed; retrying attempt %s of %s.",
                    attempt + 1,
                    MAX_REQUEST_ATTEMPTS,
                )
                self._sleep_before_retry(attempt)
                continue

            try:
                return response.json()
            except ValueError as exc:
                raise ExternalServiceError(
                    "Geoapify returned invalid JSON."
                ) from exc

        raise ExternalServiceError("Geoapify request attempts were exhausted.")

    @staticmethod
    def _sleep_before_retry(
        attempt: int,
        retry_after: str | None = None,
    ) -> None:
        delay = min(2 ** (attempt - 1), 4)
        if retry_after:
            try:
                provider_delay = max(0, int(retry_after))
            except ValueError:
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.tzinfo is None:
                        retry_at = retry_at.replace(tzinfo=datetime_timezone.utc)
                    provider_delay = max(
                        0,
                        int(
                            (
                                retry_at
                                - datetime.now(datetime_timezone.utc)
                            ).total_seconds()
                        ),
                    )
                except (TypeError, ValueError, OverflowError):
                    provider_delay = 0
            delay = max(delay, min(provider_delay, MAX_RETRY_AFTER_SECONDS))
        time.sleep(delay)

    @classmethod
    def _parse_result(
        cls,
        payload: Any,
        station: FuelStation,
    ) -> StationGeocodingResult:
        if not isinstance(payload, dict) or not isinstance(
            payload.get("results"), list
        ):
            raise ExternalServiceError(
                "The station geocoding service returned an invalid response."
            )

        results = payload["results"]
        if not results:
            return StationGeocodingResult(
                status=FuelStation.GeocodingStatus.UNVERIFIED,
                reason="No matching US address was returned.",
            )
        candidates = [
            cls._parse_candidate(result, station)
            for result in results
            if isinstance(result, dict)
        ]
        if not candidates:
            raise ExternalServiceError(
                "The station geocoding service returned no valid locations."
            )
        verified_candidates = [
            candidate
            for candidate in candidates
            if candidate.status == FuelStation.GeocodingStatus.VERIFIED
        ]
        if verified_candidates:
            return max(
                verified_candidates,
                key=lambda candidate: candidate.confidence or Decimal("0"),
            )
        return max(
            candidates,
            key=lambda candidate: (
                candidate.latitude is not None
                and candidate.longitude is not None,
                candidate.confidence or Decimal("0"),
            ),
        )

    @classmethod
    def _parse_candidate(
        cls,
        result: dict[str, Any],
        station: FuelStation,
    ) -> StationGeocodingResult:
        country_matches = cls._country_matches(result)
        state_matches = cls._state_matches(result, station.state)
        city_matches = cls._city_matches(result, station.city)
        matched_name = cls._bounded_text(result.get("name"), 255)
        name_matches = bool(matched_name) and (
            cls._normalize_text(matched_name)
            == cls._normalize_text(station.truckstop_name)
        )
        address_matches = cls._address_matches(station.address, result)
        datasource = result.get("datasource")
        if not isinstance(datasource, dict):
            datasource = {}
        source = cls._bounded_text(datasource.get("sourcename"), 100)
        attribution = cls._bounded_text(datasource.get("attribution"), 255)

        latitude, longitude = cls._coordinates(result)
        identity_matches = country_matches and state_matches and city_matches
        if not identity_matches:
            latitude = None
            longitude = None
        reason = "The returned address did not meet verification criteria."

        confidence = cls._confidence(result.get("rank"))
        match_type = (
            result.get("rank", {}).get("match_type")
            if isinstance(result.get("rank"), dict)
            else None
        )
        result_type = result.get("result_type")
        failed_checks = []
        if not country_matches:
            failed_checks.append("country does not match the United States")
        if not state_matches:
            failed_checks.append("state does not match the station record")
        if not city_matches:
            failed_checks.append("city does not match the station record")
        if not name_matches:
            failed_checks.append("returned station name does not match")
        if not address_matches:
            failed_checks.append("returned street or highway address does not match")
        if latitude is None or longitude is None:
            failed_checks.append("coordinates are missing or out of range")
        if confidence is None or confidence < CONFIDENCE_THRESHOLD:
            failed_checks.append(
                f"confidence is below {CONFIDENCE_THRESHOLD}"
            )
        if match_type != "full_match":
            failed_checks.append("provider match type is not full_match")
        if result_type not in {"building", "amenity"}:
            failed_checks.append("provider result type is not building or amenity")
        if not source or not attribution:
            failed_checks.append("provider source attribution is missing")
        verified = not failed_checks
        if verified:
            reason = ""
        else:
            reason = "The returned address did not meet verification criteria: " + "; ".join(
                failed_checks
            ) + "."

        return StationGeocodingResult(
            status=(
                FuelStation.GeocodingStatus.VERIFIED
                if verified
                else FuelStation.GeocodingStatus.UNVERIFIED
            ),
            latitude=latitude,
            longitude=longitude,
            place_id=cls._bounded_text(result.get("place_id"), 255),
            formatted_address=cls._bounded_text(result.get("formatted"), 512),
            source=source,
            attribution=attribution,
            confidence=confidence,
            matched_name=matched_name,
            match_type=cls._bounded_text(match_type, 64),
            result_type=cls._bounded_text(result_type, 64),
            reason=reason,
        )

    @staticmethod
    def _coordinates(result: dict[str, Any]) -> tuple[Decimal | None, Decimal | None]:
        try:
            latitude = Decimal(str(result["lat"]))
            longitude = Decimal(str(result["lon"]))
        except (KeyError, InvalidOperation, TypeError, ValueError):
            return None, None
        if (
            not latitude.is_finite()
            or not longitude.is_finite()
            or not Decimal("-90") <= latitude <= Decimal("90")
            or not Decimal("-180") <= longitude <= Decimal("180")
        ):
            return None, None
        try:
            return (
                latitude.quantize(Decimal("0.000001")),
                longitude.quantize(Decimal("0.000001")),
            )
        except InvalidOperation:
            return None, None

    @staticmethod
    def _confidence(rank: Any) -> Decimal | None:
        if not isinstance(rank, dict) or rank.get("confidence") is None:
            return None
        try:
            confidence = Decimal(str(rank["confidence"]))
        except (InvalidOperation, TypeError, ValueError):
            return None
        if not confidence.is_finite() or not Decimal("0") <= confidence <= Decimal("1"):
            return None
        return confidence

    @staticmethod
    def _normalize_city(value: str) -> str:
        return GeoapifyStationGeocodingService._normalize_text(value)

    @staticmethod
    def _normalize_text(value: str) -> str:
        normalized = unicodedata.normalize("NFKD", value)
        ascii_text = normalized.encode("ascii", "ignore").decode("ascii")
        return " ".join(re.sub(r"[^a-z0-9]+", " ", ascii_text.casefold()).split())

    @staticmethod
    def _normalize_state(value: str) -> str:
        normalized = value.strip().casefold().replace("_", "-")
        if normalized.startswith("us-"):
            normalized = normalized[3:]
        return US_STATE_CODES.get(normalized, normalized)

    @classmethod
    def _country_matches(cls, result: dict[str, Any]) -> bool:
        country_code = result.get("country_code")
        if isinstance(country_code, str) and country_code.strip():
            return country_code.strip().casefold() == "us"
        country = result.get("country")
        return isinstance(country, str) and cls._normalize_text(country) in {
            "united states",
            "united states of america",
            "usa",
        }

    @classmethod
    def _state_matches(cls, result: dict[str, Any], expected_state: str) -> bool:
        state = result.get("state_code") or result.get("state")
        return (
            isinstance(state, str)
            and cls._normalize_state(state) == cls._normalize_state(expected_state)
        )

    @classmethod
    def _city_matches(cls, result: dict[str, Any], expected_city: str) -> bool:
        candidate_city = next(
            (
                result.get(field)
                for field in ("city", "town", "village", "municipality")
                if isinstance(result.get(field), str) and result[field].strip()
            ),
            None,
        )
        return (
            isinstance(candidate_city, str)
            and cls._normalize_text(candidate_city)
            == cls._normalize_city(expected_city)
        )

    @staticmethod
    def _normalize_address_part(value: str) -> str:
        normalized = unicodedata.normalize("NFKC", value)
        return (
            " ".join(normalized.replace("\x00", " ").replace("&", " and ").split())
            .strip(" ,")
        )

    @classmethod
    def _address_matches(cls, station_address: str, result: dict[str, Any]) -> bool:
        candidate_address = " ".join(
            value
            for value in (
                result.get("street"),
                result.get("housenumber"),
                result.get("address_line1"),
                result.get("formatted"),
            )
            if isinstance(value, str)
        )
        station_normalized = cls._normalize_address_text(station_address)
        candidate_normalized = cls._normalize_address_text(candidate_address)
        station_routes = cls._route_numbers(station_normalized)
        if station_routes:
            if not station_routes.issubset(cls._route_numbers(candidate_normalized)):
                return False
            station_exits = cls._exit_numbers(station_normalized)
            return station_exits.issubset(cls._exit_numbers(candidate_normalized))

        station_tokens = set(station_normalized.split())
        candidate_tokens = set(candidate_normalized.split())
        return (
            len(station_tokens) >= 2
            and station_tokens.issubset(candidate_tokens)
        )

    @staticmethod
    def _normalize_address_text(value: str) -> str:
        normalized = GeoapifyStationGeocodingService._normalize_text(value)
        aliases = {
            "avenue": "ave",
            "boulevard": "blvd",
            "drive": "dr",
            "highway": "hwy",
            "lane": "ln",
            "road": "rd",
            "street": "st",
        }
        return " ".join(aliases.get(token, token) for token in normalized.split())

    @staticmethod
    def _route_numbers(normalized_address: str) -> set[str]:
        return set(
            re.findall(
                r"\b(?:us|interstate|i|sr|state route|highway|hwy|route|rte)\s+"
                r"([0-9]+[a-z]?)\b",
                normalized_address,
            )
        )

    @staticmethod
    def _exit_numbers(normalized_address: str) -> set[str]:
        return set(re.findall(r"\bexit\s+([0-9]+[a-z]?)\b", normalized_address))

    @staticmethod
    def _bounded_text(value: Any, limit: int) -> str:
        return value[:limit] if isinstance(value, str) else ""

    @staticmethod
    def _cache_key(query: str) -> str:
        digest = hashlib.sha256(
            " ".join(query.casefold().split()).encode("utf-8")
        ).hexdigest()
        return f"spotter:station-geocode:{digest}"

    @staticmethod
    def _wait_for_rate_limit() -> None:
        global _last_request_at
        with _rate_limit_lock:
            interval = float(settings.GEOAPIFY_MIN_INTERVAL_SECONDS)
            elapsed = time.monotonic() - _last_request_at
            if elapsed < interval:
                time.sleep(interval - elapsed)
            _last_request_at = time.monotonic()
