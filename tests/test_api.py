from decimal import Decimal
from unittest.mock import Mock, patch

from rest_framework.test import APITestCase

from routing.services.contracts import GeoPoint, RouteResult
from routing.services.errors import ExternalServiceError, FuelDataUnavailableError


class RouteOptimizationApiTests(APITestCase):
    url = "/api/v1/route/optimize/"

    @patch("routing.api.views.RouteOptimizationView.fuel_station_provider_class")
    @patch("routing.api.views.RouteOptimizationView.route_service_class")
    @patch("routing.api.views.RouteOptimizationView.geocoding_service_class")
    def test_new_york_to_boston_route_needs_no_station_batch(
        self,
        geocoder_class: Mock,
        route_class: Mock,
        station_provider_class: Mock,
    ) -> None:
        geocoder_class.return_value.geocode.side_effect = [
            GeoPoint(Decimal("40.7128"), Decimal("-74.0060")),
            GeoPoint(Decimal("42.3601"), Decimal("-71.0589")),
        ]
        route_class.return_value.calculate_route.return_value = RouteResult(
            distance_meters=Decimal("346410"),
            duration_seconds=Decimal("18000"),
            geometry={
                "type": "LineString",
                "coordinates": [
                    [-74.0060, 40.7128],
                    [-71.0589, 42.3601],
                ],
            },
        )

        response = self.client.post(
            self.url,
            {
                "start_location": "New York, NY, USA",
                "destination": "Boston, MA, USA",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(response.data["success"])
        self.assertEqual(response.data["fuel_stops"], [])
        self.assertEqual(response.data["route"]["distance_miles"], 215.25)
        self.assertEqual(
            response.data["route"]["geometry"]["coordinates"],
            [
                [-74.0060, 40.7128],
                [-71.0589, 42.3601],
            ],
        )
        station_provider_class.assert_not_called()

    def test_invalid_request_is_rejected_without_calling_services(self) -> None:
        response = self.client.post(
            self.url,
            {"start_location": "New York, NY"},
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.data["success"])

    def test_initial_fuel_cannot_exceed_tank_capacity(self) -> None:
        response = self.client.post(
            self.url,
            {
                "start_location": "New York, NY",
                "destination": "Washington, DC",
                "initial_fuel_gallons": "50.001",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("initial_fuel_gallons", response.data["errors"])

    @patch("routing.api.views.RouteOptimizationView.fuel_station_provider_class")
    @patch("routing.api.views.RouteOptimizationView.route_service_class")
    @patch("routing.api.views.RouteOptimizationView.geocoding_service_class")
    def test_calculates_route_once_and_reports_missing_dataset(
        self,
        geocoder_class: Mock,
        route_class: Mock,
        station_provider_class: Mock,
    ) -> None:
        geocoder = geocoder_class.return_value
        geocoder.geocode.side_effect = [
            GeoPoint(Decimal("40.7128"), Decimal("-74.0060")),
            GeoPoint(Decimal("38.9072"), Decimal("-77.0369")),
        ]
        route = RouteResult(
            distance_meters=Decimal("1000000"),
            duration_seconds=Decimal("14000"),
            geometry={"type": "LineString", "coordinates": []},
        )
        route_service = route_class.return_value
        route_service.calculate_route.return_value = route
        station_provider_class.return_value.get_stations_along_route.side_effect = (
            FuelDataUnavailableError("dataset missing")
        )

        response = self.client.post(
            self.url,
            {
                "start_location": "New York, NY, USA",
                "destination": "Washington, DC, USA",
            },
            format="json",
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.data["error"]["code"],
            "fuel_data_unavailable",
            response.data,
        )
        self.assertEqual(geocoder.geocode.call_count, 2)
        route_service.calculate_route.assert_called_once()
        station_provider_class.return_value.get_stations_along_route.assert_called_once_with(
            route
        )

    @patch("routing.api.views.RouteOptimizationView.route_service_class")
    @patch("routing.api.views.RouteOptimizationView.geocoding_service_class")
    def test_route_api_failure_returns_gateway_error(
        self,
        geocoder_class: Mock,
        route_class: Mock,
    ) -> None:
        geocoder_class.return_value.geocode.side_effect = [
            GeoPoint(Decimal("32.7767"), Decimal("-96.7970")),
            GeoPoint(Decimal("30.2672"), Decimal("-97.7431")),
        ]
        route_class.return_value.calculate_route.side_effect = ExternalServiceError(
            "The route calculation service could not be reached."
        )

        response = self.client.post(
            self.url,
            {"start": "Dallas, TX", "destination": "Austin, TX"},
            format="json",
        )

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.data["error"]["code"], "external_service_error")

    @patch("routing.api.views.RouteOptimizationView.route_service_class")
    @patch("routing.api.views.RouteOptimizationView.geocoding_service_class")
    def test_missing_station_coordinates_returns_route_and_clear_error(
        self,
        geocoder_class: Mock,
        route_class: Mock,
    ) -> None:
        geocoder_class.return_value.geocode.side_effect = [
            GeoPoint(Decimal("32.7767"), Decimal("-96.7970")),
            GeoPoint(Decimal("30.2672"), Decimal("-97.7431")),
        ]
        route_class.return_value.calculate_route.return_value = RouteResult(
            distance_meters=Decimal("1000000"),
            duration_seconds=Decimal("20000"),
            geometry={
                "type": "LineString",
                "coordinates": [[-96.7970, 32.7767], [-97.7431, 30.2672]],
            },
        )

        response = self.client.post(
            "/api/optimize/",
            {"start": "Dallas, TX", "destination": "Austin, TX"},
            format="json",
        )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.data["error"]["code"],
            "station_coordinates_unavailable",
        )
        self.assertEqual(
            response.data["error"]["message"],
            "No fuel-station coordinates are verified. Fuel recommendations "
            "are withheld until station locations have been verified.",
        )
        self.assertIn("geocode_fuel_stations --batch-size 1", response.data["error"]["next_step"])
        self.assertIn("route", response.data)
        self.assertEqual(
            response.data["route"]["geometry"]["coordinates"],
            [[-96.7970, 32.7767], [-97.7431, 30.2672]],
        )
