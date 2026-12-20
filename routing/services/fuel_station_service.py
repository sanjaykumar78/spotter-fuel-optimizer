from typing import Protocol, Sequence

from django.conf import settings
from django.db.models import Prefetch

from routing.models import FuelPrice, FuelStation
from routing.services.contracts import RouteFuelStation, RouteResult
from routing.services.distance_calculator import (
    meters_to_miles,
    project_point_to_route,
)
from routing.services.errors import (
    FuelDataUnavailableError,
    NoStationsNearRouteError,
    StationCoordinatesUnavailableError,
)


class FuelStationProvider(Protocol):
    """Contract for finding verified, priced stations near a route."""

    def get_stations_along_route(
        self, route: RouteResult
    ) -> Sequence[RouteFuelStation]:
        ...


class DatabaseFuelStationProvider:
    """Select imported stations only after coordinates have been verified."""

    def get_stations_along_route(
        self, route: RouteResult
    ) -> Sequence[RouteFuelStation]:
        verified_stations = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.VERIFIED,
            coordinates_verified=True,
            coordinate_source__gt="",
            latitude__isnull=False,
            longitude__isnull=False,
        ).prefetch_related(
            Prefetch(
                "prices",
                queryset=FuelPrice.objects.order_by("retail_price", "rack_id"),
            )
        )
        if not verified_stations.exists():
            raise StationCoordinatesUnavailableError(
                "No fuel-station coordinates are verified. Fuel recommendations "
                "are withheld until station locations have been verified."
            )

        route_coordinates = route.geometry.get("coordinates")
        if not isinstance(route_coordinates, list):
            raise FuelDataUnavailableError(
                "The route geometry cannot be used to locate fuel stations."
            )
        route_distance_miles = meters_to_miles(route.distance_meters)
        corridor_miles = settings.FUEL_STATION_ROUTE_BUFFER_MILES
        candidates: list[RouteFuelStation] = []

        try:
            for station in verified_stations:
                projection = project_point_to_route(
                    station.latitude,
                    station.longitude,
                    route_coordinates,
                    route_distance_miles,
                )
                if projection.distance_from_route_miles > corridor_miles:
                    continue

                prices = list(station.prices.all())
                if not prices:
                    continue
                price = prices[0]
                candidates.append(
                    RouteFuelStation(
                        station=station,
                        rack_id=price.rack_id,
                        price_per_gallon=price.retail_price,
                        route_position_miles=projection.route_position_miles,
                        distance_from_route_miles=(
                            projection.distance_from_route_miles
                        ),
                    )
                )
        except (TypeError, ValueError, IndexError) as exc:
            raise FuelDataUnavailableError(
                "Verified station coordinates or route geometry are invalid."
            ) from exc

        if not candidates:
            raise NoStationsNearRouteError(
                "No verified, priced fuel stations were found within "
                f"{corridor_miles} miles of the route."
            )
        return candidates


class UnconfiguredFuelStationProvider:
    """Compatibility fallback for deployments without station data."""

    def get_stations_along_route(
        self, route: RouteResult
    ) -> Sequence[RouteFuelStation]:
        raise FuelDataUnavailableError(
            "Fuel-station data is not configured for route matching."
        )
