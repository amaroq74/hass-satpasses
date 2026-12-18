"""Satellite Passes integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .const import rotator_settings
from .coordinator import SatPassesConfigEntry, SatPassesCoordinator
from .notifier import PassNotifier, handled_store
from .orbital_data import OrbitalData
from .tracker import AntennaTracker, tracker_store

PLATFORMS = [Platform.SENSOR]
TRACKER_PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.SELECT,
    Platform.SWITCH,
]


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
    await hass.config_entries.async_forward_entry_setups(entry, _platforms(entry))
    notifier = PassNotifier(hass, entry, coordinator)
    entry.async_on_unload(notifier.async_stop)
    await notifier.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> bool:
    """Unload one station."""
    return await hass.config_entries.async_unload_platforms(entry, _platforms(entry))


async def async_remove_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> None:
    """Delete the station's saved data."""
    await OrbitalData(hass, entry.entry_id).async_remove()
    await handled_store(hass, entry.entry_id).async_remove()
    await tracker_store(hass, entry.entry_id).async_remove()
