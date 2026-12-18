"""The Auto track switch."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatPassesConfigEntry
from .entity import TrackerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Auto track switch."""
    if (tracker := entry.runtime_data.tracker) is not None:
        async_add_entities([AutoTrackSwitch(entry, tracker)])


class AutoTrackSwitch(TrackerEntity, SwitchEntity):
    """Turns the antenna tracker on and off."""

    _attr_translation_key = "auto_track"

    @property
    def is_on(self) -> bool:
        """Return whether Auto track is on."""
        return self._tracker.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn Auto track on."""
        await self._tracker.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn Auto track off."""
        await self._tracker.async_set_enabled(False)
