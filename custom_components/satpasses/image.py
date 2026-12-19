"""The Sky plot: the followed pass, the satellite and the antenna on one picture."""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import SatPassesConfigEntry
from .core import PassCore
from .entity import CoreEntity
from .predictor import Pass
from .skyplot import Point, pass_track, render

_LOGGER = logging.getLogger(__name__)

MIN_INTERVAL = timedelta(seconds=2)  # between redraws
_DECIMALS = 1  # a move smaller than this, in degrees, is not redrawn

type _PassKey = tuple[int, datetime, datetime]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SatPassesConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the Sky plot to stations that follow a Target."""
    if (core := entry.runtime_data.core) is not None:
        async_add_entities([SkyPlotImage(hass, entry, core)])


def _pass_key(target: Pass | None) -> _PassKey | None:
    """Return what identifies a pass's track: the satellite, its AOS and LOS."""
    if target is None:
        return None
    return target.norad_id, target.aos, target.los


def _rounded(point: Point | None) -> Point | None:
    if point is None:
        return None
    return round(point[0], _DECIMALS), round(point[1], _DECIMALS)


class SkyPlotImage(CoreEntity, ImageEntity):
    """Draws the followed pass's track, the satellite and the antenna as SVG."""

    _attr_translation_key = "sky_plot"
    _attr_content_type = "image/svg+xml"

    def __init__(
        self, hass: HomeAssistant, entry: SatPassesConfigEntry, core: PassCore
    ) -> None:
        """Follow the core, and the tracker if the station has one."""
        CoreEntity.__init__(self, entry, core)
        ImageEntity.__init__(self, hass)
        self._entry = entry
        self._tracker = entry.runtime_data.tracker
        self._track: list[Point] = []
        self._track_key: _PassKey | None = None  # the pass self._track is for
        self._track_task: asyncio.Task[None] | None = None
        self._drawn: tuple[Any, ...] | None = None
        self._drawn_at: datetime | None = None

    async def async_added_to_hass(self) -> None:
        """Check for changes every tick, and whenever the antenna moves."""
        core = self._core
        self.async_on_remove(core.async_add_tick_listener(self._handle_tick))
        self.async_on_remove(core.async_add_listener(self._handle_update))
        if self._tracker is not None:
            self.async_on_remove(self._tracker.async_add_listener(self._handle_update))
        self.async_on_remove(self._cancel_track)
        self._handle_update()

    @callback
    def _handle_tick(self, _now: datetime) -> None:
        self._handle_update()

    @callback
    def _handle_update(self) -> None:
        """Redraw when something shown moved, at most once every MIN_INTERVAL."""
        self._follow_track()
        shown = self._shown_now()
        if shown == self._drawn:
            return
        now = dt_util.utcnow()
        if self._drawn_at is not None and now - self._drawn_at < MIN_INTERVAL:
            return  # the next tick draws it
        self._drawn = shown
        self._drawn_at = now
        self._attr_image_last_updated = now
        self.async_write_ha_state()

    def _shown_now(self) -> tuple[Any, ...]:
        return (
            _pass_key(self._core.target_pass),
            self._track_key,
            _rounded(self._satellite()),
            _rounded(self._antenna()),
        )

    def _satellite(self) -> Point | None:
        core = self._core
        position = core.target_position
        if not core.in_pass or position is None:
            return None  # before AOS the core gives the antenna's AOS point
        return position.azimuth, position.elevation

    def _antenna(self) -> Point | None:
        if self._tracker is None:
            return None
        return self._tracker.antenna_position

    # The track

    @callback
    def _follow_track(self) -> None:
        """Calculate the track once per pass, and again when its AOS or LOS moves."""
        target = self._core.target_pass
        key = _pass_key(target)
        if key == self._track_key:
            return
        if self._track_task is not None and not self._track_task.done():
            if self._track_task.get_name() == repr(key):
                return  # already calculating it
            self._track_task.cancel()
        self._track_task = None
        if target is None:
            self._track = []
            self._track_key = None
            return
        self._track_task = self._entry.async_create_background_task(
            self.hass, self._async_track(target, key), repr(key)
        )

    async def _async_track(self, target: Pass, key: _PassKey) -> None:
        coordinator = self._entry.runtime_data
        elements = coordinator.elements_for(target.norad_id)
        track: list[Point] = []
        if elements is not None:
            try:
                track = await self.hass.async_add_executor_job(
                    pass_track, elements, coordinator.station, target
                )
            except Exception as err:  # noqa: BLE001 - the plot just has no track
                _LOGGER.debug("Cannot calculate the track of %s: %s", target, err)
        if _pass_key(self._core.target_pass) != key:
            return
        self._track = track
        self._track_key = key
        self._handle_update()

    @callback
    def _cancel_track(self) -> None:
        if self._track_task is not None and not self._track_task.done():
            self._track_task.cancel()
        self._track_task = None

    # The picture

    async def async_image(self) -> bytes | None:
        """Return the plot as drawn now."""
        target = self._core.target_pass
        track = self._track if self._track_key == _pass_key(target) else []
        title = subtitle = None
        if target is not None:
            title = target.satellite
            aos = dt_util.as_local(target.aos).strftime("%H:%M")
            los = dt_util.as_local(target.los).strftime("%H:%M")
            subtitle = f"AOS {aos} · LOS {los} · max {target.max_elevation:.0f}°"
        svg = render(track, self._satellite(), self._antenna(), title, subtitle)
        return svg.encode()
