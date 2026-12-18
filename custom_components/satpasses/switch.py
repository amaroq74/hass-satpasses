"""The Auto track, Radio control and Link switches."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatPassesConfigEntry
from .entity import RadioEntity, TrackerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Auto track and radio switches."""
    if (tracker := entry.runtime_data.tracker) is not None:
        async_add_entities([AutoTrackSwitch(entry, tracker)])
    if (radio := entry.runtime_data.radio) is not None:
        async_add_entities([RadioControlSwitch(entry, radio), LinkSwitch(entry, radio)])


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


class RadioControlSwitch(RadioEntity, SwitchEntity):
    """Turns radio control on and off."""

    _attr_translation_key = "radio_control"

    @property
    def is_on(self) -> bool:
        """Return whether Radio control is on."""
        return self._radio.enabled

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn Radio control on."""
        await self._radio.async_set_enabled(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn Radio control off."""
        await self._radio.async_set_enabled(False)


class LinkSwitch(RadioEntity, SwitchEntity):
    """Links the TX radio to the RX radio's tuning."""

    _attr_translation_key = "link"

    @property
    def is_on(self) -> bool:
        """Return whether the TX follows the RX."""
        return self._radio.linked

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Link the TX to the RX."""
        await self._radio.async_set_linked(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """De-link the TX from the RX."""
        await self._radio.async_set_linked(False)
