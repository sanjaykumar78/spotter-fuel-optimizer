from django.db import models
from django.db.models import Q


class FuelStation(models.Model):
    class GeocodingStatus(models.TextChoices):
        PENDING = "pending", "Pending"
        VERIFIED = "verified", "Verified"
        UNVERIFIED = "unverified", "Unverified"
        FAILED = "failed", "Failed"

    opis_truckstop_id = models.CharField(max_length=64)
    truckstop_name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=2)
    latitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
    )
    longitude = models.DecimalField(
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
    )
    coordinates_verified = models.BooleanField(default=False)
    coordinate_source = models.CharField(max_length=255, blank=True)
    geocoding_status = models.CharField(
        max_length=16,
        choices=GeocodingStatus.choices,
        default=GeocodingStatus.PENDING,
    )
    geocoding_provider = models.CharField(max_length=64, blank=True)
    geocoding_place_id = models.CharField(max_length=255, blank=True)
    geocoding_formatted_address = models.CharField(max_length=512, blank=True)
    geocoding_source = models.CharField(max_length=100, blank=True)
    geocoding_matched_name = models.CharField(max_length=255, blank=True)
    geocoding_match_type = models.CharField(max_length=64, blank=True)
    geocoding_result_type = models.CharField(max_length=64, blank=True)
    geocoding_attribution = models.CharField(max_length=255, blank=True)
    geocoding_confidence = models.DecimalField(
        max_digits=4,
        decimal_places=3,
        null=True,
        blank=True,
    )
    geocoding_updated_at = models.DateTimeField(null=True, blank=True)
    geocoding_error = models.TextField(blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=(
                    "opis_truckstop_id",
                    "truckstop_name",
                    "address",
                    "city",
                    "state",
                ),
                name="uq_fuelstation_profile",
            ),
            models.CheckConstraint(
                condition=(
                    Q(latitude__isnull=True, longitude__isnull=True)
                    | Q(latitude__isnull=False, longitude__isnull=False)
                ),
                name="fuelstation_coords_pair",
            ),
            models.CheckConstraint(
                condition=(
                    Q(latitude__isnull=True, longitude__isnull=True)
                    | (
                        Q(latitude__gte=-90)
                        & Q(latitude__lte=90)
                        & Q(longitude__gte=-180)
                        & Q(longitude__lte=180)
                    )
                ),
                name="fuelstation_coords_bounds",
            ),
            models.CheckConstraint(
                condition=(
                    (
                        Q(coordinates_verified=False)
                        & ~Q(geocoding_status="verified")
                    )
                    | (
                        Q(coordinates_verified=True)
                        & Q(geocoding_status="verified")
                        & Q(latitude__isnull=False)
                        & Q(longitude__isnull=False)
                        & ~Q(coordinate_source="")
                    )
                ),
                name="fuelstation_verified_coords",
            ),
            models.CheckConstraint(
                condition=(
                    Q(geocoding_confidence__isnull=True)
                    | Q(
                        geocoding_confidence__gte=0,
                        geocoding_confidence__lte=1,
                    )
                ),
                name="fuelstation_geocode_confidence",
            ),
        ]
        indexes = [
            models.Index(fields=("state", "city"), name="fuelstation_state_city_idx"),
            models.Index(
                fields=("coordinates_verified", "latitude", "longitude"),
                name="fuelstation_coords_idx",
            ),
        ]
        ordering = ("opis_truckstop_id", "truckstop_name", "city")

    def __str__(self) -> str:
        return f"{self.truckstop_name} ({self.opis_truckstop_id})"


class FuelPrice(models.Model):
    station = models.ForeignKey(
        FuelStation,
        on_delete=models.CASCADE,
        related_name="prices",
    )
    rack_id = models.CharField(max_length=64)
    retail_price = models.DecimalField(max_digits=12, decimal_places=8)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("station", "rack_id", "retail_price"),
                name="uq_fuelprice_station_rack",
            ),
            models.CheckConstraint(
                condition=Q(retail_price__gt=0),
                name="fuelprice_retail_price_positive",
            ),
        ]
        indexes = [
            models.Index(fields=("rack_id", "retail_price"), name="fuelprice_rack_price_idx")
        ]
        ordering = ("station_id", "rack_id", "retail_price")

    def __str__(self) -> str:
        return f"{self.station} - Rack {self.rack_id}: ${self.retail_price}"
