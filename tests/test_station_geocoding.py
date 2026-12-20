from decimal import Decimal
from io import StringIO
from unittest.mock import Mock, patch

import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings

from routing.models import FuelPrice, FuelStation
from routing.services.contracts import RouteResult
from routing.services.errors import ExternalServiceError, ServiceConfigurationError
from routing.services.fuel_station_service import DatabaseFuelStationProvider
from routing.services import station_geocoding
from routing.services.station_geocoding import (
    GeoapifyStationGeocodingService,
    StationGeocodingResult,
)


def station_result(**overrides) -> dict:
    result = {
        "name": "Test Truck Stop",
        "lat": 42.3601,
        "lon": -71.0589,
        "street": "Main Street",
        "housenumber": "10",
        "address_line1": "10 Main Street",
        "city": "Boston",
        "state_code": "MA",
        "country_code": "us",
        "formatted": "10 Main St, Boston, MA, USA",
        "place_id": "geoapify-place-123",
        "result_type": "building",
        "rank": {"confidence": 0.95, "match_type": "full_match"},
        "datasource": {
            "sourcename": "openstreetmap",
            "attribution": "OpenStreetMap contributors",
        },
    }
    result.update(overrides)
    return result


class GeoapifyStationGeocodingTests(SimpleTestCase):
    def setUp(self) -> None:
        self.station = FuelStation(
            opis_truckstop_id="00123",
            truckstop_name="Test Truck Stop",
            address="10 Main St",
            city="Boston",
            state="MA",
        )

    @override_settings(
        GEOAPIFY_API_KEY="test-key",
        GEOAPIFY_BASE_URL="https://geoapify.example.test/search",
    )
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_exact_us_building_match_is_verified_and_cached(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {"results": [station_result()]}
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.VERIFIED)
        self.assertEqual(result.latitude, Decimal("42.360100"))
        self.assertEqual(result.longitude, Decimal("-71.058900"))
        self.assertEqual(result.place_id, "geoapify-place-123")
        self.assertEqual(result.source, "openstreetmap")
        self.assertEqual(result.confidence, Decimal("0.950"))
        self.assertEqual(
            get.call_args.kwargs["params"]["filter"],
            "countrycode:us",
        )
        self.assertEqual(
            get.call_args.kwargs["params"]["text"],
            "Test Truck Stop, 10 Main St, Boston, MA, USA",
        )
        self.assertEqual(get.call_args.kwargs["params"]["limit"], 5)
        cache.set.assert_called_once()

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._sleep_before_retry")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_timeout_is_retried_and_successful_matching_result_is_verified(
        self,
        get: Mock,
        cache: Mock,
        sleep: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {"results": [station_result(name="test-truck stop")]}
        get.side_effect = [
            requests.ReadTimeout("timed out"),
            response,
        ]

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.VERIFIED)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(1)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_selects_matching_station_from_multiple_results(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [
                station_result(
                    name="Boston",
                    result_type="city",
                    rank={
                        "confidence": 0.5,
                        "match_type": "match_by_city_or_district",
                    },
                ),
                station_result(name="TEST-TRUCK STOP"),
            ]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.VERIFIED)
        self.assertEqual(result.matched_name, "TEST-TRUCK STOP")

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._sleep_before_retry")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_exhausted_timeout_reports_attempt_count(
        self,
        get: Mock,
        cache: Mock,
        _sleep: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        get.side_effect = requests.ReadTimeout("timed out")

        with self.assertRaisesMessage(
            ExternalServiceError,
            "Geoapify request timed out after 3 attempts.",
        ):
            GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(get.call_count, 3)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._sleep_before_retry")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_http_429_honors_retry_after_then_retries(
        self,
        get: Mock,
        cache: Mock,
        sleep: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        throttled_response = Mock()
        throttled_response.status_code = 429
        throttled_response.headers = {"Retry-After": "3"}
        throttled_response.raise_for_status.side_effect = requests.HTTPError(
            response=throttled_response
        )
        success_response = Mock()
        success_response.json.return_value = {"results": [station_result()]}
        get.side_effect = [throttled_response, success_response]

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.VERIFIED)
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(1, "3")

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._sleep_before_retry")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_nontransient_http_error_is_reported_without_retry(
        self,
        get: Mock,
        cache: Mock,
        sleep: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.status_code = 401
        response.raise_for_status.side_effect = requests.HTTPError(
            response=response
        )
        get.return_value = response

        with self.assertRaisesMessage(
            ExternalServiceError,
            "Geoapify rejected the request with HTTP 401.",
        ):
            GeoapifyStationGeocodingService().geocode_station(self.station)

        get.assert_called_once()
        sleep.assert_not_called()

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_low_confidence_street_result_is_not_verified(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [
                station_result(
                    result_type="street",
                    rank={"confidence": 0.6, "match_type": "match_by_street"},
                )
            ]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.UNVERIFIED)
        self.assertIsNotNone(result.latitude)
        self.assertIn("confidence is below 0.800", result.reason)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_result_with_wrong_station_name_is_not_verified(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [station_result(name="Other Truck Stop")]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.UNVERIFIED)
        self.assertIn("returned station name does not match", result.reason)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_high_confidence_same_city_result_with_wrong_address_is_rejected(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [
                station_result(
                    street="Broadway",
                    housenumber="99",
                    address_line1="99 Broadway",
                    formatted="99 Broadway, Boston, MA, USA",
                )
            ]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.UNVERIFIED)
        self.assertIn("street or highway address does not match", result.reason)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_interstate_exit_must_match_not_only_route_number(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        self.station.address = "I-95, EXIT 40"
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [
                station_result(
                    street="I-95",
                    housenumber="",
                    address_line1="I-95",
                    formatted="I-95, Boston, MA, USA",
                )
            ]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.UNVERIFIED)
        self.assertIn("street or highway address does not match", result.reason)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_state_code_prefix_is_normalized_without_accepting_other_state(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {"results": [station_result(state_code="US-MA")]}
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.VERIFIED)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_city_state_and_country_aliases_match_exact_us_location(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [
                station_result(
                    city=None,
                    town="Boston",
                    state_code=None,
                    state="Massachusetts",
                    country_code=None,
                    country="United States of America",
                )
            ]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.VERIFIED)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_city_only_result_does_not_verify_incomplete_station_address(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        self.station.address = ""
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [
                station_result(
                    street=None,
                    housenumber=None,
                    address_line1=None,
                    formatted="Test Truck Stop, Boston, MA, USA",
                    result_type="amenity",
                )
            ]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.UNVERIFIED)
        self.assertIn("street or highway address does not match", result.reason)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_wrong_city_is_rejected_and_candidate_coordinates_discarded(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [station_result(city="Cambridge")]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.UNVERIFIED)
        self.assertIsNone(result.latitude)
        self.assertIsNone(result.longitude)
        self.assertIn("city does not match", result.reason)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_confidence_below_threshold_is_not_rounded_up_to_verified(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [
                station_result(
                    rank={"confidence": 0.7999, "match_type": "full_match"}
                )
            ]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.UNVERIFIED)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_mismatched_state_does_not_store_candidate_coordinates(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [station_result(state_code="NY")]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.UNVERIFIED)
        self.assertIsNone(result.latitude)
        self.assertIsNone(result.longitude)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.GeoapifyStationGeocodingService._wait_for_rate_limit")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_out_of_range_coordinates_remain_unverified(
        self,
        get: Mock,
        cache: Mock,
        _wait: Mock,
    ) -> None:
        cache.get.return_value = None
        response = Mock()
        response.json.return_value = {
            "results": [station_result(lat=95.0)]
        }
        get.return_value = response

        result = GeoapifyStationGeocodingService().geocode_station(self.station)

        self.assertEqual(result.status, FuelStation.GeocodingStatus.UNVERIFIED)
        self.assertIsNone(result.latitude)
        self.assertIsNone(result.longitude)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.services.station_geocoding.cache")
    @patch("routing.services.station_geocoding.requests.get")
    def test_missing_api_key_fails_before_network_request(
        self,
        get: Mock,
        cache: Mock,
    ) -> None:
        with override_settings(GEOAPIFY_API_KEY=""):
            with self.assertRaises(ServiceConfigurationError):
                GeoapifyStationGeocodingService().geocode_station(self.station)

        get.assert_not_called()
        cache.get.assert_not_called()

    @override_settings(GEOAPIFY_MIN_INTERVAL_SECONDS=0.25)
    @patch("routing.services.station_geocoding.time.sleep")
    @patch(
        "routing.services.station_geocoding.time.monotonic",
        side_effect=(100.0, 100.0, 100.1, 100.25),
    )
    def test_rate_limiter_waits_between_uncached_requests(
        self,
        _monotonic: Mock,
        sleep: Mock,
    ) -> None:
        with patch.object(station_geocoding, "_last_request_at", 0.0):
            service = GeoapifyStationGeocodingService()
            service._wait_for_rate_limit()
            service._wait_for_rate_limit()

        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args.args[0], 0.15)


class GeocodeFuelStationsCommandTests(TestCase):
    def setUp(self) -> None:
        self.station = FuelStation.objects.create(
            opis_truckstop_id="00123",
            truckstop_name="Test Truck Stop",
            address="10 Main St",
            city="Boston",
            state="MA",
        )
        self.price = FuelPrice.objects.create(
            station=self.station,
            rack_id="0001",
            retail_price=Decimal("3.12345678"),
        )

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.management.commands.geocode_fuel_stations.GeoapifyStationGeocodingService")
    def test_command_persists_verified_result_without_changing_prices(
        self,
        service_class: Mock,
    ) -> None:
        service_class.return_value.geocode_station.return_value = (
            StationGeocodingResult(
                status=FuelStation.GeocodingStatus.VERIFIED,
                latitude=Decimal("42.360100"),
                longitude=Decimal("-71.058900"),
                place_id="geoapify-place-123",
                formatted_address="10 Main St, Boston, MA, USA",
                source="openstreetmap",
                attribution="OpenStreetMap contributors",
                confidence=Decimal("0.950"),
            )
        )

        output = StringIO()
        call_command("geocode_fuel_stations", "--batch-size", "1", stdout=output)

        self.station.refresh_from_db()
        self.price.refresh_from_db()
        self.assertEqual(
            self.station.geocoding_status,
            FuelStation.GeocodingStatus.VERIFIED,
        )
        self.assertTrue(self.station.coordinates_verified)
        self.assertEqual(self.station.opis_truckstop_id, "00123")
        self.assertEqual(self.station.latitude, Decimal("42.360100"))
        self.assertEqual(self.price.rack_id, "0001")
        self.assertEqual(self.price.retail_price, Decimal("3.12345678"))
        self.assertIn("Verified: 1", output.getvalue())

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.management.commands.geocode_fuel_stations.GeoapifyStationGeocodingService")
    def test_retry_option_includes_failed_station_and_forces_fresh_lookup(
        self,
        service_class: Mock,
    ) -> None:
        self.station.geocoding_status = FuelStation.GeocodingStatus.FAILED
        self.station.save(update_fields=("geocoding_status",))
        service_class.return_value.geocode_station.return_value = (
            StationGeocodingResult(
                status=FuelStation.GeocodingStatus.UNVERIFIED,
                reason="No matching US address was returned.",
            )
        )

        call_command("geocode_fuel_stations", "--retry-failed", "--limit", "1")

        service_class.return_value.geocode_station.assert_called_once_with(
            self.station,
            force_refresh=True,
        )
        self.station.refresh_from_db()
        self.assertEqual(
            self.station.geocoding_status,
            FuelStation.GeocodingStatus.UNVERIFIED,
        )
        self.assertFalse(self.station.coordinates_verified)

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.management.commands.geocode_fuel_stations.GeoapifyStationGeocodingService")
    def test_retry_option_does_not_consume_pending_batch(
        self,
        service_class: Mock,
    ) -> None:
        self.station.geocoding_status = FuelStation.GeocodingStatus.UNVERIFIED
        self.station.save(update_fields=("geocoding_status",))
        pending = FuelStation.objects.create(
            opis_truckstop_id="00456",
            truckstop_name="Another Truck Stop",
            address="20 Main St",
            city="Boston",
            state="MA",
        )
        service_class.return_value.geocode_station.return_value = (
            StationGeocodingResult(
                status=FuelStation.GeocodingStatus.UNVERIFIED,
                reason="No matching US address was returned.",
            )
        )

        call_command("geocode_fuel_stations", "--retry-failed", "--limit", "1")

        service_class.return_value.geocode_station.assert_called_once_with(
            self.station,
            force_refresh=True,
        )
        pending.refresh_from_db()
        self.assertEqual(
            pending.geocoding_status,
            FuelStation.GeocodingStatus.PENDING,
        )

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.management.commands.geocode_fuel_stations.GeoapifyStationGeocodingService")
    def test_station_id_retries_only_the_requested_failed_profile(
        self,
        service_class: Mock,
    ) -> None:
        self.station.geocoding_status = FuelStation.GeocodingStatus.UNVERIFIED
        self.station.save(update_fields=("geocoding_status",))
        target = FuelStation.objects.create(
            opis_truckstop_id="00685",
            truckstop_name="Target Stop",
            address="5 Main St",
            city="Buffalo",
            state="NY",
            geocoding_status=FuelStation.GeocodingStatus.FAILED,
        )
        service_class.return_value.geocode_station.return_value = (
            StationGeocodingResult(
                status=FuelStation.GeocodingStatus.UNVERIFIED,
                reason="The address is incomplete.",
            )
        )

        call_command(
            "geocode_fuel_stations",
            "--retry-failed",
            "--station-id",
            "00685",
        )

        service_class.return_value.geocode_station.assert_called_once_with(
            target,
            force_refresh=True,
        )
        self.station.refresh_from_db()
        self.assertEqual(
            self.station.geocoding_status,
            FuelStation.GeocodingStatus.UNVERIFIED,
        )

    @override_settings(GEOAPIFY_API_KEY="")
    def test_missing_credentials_fails_before_station_changes(self) -> None:
        with self.assertRaisesMessage(CommandError, "GEOAPIFY_API_KEY"):
            call_command("geocode_fuel_stations")

        self.station.refresh_from_db()
        self.assertEqual(
            self.station.geocoding_status,
            FuelStation.GeocodingStatus.PENDING,
        )

    @override_settings(GEOAPIFY_API_KEY="test-key")
    @patch("routing.management.commands.geocode_fuel_stations.GeoapifyStationGeocodingService")
    def test_failed_retry_preserves_previous_candidate_and_verified_records(
        self,
        service_class: Mock,
    ) -> None:
        self.station.latitude = Decimal("42.360100")
        self.station.longitude = Decimal("-71.058900")
        self.station.coordinate_source = "Geoapify Geocoding API"
        self.station.geocoding_status = FuelStation.GeocodingStatus.UNVERIFIED
        self.station.geocoding_formatted_address = "Candidate address"
        self.station.save()
        verified = FuelStation.objects.create(
            opis_truckstop_id="00789",
            truckstop_name="Verified Stop",
            address="30 Main St",
            city="Boston",
            state="MA",
            latitude=Decimal("42.361000"),
            longitude=Decimal("-71.059000"),
            coordinate_source="Geoapify Geocoding API",
            coordinates_verified=True,
            geocoding_status=FuelStation.GeocodingStatus.VERIFIED,
        )
        service_class.return_value.geocode_station.side_effect = ExternalServiceError(
            "Geoapify request timed out after 3 attempts."
        )

        with self.assertRaises(CommandError):
            call_command("geocode_fuel_stations", "--retry-failed", "--limit", "1")

        self.station.refresh_from_db()
        verified.refresh_from_db()
        self.assertEqual(self.station.geocoding_status, FuelStation.GeocodingStatus.FAILED)
        self.assertEqual(self.station.latitude, Decimal("42.360100"))
        self.assertEqual(self.station.longitude, Decimal("-71.058900"))
        self.assertEqual(self.station.geocoding_formatted_address, "Candidate address")
        self.assertTrue(verified.coordinates_verified)
        self.assertEqual(verified.latitude, Decimal("42.361000"))


class StationRouteMatchingTests(TestCase):
    def test_only_verified_coordinates_are_matched_to_route(self) -> None:
        verified = FuelStation.objects.create(
            opis_truckstop_id="00123",
            truckstop_name="Verified Stop",
            address="10 Main St",
            city="Boston",
            state="MA",
            latitude=Decimal("42.360100"),
            longitude=Decimal("-71.058900"),
            coordinates_verified=True,
            coordinate_source="Geoapify Geocoding API",
            geocoding_status=FuelStation.GeocodingStatus.VERIFIED,
        )
        unverified = FuelStation.objects.create(
            opis_truckstop_id="00456",
            truckstop_name="Unverified Stop",
            address="20 Main St",
            city="Boston",
            state="MA",
            latitude=Decimal("42.360200"),
            longitude=Decimal("-71.058800"),
            coordinate_source="Geoapify Geocoding API",
            geocoding_status=FuelStation.GeocodingStatus.UNVERIFIED,
        )
        for station in (verified, unverified):
            FuelPrice.objects.create(
                station=station,
                rack_id="0001",
                retail_price=Decimal("3.12345678"),
            )
        route = RouteResult(
            distance_meters=Decimal("32186.88"),
            duration_seconds=Decimal("3600"),
            geometry={
                "type": "LineString",
                "coordinates": [[-71.06, 42.36], [-71.0, 42.4]],
            },
        )

        candidates = DatabaseFuelStationProvider().get_stations_along_route(route)

        self.assertEqual(
            [candidate.station.opis_truckstop_id for candidate in candidates],
            ["00123"],
        )
