from django.contrib import admin

from routing.models import FuelPrice, FuelStation


@admin.register(FuelStation)
class FuelStationAdmin(admin.ModelAdmin):
    list_display = (
        "opis_truckstop_id",
        "truckstop_name",
        "city",
        "state",
        "geocoding_status",
        "coordinates_verified",
    )
    list_filter = ("state", "geocoding_status", "coordinates_verified")
    search_fields = (
        "opis_truckstop_id",
        "truckstop_name",
        "address",
        "city",
        "coordinate_source",
        "geocoding_place_id",
    )


@admin.register(FuelPrice)
class FuelPriceAdmin(admin.ModelAdmin):
    list_display = ("station", "rack_id", "retail_price")
    list_filter = ("rack_id",)
    search_fields = ("station__opis_truckstop_id", "station__truckstop_name")
