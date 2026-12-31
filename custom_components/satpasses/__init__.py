"""Satellite Passes integration."""

from collections.abc import Callable
from typing import Any

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import radio_settings, rotator_settings
from .coordinator import SatPassesConfigEntry, SatPassesCoordinator
from .core import PassCore, core_store
from .notifier import PassNotifier, handled_store
from .orbital_data import OrbitalData
from .radio import RadioController, radio_store
from .tracker import AntennaTracker, tracker_store
from .transponder_data import TransponderData

PLATFORMS = [Platform.SENSOR]
CORE_PLATFORMS = [Platform.IMAGE, Platform.SELECT]
TRACKER_PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SWITCH,
]
RADIO_PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]
# The translation keys, and unique ID suffixes, of the core's entities.
CORE_KEYS = {
    "target",
    "target_azimuth",
    "target_elevation",
    "tracked_satellite",
    "tracked_aos",
    "sky_plot",
}
# The translation keys, and unique ID suffixes, of the tracker entities.
TRACKER_KEYS = {
    "auto_track",
    "stop",
    "rotator_connected",
    "tracking_state",
    "antenna_azimuth",
    "antenna_elevation",
}
# The translation keys, and unique ID suffixes, of the radio entities.
RADIO_KEYS = {
    "radio_control",
    "link",
    "transponder",
    "ctcss_tone",
    "passband_position",
    "uplink_offset",
    "reset_position",
    "reset_offset",
    "radio_state",
    "downlink_frequency",
    "uplink_frequency",
    "qso_uplink",
    "rx_frequency",
    "tx_frequency",
    "rx_connected",
    "tx_connected",
}


def _platforms(entry: SatPassesConfigEntry) -> list[Platform]:
    """Return the platforms to load for the parts this station has."""
    coordinator = entry.runtime_data
    platforms = list(PLATFORMS)
    if coordinator.core is not None:
        platforms += CORE_PLATFORMS
    if coordinator.tracker is not None:
        platforms += TRACKER_PLATFORMS
    if coordinator.radio is not None:
        platforms += RADIO_PLATFORMS
    return list(dict.fromkeys(platforms))


async def async_setup_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> bool:
    """Set up one station."""
    coordinator = SatPassesCoordinator(hass, entry)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    rotator = rotator_settings(entry.options)
    radios = radio_settings(entry.options)
    core: PassCore | None = None
    if rotator is not None or radios is not None:  # either needs a core
        core = PassCore(hass, entry, coordinator)
        coordinator.core = core
        # Unload runs these last first: the tracker stops before the core.
        entry.async_on_unload(core.async_stop)
        await core.async_start()
    else:
        await _async_forget(hass, entry, core_store, CORE_KEYS)
    if rotator is not None:
        assert core is not None
        host, port = rotator
        tracker = AntennaTracker(hass, entry, core, host, port)
        coordinator.tracker = tracker
        # Unload waits for this, so the connection is closed before a
        # reloaded station connects: the server takes only one client.
        entry.async_on_unload(tracker.async_stop)
        await tracker.async_start()
    else:
        # Otherwise a rotator set again later would start with Auto track on.
        await _async_forget(hass, entry, tracker_store, TRACKER_KEYS)
    if radios is not None:
        assert core is not None
        radio = RadioController(hass, entry, core, radios)
        coordinator.radio = radio
        # Unload waits for this too, so both connections are closed, and a
        # pending dial save written, before a reloaded station starts.
        entry.async_on_unload(radio.async_stop)
        await radio.async_start()
    else:
        await _async_forget(hass, entry, radio_store, RADIO_KEYS)
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    notifier = PassNotifier(hass, entry, coordinator)
    entry.async_on_unload(notifier.async_stop)
    await notifier.async_start()
    return True


async def _async_forget(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    store: Callable[[HomeAssistant, str], Store[Any]],
    keys: set[str],
) -> None:
    """Delete a removed part's settings and entities."""
    await store(hass, entry.entry_id).async_remove()
    registry = er.async_get(hass)
    unique_ids = {f"{entry.entry_id}_{key}" for key in keys}
    for item in er.async_entries_for_config_entry(registry, entry.entry_id):
        if item.unique_id in unique_ids:
            registry.async_remove(item.entity_id)


async def async_unload_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> bool:
    """Unload one station."""
    return await hass.config_entries.async_unload_platforms(entry, _platforms(entry))


async def async_remove_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> None:
    """Delete the station's saved data."""
    await OrbitalData(hass, entry.entry_id).async_remove()
    await TransponderData(hass, entry.entry_id).async_remove()
    await handled_store(hass, entry.entry_id).async_remove()
    await tracker_store(hass, entry.entry_id).async_remove()
    await core_store(hass, entry.entry_id).async_remove()
    await radio_store(hass, entry.entry_id).async_remove()
