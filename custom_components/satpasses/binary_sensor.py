"""The Rotator connected sensor."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatPassesConfigEntry
from .entity import TrackerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Rotator connected sensor."""
    if (tracker := entry.runtime_data.tracker) is not None:
        async_add_entities([RotatorConnectedSensor(entry, tracker)])


class RotatorConnectedSensor(TrackerEntity, BinarySensorEntity):
    """Whether the tracker holds a connection to the rotator."""

    _attr_translation_key = "rotator_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    @property
    def is_on(self) -> bool:
        """Return whether Auto track is on and the server is connected.

        Stop connects briefly while Auto track is off; that is not shown.
        """
        return self._tracker.enabled and self._tracker.connected
