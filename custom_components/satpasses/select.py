"""The Target select."""

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatPassesConfigEntry
from .entity import TrackerEntity
from .tracker import AntennaTracker

NEXT_PASS = "Next pass"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Target select."""
    if (tracker := entry.runtime_data.tracker) is not None:
        async_add_entities([TargetSelect(entry, tracker)])


class TargetSelect(TrackerEntity, SelectEntity):
    """Chooses which satellite to follow."""

    _attr_translation_key = "target"

    def __init__(self, entry: SatPassesConfigEntry, tracker: AntennaTracker) -> None:
        """Keep the coordinator to name the satellites."""
        super().__init__(entry, tracker)
        self._coordinator = entry.runtime_data

    async def async_added_to_hass(self) -> None:
        """Follow the tracker, and the coordinator for the satellite names."""
        await super().async_added_to_hass()
        self.async_on_remove(self._coordinator.async_add_listener(self._handle_update))

    def _names(self) -> dict[str, int | None]:
        """Return each option with its NORAD ID, in station order."""
        found = [
            (item.name, norad_id)
            for norad_id in self._coordinator.tracked
            if (item := self._coordinator.elements_for(norad_id)) is not None
        ]
        counts = [name for name, _ in found]
        names: dict[str, int | None] = {NEXT_PASS: None}
        for name, norad_id in found:
            names[f"{name} ({norad_id})" if counts.count(name) > 1 else name] = norad_id
        return names

    @property
    def options(self) -> list[str]:
        """Return Next pass and the tracked satellites with orbital data."""
        return list(self._names())

    @property
    def current_option(self) -> str | None:
        """Return the chosen satellite."""
        target = self._tracker.target_satellite
        for option, norad_id in self._names().items():
            if norad_id == target:
                return option
        return None

    async def async_select_option(self, option: str) -> None:
        """Choose a satellite, or Next pass."""
        await self._tracker.async_set_target(self._names()[option])
        self.async_write_ha_state()
