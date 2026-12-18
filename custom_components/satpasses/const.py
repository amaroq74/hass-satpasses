"""Constants for the Satellite Passes integration."""

from collections.abc import Mapping
from dataclasses import dataclass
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
CONF_RADIOS = "radios"
CONF_RX_HOST = "rx_host"
CONF_RX_PORT = "rx_port"
CONF_TX_HOST = "tx_host"
CONF_TX_PORT = "tx_port"
CONF_SIGNAL_AOS_LOS = "signal_aos_los"
CONF_DEFAULT_OFFSET = "default_offset"

DEFAULT_NAME = "Satellite Passes"
DEFAULT_MIN_ELEVATION = 10
DEFAULT_PASS_COUNT = 10
DEFAULT_LEAD_TIME = 10
DEFAULT_ROTATOR_PORT = 4533
DEFAULT_RIG_PORT = 4532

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


@dataclass(frozen=True, slots=True)
class RadioSettings:
    """The station's radios: two rigctld servers and how to use them."""

    rx_host: str
    rx_port: int
    tx_host: str
    tx_port: int
    signal_aos_los: bool
    default_offset: int


def radio_settings(options: Mapping[str, Any]) -> RadioSettings | None:
    """Return the radio settings, or None unless both radios have a host."""
    radios = options.get(CONF_RADIOS)
    if (
        not radios
        or not str(radios.get(CONF_RX_HOST, "")).strip()
        or not str(radios.get(CONF_TX_HOST, "")).strip()
    ):
        return None
    return RadioSettings(
        rx_host=radios[CONF_RX_HOST],
        rx_port=radios[CONF_RX_PORT],
        tx_host=radios[CONF_TX_HOST],
        tx_port=radios[CONF_TX_PORT],
        signal_aos_los=radios[CONF_SIGNAL_AOS_LOS],
        default_offset=radios[CONF_DEFAULT_OFFSET],
    )


# Radio dial read-back and tuning limits, in Hz, defined in the pure tuning module.
from .tuning import DIAL_TOLERANCE, OFFSET_LIMIT, SINGLE_POSITION_LIMIT

__all__ = ["DIAL_TOLERANCE", "OFFSET_LIMIT", "SINGLE_POSITION_LIMIT"]
