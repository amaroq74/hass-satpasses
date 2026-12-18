"""Satellite Passes integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .const import rotator_settings
from .coordinator import SatPassesConfigEntry, SatPassesCoordinator
from .notifier import PassNotifier, handled_store
from .orbital_data import OrbitalData
from .tracker import AntennaTracker, tracker_store
from .transponder_data import TransponderData

PLATFORMS = [Platform.SENSOR]
TRACKER_PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SELECT,
    Platform.SWITCH,
]
# The translation keys, and unique ID suffixes, of the tracker entities.
TRACKER_KEYS = {
    "auto_track",
    "target",
    "stop",
    "rotator_connected",
    "tracking_state",
    "target_azimuth",
    "target_elevation",
    "antenna_azimuth",
    "antenna_elevation",
}


def _platforms(entry: SatPassesConfigEntry) -> list[Platform]:
    """Return the platforms to load: the tracker ones only with a rotator."""
    if entry.runtime_data.tracker is None:
        return PLATFORMS
    return PLATFORMS + TRACKER_PLATFORMS


async def async_setup_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> bool:
    """Set up one station."""
    coordinator = SatPassesCoordinator(hass, entry)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    if (rotator := rotator_settings(entry.options)) is not None:
        host, port = rotator
        tracker = AntennaTracker(hass, entry, coordinator, host, port)
        coordinator.tracker = tracker
        # Unload waits for this, so the connection is closed before a
        # reloaded station connects: the server takes only one client.
        entry.async_on_unload(tracker.async_stop)
        await tracker.async_start()
    else:
        await _async_forget_tracker(hass, entry)
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    notifier = PassNotifier(hass, entry, coordinator)
    entry.async_on_unload(notifier.async_stop)
    await notifier.async_start()
    return True


async def _async_forget_tracker(
    hass: HomeAssistant, entry: SatPassesConfigEntry
) -> None:
    """Delete a removed rotator's settings and entities.

    Otherwise a rotator set again later would start with Auto track on.
    """
    await tracker_store(hass, entry.entry_id).async_remove()
    registry = er.async_get(hass)
    unique_ids = {f"{entry.entry_id}_{key}" for key in TRACKER_KEYS}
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
