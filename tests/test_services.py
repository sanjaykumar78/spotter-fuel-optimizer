from decimal import Decimal
from unittest.mock import Mock, patch

from django.test import SimpleTestCase, override_settings

from routing.services.contracts import GeoPoint
from routing.services.errors import ExternalServiceError, LocationNotFoundError
from routing.services.geocoding import NominatimGeocodingService
from routing.services.route_service import OpenRouteService


class GeocodingServiceTests(SimpleTestCase):
    @override_settings(
        NOMINATIM_USER_AGENT="SpotterTest/1.0 (test@example.com)",
        NOMINATIM_BASE_URL="https://nominatim.example.test",
    )
    @patch("routing.services.geocoding.cache")
    @patch("routing.services.geocoding.requests.get")
    def test_geocodes_with_us_restriction_and_caches_coordinates(
        self, get: Mock, cache: Mock
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = [
            {
                "lat": "40.7128",
                "lon": "-74.0060",
                "address": {"country_code": "us"},
            }
        ]
        get.return_value = response

        point = NominatimGeocodingService().geocode("New York, NY, USA")

        self.assertEqual(
            point,
            GeoPoint(Decimal("40.7128"), Decimal("-74.0060")),
        )
        self.assertEqual(get.call_args.kwargs["params"]["countrycodes"], "us")
        self.assertEqual(get.call_args.kwargs["timeout"], 10.0)
        cache.set.assert_called_once()

    @override_settings(
        NOMINATIM_USER_AGENT="SpotterTest/1.0 (test@example.com)",
    )
    @patch("routing.services.geocoding.cache")
    @patch("routing.services.geocoding.requests.get")
    def test_unknown_location_raises_domain_error(
        self, get: Mock, cache: Mock
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = []
        get.return_value = response

        with self.assertRaises(LocationNotFoundError):
            NominatimGeocodingService().geocode("Nowhere, USA")

    @override_settings(
        NOMINATIM_USER_AGENT="SpotterTest/1.0 (test@example.com)",
    )
    @patch("routing.services.geocoding.cache")
    @patch("routing.services.geocoding.requests.get")
    def test_location_without_verified_us_country_is_rejected(
        self, get: Mock, cache: Mock
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = [
            {
                "lat": "40.7128",
                "lon": "-74.0060",
                "address": {"country_code": "ca"},
            }
        ]
        get.return_value = response

        with self.assertRaises(LocationNotFoundError):
            NominatimGeocodingService().geocode("Non-US result")

    @override_settings(
        NOMINATIM_USER_AGENT="SpotterTest/1.0 (test@example.com)",
    )
    @patch("routing.services.geocoding.cache")
    @patch("routing.services.geocoding.requests.get")
    def test_location_without_country_metadata_is_not_assumed_us(
        self, get: Mock, cache: Mock
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = [{"lat": "40.7128", "lon": "-74.0060"}]
        get.return_value = response

        with self.assertRaises(ExternalServiceError):
            NominatimGeocodingService().geocode("Unverified country")


class RouteServiceTests(SimpleTestCase):
    @override_settings(
        ORS_API_KEY="test-key",
        ORS_BASE_URL="https://ors.example.test",
    )
    @patch("routing.services.route_service.requests.post")
    @patch("routing.services.route_service.cache")
    def test_requests_one_route_and_caches_parsed_geojson(
        self, cache: Mock, post: Mock
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        geometry = {
            "type": "LineString",
            "coordinates": [[-74.0, 40.7], [-73.9, 40.8]],
        }
        response.json.return_value = {
            "features": [
                {
                    "properties": {"summary": {"distance": 1609.344, "duration": 600}},
                    "geometry": geometry,
                }
            ]
        }
        post.return_value = response

        result = OpenRouteService().calculate_route(
            GeoPoint(Decimal("40.7"), Decimal("-74.0")),
            GeoPoint(Decimal("40.8"), Decimal("-73.9")),
        )

        self.assertEqual(result.distance_meters, Decimal("1609.344"))
        self.assertEqual(result.duration_seconds, Decimal("600"))
        self.assertEqual(result.geometry, geometry)
        post.assert_called_once()
        self.assertEqual(
            post.call_args.kwargs["json"]["coordinates"],
            [[-74.0, 40.7], [-73.9, 40.8]],
        )
        self.assertEqual(post.call_args.kwargs["timeout"], 10.0)
        cache.set.assert_called_once()

        cache.get.return_value = result
        cached_result = OpenRouteService().calculate_route(
            GeoPoint(Decimal("40.7"), Decimal("-74.0")),
            GeoPoint(Decimal("40.8"), Decimal("-73.9")),
        )
        self.assertEqual(cached_result, result)
        post.assert_called_once()
