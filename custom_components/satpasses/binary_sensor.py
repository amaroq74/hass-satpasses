"""The Rotator, RX and TX connected sensors."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatPassesConfigEntry
from .entity import RadioEntity, TrackerEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Rotator, RX and TX connected sensors."""
    if (tracker := entry.runtime_data.tracker) is not None:
        async_add_entities([RotatorConnectedSensor(entry, tracker)])
    if (radio := entry.runtime_data.radio) is not None:
        async_add_entities(
            [RxConnectedSensor(entry, radio), TxConnectedSensor(entry, radio)]
        )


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


class _RadioConnectedSensor(RadioEntity, BinarySensorEntity):
    """Whether Radio control holds a connection to one radio."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC


class RxConnectedSensor(_RadioConnectedSensor):
    """Whether the RX radio is connected."""

    _attr_translation_key = "rx_connected"

    @property
    def is_on(self) -> bool:
        """Return whether Radio control is on and the RX is connected."""
        return self._radio.enabled and self._radio.rx_connected


class TxConnectedSensor(_RadioConnectedSensor):
    """Whether the TX radio is connected."""

    _attr_translation_key = "tx_connected"

    @property
    def is_on(self) -> bool:
        """Return whether Radio control is on and the TX is connected."""
        return self._radio.enabled and self._radio.tx_connected
