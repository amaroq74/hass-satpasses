"""Choose the target pass and follow it, once a second.

The antenna tracker and the radio controller both follow this core, so they
always work on the same pass.
"""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, TRACK_INTERVAL
from .coordinator import SatPassesConfigEntry, SatPassesCoordinator
from .pointing import Position, aos_position, choose_target, position_at, same_pass
from .predictor import Pass
from .tracker import tracker_store

_LOGGER = logging.getLogger(__name__)

_STORAGE_VERSION = 1


def core_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the store that remembers Target across restarts."""
    return Store(hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}.core")


def _remove_from(items: list[Any], item: Any) -> CALLBACK_TYPE:
    """Return a callback that removes item from items."""

    @callback
    def remove() -> None:
        if item in items:
            items.remove(item)

    return remove


class PassCore:
    """Own the Target choice, the 1 s timer and the target's geometry."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SatPassesConfigEntry,
        coordinator: SatPassesCoordinator,
    ) -> None:
        """Create the core; call async_start to begin."""
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._store = core_store(hass, entry.entry_id)
        self._target: int | None = None
        self._target_pass: Pass | None = None
        self._in_pass = False
        self._target_position: Position | None = None
        self._aos_range_rate: float | None = None
        self._aos_pass: Pass | None = None  # the pass aos_range_rate is for
        self._aos_task: asyncio.Task[None] | None = None
        self._listeners: list[Callable[[], None]] = []
        self._tick_listeners: list[Callable[[datetime], None]] = []
        self._shown: tuple[Any, ...] | None = None
        self._stopped = False
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._position_failed = False
        self._tick_task: asyncio.Task[None] | None = None
        self._tick_again = False

    @property
    def target_satellite(self) -> int | None:
        """Return the chosen satellite, or None for Next pass."""
        if self._target in self._coordinator.tracked:
            return self._target
        return None

    @property
    def target_pass(self) -> Pass | None:
        """Return the pass being followed or waited for."""
        return self._target_pass

    @property
    def in_pass(self) -> bool:
        """Return whether the target pass is in progress."""
        return self._in_pass

    @property
    def target_position(self) -> Position | None:
        """Return the satellite's position during its pass, else its AOS position.

        Before the pass this is the AOS azimuth at 0 degrees elevation, where
        the antenna waits.
        """
        return self._target_position

    @property
    def aos_range_rate(self) -> float | None:
        """Return the range rate in m/s at the target pass's AOS, if known."""
        return self._aos_range_rate

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        """Call update whenever the target, its pass or its position changes."""
        self._listeners.append(update)
        return _remove_from(self._listeners, update)

    @callback
    def async_add_tick_listener(
        self, handle: Callable[[datetime], None]
    ) -> CALLBACK_TYPE:
        """Call handle after every tick, once the geometry is current."""
        self._tick_listeners.append(handle)
        return _remove_from(self._tick_listeners, handle)

    @callback
    def _notify(self) -> None:
        """Call the listeners if anything the entities show has changed."""
        shown = (
            self.target_satellite,
            self._target_pass,
            self._in_pass,
            self._target_position,
        )
        if shown == self._shown:
            return
        self._shown = shown
        for update in list(self._listeners):
            update()

    async def async_start(self) -> None:
        """Load the Target, start the timer and run a first tick."""
        saved = await self._store.async_load()
        if saved is None:
            # Target was kept by the antenna tracker before there was a core.
            legacy = await tracker_store(self._hass, self._entry.entry_id).async_load()
            target = (legacy or {}).get("target")
            self._target = target if isinstance(target, int) else None
            await self._async_save()
        else:
            target = saved.get("target")
            self._target = target if isinstance(target, int) else None
        self._cancel_timer = async_track_time_interval(
            self._hass,
            self._handle_timer,
            TRACK_INTERVAL,
            name=f"{DOMAIN} pass core",
        )
        self.async_request_tick()

    async def async_stop(self) -> None:
        """Stop the timer and the calculations."""
        self._stopped = True
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None
        if self._aos_task is not None and not self._aos_task.done():
            self._aos_task.cancel()

    async def async_set_target(self, norad_id: int | None) -> None:
        """Choose a satellite, or None for Next pass, and remember it."""
        self._target = norad_id
        await self._async_save()
        self.async_request_tick()

    async def _async_save(self) -> None:
        await self._store.async_save({"target": self._target})

    # The timer

    @callback
    def _handle_timer(self, _now: datetime) -> None:
        """Run a tick, unless the previous one is still calculating."""
        self.async_ensure_tick()

    @callback
    def async_request_tick(self) -> None:
        """Run a tick now, or right after the one in progress."""
        if self._stopped:
            return
        if self._tick_task is not None and not self._tick_task.done():
            self._tick_again = True
            return
        self._tick_task = self._entry.async_create_task(
            self._hass, self._async_tick(), f"{DOMAIN} core tick"
        )

    @callback
    def async_ensure_tick(self) -> None:
        """Run a tick now, unless one in progress will soon tell the followers.

        For a follower that has just connected: the tick in progress has not
        reached it yet, and a second one would send the same commands again.
        """
        if self._tick_task is None or self._tick_task.done():
            self.async_request_tick()

    async def _async_tick(self) -> None:
        self._tick_again = True
        while self._tick_again and not self._stopped:
            self._tick_again = False
            await self._async_update()

    async def _async_update(self) -> None:
        """Choose the target, find its position and tell the followers."""
        now = dt_util.utcnow()
        target = self._choose_target(now)
        in_pass = target is not None and target.aos <= now < target.los
        position = None
        if target is not None and in_pass:
            position = await self._async_position(target, now)
        if self._stopped:
            return
        self._target_pass = target
        self._in_pass = in_pass
        if target is not None and not in_pass:
            self._target_position = aos_position(target)
        else:
            self._target_position = position
        self._follow_aos(target)
        for handle in list(self._tick_listeners):
            try:
                handle(now)
            except Exception:  # one follower failing must not stop the others
                _LOGGER.exception("Error following the target pass")
        self._notify()

    def _choose_target(self, now: datetime) -> Pass | None:
        coordinator = self._coordinator
        if coordinator.data is None:
            return None
        current = self._target_pass
        if current is not None and current.aos > now:
            current = None  # only a pass in progress is kept
        return choose_target(
            coordinator.data.passes,
            now,
            coordinator.min_elevation,
            self.target_satellite,
            current,
        )

    async def _async_position(self, target: Pass, now: datetime) -> Position | None:
        """Calculate the position in the executor; None if it cannot be done."""
        elements = self._coordinator.elements_for(target.norad_id)
        if elements is None:
            self._no_position(target, "no orbital data")
            return None
        try:
            position = await self._hass.async_add_executor_job(
                position_at, elements, self._coordinator.station, now
            )
        except Exception as err:  # noqa: BLE001 - the timer must keep running
            self._no_position(target, err)
            return None
        if position is None:
            self._no_position(target, "unusable orbital data")
            return None
        self._position_failed = False
        return position

    @callback
    def _no_position(self, target: Pass, reason: object) -> None:
        """Log the first failure to calculate a position, until one works."""
        if not self._position_failed:
            _LOGGER.warning(
                "Cannot calculate the position of %s: %s", target.satellite, reason
            )
        self._position_failed = True

    # The range rate at AOS

    @callback
    def _follow_aos(self, target: Pass | None) -> None:
        """Calculate the AOS range rate once per pass, and when its AOS moves.

        The calculation runs in its own task so that it never delays a tick.
        """
        current = self._aos_pass
        if target is None:
            self._cancel_aos()
            self._aos_pass = None
            self._aos_range_rate = None
            return
        if (
            current is not None
            and same_pass(current, target)
            and current.aos == target.aos
        ):
            return
        if current is None or not same_pass(current, target):
            self._aos_range_rate = None  # a shifted AOS keeps the old value
        self._cancel_aos()
        self._aos_pass = target
        self._aos_task = self._entry.async_create_task(
            self._hass, self._async_aos_range_rate(target), f"{DOMAIN} AOS range rate"
        )

    @callback
    def _cancel_aos(self) -> None:
        if self._aos_task is not None and not self._aos_task.done():
            self._aos_task.cancel()
        self._aos_task = None

    async def _async_aos_range_rate(self, target: Pass) -> None:
        elements = self._coordinator.elements_for(target.norad_id)
        position = None
        if elements is not None:
            try:
                position = await self._hass.async_add_executor_job(
                    position_at, elements, self._coordinator.station, target.aos
                )
            except Exception as err:  # noqa: BLE001 - None means unknown
                _LOGGER.debug(
                    "Cannot calculate the range rate of %s at AOS: %s",
                    target.satellite,
                    err,
                )
        if self._aos_pass is target:
            self._aos_range_rate = None if position is None else position.range_rate
