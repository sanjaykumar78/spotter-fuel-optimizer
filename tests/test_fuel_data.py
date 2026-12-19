import csv
import tempfile
from collections import defaultdict
from decimal import Decimal
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings

from routing.models import FuelPrice, FuelStation
from routing.services.contracts import RouteResult
from routing.services.errors import StationCoordinatesUnavailableError
from routing.services.fuel_station_service import DatabaseFuelStationProvider

SOURCE_CSV = (
    Path(__file__).resolve().parents[1]
    / "fuel_data"
    / "fuel-prices-for-be-assessment.csv"
)
CSV_COLUMNS = (
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
)


def source_rows() -> list[dict[str, str]]:
    with SOURCE_CSV.open(encoding="utf-8-sig", newline="") as csv_file:
        return list(csv.DictReader(csv_file))


def station_key(row: dict[str, str]) -> tuple[str, str, str, str, str]:
    return (
        row["OPIS Truckstop ID"],
        row["Truckstop Name"].strip(),
        row["Address"].strip(),
        row["City"].strip(),
        row["State"].strip(),
    )


def metadata_variant_pair() -> tuple[dict[str, str], dict[str, str]]:
    rows_by_id: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in source_rows():
        rows_by_id[row["OPIS Truckstop ID"]].append(row)

    for rows in rows_by_id.values():
        for first_index, first in enumerate(rows):
            for second in rows[first_index + 1 :]:
                first_price_key = (first["Rack ID"], Decimal(first["Retail Price"]))
                second_price_key = (second["Rack ID"], Decimal(second["Retail Price"]))
                if station_key(first) != station_key(second) and first_price_key != second_price_key:
                    return first, second
    raise AssertionError("The supplied CSV contains no suitable metadata-variant pair.")


def fuel_station_from_row(row: dict[str, str]) -> FuelStation:
    return FuelStation.objects.create(
        opis_truckstop_id=row["OPIS Truckstop ID"],
        truckstop_name=row["Truckstop Name"].strip(),
        address=row["Address"].strip(),
        city=row["City"].strip(),
        state=row["State"].strip(),
    )


class FuelModelTests(TestCase):
    def test_station_profiles_preserve_metadata_variants_for_same_source_id(self) -> None:
        first, second = metadata_variant_pair()
        fuel_station_from_row(first)
        fuel_station_from_row(second)

        self.assertEqual(
            FuelStation.objects.filter(
                opis_truckstop_id=first["OPIS Truckstop ID"]
            ).count(),
            2,
        )

    def test_price_precision_and_duplicate_constraint(self) -> None:
        first, second = metadata_variant_pair()
        first_station = fuel_station_from_row(first)
        second_station = fuel_station_from_row(second)
        first_price = Decimal(first["Retail Price"])
        second_price = Decimal(second["Retail Price"])
        FuelPrice.objects.create(
            station=first_station,
            rack_id=first["Rack ID"],
            retail_price=first_price,
        )
        FuelPrice.objects.create(
            station=second_station,
            rack_id=second["Rack ID"],
            retail_price=second_price,
        )

        self.assertEqual(
            FuelPrice.objects.get(
                station=first_station,
                rack_id=first["Rack ID"],
            ).retail_price,
            first_price,
        )
        self.assertEqual(FuelPrice.objects.count(), 2)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                FuelPrice.objects.create(
                    station=first_station,
                    rack_id=first["Rack ID"],
                    retail_price=first_price,
                )


class FuelStationProviderTests(TestCase):
    def test_imported_station_without_coordinates_is_not_returned(self) -> None:
        row = source_rows()[0]
        station = fuel_station_from_row(row)
        FuelPrice.objects.create(
            station=station,
            rack_id=row["Rack ID"],
            retail_price=Decimal(row["Retail Price"]),
        )
        route = RouteResult(
            distance_meters=Decimal("10000"),
            duration_seconds=Decimal("600"),
            geometry={},
        )

        with self.assertRaises(StationCoordinatesUnavailableError):
            DatabaseFuelStationProvider().get_stations_along_route(route)


class FuelDataImportCommandTests(TestCase):
    def setUp(self) -> None:
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        self.base_dir = Path(self.temporary_directory.name)
        (self.base_dir / "fuel_data").mkdir()

    def write_csv(
        self,
        rows: list[dict[str, str]],
        columns: tuple[str, ...] = CSV_COLUMNS,
    ) -> Path:
        path = self.base_dir / "fuel_data" / "fuel-prices-for-be-assessment.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as csv_file:
            writer = csv.DictWriter(
                csv_file,
                fieldnames=columns,
                extrasaction="ignore",
            )
            writer.writeheader()
            writer.writerows(rows)
        return path

    def run_import(self) -> str:
        output = StringIO()
        with override_settings(BASE_DIR=self.base_dir):
            call_command("import_fuel_data", stdout=output)
        return output.getvalue()

    def test_valid_csv_import_preserves_identifiers_and_decimal_precision(self) -> None:
        row = source_rows()[0]
        self.write_csv([row])

        output = self.run_import()

        station = FuelStation.objects.get()
        price = FuelPrice.objects.get()
        self.assertEqual(station.opis_truckstop_id, row["OPIS Truckstop ID"])
        self.assertEqual(price.rack_id, row["Rack ID"])
        self.assertEqual(price.retail_price, Decimal(row["Retail Price"]))
        self.assertIn("Imported price rows: 1", output)
        self.assertIn("Unique station IDs in valid input: 1", output)
        self.assertIn("Rejected rows: 0", output)

    def test_missing_required_column_fails_before_import(self) -> None:
        columns = tuple(column for column in CSV_COLUMNS if column != "Rack ID")
        self.write_csv([source_rows()[0]], columns)

        with self.assertRaisesMessage(CommandError, "Invalid CSV header"):
            self.run_import()

        self.assertEqual(FuelStation.objects.count(), 0)
        self.assertEqual(FuelPrice.objects.count(), 0)

    def test_invalid_price_is_rejected_without_creating_records(self) -> None:
        row = source_rows()[0].copy()
        row["Retail Price"] = "not-a-price"
        self.write_csv([row])

        output = self.run_import()

        self.assertEqual(FuelStation.objects.count(), 0)
        self.assertEqual(FuelPrice.objects.count(), 0)
        self.assertIn("Rejected rows: 1", output)

    def test_repeated_ids_and_metadata_variants_keep_all_prices(self) -> None:
        first, second = metadata_variant_pair()
        self.write_csv([first, second])

        output = self.run_import()

        self.assertEqual(
            FuelStation.objects.filter(
                opis_truckstop_id=first["OPIS Truckstop ID"]
            ).count(),
            2,
        )
        self.assertEqual(FuelPrice.objects.count(), 2)
        self.assertIn("Unique station IDs in valid input: 1", output)
        self.assertIn("Imported price rows: 2", output)

    def test_duplicate_rows_and_repeated_import_are_idempotent(self) -> None:
        row = source_rows()[0]
        self.write_csv([row, row])

        first_output = self.run_import()
        second_output = self.run_import()

        self.assertEqual(FuelStation.objects.count(), 1)
        self.assertEqual(FuelPrice.objects.count(), 1)
        self.assertIn("Imported price rows: 1", first_output)
        self.assertIn("Duplicate price rows skipped: 1", first_output)
        self.assertIn("Imported price rows: 0", second_output)
        self.assertIn("Skipped rows: 2", second_output)
