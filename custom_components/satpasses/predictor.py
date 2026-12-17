"""Predict satellite passes over a station.

This module has no Home Assistant dependencies and does no network access.
Its work is CPU-bound, so call predict from an executor.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from math import isnan

from skyfield.api import EarthSatellite, load, wgs84
from skyfield.timelib import Timescale

from .const import LOOK_BACK
from .elements import ElementSet

_RISE, _PEAK, _SET = 0, 1, 2


@dataclass(frozen=True, slots=True)
class Station:
    """A location on the ground; altitude is in metres."""

    latitude: float
    longitude: float
    altitude: float


@dataclass(frozen=True, slots=True)
class Pass:
    """One pass, from rising to setting through the 0° horizon."""

    norad_id: int
    satellite: str
    aos: datetime
    los: datetime
    max_elevation: float
    max_elevation_time: datetime
    aos_azimuth: float
    los_azimuth: float


@dataclass(frozen=True, slots=True)
class Prediction:
    """Passes sorted by AOS, and satellites whose elements cannot be used."""

    passes: list[Pass]
    unusable: frozenset[int]


@cache
def _timescale() -> Timescale:
    """Load the time data bundled with Skyfield, without downloading."""
    return load.timescale(builtin=True)


def predict(
    elements: Iterable[ElementSet], station: Station, start: datetime, end: datetime
) -> Prediction:
    """Find every pass that ends after start and before end."""
    passes: list[Pass] = []
    unusable: set[int] = set()
    for item in elements:
        found = _predict_one(item, station, start, end)
        if found is None:
            unusable.add(item.norad_id)
        else:
            passes.extend(found)
    passes.sort(key=lambda found: found.aos)
    return Prediction(passes, frozenset(unusable))


def _predict_one(
    item: ElementSet, station: Station, start: datetime, end: datetime
) -> list[Pass] | None:
    """Return one satellite's passes, or None if its elements are unusable."""
    timescale = _timescale()
    satellite = EarthSatellite(item.line1, item.line2, item.name, timescale)
    ground = wgs84.latlon(
        station.latitude, station.longitude, elevation_m=station.altitude
    )
    relative = satellite - ground

    # Skyfield does not raise for a decayed orbit. It returns NaN positions, or
    # finite ones with a message from SGP4.
    now = timescale.from_datetime(start)
    if satellite.at(now).message or isnan(relative.at(now).altaz()[0].degrees):
        return None

    times, events = satellite.find_events(
        ground,
        timescale.from_datetime(start - LOOK_BACK),
        timescale.from_datetime(end),
        altitude_degrees=0.0,
    )
    if not len(times):
        return []
    altitude, azimuth, _ = relative.at(times).altaz()
    moments = times.utc_datetime()

    passes: list[Pass] = []
    rise: int | None = None
    peak: int | None = None
    for index, event in enumerate(events):
        if event == _RISE:
            rise, peak = index, None
        elif event == _PEAK:
            if peak is None or altitude.degrees[index] > altitude.degrees[peak]:
                peak = index
        elif event == _SET:
            if rise is not None and peak is not None and moments[index] > start:
                passes.append(
                    Pass(
                        norad_id=item.norad_id,
                        satellite=item.name,
                        aos=moments[rise],
                        los=moments[index],
                        max_elevation=float(altitude.degrees[peak]),
                        max_elevation_time=moments[peak],
                        aos_azimuth=float(azimuth.degrees[rise]),
                        los_azimuth=float(azimuth.degrees[index]),
                    )
                )
            rise = peak = None
    return passes


def list_passes(
    passes: Iterable[Pass], now: datetime, min_elevation: float, count: int | None
) -> list[Pass]:
    """Return the next passes that have not ended, sorted by AOS."""
    wanted = [
        item
        for item in passes
        if item.los > now and item.max_elevation >= min_elevation
    ]
    return sorted(wanted, key=lambda item: item.aos)[:count]
