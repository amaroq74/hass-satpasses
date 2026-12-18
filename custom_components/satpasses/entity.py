"""Parts shared by the station's entities."""

from collections.abc import Callable
from typing import Any, Protocol

from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import SatPassesConfigEntry
from .core import PassCore
from .radio import RadioController
from .tracker import AntennaTracker


def station_device_info(entry: SatPassesConfigEntry) -> DeviceInfo:
    """Return the device that all of a station's entities belong to."""
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        name=entry.title,
        entry_type=DeviceEntryType.SERVICE,
    )


class Source(Protocol):
    """Something entities follow: it calls listeners when it changes."""

    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        """Call update whenever the source may have changed."""
        ...


class SourceEntity[SourceT: Source](Entity):
    """An entity that shows or controls one of the station's parts."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _shown: tuple[Any, ...] | None = None

    def __init__(self, entry: SatPassesConfigEntry, source: SourceT) -> None:
        """Attach the entity to its station's device."""
        self._source = source
        self._attr_unique_id = f"{entry.entry_id}_{self._attr_translation_key}"
        self._attr_device_info = station_device_info(entry)

    async def async_added_to_hass(self) -> None:
        """Follow the source."""
        self.async_on_remove(self._source.async_add_listener(self._handle_update))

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


class TrackerEntity(SourceEntity[AntennaTracker]):
    """An entity that shows or controls the antenna tracker."""

    @property
    def _tracker(self) -> AntennaTracker:
        return self._source


class CoreEntity(SourceEntity[PassCore]):
    """An entity that shows or controls the pass core."""

    @property
    def _core(self) -> PassCore:
        return self._source


class RadioEntity(SourceEntity[RadioController]):
    """An entity that shows or controls the radio controller."""

    # Set on entities whose content depends on the Target too.
    _follows_core = False

    def __init__(self, entry: SatPassesConfigEntry, source: RadioController) -> None:
        """Keep the core, to follow the Target."""
        super().__init__(entry, source)
        self._core = entry.runtime_data.core

    @property
    def _radio(self) -> RadioController:
        return self._source

    async def async_added_to_hass(self) -> None:
        """Follow the radio controller, and the core if the content depends on it."""
        await super().async_added_to_hass()
        if self._follows_core and (core := self._core) is not None:
            self.async_on_remove(core.async_add_listener(self._handle_update))
