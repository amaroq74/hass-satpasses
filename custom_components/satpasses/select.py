"""The Target, Transponder and CTCSS tone selects."""

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SatPassesConfigEntry
from .core import PassCore
from .entity import CoreEntity, RadioEntity
from .radio import RadioController
from .transponders import CTCSS_TONES, labels

NEXT_PASS = "Next pass"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Target and radio selects."""
    if (core := entry.runtime_data.core) is not None:
        async_add_entities([TargetSelect(entry, core)])
    if (radio := entry.runtime_data.radio) is not None:
        async_add_entities(
            [TransponderSelect(entry, radio), CtcssToneSelect(entry, radio)]
        )


class TargetSelect(CoreEntity, SelectEntity):
    """Chooses which satellite to follow."""

    _attr_translation_key = "target"

    def __init__(self, entry: SatPassesConfigEntry, core: PassCore) -> None:
        """Keep the coordinator to name the satellites."""
        super().__init__(entry, core)
        self._coordinator = entry.runtime_data

    async def async_added_to_hass(self) -> None:
        """Follow the core, and the coordinator for the satellite names."""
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
        target = self._core.target_satellite
        for option, norad_id in self._names().items():
            if norad_id == target:
                return option
        return None

    async def async_select_option(self, option: str) -> None:
        """Choose a satellite, or Next pass."""
        await self._core.async_set_target(self._names()[option])
        self.async_write_ha_state()


class TransponderSelect(RadioEntity, SelectEntity):
    """Chooses the transponder of the satellite being tuned for."""

    _attr_translation_key = "transponder"
    _follows_core = True

    @property
    def available(self) -> bool:
        """Return whether the satellite has a transponder."""
        return self._radio.transponder is not None

    @property
    def options(self) -> list[str]:
        """Return the satellite's transponders."""
        return list(labels(self._radio.transponders))

    @property
    def current_option(self) -> str | None:
        """Return the chosen transponder."""
        chosen = self._radio.transponder
        for option, item in labels(self._radio.transponders).items():
            if item == chosen:
                return option
        return None

    async def async_select_option(self, option: str) -> None:
        """Choose a transponder."""
        await self._radio.async_set_transponder(
            labels(self._radio.transponders)[option].uuid
        )


NO_TONE = "None"


class CtcssToneSelect(RadioEntity, SelectEntity):
    """Chooses the CTCSS tone sent with the transmitter's signal."""

    _attr_translation_key = "ctcss_tone"
    _follows_core = True

    def __init__(self, entry: SatPassesConfigEntry, radio: RadioController) -> None:
        """List None and the standard tones as the options."""
        super().__init__(entry, radio)
        self._attr_options = [NO_TONE, *(f"{tone:.1f}" for tone in CTCSS_TONES)]

    @property
    def available(self) -> bool:
        """Return whether the satellite has a transponder."""
        return self._radio.transponder is not None

    @property
    def current_option(self) -> str:
        """Return the current transponder's tone."""
        tone = self._radio.tone
        return NO_TONE if tone is None else f"{tone:.1f}"

    async def async_select_option(self, option: str) -> None:
        """Set the tone."""
        await self._radio.async_set_tone(None if option == NO_TONE else float(option))
