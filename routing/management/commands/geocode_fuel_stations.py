import logging

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from routing.models import FuelStation
from routing.services.errors import ServiceError
from routing.services.station_geocoding import (
    COORDINATE_SOURCE,
    GeoapifyStationGeocodingService,
)

DEFAULT_BATCH_SIZE = 5
MAX_BATCH_SIZE = 1000
logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = (
        "Geocode a limited batch of fuel stations; only high-confidence "
        "address matches are verified."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--limit",
            "--batch-size",
            dest="limit",
            type=int,
            default=DEFAULT_BATCH_SIZE,
            help=f"Maximum stations to attempt (1-{MAX_BATCH_SIZE}; default 5).",
        )
        parser.add_argument(
            "--retry-failed",
            action="store_true",
            help="Also retry previously failed and unverified stations.",
        )
        parser.add_argument(
            "--station-id",
            "--opis-truckstop-id",
            dest="station_id",
            help=(
                "Target one OPIS Truckstop ID; requires --retry-failed and "
                "must identify exactly one eligible station profile."
            ),
        )

    def handle(self, *args, **options) -> None:
        limit = options["limit"]
        if not 1 <= limit <= MAX_BATCH_SIZE:
            raise CommandError(
                f"--limit must be between 1 and {MAX_BATCH_SIZE}."
            )
        if not settings.GEOAPIFY_API_KEY:
            raise CommandError(
                "Set GEOAPIFY_API_KEY before geocoding fuel stations."
            )

        if options["retry_failed"]:
            statuses = [
                FuelStation.GeocodingStatus.FAILED,
                FuelStation.GeocodingStatus.UNVERIFIED,
            ]
        else:
            statuses = [FuelStation.GeocodingStatus.PENDING]
        eligible_stations = FuelStation.objects.filter(
            geocoding_status__in=statuses
        ).order_by("id")
        station_id = options["station_id"]
        if station_id is not None:
            if not options["retry_failed"]:
                raise CommandError("--station-id requires --retry-failed.")
            eligible_stations = eligible_stations.filter(
                opis_truckstop_id=station_id
            )
            stations = list(eligible_stations[:2])
            if not stations:
                raise CommandError(
                    f"No failed or unverified station found for OPIS "
                    f"Truckstop ID {station_id}."
                )
            if len(stations) > 1:
                raise CommandError(
                    f"OPIS Truckstop ID {station_id} matches multiple eligible "
                    "station profiles; retry them separately after resolving "
                    "the profile ambiguity."
                )
        else:
            stations = list(eligible_stations[:limit])
        if not stations:
            self.stdout.write("No stations are eligible for geocoding.")
            return

        service = GeoapifyStationGeocodingService()
        verified = 0
        unverified = 0
        attempted = 0
        for station in stations:
            try:
                result = service.geocode_station(
                    station,
                    force_refresh=options["retry_failed"],
                )
            except ServiceError as exc:
                self._mark_failed(station, str(exc))
                attempted += 1
                raise CommandError(
                    f"Stopped after {attempted} attempt(s): station "
                    f"{station.opis_truckstop_id} could not be geocoded: {exc}"
                ) from exc

            updated = FuelStation.objects.filter(
                pk=station.pk,
                coordinates_verified=False,
                geocoding_status__in=statuses,
            ).update(
                latitude=result.latitude,
                longitude=result.longitude,
                coordinates_verified=(
                    result.status == FuelStation.GeocodingStatus.VERIFIED
                ),
                coordinate_source=COORDINATE_SOURCE,
                geocoding_status=result.status,
                geocoding_provider="Geoapify",
                geocoding_place_id=result.place_id,
                geocoding_formatted_address=result.formatted_address,
                geocoding_source=result.source,
                geocoding_attribution=result.attribution,
                geocoding_confidence=result.confidence,
                geocoding_matched_name=result.matched_name,
                geocoding_match_type=result.match_type,
                geocoding_result_type=result.result_type,
                geocoding_updated_at=timezone.now(),
                geocoding_error=result.reason,
            )
            if not updated:
                logger.info(
                    "Skipped station %s because its geocoding status changed "
                    "during the external request.",
                    station.pk,
                )
                continue
            attempted += 1
            if result.status == FuelStation.GeocodingStatus.VERIFIED:
                verified += 1
            else:
                unverified += 1
                self.stderr.write(
                    self.style.WARNING(
                        f"Station {station.opis_truckstop_id} remains "
                        f"unverified: {result.reason or 'address match was not exact'}"
                    )
                )

        remaining = FuelStation.objects.filter(
            geocoding_status=FuelStation.GeocodingStatus.PENDING
        ).count()
        self.stdout.write(f"Attempted: {attempted}")
        self.stdout.write(f"Verified: {verified}")
        self.stdout.write(f"Unverified: {unverified}")
        self.stdout.write(f"Pending stations remaining: {remaining}")

    @staticmethod
    def _mark_failed(station: FuelStation, reason: str) -> None:
        updated = FuelStation.objects.filter(
            pk=station.pk,
            coordinates_verified=False,
            geocoding_status__in=(
                FuelStation.GeocodingStatus.PENDING,
                FuelStation.GeocodingStatus.FAILED,
                FuelStation.GeocodingStatus.UNVERIFIED,
            ),
        ).update(
            geocoding_status=FuelStation.GeocodingStatus.FAILED,
            geocoding_provider="Geoapify",
            geocoding_updated_at=timezone.now(),
            geocoding_error=reason,
        )
        if not updated:
            logger.info(
                "Did not mark station %s failed because its geocoding status "
                "changed during the external request.",
                station.pk,
            )
