"""The Stop button."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatPassesConfigEntry
from .entity import TrackerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Stop button."""
    if (tracker := entry.runtime_data.tracker) is not None:
        async_add_entities([StopButton(entry, tracker)])


class StopButton(TrackerEntity, ButtonEntity):
    """Stops the rotator and turns Auto track off."""

    _attr_translation_key = "stop"

    async def async_press(self) -> None:
        """Send S and turn Auto track off."""
        await self._tracker.async_stop_rotator()
