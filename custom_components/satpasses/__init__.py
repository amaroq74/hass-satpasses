"""Satellite Passes integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import SatPassesConfigEntry, SatPassesCoordinator
from .notifier import PassNotifier, handled_store
from .orbital_data import OrbitalData

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> bool:
    """Set up one station."""
    coordinator = SatPassesCoordinator(hass, entry)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    notifier = PassNotifier(hass, entry, coordinator)
    entry.async_on_unload(notifier.async_stop)
    await notifier.async_start()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> bool:
    """Unload one station."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> None:
    """Delete the station's saved data."""
    await OrbitalData(hass, entry.entry_id).async_remove()
    await handled_store(hass, entry.entry_id).async_remove()
