"""Satellite Passes integration."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import SatPassesConfigEntry, SatPassesCoordinator
from .orbital_data import OrbitalData

PLATFORMS = [Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> bool:
    """Set up one station."""
    coordinator = SatPassesCoordinator(hass, entry)
    await coordinator.async_start()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> bool:
    """Unload one station."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SatPassesConfigEntry) -> None:
    """Delete the station's saved data."""
    await OrbitalData(hass, entry.entry_id).async_remove()
