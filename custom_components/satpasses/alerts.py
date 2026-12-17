"""Decide which alerts are due, and write their text.

This module has no Home Assistant dependencies.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any

from .predictor import Pass

_COMPASS = (
    "north",
    "northeast",
    "east",
    "southeast",
    "south",
    "southwest",
    "west",
    "northwest",
)


@dataclass(frozen=True, slots=True)
class HandledPass:
    """A pass whose alert has been sent."""

    norad_id: int
    aos: datetime
    los: datetime

    def matches(self, item: Pass) -> bool:
        """Return whether item is this pass, perhaps with shifted times."""
        return (
            item.norad_id == self.norad_id
            and item.aos < self.los
            and self.aos < item.los
        )


def pending(
    passes: Iterable[Pass],
    handled: Iterable[HandledPass],
    min_elevation: float,
    now: datetime,
) -> list[Pass]:
    """Return passes still to be announced, soonest first."""
    done = list(handled)
    waiting = [
        item
        for item in passes
        if item.aos > now
        and item.max_elevation >= min_elevation
        and not any(other.matches(item) for other in done)
    ]
    return sorted(waiting, key=lambda item: item.aos)


def compass(azimuth: float) -> str:
    """Return the nearest of eight compass points."""
    return _COMPASS[round(azimuth / 45) % 8]


def alert_text(item: Pass, now: datetime, tz: tzinfo) -> dict[str, Any]:
    """Return the minutes left and ready-made text, with times in tz."""
    minutes = max(1, round((item.aos - now).total_seconds() / 60))
    aos, los = (
        moment.astimezone(tz).strftime("%H:%M") for moment in (item.aos, item.los)
    )
    aos_azimuth, los_azimuth = (
        round(azimuth) % 360 for azimuth in (item.aos_azimuth, item.los_azimuth)
    )
    peak = round(item.max_elevation)
    return {
        "minutes": minutes,
        "title": f"{item.satellite} in {minutes} min",
        "message": (
            f"AOS {aos} (az {aos_azimuth}°), max {peak}°, LOS {los} (az {los_azimuth}°)"
        ),
        "spoken": (
            f"{item.satellite} pass in {minutes} minute{'' if minutes == 1 else 's'}, "
            f"rising in the {compass(item.aos_azimuth)}, "
            f"maximum elevation {peak} degree{'' if peak == 1 else 's'}."
        ),
    }
