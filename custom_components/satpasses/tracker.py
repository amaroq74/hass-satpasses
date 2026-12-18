"""Point the rotator at the core's target pass, once a second."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.storage import Store

from .const import (
    COMMAND_TIMEOUT,
    DOMAIN,
    READBACK_IDLE,
    RECONNECT_MAX,
    RECONNECT_MIN,
)
from .coordinator import SatPassesConfigEntry
from .pointing import (
    Position,
    rotator_azimuth,
    rotator_elevation,
    same_pass,
)
from .predictor import Pass
from .rotctld import (
    RotctldClient,
    RotctldConnectionError,
    RotctldError,
    RotctldReplyError,
    RotctldReportError,
)

if TYPE_CHECKING:
    from .core import PassCore

_LOGGER = logging.getLogger(__name__)

_STORAGE_VERSION = 1
_AOS_MOVED = 1.0  # degrees of AOS azimuth change that make it worth resending

# A command for the background task: ("P", azimuth, elevation) or ("p",).
type _Command = tuple[str, float, float] | tuple[str]


class TrackingState(StrEnum):
    """What the tracker is doing."""

    OFF = "off"
    IDLE = "idle"
    WAITING = "waiting"
    TRACKING = "tracking"
    DISCONNECTED = "disconnected"


def tracker_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the store that remembers Auto track across restarts.

    Before the pass core it also held Target, which the core takes over.
    """
    return Store(hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}.tracker")


def _azimuth_change(a: float, b: float) -> float:
    """Return the smallest angle between two azimuths."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


class AntennaTracker:
    """Send the core's target position to a rotctld server.

    The connection is held only while Auto track is on, because the server
    accepts a single client.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SatPassesConfigEntry,
        core: PassCore,
        host: str,
        port: int,
    ) -> None:
        """Create the tracker; call async_start to begin."""
        self._hass = hass
        self._entry = entry
        self._core = core
        self._address = f"{host}:{port}"
        self._client = RotctldClient(host, port, COMMAND_TIMEOUT)
        self._store = tracker_store(hass, entry.entry_id)
        self._enabled = False
        self._antenna_position: tuple[float, float] | None = None
        self._listeners: list[Callable[[], None]] = []
        self._stopped = False
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._cancel_retry: CALLBACK_TYPE | None = None
        self._retry_delay = RECONNECT_MIN
        self._failing = False
        self._rejecting = False
        self._shown: tuple[Any, ...] | None = None
        self._connect_task: asyncio.Task[None] | None = None
        self._command_task: asyncio.Task[None] | None = None
        self._sent_aos: Pass | None = None
        self._last_readback: datetime | None = None

    @property
    def core(self) -> PassCore:
        """Return the core whose target pass the tracker follows."""
        return self._core

    @property
    def enabled(self) -> bool:
        """Return whether Auto track is on."""
        return self._enabled

    @property
    def connected(self) -> bool:
        """Return whether the connection to the server is open."""
        return self._client.connected

    @property
    def state(self) -> TrackingState:
        """Return what the tracker is doing."""
        if not self._enabled:
            return TrackingState.OFF
        if not self.connected:
            return TrackingState.DISCONNECTED
        if self._core.target_pass is None:
            return TrackingState.IDLE
        if self._core.in_pass:
            return TrackingState.TRACKING
        return TrackingState.WAITING

    @property
    def antenna_position(self) -> tuple[float, float] | None:
        """Return the last azimuth and elevation read back from the server."""
        return self._antenna_position if self.connected else None

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        """Call update whenever the tracker's state may have changed."""
        self._listeners.append(update)

        @callback
        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    @callback
    def _notify(self) -> None:
        """Call the listeners if anything the entities show has changed."""
        core = self._core
        shown = (
            self.state,
            core.target_satellite,
            core.target_pass,
            core.target_position,
            self.antenna_position,
            self.connected,
            self._enabled,
        )
        if shown == self._shown:
            return
        self._shown = shown
        for update in list(self._listeners):
            update()

    async def async_start(self) -> None:
        """Follow the core, load the settings and connect if Auto track is on."""
        self._unsubscribe = [
            self._core.async_add_listener(self._notify),
            self._core.async_add_tick_listener(self._handle_tick),
        ]
        saved = await self._store.async_load() or {}
        self._enabled = saved.get("enabled") is True
        if self._enabled:
            self._start_connect()

    async def async_stop(self) -> None:
        """Stop following the core and close the connection, waiting for it."""
        self._stopped = True
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe = []
        await self._async_disconnect()

    async def async_set_enabled(self, enabled: bool) -> None:
        """Turn Auto track on or off and remember it."""
        self._enabled = enabled
        await self._async_save()
        if enabled:
            self._start_connect()
        else:
            await self._async_disconnect()
        self._notify()

    async def async_stop_rotator(self) -> None:
        """Send S and turn Auto track off.

        Auto track is off even if the server cannot be reached or rejects
        the command; then HomeAssistantError is raised.
        """
        self._enabled = False
        self._cancel_reconnect()
        await self._async_save()
        if self._connect_task is not None and not self._connect_task.done():
            self._connect_task.cancel()
            await asyncio.wait([self._connect_task])
        if self._command_task is not None and not self._command_task.done():
            # Let it finish rather than drop the connection mid-command.
            await asyncio.wait([self._command_task])
        try:
            if not self._client.connected:
                await self._client.connect()
            await self._client.stop()
        except RotctldError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="stop_failed",
                translation_placeholders={"address": self._address, "error": str(err)},
            ) from err
        finally:
            await self._async_disconnect()
            # Auto track may have been turned on again while S was sent; its
            # connect was skipped because this connection was open.
            if self._enabled and not self._stopped:
                self._start_connect()
            self._notify()

    async def _async_save(self) -> None:
        await self._store.async_save({"enabled": self._enabled})

    # Following the core

    @callback
    def _handle_tick(self, now: datetime) -> None:
        """Send what is due for this second; the core's geometry is current."""
        core = self._core
        in_pass = core.in_pass
        self._send(
            now, core.target_pass, in_pass, core.target_position if in_pass else None
        )

    @callback
    def _send(
        self,
        now: datetime,
        target: Pass | None,
        in_pass: bool,
        position: Position | None,
    ) -> None:
        """Start one background task for the commands due, if not busy."""
        if not self._enabled or self._stopped or not self._client.connected:
            return
        if self._client.busy or (
            self._command_task is not None and not self._command_task.done()
        ):
            return  # skip this second rather than queue
        commands: list[_Command] = []
        aos: Pass | None = None
        if in_pass:
            if position is not None:
                commands.append(
                    (
                        "P",
                        rotator_azimuth(position.azimuth),
                        rotator_elevation(position.elevation),
                    )
                )
            commands.append(("p",))
        else:
            if target is not None and self._aos_due(target):
                aos = target
                commands.append(("P", rotator_azimuth(target.aos_azimuth), 0.0))
            if (
                self._last_readback is None
                or now - self._last_readback >= READBACK_IDLE
            ):
                commands.append(("p",))
        if not commands:
            return
        if ("p",) in commands:
            self._last_readback = now
        self._command_task = self._entry.async_create_background_task(
            self._hass, self._async_send(commands, aos), f"{DOMAIN} rotator command"
        )

    def _aos_due(self, target: Pass) -> bool:
        sent = self._sent_aos
        return (
            sent is None
            or not same_pass(sent, target)
            or _azimuth_change(sent.aos_azimuth, target.aos_azimuth) >= _AOS_MOVED
        )

    async def _async_send(self, commands: list[_Command], aos: Pass | None) -> None:
        """Send the commands; aos is the pass whose AOS azimuth is among them."""
        rejected = False
        try:
            for command in commands:
                try:
                    if command[0] == "P":
                        _, azimuth, elevation = command
                        await self._client.set_position(azimuth, elevation)
                        if aos is not None:
                            self._sent_aos = aos  # only once it is accepted
                            aos = None
                    else:
                        self._antenna_position = await self._client.get_position()
                except (RotctldReportError, RotctldReplyError) as err:
                    rejected = True
                    self._command_rejected(command[0], err)
        except RotctldConnectionError as err:
            self._connection_lost(err)
        else:
            self._connection_works()
            if not rejected and self._rejecting:
                self._rejecting = False
                _LOGGER.info("The rotator at %s accepted commands again", self._address)
        self._notify()

    @callback
    def _command_rejected(self, command: str, err: RotctldError) -> None:
        """Log the first rejected command, until all are accepted again."""
        if not self._rejecting:
            self._rejecting = True
            _LOGGER.warning(
                "The rotator at %s did not accept %s: %s", self._address, command, err
            )
        else:
            _LOGGER.debug(
                "The rotator at %s still did not accept %s: %s",
                self._address,
                command,
                err,
            )

    # The connection

    @callback
    def _start_connect(self) -> None:
        if self._stopped or self._client.connected or self._cancel_retry is not None:
            return
        if self._connect_task is not None and not self._connect_task.done():
            return
        self._connect_task = self._entry.async_create_background_task(
            self._hass, self._async_connect(), f"{DOMAIN} rotator connect"
        )

    async def _async_connect(self) -> None:
        try:
            await self._client.connect()
        except RotctldConnectionError as err:
            self._connection_lost(err)
            return
        if not self._enabled or self._stopped:
            await self._client.close()
            return
        # Resend the AOS azimuth and read back at once after every connect.
        self._sent_aos = None
        self._last_readback = None
        self._notify()
        self._core.async_request_tick()

    @callback
    def _connection_works(self) -> None:
        """Note that the server answered."""
        self._retry_delay = RECONNECT_MIN
        if self._failing:
            self._failing = False
            _LOGGER.info("The rotator at %s reconnected", self._address)

    @callback
    def _connection_lost(self, err: RotctldConnectionError) -> None:
        """Log the first failure and retry later, backing off."""
        if not self._enabled or self._stopped:
            return
        if not self._failing:
            self._failing = True
            _LOGGER.warning(
                "Cannot reach the rotator at %s, retrying: %s", self._address, err
            )
        else:
            _LOGGER.debug(
                "The rotator at %s is still unreachable: %s", self._address, err
            )
        self._antenna_position = None
        delay = self._retry_delay
        self._retry_delay = min(delay * 2, RECONNECT_MAX)
        self._cancel_reconnect()
        self._cancel_retry = async_call_later(self._hass, delay, self._handle_retry)
        self._notify()

    @callback
    def _handle_retry(self, _now: datetime) -> None:
        self._cancel_retry = None
        if self._enabled:
            self._start_connect()

    @callback
    def _cancel_reconnect(self) -> None:
        if self._cancel_retry is not None:
            self._cancel_retry()
            self._cancel_retry = None

    async def _async_disconnect(self) -> None:
        """Cancel connection work and close the connection, waiting for it."""
        self._cancel_reconnect()
        tasks = [
            task
            for task in (self._connect_task, self._command_task)
            if task is not None and not task.done()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.wait(tasks)
        await self._client.close()
        self._antenna_position = None
        self._failing = False
        self._retry_delay = RECONNECT_MIN
