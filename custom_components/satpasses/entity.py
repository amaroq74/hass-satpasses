"""Parts shared by the station's entities."""

from typing import Any

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import SatPassesConfigEntry
from .tracker import AntennaTracker


def station_device_info(entry: SatPassesConfigEntry) -> DeviceInfo:
    """Return the device that all of a station's entities belong to."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        entry_type=DeviceEntryType.SERVICE,
    )


class TrackerEntity(Entity):
    """An entity that shows or controls the antenna tracker."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _shown: tuple[Any, ...] | None = None

    def __init__(self, entry: SatPassesConfigEntry, tracker: AntennaTracker) -> None:
        """Attach the entity to its station's device."""
        self._tracker = tracker
        self._attr_unique_id = f"{entry.entry_id}_{self._attr_translation_key}"
        self._attr_device_info = station_device_info(entry)

    async def async_added_to_hass(self) -> None:
        """Follow the tracker."""
        self.async_on_remove(self._tracker.async_add_listener(self._handle_update))

    @callback
    def _handle_update(self) -> None:
        """Write the state, unless nothing this entity shows has changed."""
        shown = (
            self.available,
            self.state,
            self.extra_state_attributes,
            self.capability_attributes,
        )
        if shown != self._shown:
            self._shown = shown
            self.async_write_ha_state()
