import csv
from decimal import Decimal
from pathlib import Path

from django.test import SimpleTestCase

from routing.models import FuelStation
from routing.services.contracts import RouteFuelStation, VehicleConfiguration
from routing.services.errors import UnreachableRouteError
from routing.services.fuel_optimizer import FuelOptimizer

SOURCE_CSV = (
    Path(__file__).resolve().parents[1]
    / "fuel_data"
    / "fuel-prices-for-be-assessment.csv"
)


def assessment_rows() -> list[dict[str, str]]:
    with SOURCE_CSV.open(encoding="utf-8-sig", newline="") as csv_file:
        return list(csv.DictReader(csv_file))


def candidate_from_row(
    row: dict[str, str],
    route_position_miles: Decimal,
) -> RouteFuelStation:
    station = FuelStation(
        opis_truckstop_id=row["OPIS Truckstop ID"],
        truckstop_name=row["Truckstop Name"].strip(),
        address=row["Address"].strip(),
        city=row["City"].strip(),
        state=row["State"].strip(),
    )
    return RouteFuelStation(
        station=station,
        rack_id=row["Rack ID"],
        price_per_gallon=Decimal(row["Retail Price"]),
        route_position_miles=route_position_miles,
        distance_from_route_miles=Decimal("0"),
    )


class FuelOptimizerTests(SimpleTestCase):
    def setUp(self) -> None:
        rows = assessment_rows()
        self.low_price_row = min(rows, key=lambda row: Decimal(row["Retail Price"]))
        self.middle_price_row = min(
            (
                row
                for row in rows
                if Decimal(row["Retail Price"])
                > Decimal(self.low_price_row["Retail Price"])
            ),
            key=lambda row: Decimal(row["Retail Price"]),
        )
        self.high_price_row = max(rows, key=lambda row: Decimal(row["Retail Price"]))
        self.vehicle = VehicleConfiguration(
            maximum_range_miles=Decimal("500"),
            mileage_mpg=Decimal("10"),
            tank_capacity_gallons=Decimal("50"),
        )
        self.optimizer = FuelOptimizer()

    def test_multiple_stops_minimize_cost_within_range(self) -> None:
        route_distance = Decimal("1200")
        candidates = [
            candidate_from_row(self.low_price_row, Decimal("400")),
            candidate_from_row(self.high_price_row, Decimal("800")),
        ]

        result = self.optimizer.optimize(
            route_distance_miles=route_distance,
            stations=candidates,
            vehicle=self.vehicle,
            initial_fuel_gallons=Decimal("50"),
        )

        self.assertEqual(len(result.stops), 2)
        self.assertEqual(
            result.stops[0].station.station.opis_truckstop_id,
            self.low_price_row["OPIS Truckstop ID"],
        )
        self.assertEqual(
            result.total_cost_usd,
            Decimal("40") * Decimal(self.low_price_row["Retail Price"])
            + Decimal("30") * Decimal(self.high_price_row["Retail Price"]),
        )
        self.assertEqual(result.total_gallons_consumed, Decimal("120"))
        self.assertEqual(result.total_gallons_purchased, Decimal("70.00000000"))
        self.assertEqual(
            [stop.gallons_purchased for stop in result.stops],
            [Decimal("40.00000000"), Decimal("30.00000000")],
        )

        leg_positions = [
            Decimal("0"),
            *(stop.station.route_position_miles for stop in result.stops),
            route_distance,
        ]
        self.assertTrue(
            all(
                end - start <= self.vehicle.maximum_range_miles
                for start, end in zip(leg_positions, leg_positions[1:])
            )
        )

    def test_route_without_reachable_fuel_stop_is_rejected(self) -> None:
        candidate = candidate_from_row(
            self.low_price_row,
            Decimal("600"),
        )

        with self.assertRaises(UnreachableRouteError):
            self.optimizer.optimize(
                route_distance_miles=Decimal("700"),
                stations=[candidate],
                vehicle=self.vehicle,
                initial_fuel_gallons=Decimal("50"),
            )

    def test_prefers_cheapest_reachable_station_and_buys_before_leaving(self) -> None:
        candidates = [
            candidate_from_row(self.low_price_row, Decimal("0")),
            candidate_from_row(self.middle_price_row, Decimal("200")),
            candidate_from_row(self.high_price_row, Decimal("490")),
        ]

        result = self.optimizer.optimize(
            route_distance_miles=Decimal("700"),
            stations=candidates,
            vehicle=self.vehicle,
            initial_fuel_gallons=Decimal("50"),
        )

        self.assertEqual(len(result.stops), 1)
        self.assertEqual(
            result.stops[0].station.station.opis_truckstop_id,
            self.middle_price_row["OPIS Truckstop ID"],
        )
        self.assertEqual(
            result.total_cost_usd,
            Decimal("20") * Decimal(self.middle_price_row["Retail Price"]),
        )

    def test_station_access_distance_is_included_in_range_checks(self) -> None:
        candidate = candidate_from_row(
            self.low_price_row,
            Decimal("499"),
        )
        candidate = RouteFuelStation(
            station=candidate.station,
            rack_id=candidate.rack_id,
            price_per_gallon=candidate.price_per_gallon,
            route_position_miles=candidate.route_position_miles,
            distance_from_route_miles=Decimal("2"),
        )

        with self.assertRaises(UnreachableRouteError):
            self.optimizer.optimize(
                route_distance_miles=Decimal("700"),
                stations=[candidate],
                vehicle=self.vehicle,
                initial_fuel_gallons=Decimal("50"),
            )

    def test_starting_fuel_can_cover_route_without_station_coordinates(self) -> None:
        result = self.optimizer.optimize(
            route_distance_miles=Decimal("250"),
            stations=[],
            vehicle=self.vehicle,
            initial_fuel_gallons=Decimal("50"),
        )

        self.assertEqual(result.stops, ())
        self.assertEqual(result.total_gallons_consumed, Decimal("25"))
        self.assertEqual(result.total_gallons_purchased, Decimal("0"))
        self.assertEqual(result.total_cost_usd, Decimal("0"))

    def test_full_starting_tank_covers_exact_configured_maximum_range(self) -> None:
        result = self.optimizer.optimize(
            route_distance_miles=Decimal("500"),
            stations=[],
            vehicle=self.vehicle,
            initial_fuel_gallons=Decimal("50"),
        )

        self.assertEqual(result.route_gallons_consumed, Decimal("50"))
        self.assertEqual(result.total_gallons_purchased, Decimal("0"))
        self.assertEqual(result.remaining_fuel_gallons, Decimal("0"))
        self.assertEqual(result.total_cost_usd, Decimal("0"))

    def test_destination_beyond_maximum_range_without_stations_is_unreachable(
        self,
    ) -> None:
        with self.assertRaises(UnreachableRouteError):
            self.optimizer.optimize(
                route_distance_miles=Decimal("501"),
                stations=[],
                vehicle=self.vehicle,
                initial_fuel_gallons=Decimal("50"),
            )
