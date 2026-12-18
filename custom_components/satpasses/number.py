"""The Passband position and Uplink offset numbers."""

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.const import UnitOfFrequency
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import OFFSET_LIMIT
from .coordinator import SatPassesConfigEntry
from .entity import RadioEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the radio numbers."""
    if (radio := entry.runtime_data.radio) is not None:
        async_add_entities(
            [PassbandPositionNumber(entry, radio), UplinkOffsetNumber(entry, radio)]
        )


class _TuningNumber(RadioEntity, NumberEntity):
    """A whole number of hertz that belongs to the current transponder."""

    _attr_mode = NumberMode.BOX
    _attr_native_step = 1
    _attr_native_unit_of_measurement = UnitOfFrequency.HERTZ
    _follows_core = True

    @property
    def available(self) -> bool:
        """Return whether the satellite has a transponder."""
        return self._radio.transponder is not None


class PassbandPositionNumber(_TuningNumber):
    """Where in the passband the downlink is tuned, from its middle."""

    _attr_translation_key = "passband_position"

    @property
    def native_min_value(self) -> float:
        """Return the lowest position of the current transponder."""
        return -self._radio.position_limit

    @property
    def native_max_value(self) -> float:
        """Return the highest position of the current transponder."""
        return self._radio.position_limit

    @property
    def native_value(self) -> float | None:
        """Return the position."""
        tuning = self._radio.tuning
        return None if tuning is None else tuning.position

    async def async_set_native_value(self, value: float) -> None:
        """Set the position."""
        await self._radio.async_set_position(value)


class UplinkOffsetNumber(_TuningNumber):
    """How far the uplink is moved from the transponder's relation."""

    _attr_translation_key = "uplink_offset"
    _attr_native_min_value = -OFFSET_LIMIT
    _attr_native_max_value = OFFSET_LIMIT

    @property
    def native_value(self) -> float | None:
        """Return the offset."""
        tuning = self._radio.tuning
        return None if tuning is None else tuning.offset

    async def async_set_native_value(self, value: float) -> None:
        """Set the offset."""
        await self._radio.async_set_offset(value)
