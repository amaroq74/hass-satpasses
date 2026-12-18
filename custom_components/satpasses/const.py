"""Constants for the Satellite Passes integration."""

from collections.abc import Mapping
from datetime import timedelta
from typing import Any

from homeassistant.const import CONF_HOST, CONF_PORT

DOMAIN = "satpasses"
EVENT_PASS_SOON = "satpasses_pass_soon"

CONF_LOCATION = "location"
CONF_ALTITUDE = "altitude"
CONF_SATELLITES = "satellites"
CONF_MIN_ELEVATION = "min_elevation"
CONF_PASS_COUNT = "pass_count"
CONF_LEAD_TIME = "lead_time"
CONF_ROTATOR = "rotator"

DEFAULT_NAME = "Satellite Passes"
DEFAULT_MIN_ELEVATION = 10
DEFAULT_PASS_COUNT = 10
DEFAULT_LEAD_TIME = 10
DEFAULT_ROTATOR_PORT = 4533

AMSAT_URL = "https://www.amsat.org/amsat/ftp/keps/current/nasabare.txt"
SATNOGS_URL = "https://db.satnogs.org/api/tle/"
TRANSMITTERS_URL = "https://db.satnogs.org/api/transmitters/"

LOOK_AHEAD = timedelta(days=7)
LOOK_BACK = timedelta(hours=12)
DOWNLOAD_INTERVAL = timedelta(days=1)
UPDATE_INTERVAL = timedelta(hours=1)
MAX_ELEMENT_AGE = timedelta(days=14)

TRACK_INTERVAL = timedelta(seconds=1)
READBACK_IDLE = timedelta(seconds=10)
COMMAND_TIMEOUT = 2.0
RECONNECT_MIN = timedelta(seconds=5)
RECONNECT_MAX = timedelta(seconds=60)


def rotator_settings(options: Mapping[str, Any]) -> tuple[str, int] | None:
    """Return the rotator's (host, port), or None if the station has none."""
    rotator = options.get(CONF_ROTATOR)
    if not rotator or not rotator.get(CONF_HOST):
        return None
    return rotator[CONF_HOST], rotator[CONF_PORT]


# Radio dial read-back and tuning limits, in Hz, defined in the pure tuning module.
from .tuning import DIAL_TOLERANCE, OFFSET_LIMIT, SINGLE_POSITION_LIMIT

__all__ = ["DIAL_TOLERANCE", "OFFSET_LIMIT", "SINGLE_POSITION_LIMIT"]
