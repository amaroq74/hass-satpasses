"""Keep predictions and repairs up to date."""

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ALTITUDE,
    CONF_LOCATION,
    CONF_MIN_ELEVATION,
    CONF_PASS_COUNT,
    CONF_SATELLITES,
    DOMAIN,
    LOOK_AHEAD,
    MAX_ELEMENT_AGE,
    UPDATE_INTERVAL,
    radio_settings,
)
from .elements import ElementSet
from .orbital_data import OrbitalData
from .predictor import Pass, Prediction, Station, list_passes, predict
from .transponder_data import TransponderData
from .transponders import Transponder

if TYPE_CHECKING:
    from .core import PassCore
    from .radio import RadioController
    from .tracker import AntennaTracker

_LOGGER = logging.getLogger(__name__)

type SatPassesConfigEntry = ConfigEntry[SatPassesCoordinator]


def pass_as_dict(item: Pass) -> dict[str, Any]:
    """Return a pass as shown to the user: whole degrees and seconds."""
    return {
        "satellite": item.satellite,
        "norad_id": item.norad_id,
        "aos": item.aos.isoformat(timespec="seconds"),
        "los": item.los.isoformat(timespec="seconds"),
        "max_elevation": round(item.max_elevation),
        "max_elevation_time": item.max_elevation_time.isoformat(timespec="seconds"),
        "duration": round((item.los - item.aos).total_seconds()),
        "aos_azimuth": round(item.aos_azimuth) % 360,
        "los_azimuth": round(item.los_azimuth) % 360,
    }


class SatPassesCoordinator(DataUpdateCoordinator[Prediction]):
    """Download elements, predict passes and report problems."""

    config_entry: SatPassesConfigEntry

    def __init__(self, hass: HomeAssistant, entry: SatPassesConfigEntry) -> None:
        """Read the settings; they only change through a reload."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=entry.title,
            update_interval=UPDATE_INTERVAL,
        )
        options = entry.options
        location = options[CONF_LOCATION]
        self.orbital_data = OrbitalData(hass, entry.entry_id)
        self.transponder_data = TransponderData(hass, entry.entry_id)
        # Only a station with radios uses transponders, so only it downloads them.
        self._has_radios = radio_settings(options) is not None
        self.tracked: list[int] = list(options[CONF_SATELLITES])
        self.min_elevation: float = options[CONF_MIN_ELEVATION]
        self._pass_count: int = options[CONF_PASS_COUNT]
        self._station = Station(
            location["latitude"], location["longitude"], options[CONF_ALTITUDE]
        )
        self._issues: set[str] = set()
        self._cancel_boundary: CALLBACK_TYPE | None = None
        self.core: PassCore | None = None
        self.tracker: AntennaTracker | None = None
        self.radio: RadioController | None = None

    @property
    def station(self) -> Station:
        """Return the station's location."""
        return self._station

    def elements_for(self, norad_id: int) -> ElementSet | None:
        """Return a satellite's elements, or None if missing or unusable."""
        if self.data is not None and norad_id in self.data.unusable:
            return None
        return self.orbital_data.elements.get(norad_id)

    def transponders_for(self, norad_id: int) -> list[Transponder]:
        """Return a satellite's transponders; empty if none are known."""
        return self.transponder_data.by_satellite.get(norad_id, [])

    @property
    def has_data(self) -> bool:
        """Return whether any tracked satellite can be predicted."""
        return any(
            item in self.orbital_data.elements and item not in self.data.unusable
            for item in self.tracked
        )

    @property
    def oldest_epoch(self) -> datetime | None:
        """Return the oldest element set epoch among tracked satellites."""
        elements = self.orbital_data.elements
        return min(
            (elements[item].epoch for item in self.tracked if item in elements),
            default=None,
        )

    def listed(self, now: datetime) -> list[Pass]:
        """Return the passes to show, including any in progress."""
        return list_passes(self.data.passes, now, self.min_elevation, self._pass_count)

    async def async_start(self) -> None:
        """Load saved data and make the first prediction.

        With saved data, passes are shown at once and any download happens in
        the background, so a slow or missing internet connection does not
        delay startup.
        """
        await self.orbital_data.async_load()
        await self.transponder_data.async_load()
        saved = self.orbital_data.elements
        if not any(item in saved for item in self.tracked):
            await self.async_config_entry_first_refresh()
            return
        self.async_set_updated_data(await self._async_predict())
        self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), f"{DOMAIN} first download"
        )

    async def _async_update_data(self) -> Prediction:
        """Download if due, then predict. Missing data is not a failure."""
        await self.orbital_data.async_refresh(self.tracked, dt_util.utcnow())
        if self._has_radios:
            try:
                await self.transponder_data.async_refresh(
                    self.tracked, dt_util.utcnow()
                )
            except Exception:
                _LOGGER.exception("Updating transponders failed")
        prediction = await self._async_predict()
        self._sync_issues(prediction)
        return prediction

    async def _async_predict(self) -> Prediction:
        """Predict passes from the current elements in the executor."""
        elements = self.orbital_data.elements
        tracked = [elements[item] for item in self.tracked if item in elements]
        now = dt_util.utcnow()
        return await self.hass.async_add_executor_job(
            predict, tracked, self._station, now, now + LOOK_AHEAD
        )

    @callback
    def _async_refresh_finished(self) -> None:
        """Set the timer for the new passes."""
        self._schedule_boundary()

    @callback
    def _schedule_boundary(self) -> None:
        """Wake up at the next AOS or LOS, when the pass list changes."""
        self._unschedule_boundary()
        if self.data is None:
            return
        now = dt_util.utcnow()
        moments = [
            moment
            for item in list_passes(self.data.passes, now, self.min_elevation, None)
            for moment in (item.aos, item.los)
            if moment > now
        ]
        if moments:
            self._cancel_boundary = async_track_point_in_utc_time(
                self.hass, self._handle_boundary, min(moments)
            )

    @callback
    def _unschedule_boundary(self) -> None:
        """Cancel the AOS or LOS timer."""
        if self._cancel_boundary is not None:
            self._cancel_boundary()
            self._cancel_boundary = None

    @callback
    def _handle_boundary(self, _now: datetime) -> None:
        """Refresh the sensors at an AOS or LOS."""
        self._cancel_boundary = None
        self._schedule_boundary()
        self.async_update_listeners()

    @callback
    def _sync_issues(self, prediction: Prediction) -> None:
        """Create repairs for current problems and clear solved ones."""
        oldest_allowed = dt_util.utcnow() - MAX_ELEMENT_AGE
        current: set[str] = set()
        for norad_id in self.tracked:
            item = self.orbital_data.elements.get(norad_id)
            if item is None or norad_id in prediction.unusable:
                problem = "no_data"
            elif item.epoch < oldest_allowed:
                problem = "old_data"
            else:
                continue
            issue_id = f"{problem}_{self.config_entry.entry_id}_{norad_id}"
            current.add(issue_id)
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key=problem,
                translation_placeholders={
                    "satellite": item.name if item else str(norad_id)
                },
            )
        for issue_id in self._issues - current:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        self._issues = current

    async def async_shutdown(self) -> None:
        """Stop the timers and clear the repairs."""
        await super().async_shutdown()
        self._unschedule_boundary()
        for issue_id in self._issues:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        self._issues = set()
