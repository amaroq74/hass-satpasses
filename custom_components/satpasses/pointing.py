"""Calculate where to point an antenna, and which pass to follow.

This module has no Home Assistant dependencies and does no network access.
Its work is CPU-bound, so call position_at from an executor.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from math import isnan

from skyfield.api import EarthSatellite, wgs84

from .elements import ElementSet
from .predictor import Pass, Station, _timescale

_MAX_ROTATOR_ELEVATION = 85.0
_DECIMALS = 2  # in commands to the rotator and in the angle sensors


@dataclass(frozen=True, slots=True)
class Position:
    """Where a satellite is: true azimuth 0-360, elevation not clamped."""

    azimuth: float
    elevation: float
    range_rate: float = 0.0  # m/s, positive when the satellite is receding


def position_at(
    item: ElementSet, station: Station, moment: datetime
) -> Position | None:
    """Return the satellite's position, or None if its elements are unusable."""
    timescale = _timescale()
    satellite = EarthSatellite(item.line1, item.line2, item.name, timescale)
    ground = wgs84.latlon(
        station.latitude, station.longitude, elevation_m=station.altitude
    )
    time = timescale.from_datetime(moment)
    if satellite.at(time).message:
        return None
    difference = satellite - ground
    elevation, azimuth, _ = difference.at(time).altaz()
    if isnan(azimuth.degrees) or isnan(elevation.degrees):
        return None
    _, _, _, _, _, range_rate = difference.at(time).frame_latlon_and_rates(ground)
    return Position(
        float(azimuth.degrees),
        float(elevation.degrees),
        float(range_rate.km_per_s) * 1000.0,
    )


def aos_position(target: Pass) -> Position:
    """Return the position the antenna is asked for while waiting at AOS."""
    return Position(rotator_azimuth(target.aos_azimuth) % 360.0, 0.0)


def rotator_azimuth(azimuth: float) -> float:
    """Convert a true azimuth to two decimals in (-180, 180], 0 north, east positive."""
    sent = round((azimuth + 180.0) % 360.0 - 180.0, _DECIMALS)
    if sent == -180.0:
        return 180.0
    if sent == 0.0:  # also turns -0.0 into 0.0
        return 0.0
    return sent


def rotator_elevation(elevation: float) -> float:
    """Clamp an elevation to 0-85 degrees and round it to two decimals."""
    return round(min(max(elevation, 0.0), _MAX_ROTATOR_ELEVATION), _DECIMALS)


def display_elevation(elevation: float) -> float:
    """Return an elevation rounded to two decimals."""
    return round(elevation, _DECIMALS) + 0.0  # + 0.0 turns -0.0 into 0.0


def same_pass(a: Pass, b: Pass) -> bool:
    """Return whether a and b are one pass, perhaps with shifted times."""
    return a.norad_id == b.norad_id and a.aos < b.los and b.aos < a.los


def choose_target(
    passes: Iterable[Pass],
    now: datetime,
    min_elevation: float,
    satellite: int | None,
    current: Pass | None,
) -> Pass | None:
    """Return the pass to follow, or None.

    The current pass is kept, as its newly predicted object, while it lasts.
    Otherwise take the earliest pass that has not ended.
    """
    wanted = sorted(
        (
            item
            for item in passes
            if item.los > now
            and item.max_elevation >= min_elevation
            and satellite in (None, item.norad_id)
        ),
        key=lambda item: item.aos,
    )
    if current is not None:
        for item in wanted:
            if same_pass(current, item):
                return item
    return wanted[0] if wanted else None
