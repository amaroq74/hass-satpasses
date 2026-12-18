"""Diagnostics that do not reveal the station's location."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant

from .const import CONF_ALTITUDE, CONF_LOCATION, CONF_RX_HOST, CONF_TX_HOST
from .coordinator import SatPassesConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SatPassesConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for one station.

    Pass times and angles are left out, because together with the public
    orbital data they reveal where the station is.
    """
    coordinator = entry.runtime_data
    elements = coordinator.orbital_data.elements
    core = coordinator.core
    tracker = coordinator.tracker
    radio = coordinator.radio
    last_success = coordinator.orbital_data.last_success
    return {
        "options": async_redact_data(
            entry.options,
            {CONF_LOCATION, CONF_ALTITUDE, CONF_HOST, CONF_RX_HOST, CONF_TX_HOST},
        ),
        "last_success": last_success and last_success.isoformat(),
        "satellites": [
            {
                "norad_id": norad_id,
                "name": item.name if (item := elements.get(norad_id)) else None,
                "epoch": item.epoch.isoformat() if item else None,
                "usable": item is not None
                and norad_id not in coordinator.data.unusable,
            }
            for norad_id in coordinator.tracked
        ],
        "pass_count": len(coordinator.data.passes),
        "core": core
        and {
            "target_satellite": core.target_satellite,
            "in_pass": core.in_pass,
        },
        "tracker": tracker
        and {
            "state": tracker.state.value,
            "enabled": tracker.enabled,
            "connected": tracker.connected,
        },
        "radio": radio
        and {
            "state": radio.state.value,
            "enabled": radio.enabled,
            "rx_connected": radio.rx_connected,
            "tx_connected": radio.tx_connected,
        },
    }
