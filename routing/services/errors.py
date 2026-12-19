class ServiceError(Exception):
    """A safe-to-return error raised by an external or domain service."""

    code = "service_error"
    status_code = 502


class ServiceConfigurationError(ServiceError):
    code = "service_not_configured"
    status_code = 503


class ExternalServiceError(ServiceError):
    code = "external_service_error"
    status_code = 502


class LocationNotFoundError(ServiceError):
    code = "location_not_found"
    status_code = 400


class FuelDataUnavailableError(ServiceError):
    code = "fuel_data_unavailable"
    status_code = 503


class StationCoordinatesUnavailableError(FuelDataUnavailableError):
    code = "station_coordinates_unavailable"


class NoStationsNearRouteError(FuelDataUnavailableError):
    code = "no_stations_near_route"


class UnreachableRouteError(ServiceError):
    code = "unreachable_route"
    status_code = 422
