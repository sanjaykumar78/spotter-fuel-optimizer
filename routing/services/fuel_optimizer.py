from dataclasses import dataclass
from decimal import Decimal
from decimal import ROUND_CEILING
from typing import Sequence

from routing.services.contracts import RouteFuelStation, VehicleConfiguration
from routing.services.errors import UnreachableRouteError


GALLON_QUANTUM = Decimal("0.00000001")
POSITION_EPSILON_MILES = Decimal("0.000001")
ALGORITHM_NAME = (
    "Minimum-cost continuous-refuelling greedy strategy: stop at the next "
    "cheaper reachable station; otherwise buy enough to continue at the "
    "current station."
)


@dataclass(frozen=True)
class FuelStopRecommendation:
    station: RouteFuelStation
    gallons_purchased: Decimal
    estimated_cost_usd: Decimal


@dataclass(frozen=True)
class FuelOptimizationResult:
    route_gallons_consumed: Decimal
    total_gallons_consumed: Decimal
    total_gallons_purchased: Decimal
    remaining_fuel_gallons: Decimal
    total_cost_usd: Decimal
    stops: tuple[FuelStopRecommendation, ...]
    algorithm: str = ALGORITHM_NAME


class FuelOptimizer:
    """Minimize purchase cost for continuous refuelling at known route stops.

    Prices are treated as interchangeable fuel prices. Station availability,
    fuel grade, and starting-fuel purchase cost are outside the source data.
    """

    def optimize(
        self,
        *,
        route_distance_miles: Decimal,
        stations: Sequence[RouteFuelStation],
        vehicle: VehicleConfiguration,
        initial_fuel_gallons: Decimal,
    ) -> FuelOptimizationResult:
        if route_distance_miles <= 0:
            raise ValueError("Route distance must be greater than zero.")
        if not Decimal("0") <= initial_fuel_gallons <= vehicle.tank_capacity_gallons:
            raise ValueError("Initial fuel must be within the configured tank capacity.")

        maximum_leg_miles = min(
            vehicle.maximum_range_miles,
            vehicle.tank_capacity_gallons * vehicle.mileage_mpg,
        )
        ordered_stations = self._normalize_stations(
            stations,
            route_distance_miles,
        )
        position = Decimal("0")
        fuel = initial_fuel_gallons
        current_station: RouteFuelStation | None = None
        stops: list[FuelStopRecommendation] = []
        purchased = Decimal("0")

        start_stations = [
            station
            for station in ordered_stations
            if station.route_position_miles <= POSITION_EPSILON_MILES
        ]
        if start_stations:
            current_station = min(
                start_stations,
                key=lambda station: station.price_per_gallon,
            )
            distance_to_station = self._leg_distance(
                position,
                current_station.route_position_miles,
                None,
                current_station,
            )
            fuel = self._travel(
                distance_miles=distance_to_station,
                fuel=fuel,
                vehicle=vehicle,
                maximum_leg_miles=maximum_leg_miles,
            )
            position = current_station.route_position_miles

        while route_distance_miles - position > POSITION_EPSILON_MILES:
            remaining_distance = self._leg_distance(
                position,
                route_distance_miles,
                current_station,
                None,
            )
            if remaining_distance <= min(maximum_leg_miles, fuel * vehicle.mileage_mpg):
                fuel = self._travel(
                    distance_miles=remaining_distance,
                    fuel=fuel,
                    vehicle=vehicle,
                    maximum_leg_miles=maximum_leg_miles,
                )
                position = route_distance_miles
                break

            if current_station is None:
                reachable_without_refuelling = [
                    station
                    for station in ordered_stations
                    if station.route_position_miles > position
                    and self._leg_distance(
                        position,
                        station.route_position_miles,
                        None,
                        station,
                    )
                    <= min(maximum_leg_miles, fuel * vehicle.mileage_mpg)
                ]
                if not reachable_without_refuelling:
                    raise UnreachableRouteError(
                        "No verified fuel station is reachable with the configured "
                        "starting fuel."
                    )
                target = min(
                    reachable_without_refuelling,
                    key=lambda station: (
                        station.price_per_gallon,
                        station.route_position_miles,
                    ),
                )
                distance_to_target = self._leg_distance(
                    position,
                    target.route_position_miles,
                    None,
                    target,
                )
                fuel = self._travel(
                    distance_miles=distance_to_target,
                    fuel=fuel,
                    vehicle=vehicle,
                    maximum_leg_miles=maximum_leg_miles,
                )
                position = target.route_position_miles
                current_station = target
                continue

            reachable_stations = [
                station
                for station in ordered_stations
                if station.route_position_miles
                > position + POSITION_EPSILON_MILES
                and self._leg_distance(
                    position,
                    station.route_position_miles,
                    current_station,
                    station,
                )
                <= maximum_leg_miles
            ]
            cheaper_stations = [
                station
                for station in reachable_stations
                if station.price_per_gallon < current_station.price_per_gallon
            ]

            if cheaper_stations:
                target = min(
                    cheaper_stations,
                    key=lambda station: station.route_position_miles,
                )
                distance_to_target = self._leg_distance(
                    position,
                    target.route_position_miles,
                    current_station,
                    target,
                )
                gallons_required = self._gallons_for_distance(
                    distance_to_target,
                    vehicle.mileage_mpg,
                )
                purchase = max(Decimal("0"), gallons_required - fuel)
                if purchase:
                    fuel = self._purchase(
                        current_station,
                        purchase,
                        fuel,
                        vehicle,
                        stops,
                    )
                    purchased += purchase
                fuel = self._travel(
                    distance_miles=distance_to_target,
                    fuel=fuel,
                    vehicle=vehicle,
                    maximum_leg_miles=maximum_leg_miles,
                )
                position = target.route_position_miles
                current_station = target
                continue

            if remaining_distance <= maximum_leg_miles:
                gallons_required = self._gallons_for_distance(
                    remaining_distance,
                    vehicle.mileage_mpg,
                )
                purchase = max(Decimal("0"), gallons_required - fuel)
                if purchase:
                    fuel = self._purchase(
                        current_station,
                        purchase,
                        fuel,
                        vehicle,
                        stops,
                    )
                    purchased += purchase
                fuel = self._travel(
                    distance_miles=remaining_distance,
                    fuel=fuel,
                    vehicle=vehicle,
                    maximum_leg_miles=maximum_leg_miles,
                )
                position = route_distance_miles
                break

            if not reachable_stations:
                raise UnreachableRouteError(
                    "No verified, priced fuel station is reachable before the "
                    "remaining route exceeds the vehicle's maximum range."
                )

            target = min(
                reachable_stations,
                key=lambda station: (
                    station.price_per_gallon,
                    -station.route_position_miles,
                ),
            )
            distance_to_target = self._leg_distance(
                position,
                target.route_position_miles,
                current_station,
                target,
            )
            purchase = vehicle.tank_capacity_gallons - fuel
            if purchase > 0:
                fuel = self._purchase(
                    current_station,
                    purchase,
                    fuel,
                    vehicle,
                    stops,
                )
                purchased += purchase

            fuel = self._travel(
                distance_miles=distance_to_target,
                fuel=fuel,
                vehicle=vehicle,
                maximum_leg_miles=maximum_leg_miles,
            )
            position = target.route_position_miles
            current_station = target

        return FuelOptimizationResult(
            route_gallons_consumed=route_distance_miles / vehicle.mileage_mpg,
            total_gallons_consumed=(
                initial_fuel_gallons + purchased - fuel
            ),
            total_gallons_purchased=purchased,
            remaining_fuel_gallons=fuel,
            total_cost_usd=sum(
                (stop.estimated_cost_usd for stop in stops),
                start=Decimal("0"),
            ),
            stops=tuple(stops),
        )

    @staticmethod
    def _normalize_stations(
        stations: Sequence[RouteFuelStation],
        route_distance_miles: Decimal,
    ) -> list[RouteFuelStation]:
        by_position: dict[Decimal, RouteFuelStation] = {}
        for station in stations:
            if (
                not station.price_per_gallon.is_finite()
                or station.price_per_gallon <= 0
                or not station.distance_from_route_miles.is_finite()
                or station.distance_from_route_miles < 0
                or not Decimal("0")
                <= station.route_position_miles
                <= route_distance_miles
            ):
                raise UnreachableRouteError(
                    "Fuel-station route positions and prices must be valid."
                )
            existing = by_position.get(station.route_position_miles)
            if (
                existing is None
                or station.price_per_gallon < existing.price_per_gallon
            ):
                by_position[station.route_position_miles] = station
        return sorted(
            by_position.values(),
            key=lambda station: station.route_position_miles,
        )

    @staticmethod
    def _gallons_for_distance(distance_miles: Decimal, mileage_mpg: Decimal) -> Decimal:
        return (distance_miles / mileage_mpg).quantize(
            GALLON_QUANTUM,
            rounding=ROUND_CEILING,
        )

    @staticmethod
    def _leg_distance(
        start_position: Decimal,
        end_position: Decimal,
        start_station: RouteFuelStation | None,
        end_station: RouteFuelStation | None,
    ) -> Decimal:
        distance = end_position - start_position
        if start_station is not None:
            distance += start_station.distance_from_route_miles
        if end_station is not None:
            distance += end_station.distance_from_route_miles
        return distance

    def _purchase(
        self,
        station: RouteFuelStation,
        gallons: Decimal,
        current_fuel: Decimal,
        vehicle: VehicleConfiguration,
        stops: list[FuelStopRecommendation],
    ) -> Decimal:
        if gallons <= 0 or current_fuel + gallons > vehicle.tank_capacity_gallons:
            raise UnreachableRouteError(
                "The required refuelling amount exceeds the vehicle's tank capacity."
            )
        stops.append(
            FuelStopRecommendation(
                station=station,
                gallons_purchased=gallons,
                estimated_cost_usd=gallons * station.price_per_gallon,
            )
        )
        return current_fuel + gallons

    @staticmethod
    def _travel(
        *,
        distance_miles: Decimal,
        fuel: Decimal,
        vehicle: VehicleConfiguration,
        maximum_leg_miles: Decimal,
    ) -> Decimal:
        if distance_miles < 0 or distance_miles > maximum_leg_miles:
            raise UnreachableRouteError(
                "A route leg exceeds the vehicle's maximum range."
            )
        gallons_required = distance_miles / vehicle.mileage_mpg
        if gallons_required > fuel:
            raise UnreachableRouteError(
                "The next route segment cannot be reached with the available fuel."
            )
        return fuel - gallons_required
