import csv
import io
import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TypeAlias

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from routing.models import FuelPrice, FuelStation

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = (
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
)
STATION_KEY: TypeAlias = tuple[str, str, str, str, str]
PRICE_KEY: TypeAlias = tuple[STATION_KEY, str, Decimal]
FIELD_LIMITS = {
    "OPIS Truckstop ID": 64,
    "Truckstop Name": 255,
    "Address": 255,
    "City": 100,
    "State": 2,
    "Rack ID": 64,
}
PRICE_MAX_DIGITS = 12
PRICE_DECIMAL_PLACES = 8
MAX_ROW_ERRORS_TO_DISPLAY = 20


@dataclass(frozen=True)
class FuelPriceRow:
    row_number: int
    station_key: STATION_KEY
    rack_id: str
    retail_price: Decimal


class Command(BaseCommand):
    help = "Import the assessment fuel-price CSV without overwriting existing records."

    def handle(self, *args: object, **options: object) -> None:
        csv_path = (
            Path(settings.BASE_DIR)
            / "fuel_data"
            / "fuel-prices-for-be-assessment.csv"
        )
        if not csv_path.is_file():
            raise CommandError(
                f"Fuel-price CSV was not found at {csv_path}. Place the original "
                "fuel-prices-for-be-assessment.csv in fuel_data/."
            )

        try:
            raw_csv = csv_path.read_bytes()
        except OSError as exc:
            raise CommandError(f"Could not read {csv_path}: {exc}") from exc

        try:
            csv_text = raw_csv.decode("utf-8-sig")
            encoding = "utf-8-sig"
        except UnicodeDecodeError:
            try:
                csv_text = raw_csv.decode("cp1252")
                encoding = "cp1252"
            except UnicodeDecodeError as exc:
                raise CommandError(
                    "The fuel-price CSV is not valid UTF-8 or Windows-1252."
                ) from exc

        rows, skipped_rows, rejected_rows, row_errors = self._parse_rows(csv_text)
        station_ids = {row.station_key[0] for row in rows}
        station_keys = {row.station_key for row in rows}
        duplicate_price_rows = 0
        imported_rows = 0
        new_station_profiles = 0

        try:
            with transaction.atomic():
                existing_profiles = {
                    self._station_key(
                        station.opis_truckstop_id,
                        station.truckstop_name,
                        station.address,
                        station.city,
                        station.state,
                    )
                    for station in FuelStation.objects.filter(
                        opis_truckstop_id__in=station_ids
                    )
                }
                new_profiles = station_keys - existing_profiles
                FuelStation.objects.bulk_create(
                    [
                        FuelStation(
                            opis_truckstop_id=key[0],
                            truckstop_name=key[1],
                            address=key[2],
                            city=key[3],
                            state=key[4],
                        )
                        for key in new_profiles
                    ],
                    batch_size=500,
                )
                new_station_profiles = len(new_profiles)

                stations_by_key = {
                    self._station_key(
                        station.opis_truckstop_id,
                        station.truckstop_name,
                        station.address,
                        station.city,
                        station.state,
                    ): station
                    for station in FuelStation.objects.filter(
                        opis_truckstop_id__in=station_ids
                    )
                }
                existing_price_keys = {
                    (
                        self._station_key(
                            station_id,
                            truckstop_name,
                            address,
                            city,
                            state,
                        ),
                        rack_id,
                        retail_price,
                    )
                    for (
                        station_id,
                        truckstop_name,
                        address,
                        city,
                        state,
                        rack_id,
                        retail_price,
                    ) in FuelPrice.objects.filter(
                        station__opis_truckstop_id__in=station_ids
                    ).values_list(
                        "station__opis_truckstop_id",
                        "station__truckstop_name",
                        "station__address",
                        "station__city",
                        "station__state",
                        "rack_id",
                        "retail_price",
                    )
                }

                pending_prices = []
                for row in rows:
                    price_key: PRICE_KEY = (
                        row.station_key,
                        row.rack_id,
                        row.retail_price,
                    )
                    if price_key in existing_price_keys:
                        skipped_rows += 1
                        duplicate_price_rows += 1
                        continue

                    existing_price_keys.add(price_key)
                    pending_prices.append(
                        FuelPrice(
                            station=stations_by_key[row.station_key],
                            rack_id=row.rack_id,
                            retail_price=row.retail_price,
                        )
                    )

                FuelPrice.objects.bulk_create(pending_prices, batch_size=500)
                imported_rows = len(pending_prices)
        except IntegrityError as exc:
            raise CommandError(
                "The import was rolled back because a database constraint was "
                f"violated: {exc}"
            ) from exc

        for error in row_errors[:MAX_ROW_ERRORS_TO_DISPLAY]:
            self.stderr.write(self.style.WARNING(error))
        if len(row_errors) > MAX_ROW_ERRORS_TO_DISPLAY:
            self.stderr.write(
                self.style.WARNING(
                    f"{len(row_errors) - MAX_ROW_ERRORS_TO_DISPLAY} additional "
                    "row errors were omitted."
                )
            )

        self.stdout.write(f"CSV: {csv_path}")
        self.stdout.write(f"Encoding: {encoding}")
        self.stdout.write(f"Imported price rows: {imported_rows}")
        self.stdout.write(f"Unique station IDs in valid input: {len(station_ids)}")
        self.stdout.write(f"New station metadata profiles: {new_station_profiles}")
        self.stdout.write(f"Skipped rows: {skipped_rows}")
        self.stdout.write(f"Duplicate price rows skipped: {duplicate_price_rows}")
        self.stdout.write(f"Rejected rows: {rejected_rows}")

        if rejected_rows:
            logger.warning(
                "Fuel-price import completed with %s rejected row(s).",
                rejected_rows,
            )

    def _parse_rows(
        self, csv_text: str
    ) -> tuple[list[FuelPriceRow], int, int, list[str]]:
        reader = csv.reader(io.StringIO(csv_text, newline=""), strict=True)
        try:
            headers = next(reader)
        except StopIteration as exc:
            raise CommandError("The fuel-price CSV is empty.") from exc
        except csv.Error as exc:
            raise CommandError(f"Could not read the CSV header: {exc}") from exc

        if len(headers) != len(set(headers)):
            raise CommandError("The CSV header contains duplicate column names.")
        if set(headers) != set(REQUIRED_COLUMNS):
            missing = sorted(set(REQUIRED_COLUMNS) - set(headers))
            unexpected = sorted(set(headers) - set(REQUIRED_COLUMNS))
            details = []
            if missing:
                details.append(f"missing required columns: {', '.join(missing)}")
            if unexpected:
                details.append(f"unexpected columns: {', '.join(unexpected)}")
            raise CommandError("Invalid CSV header (" + "; ".join(details) + ").")

        parsed_rows: list[FuelPriceRow] = []
        skipped_rows = 0
        rejected_rows = 0
        row_errors: list[str] = []

        try:
            for values in reader:
                row_number = reader.line_num
                if not values or all(not value.strip() for value in values):
                    skipped_rows += 1
                    continue
                if len(values) != len(headers):
                    rejected_rows += 1
                    row_errors.append(
                        f"Row {row_number}: expected {len(headers)} fields, "
                        f"found {len(values)}."
                    )
                    continue

                source = dict(zip(headers, values))
                normalized = {column: value.strip() for column, value in source.items()}
                normalized["OPIS Truckstop ID"] = source["OPIS Truckstop ID"]
                normalized["Rack ID"] = source["Rack ID"]
                error = self._validate_row(normalized)
                if error is not None:
                    rejected_rows += 1
                    row_errors.append(f"Row {row_number}: {error}")
                    continue

                price_text = normalized["Retail Price"]
                try:
                    price = Decimal(price_text)
                except InvalidOperation:
                    rejected_rows += 1
                    row_errors.append(
                        f"Row {row_number}: Retail Price is not a valid decimal."
                    )
                    continue

                if not self._price_fits_field(price):
                    rejected_rows += 1
                    row_errors.append(
                        f"Row {row_number}: Retail Price must be positive and fit "
                        f"DecimalField(max_digits={PRICE_MAX_DIGITS}, "
                        f"decimal_places={PRICE_DECIMAL_PLACES})."
                    )
                    continue

                parsed_rows.append(
                    FuelPriceRow(
                        row_number=row_number,
                        station_key=self._station_key(
                            normalized["OPIS Truckstop ID"],
                            normalized["Truckstop Name"],
                            normalized["Address"],
                            normalized["City"],
                            normalized["State"],
                        ),
                        rack_id=normalized["Rack ID"],
                        retail_price=price,
                    )
                )
        except csv.Error as exc:
            raise CommandError(
                f"Malformed CSV quoting near line {reader.line_num}: {exc}"
            ) from exc

        return parsed_rows, skipped_rows, rejected_rows, row_errors

    @staticmethod
    def _validate_row(row: dict[str, str]) -> str | None:
        for column in REQUIRED_COLUMNS:
            if not row[column].strip():
                return f"{column} is required."
            if "\x00" in row[column]:
                return f"{column} contains a null character."

        for column, limit in FIELD_LIMITS.items():
            if len(row[column]) > limit:
                return f"{column} exceeds the maximum length of {limit} characters."

        try:
            Decimal(row["Retail Price"])
        except InvalidOperation:
            return "Retail Price is not a valid decimal."
        return None

    @staticmethod
    def _price_fits_field(price: Decimal) -> bool:
        if not price.is_finite() or price <= 0:
            return False
        decimal_places = max(0, -price.as_tuple().exponent)
        integer_digits = max(0, len(price.as_tuple().digits) + price.as_tuple().exponent)
        return (
            decimal_places <= PRICE_DECIMAL_PLACES
            and integer_digits <= PRICE_MAX_DIGITS - PRICE_DECIMAL_PLACES
        )

    @staticmethod
    def _station_key(
        station_id: str,
        truckstop_name: str,
        address: str,
        city: str,
        state: str,
    ) -> STATION_KEY:
        return station_id, truckstop_name, address, city, state
