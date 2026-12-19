from decimal import Decimal
from typing import Any

from django.conf import settings
from rest_framework import serializers

from routing.services.contracts import VehicleConfiguration


class RouteOptimizationRequestSerializer(serializers.Serializer):
    start = serializers.CharField(
        min_length=2,
        max_length=300,
        trim_whitespace=True,
        required=False,
    )
    start_location = serializers.CharField(
        min_length=2,
        max_length=300,
        trim_whitespace=True,
        required=False,
    )
    destination = serializers.CharField(min_length=2, max_length=300, trim_whitespace=True)
    initial_fuel_gallons = serializers.DecimalField(
        max_digits=7,
        decimal_places=3,
        min_value=Decimal("0"),
        required=False,
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        start = attrs.get("start")
        legacy_start = attrs.get("start_location")
        if start is None and legacy_start is None:
            raise serializers.ValidationError(
                {"start": "This field or start_location is required."}
            )
        if (
            start is not None
            and legacy_start is not None
            and start.casefold() != legacy_start.casefold()
        ):
            raise serializers.ValidationError(
                {"start": "Use the same value for start and start_location."}
            )

        start_location = start or legacy_start
        if start_location.casefold() == attrs["destination"].casefold():
            raise serializers.ValidationError(
                {"destination": "Destination must differ from the starting location."}
            )

        initial_fuel = attrs.get(
            "initial_fuel_gallons", settings.VEHICLE_INITIAL_FUEL_GALLONS
        )
        vehicle = VehicleConfiguration.from_settings()
        if initial_fuel > vehicle.tank_capacity_gallons:
            raise serializers.ValidationError(
                {
                    "initial_fuel_gallons": (
                        "Initial fuel cannot exceed the configured tank capacity."
                    )
                }
            )
        attrs["initial_fuel_gallons"] = initial_fuel
        attrs["start_location"] = start_location
        attrs.pop("start", None)
        return attrs
