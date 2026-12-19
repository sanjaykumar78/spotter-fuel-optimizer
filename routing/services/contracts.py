from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from routing.models import FuelStation


@dataclass(frozen=True)
class GeoPoint:
    latitude: Decimal
    longitude: Decimal


@dataclass(frozen=True)
class RouteResult:
    distance_meters: Decimal
    duration_seconds: Decimal
    geometry: dict[str, Any]


@dataclass(frozen=True)
class RouteFuelStation:
    station: FuelStation
    rack_id: str
    price_per_gallon: Decimal
    route_position_miles: Decimal
    distance_from_route_miles: Decimal


@dataclass(frozen=True)
class VehicleConfiguration:
    maximum_range_miles: Decimal
    mileage_mpg: Decimal
    tank_capacity_gallons: Decimal

    def __post_init__(self) -> None:
        if min(
            self.maximum_range_miles,
            self.mileage_mpg,
            self.tank_capacity_gallons,
        ) <= 0:
            raise ValueError("Vehicle values must be greater than zero.")
        if self.maximum_range_miles > self.tank_capacity_gallons * self.mileage_mpg:
            raise ValueError(
                "Maximum range cannot exceed the range provided by a full tank."
            )

    @classmethod
    def from_settings(cls) -> "VehicleConfiguration":
        from django.conf import settings

        return cls(
            maximum_range_miles=settings.VEHICLE_MAXIMUM_RANGE_MILES,
            mileage_mpg=settings.VEHICLE_MILEAGE_MPG,
            tank_capacity_gallons=settings.VEHICLE_TANK_CAPACITY_GALLONS,
        )
