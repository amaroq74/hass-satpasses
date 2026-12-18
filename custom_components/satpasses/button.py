"""The Stop and radio reset buttons."""

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatPassesConfigEntry
from .entity import RadioEntity, TrackerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Stop and radio reset buttons."""
    if (tracker := entry.runtime_data.tracker) is not None:
        async_add_entities([StopButton(entry, tracker)])
    if (radio := entry.runtime_data.radio) is not None:
        async_add_entities(
            [ResetPositionButton(entry, radio), ResetOffsetButton(entry, radio)]
        )


class StopButton(TrackerEntity, ButtonEntity):
    """Stops the rotator and turns Auto track off."""

    _attr_translation_key = "stop"

    async def async_press(self) -> None:
        """Send S and turn Auto track off."""
        await self._tracker.async_stop_rotator()


class ResetPositionButton(RadioEntity, ButtonEntity):
    """Moves the passband position back to the middle."""

    _attr_translation_key = "reset_position"

    async def async_press(self) -> None:
        """Reset the passband position."""
        await self._radio.async_reset_position()


class ResetOffsetButton(RadioEntity, ButtonEntity):
    """Sets the uplink offset back to the station's default."""

    _attr_translation_key = "reset_offset"

    async def async_press(self) -> None:
        """Reset the uplink offset."""
        await self._radio.async_reset_offset()
