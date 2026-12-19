"""Distance conversions shared by route and future station-matching services."""

import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Sequence

METERS_PER_MILE = Decimal("1609.344")
SECONDS_PER_MINUTE = Decimal("60")
EARTH_RADIUS_MILES = 3958.7613


def meters_to_miles(meters: Decimal) -> Decimal:
    return meters / METERS_PER_MILE


def seconds_to_minutes(seconds: Decimal) -> Decimal:
    return seconds / SECONDS_PER_MINUTE


@dataclass(frozen=True)
class RouteProjection:
    route_position_miles: Decimal
    distance_from_route_miles: Decimal
    geometry_length_miles: Decimal


def project_point_to_route(
    latitude: Decimal,
    longitude: Decimal,
    coordinates: Sequence[Sequence[float]],
    route_distance_miles: Decimal,
) -> RouteProjection:
    if len(coordinates) < 2:
        raise ValueError("Route geometry must contain at least two coordinates.")
    if route_distance_miles <= 0:
        raise ValueError("Route distance must be greater than zero.")
    if (
        not latitude.is_finite()
        or not longitude.is_finite()
        or not Decimal("-90") <= latitude <= Decimal("90")
        or not Decimal("-180") <= longitude <= Decimal("180")
    ):
        raise ValueError("Station coordinates are outside valid latitude/longitude bounds.")

    point_latitude = float(latitude)
    point_longitude = float(longitude)
    cumulative_miles = 0.0
    best_distance = math.inf
    best_position = 0.0

    for start, end in zip(coordinates, coordinates[1:]):
        if len(start) < 2 or len(end) < 2:
            raise ValueError("Route geometry contains an invalid coordinate.")
        start_longitude, start_latitude = float(start[0]), float(start[1])
        end_longitude, end_latitude = float(end[0]), float(end[1])
        segment_values = (
            start_longitude,
            start_latitude,
            end_longitude,
            end_latitude,
        )
        if not all(math.isfinite(value) for value in segment_values):
            raise ValueError("Route geometry contains non-finite coordinates.")
        if (
            not -180 <= start_longitude <= 180
            or not -180 <= end_longitude <= 180
            or not -90 <= start_latitude <= 90
            or not -90 <= end_latitude <= 90
        ):
            raise ValueError("Route geometry contains out-of-range coordinates.")

        reference_latitude = math.radians(
            (point_latitude + start_latitude + end_latitude) / 3
        )
        longitude_scale = math.cos(reference_latitude) * EARTH_RADIUS_MILES
        latitude_scale = math.pi / 180 * EARTH_RADIUS_MILES
        start_x = math.radians(start_longitude) * longitude_scale
        start_y = start_latitude * latitude_scale
        end_x = math.radians(end_longitude) * longitude_scale
        end_y = end_latitude * latitude_scale
        point_x = math.radians(point_longitude) * longitude_scale
        point_y = point_latitude * latitude_scale
        delta_x = end_x - start_x
        delta_y = end_y - start_y
        segment_length_squared = delta_x * delta_x + delta_y * delta_y
        if segment_length_squared == 0:
            projection_fraction = 0.0
            segment_length = 0.0
        else:
            projection_fraction = (
                (point_x - start_x) * delta_x + (point_y - start_y) * delta_y
            ) / segment_length_squared
            projection_fraction = min(1.0, max(0.0, projection_fraction))
            segment_length = math.sqrt(segment_length_squared)

        projected_x = start_x + projection_fraction * delta_x
        projected_y = start_y + projection_fraction * delta_y
        distance = math.hypot(point_x - projected_x, point_y - projected_y)
        position = cumulative_miles + projection_fraction * segment_length
        if distance < best_distance:
            best_distance = distance
            best_position = position
        cumulative_miles += segment_length

    if cumulative_miles <= 0 or not math.isfinite(best_distance):
        raise ValueError("Route geometry has no measurable length.")

    scale_to_route_distance = float(route_distance_miles) / cumulative_miles
    position_on_route = min(
        float(route_distance_miles),
        max(0.0, best_position * scale_to_route_distance),
    )
    return RouteProjection(
        route_position_miles=Decimal(str(position_on_route)).quantize(
            Decimal("0.000001")
        ),
        distance_from_route_miles=Decimal(str(best_distance)).quantize(
            Decimal("0.000001")
        ),
        geometry_length_miles=Decimal(str(cumulative_miles)).quantize(
            Decimal("0.000001")
        ),
    )
