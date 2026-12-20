from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from rest_framework.response import Response
from rest_framework.request import Request
from rest_framework.views import APIView

from routing.api.serializers import RouteOptimizationRequestSerializer
from routing.services.contracts import RouteResult, VehicleConfiguration
from routing.services.distance_calculator import (
    meters_to_miles,
    seconds_to_minutes,
)
from routing.services.errors import (
    NoStationsNearRouteError,
    ServiceError,
    StationCoordinatesUnavailableError,
    UnreachableRouteError,
)
from routing.services.fuel_optimizer import FuelOptimizer
from routing.services.fuel_station_service import DatabaseFuelStationProvider
from routing.services.geocoding import NominatimGeocodingService
from routing.services.route_service import OpenRouteService


class RouteOptimizationView(APIView):
    geocoding_service_class = NominatimGeocodingService
    route_service_class = OpenRouteService
    fuel_station_provider_class = DatabaseFuelStationProvider
    fuel_optimizer_class = FuelOptimizer

    def post(self, request: Request) -> Response:
        serializer = RouteOptimizationRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {"success": False, "errors": serializer.errors},
                status=400,
            )

        request_data = serializer.validated_data
        vehicle = VehicleConfiguration.from_settings()
        initial_fuel = request_data["initial_fuel_gallons"]
        route = None
        try:
            geocoder = self.geocoding_service_class()
            start = geocoder.geocode(request_data["start_location"])
            destination = geocoder.geocode(request_data["destination"])

            route_service = self.route_service_class()
            route = route_service.calculate_route(start, destination)
            route_distance_miles = meters_to_miles(route.distance_meters)

            if route_distance_miles <= min(
                vehicle.maximum_range_miles,
                initial_fuel * vehicle.mileage_mpg,
            ):
                stations = []
            else:
                stations = self.fuel_station_provider_class().get_stations_along_route(
                    route
                )
            result = self.fuel_optimizer_class().optimize(
                route_distance_miles=route_distance_miles,
                stations=stations,
                vehicle=vehicle,
                initial_fuel_gallons=initial_fuel,
            )
        except ServiceError as exc:
            error = {"code": exc.code, "message": str(exc)}
            if isinstance(exc, StationCoordinatesUnavailableError):
                error["next_step"] = (
                    "Verify stations in small batches with "
                    "`python manage.py geocode_fuel_stations --batch-size 1`, "
                    "then retry the route."
                )
            elif isinstance(exc, NoStationsNearRouteError):
                error["next_step"] = (
                    "Verify priced stations within the configured route "
                    "buffer, then retry."
                )
            elif isinstance(exc, UnreachableRouteError):
                error["next_step"] = (
                    "Verify additional priced stations along the route or "
                    "review the vehicle range and starting fuel."
                )
            response_data = {
                "success": False,
                "error": error,
            }
            if route is not None:
                response_data["route"] = self._route_payload(route)
            return Response(response_data, status=exc.status_code)

        route_payload = self._route_payload(route)
        fuel_stops = [
            {
                "station_id": stop.station.station.opis_truckstop_id,
                "station_name": stop.station.station.truckstop_name,
                "address": stop.station.station.address,
                "city": stop.station.station.city,
                "state": stop.station.station.state,
                "rack_id": stop.station.rack_id,
                "latitude": str(stop.station.station.latitude),
                "longitude": str(stop.station.station.longitude),
                "coordinates_verified": stop.station.station.coordinates_verified,
                "geocoding_provider": stop.station.station.geocoding_provider,
                "geocoding_source": stop.station.station.geocoding_source,
                "geocoding_attribution": (
                    stop.station.station.geocoding_attribution
                ),
                "route_position_miles": self._number(
                    stop.station.route_position_miles,
                    Decimal("0.01"),
                ),
                "distance_from_route_miles": self._number(
                    stop.station.distance_from_route_miles,
                    Decimal("0.01"),
                ),
                "price_per_gallon_usd": format(
                    stop.station.price_per_gallon,
                    "f",
                ),
                "gallons_purchased": format(stop.gallons_purchased, "f"),
                "estimated_cost_usd": self._money(stop.estimated_cost_usd),
            }
            for stop in result.stops
        ]
        return Response(
            {
                "success": True,
                "route": route_payload,
                "vehicle": {
                    "maximum_range_miles": float(vehicle.maximum_range_miles),
                    "mileage_mpg": float(vehicle.mileage_mpg),
                    "tank_capacity_gallons": float(
                        vehicle.tank_capacity_gallons
                    ),
                    "initial_fuel_gallons": format(initial_fuel, "f"),
                },
                "fuel_summary": {
                    "total_gallons_consumed": format(
                        result.total_gallons_consumed.quantize(
                            Decimal("0.001"),
                            rounding=ROUND_HALF_UP,
                        ),
                        "f",
                    ),
                    "route_gallons_consumed": format(
                        result.route_gallons_consumed.quantize(
                            Decimal("0.001"),
                            rounding=ROUND_HALF_UP,
                        ),
                        "f",
                    ),
                    "total_gallons_purchased": format(
                        result.total_gallons_purchased,
                        "f",
                    ),
                    "remaining_fuel_gallons": format(
                        result.remaining_fuel_gallons.quantize(
                            Decimal("0.001"),
                            rounding=ROUND_HALF_UP,
                        ),
                        "f",
                    ),
                    "total_cost_usd": self._money(result.total_cost_usd),
                },
                "fuel_stops": fuel_stops,
                "optimization": {
                    "algorithm": result.algorithm,
                    "total_stops": len(result.stops),
                },
                "assumptions": {
                    "starting_fuel_is_prepaid": True,
                    "starting_fuel_purchase_cost_included": False,
                    "station_route_buffer_miles": float(
                        settings.FUEL_STATION_ROUTE_BUFFER_MILES
                    ),
                },
                "warnings": [
                    "The fuel-price dataset has no observation timestamp; "
                    "prices may not be current.",
                    "Fuel grade and station operating availability are not "
                    "provided by the dataset and are assumed suitable.",
                    "Station access mileage uses straight-line distance from "
                    "the route; access-road driving distance is not calculated.",
                    "Starting fuel is treated as already paid for; only "
                    "recommended en-route purchases are included in the cost.",
                ],
            },
        )

    @classmethod
    def _route_payload(cls, route: RouteResult) -> dict[str, object]:
        distance_miles = meters_to_miles(route.distance_meters)
        duration_minutes = seconds_to_minutes(route.duration_seconds)
        return {
            "distance_miles": cls._number(distance_miles, Decimal("0.01")),
            "duration_minutes": cls._number(duration_minutes, Decimal("0.01")),
            "geometry": route.geometry,
        }

    @staticmethod
    def _number(value: Decimal, quantum: Decimal) -> float:
        return float(value.quantize(quantum, rounding=ROUND_HALF_UP))

    @staticmethod
    def _money(value: Decimal) -> str:
        return format(
            value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            "f",
        )
