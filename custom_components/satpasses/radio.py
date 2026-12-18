"""Tune the RX and TX radios through the core's target pass, once a second.

Home Assistant holds a passband position and an uplink offset per
transponder, at the satellite, and sends each radio its frequency with the
Doppler shift. Each radio's dial is read before it is set, and read back
after: a dial that differs from that read-back (its baseline) by more than
DIAL_TOLERANCE was turned by the owner, and moves the position or offset.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.storage import Store

from .connection import ServerConnection
from .const import COMMAND_TIMEOUT, DOMAIN, RadioSettings
from .coordinator import SatPassesConfigEntry
from .hamlib import (
    HamlibConnectionError,
    HamlibReplyError,
    HamlibReportError,
    RigctldClient,
)
from .pointing import same_pass
from .predictor import Pass
from .transponders import Transponder, default_transponder, tone_from_description
from .tuning import (
    DIAL_TOLERANCE,
    Tuning,
    after_rx_dial,
    after_tx_dial,
    clamp,
    downlink_at,
    downlink_from_rx,
    position_limit,
    rx_dial,
    tx_dial,
    uplink_at,
    uplink_from_tx,
)

if TYPE_CHECKING:
    from .core import PassCore

_LOGGER = logging.getLogger(__name__)

_STORAGE_VERSION = 1
_DIAL_SAVE_DELAY = 10  # seconds; the dial may still be turning
_MODES = frozenset({"USB", "LSB", "CW", "FM", "AM"})  # the modes sent to a radio


class RadioState(StrEnum):
    """What the radio controller is doing."""

    OFF = "off"
    IDLE = "idle"
    WAITING = "waiting"
    TRACKING = "tracking"
    DISCONNECTED = "disconnected"


def radio_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the store that remembers Radio control, link and tuning."""
    return Store(hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}.radio")


@dataclass(frozen=True, slots=True)
class _Pretune:
    """What a radio was tuned for between passes."""

    target: Pass
    uuid: str
    tuning: Tuning
    tone: float | None

    def covers(self, other: _Pretune | None) -> bool:
        """Return whether other is the same tune; a re-predicted pass is the same."""
        return (
            other is not None
            and same_pass(self.target, other.target)
            and self.uuid == other.uuid
            and self.tuning == other.tuning
            and self.tone == other.tone
        )


@dataclass(slots=True)
class _Radio:
    """One radio: its connection and what Home Assistant knows of its dial."""

    name: str  # "RX" or "TX"
    client: RigctldClient
    connection: ServerConnection
    baseline: int | None = None  # the dial as read right after our F
    rate: float = 0.0  # the range rate the baseline was tuned for
    fresh: bool = True  # take only a new baseline on the next tick
    sent: int | None = None  # the last frequency sent
    pretuned: _Pretune | None = None  # what the between-pass tune was for
    configured: tuple[str, str | None] | None = None  # transponder, mode sent
    toned: tuple[str, float | None] | None = None  # transponder, tone sent


@dataclass(frozen=True, slots=True)
class _Plan:
    """What one tick's task does; decided when the tick starts."""

    transponder: Transponder | None  # None: only the signal is sent
    rate: float
    read_rx: bool
    read_tx: bool
    pretune: _Pretune | None  # None during a pass
    signals: tuple[tuple[Literal["AOS", "LOS"], Pass | None], ...] = ()


class RadioController:
    """Tune a receiver and a transmitter, each behind a rigctld server.

    Each radio is connected only while Radio control is on.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SatPassesConfigEntry,
        core: PassCore,
        settings: RadioSettings,
    ) -> None:
        """Create the controller; call async_start to begin."""
        self._hass = hass
        self._entry = entry
        self._core = core
        self._settings = settings
        self._coordinator = entry.runtime_data
        self._store = radio_store(hass, entry.entry_id)
        self._enabled = False
        self._linked = True
        self._chosen: dict[str, str] = {}
        self._memory: dict[str, dict[str, Any]] = {}
        self._dirty = False  # a delayed save is pending
        self._rx = self._radio("RX", settings.rx_host, settings.rx_port)
        self._tx = self._radio("TX", settings.tx_host, settings.tx_port)
        self._listeners: list[Callable[[], None]] = []
        self._shown: tuple[Any, ...] | None = None
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._stopped = False
        self._task: asyncio.Task[None] | None = None
        self._following: Pass | None = None  # the pass in progress last tick
        self._rejecting: set[str] = set()
        self._delivered: Pass | None = None  # the pass RX was sent AOS for
        self._switching = asyncio.Lock()  # one turn on, turn off or stop at a time

    def _radio(self, name: str, host: str, port: int) -> _Radio:
        client = RigctldClient(host, port, COMMAND_TIMEOUT)
        label = f"{name} radio at {host}:{port}"
        connection = ServerConnection(
            self._hass, self._entry, client, label, self._connection_changed
        )
        return _Radio(name, client, connection)

    # What the entities show

    @property
    def enabled(self) -> bool:
        """Return whether Radio control is on."""
        return self._enabled

    @property
    def linked(self) -> bool:
        """Return whether the TX follows the RX."""
        return self._linked

    @property
    def rx_connected(self) -> bool:
        """Return whether the RX radio's connection is open."""
        return self._rx.client.connected

    @property
    def tx_connected(self) -> bool:
        """Return whether the TX radio's connection is open."""
        return self._tx.client.connected

    @property
    def state(self) -> RadioState:
        """Return what the controller is doing."""
        if not self._enabled:
            return RadioState.OFF
        if not self.rx_connected or not self.tx_connected:
            return RadioState.DISCONNECTED
        if self._core.target_pass is None or self.transponder is None:
            return RadioState.IDLE
        if self._core.in_pass:
            return RadioState.TRACKING
        return RadioState.WAITING

    @property
    def satellite(self) -> int | None:
        """Return the satellite being tuned for: the target pass's, else Target."""
        target = self._core.target_pass
        if target is not None:
            return target.norad_id
        return self._core.target_satellite

    @property
    def transponders(self) -> list[Transponder]:
        """Return the satellite's transponders."""
        satellite = self.satellite
        if satellite is None:
            return []
        return self._coordinator.transponders_for(satellite)

    @property
    def transponder(self) -> Transponder | None:
        """Return the chosen transponder, else the default one."""
        satellite = self.satellite
        if satellite is None:
            return None
        items = self._coordinator.transponders_for(satellite)
        chosen = self._chosen.get(str(satellite))
        for item in items:
            if item.uuid == chosen:
                return item
        return default_transponder(items)

    @property
    def tuning(self) -> Tuning | None:
        """Return the current transponder's position and offset."""
        t = self.transponder
        return None if t is None else self._tuning_for(t)

    @property
    def tone(self) -> float | None:
        """Return the current transponder's CTCSS tone."""
        t = self.transponder
        return None if t is None else self._memory_for(t)["tone"]

    @property
    def position_limit(self) -> float:
        """Return how far the passband position may move either way."""
        t = self.transponder
        return 0.0 if t is None else float(position_limit(t))

    @property
    def downlink_hz(self) -> float | None:
        """Return the downlink at the satellite."""
        t = self.transponder
        return None if t is None else downlink_at(t, self._tuning_for(t))

    @property
    def uplink_hz(self) -> float | None:
        """Return the uplink at the satellite; None without an uplink."""
        t = self.transponder
        return None if t is None else uplink_at(t, self._tuning_for(t))

    @property
    def rx_hz(self) -> int | None:
        """Return the frequency last sent to the RX radio."""
        return self._rx.sent

    @property
    def tx_hz(self) -> int | None:
        """Return the frequency last sent to the TX radio."""
        return self._tx.sent

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        """Call update whenever what the entities show may have changed."""
        self._listeners.append(update)

        @callback
        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    @callback
    def _notify(self) -> None:
        """Call the listeners if anything the entities show has changed."""
        shown = (
            self.state,
            self._enabled,
            self._linked,
            self.rx_connected,
            self.tx_connected,
            self.satellite,
            tuple(self.transponders),
            self.transponder,
            self.tuning,
            self.tone,
            self.rx_hz,
            self.tx_hz,
        )
        if shown == self._shown:
            return
        self._shown = shown
        for update in list(self._listeners):
            update()

    # Lifecycle

    async def async_start(self) -> None:
        """Load the settings, follow the core and connect if Radio control is on."""
        self._load(await self._store.async_load())
        self._unsubscribe = [
            self._core.async_add_listener(self._notify),
            self._core.async_add_tick_listener(self._handle_tick),
            self._coordinator.async_add_listener(self._notify),
        ]
        if self._enabled:
            self._connect()

    async def async_stop(self) -> None:
        """Stop following the core, end a pass with LOS, close and save.

        The LOS is bounded by the command timeouts, like turning off.
        """
        self._stopped = True
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe = []
        async with self._switching:
            await self._async_disconnect(signal_los=True)
        if self._dirty:
            # Replaces the delayed save, so a reloaded station loads it.
            await self._async_save()

    def _load(self, saved: Any) -> None:
        if not isinstance(saved, dict):
            return
        self._enabled = saved.get("enabled") is True
        self._linked = saved.get("linked") is not False
        chosen = saved.get("chosen")
        if isinstance(chosen, dict):
            self._chosen = {
                str(key): value
                for key, value in chosen.items()
                if isinstance(value, str)
            }
        memory = saved.get("memory")
        if isinstance(memory, dict):
            for uuid, item in memory.items():
                if not isinstance(item, dict):
                    continue
                position = item.get("position")
                offset = item.get("offset")
                tone = item.get("tone")
                if not _is_number(position) or not _is_number(offset):
                    continue
                self._memory[str(uuid)] = {
                    "position": float(position),
                    "offset": float(offset),
                    "tone": float(tone) if _is_number(tone) else None,
                }

    def _data(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "linked": self._linked,
            "chosen": dict(self._chosen),
            "memory": {uuid: dict(item) for uuid, item in self._memory.items()},
        }

    async def _async_save(self) -> None:
        """Save now; this also replaces a pending delayed save."""
        self._dirty = False
        await self._store.async_save(self._data())

    @callback
    def _delay_save(self) -> None:
        self._dirty = True
        self._store.async_delay_save(self._data, _DIAL_SAVE_DELAY)

    # User actions

    async def async_set_enabled(self, on: bool) -> None:
        """Turn Radio control on or off and remember it.

        One change finishes before the next starts, so a turn on cannot
        land in the middle of a turn off's disconnect and be undone by it.
        """
        async with self._switching:
            self._enabled = on
            await self._async_save()
            if not on:
                await self._async_disconnect(signal_los=True)
            if self._enabled:
                self._connect()
            self._notify()

    async def async_set_linked(self, on: bool) -> None:
        """Link or de-link the TX from the RX and remember it."""
        self._linked = on
        await self._async_save()
        self._notify()

    async def async_set_transponder(self, uuid: str) -> None:
        """Choose the satellite's transponder and remember it."""
        satellite = self.satellite
        if satellite is None or not any(t.uuid == uuid for t in self.transponders):
            raise ValueError(f"unknown transponder {uuid!r}")
        self._chosen[str(satellite)] = uuid
        self._mark_fresh()
        await self._async_save()
        self._notify()

    async def async_set_position(self, hz: float) -> None:
        """Set the passband position; it is sent on the next second."""
        t = self.transponder
        if t is None:
            return
        await self._async_set_tuning(t, Tuning(hz, self._tuning_for(t).offset))

    async def async_set_offset(self, hz: float) -> None:
        """Set the uplink offset; it is sent on the next second."""
        t = self.transponder
        if t is None:
            return
        await self._async_set_tuning(t, Tuning(self._tuning_for(t).position, hz))

    async def async_reset_position(self) -> None:
        """Move to the middle of the passband."""
        await self.async_set_position(0)

    async def async_reset_offset(self) -> None:
        """Set the uplink offset to the station's default."""
        await self.async_set_offset(self._settings.default_offset)

    async def async_set_tone(self, tone: float | None) -> None:
        """Set the current transponder's CTCSS tone, or None for no tone."""
        t = self.transponder
        if t is None:
            return
        self._memory[t.uuid] = {**self._memory_for(t), "tone": tone}
        await self._async_save()
        self._notify()

    async def _async_set_tuning(self, t: Transponder, tuning: Tuning) -> None:
        self._remember(t, clamp(t, tuning))
        self._mark_fresh()
        await self._async_save()
        self._notify()

    # Memory

    def _memory_for(self, t: Transponder) -> dict[str, Any]:
        """Return the transponder's saved tuning, or the starting values."""
        saved = self._memory.get(t.uuid)
        if saved is not None:
            return saved
        return {
            "position": 0.0,
            "offset": float(self._settings.default_offset),
            "tone": tone_from_description(t.description),
        }

    def _tuning_for(self, t: Transponder) -> Tuning:
        saved = self._memory_for(t)
        return clamp(t, Tuning(saved["position"], saved["offset"]))

    def _remember(self, t: Transponder, tuning: Tuning) -> None:
        self._memory[t.uuid] = {
            **self._memory_for(t),
            "position": tuning.position,
            "offset": tuning.offset,
        }

    @callback
    def _mark_fresh(self) -> None:
        """Take only a new baseline on the next tick, without reading dials."""
        self._rx.fresh = True
        self._tx.fresh = True

    # Following the core

    @callback
    def _handle_tick(self, _now: datetime) -> None:
        """Start this second's tuning task, unless the last one is running."""
        core = self._core
        target = core.target_pass
        in_pass = target is not None and core.in_pass
        if in_pass and (
            self._following is None or not same_pass(self._following, target)
        ):
            self._mark_fresh()  # the saved spot wins at the start of a pass
        self._following = target if in_pass else None
        for radio in (self._rx, self._tx):
            if radio.connection.take_reconnected():
                radio.fresh = True
                radio.pretuned = None
                radio.configured = None
                radio.toned = None
        if not self._enabled or self._stopped:
            return
        if self._task is not None and not self._task.done():
            return  # skip this second rather than queue
        plan = self._tuning_plan(target, in_pass)
        signals = self._signals_due()
        if plan is None:
            if not signals:
                return
            plan = _Plan(None, 0.0, False, False, None, signals)
        else:
            plan = replace(plan, signals=signals)
            self._rx.fresh = False
            self._tx.fresh = False
        # Not tied to the entry: unload would cancel it at once, dropping the
        # RX connection before async_stop can send LOS. async_stop ends it.
        self._task = self._hass.async_create_background_task(
            self._async_tune(plan), f"{DOMAIN} radio tuning"
        )

    def _tuning_plan(self, target: Pass | None, in_pass: bool) -> _Plan | None:
        """Return this second's tuning, or None if there is nothing to send."""
        core = self._core
        t = self.transponder
        if target is None or t is None:
            return None
        if in_pass:
            position = core.target_position
            if position is None:
                return None
            rate = position.range_rate
            pretune = None
        else:
            if core.aos_range_rate is None:
                return None  # not known yet for a new target pass
            rate = core.aos_range_rate
            pretune = _Pretune(target, t.uuid, self._tuning_for(t), self.tone)
            if pretune.covers(self._rx.pretuned) and pretune.covers(self._tx.pretuned):
                return None
        return _Plan(
            transponder=t,
            rate=rate,
            read_rx=in_pass and self._dial_readable(self._rx),
            read_tx=in_pass and not self._linked and self._dial_readable(self._tx),
            pretune=pretune,
        )

    def _signals_due(self) -> tuple[tuple[Literal["AOS", "LOS"], Pass | None], ...]:
        """Return the signals the RX radio is owed: LOS for a pass left, AOS for one."""
        if not self._settings.signal_aos_los or not self._rx.client.connected:
            return ()  # still owed once the RX radio is connected
        following = self._following
        delivered = self._delivered
        due: list[tuple[Literal["AOS", "LOS"], Pass | None]] = []
        if delivered is not None and (
            following is None or not same_pass(delivered, following)
        ):
            due.append(("LOS", None))
            delivered = None
        if following is not None and delivered is None:
            due.append(("AOS", following))
        return tuple(due)

    @staticmethod
    def _dial_readable(radio: _Radio) -> bool:
        return not radio.fresh and radio.baseline is not None

    async def _async_tune(self, plan: _Plan) -> None:
        """Tune RX, then TX; one radio failing never skips the other."""
        for radio, read in ((self._rx, plan.read_rx), (self._tx, plan.read_tx)):
            if not radio.client.connected:
                continue
            signals = plan.signals if radio is self._rx else ()
            tune = plan.transponder is not None and not (
                plan.pretune is not None and plan.pretune.covers(radio.pretuned)
            )
            if not signals and not tune:
                continue
            try:
                await self._async_signals(signals)
                if tune:
                    await self._async_tune_radio(radio, plan, read)
            except HamlibConnectionError as err:
                radio.baseline = None
                radio.connection.lost(err)
            else:
                radio.connection.works()
        self._notify()

    async def _async_tune_radio(self, radio: _Radio, plan: _Plan, read: bool) -> None:
        t = plan.transponder
        assert t is not None
        if read:
            dial = await self._async_get(radio)
            baseline = radio.baseline
            if (
                dial is not None
                and baseline is not None
                and abs(dial - baseline) > DIAL_TOLERANCE
                and not radio.fresh  # nothing changed while reading
                and self.transponder == t
            ):
                self._dial_turned(radio, t, dial)
        tuning = self._tuning_for(t)
        if radio is self._rx:
            hz = rx_dial(downlink_at(t, tuning), plan.rate)
        else:
            uplink = uplink_at(t, tuning)
            if uplink is None:  # a downlink-only transponder: nothing to send
                radio.sent = None
                radio.configured = None
                radio.pretuned = plan.pretune
                return
            hz = tx_dial(uplink, plan.rate)
        await self._async_configure(radio, t)
        if not await self._async_set(radio, hz):
            return  # the radio did not move, so its baseline still holds
        radio.sent = hz
        radio.rate = plan.rate
        radio.pretuned = plan.pretune
        radio.baseline = await self._async_get(radio)

    async def _async_configure(self, radio: _Radio, t: Transponder) -> None:
        """Send the mode, and to the TX the tone, when they are not yet sent."""
        mode = t.downlink_mode if radio is self._rx else t.uplink_mode
        mode = mode if mode in _MODES else None
        if radio.configured != (t.uuid, mode):
            radio.configured = (t.uuid, mode)
            if mode is not None:
                await self._async_report(radio, "M", radio.client.set_mode(mode))
                radio.fresh = True  # the radio may have moved its dial
        if radio is self._tx:
            tone = self._memory_for(t)["tone"]
            # Sent once per connection and transponder even when None, so a
            # radio left with tone encoding on has it turned off.
            if radio.toned != (t.uuid, tone):
                radio.toned = (t.uuid, tone)
                await self._async_report(radio, "C", radio.client.set_tone(tone))

    async def _async_signals(
        self, signals: tuple[tuple[Literal["AOS", "LOS"], Pass | None], ...]
    ) -> None:
        """Send the RX radio its signals; one it answered, even by refusing, is done."""
        for word, target in signals:
            await self._async_report(self._rx, word, self._rx.client.signal(word))
            self._delivered = target

    async def _async_report(self, radio: _Radio, command: str, call: Any) -> None:
        """Await a command that sets something; a rejection is only logged."""
        try:
            await call
        except (HamlibReportError, HamlibReplyError) as err:
            self._rejected(radio, command, err)
        else:
            self._accepted(radio, command)

    @callback
    def _dial_turned(self, radio: _Radio, t: Transponder, dial: int) -> None:
        """Move the position or offset to where the owner turned the dial."""
        tuning = self._tuning_for(t)
        # The dial was read before this second's F, so it still carries the
        # Doppler shift it was last tuned with, not this second's.
        if radio is self._rx:
            downlink = round(downlink_from_rx(dial, radio.rate))
            moved = after_rx_dial(t, tuning, downlink, self._linked)
        else:
            uplink = round(uplink_from_tx(dial, radio.rate))
            moved = after_tx_dial(t, tuning, uplink)
        if moved == tuning:
            return
        _LOGGER.debug("The %s dial moved to %s Hz", radio.name, dial)
        self._remember(t, moved)
        self._delay_save()
        self._notify()

    async def _async_get(self, radio: _Radio) -> int | None:
        """Read the dial; None if the radio would not say."""
        try:
            hz = await radio.client.get_frequency()
        except (HamlibReportError, HamlibReplyError) as err:
            self._rejected(radio, "f", err)
            return None
        self._accepted(radio, "f")
        return hz

    async def _async_set(self, radio: _Radio, hz: int) -> bool:
        """Set the dial; False if the radio rejected it."""
        try:
            await radio.client.set_frequency(hz)
        except (HamlibReportError, HamlibReplyError) as err:
            self._rejected(radio, "F", err)
            return False
        self._accepted(radio, "F")
        return True

    @callback
    def _rejected(self, radio: _Radio, command: str, err: Exception) -> None:
        """Log the first rejection of a command, until it is accepted again."""
        kind = f"{radio.name} {command}"
        if kind not in self._rejecting:
            self._rejecting.add(kind)
            _LOGGER.warning(
                "The %s radio did not accept %s: %s", radio.name, command, err
            )
        else:
            _LOGGER.debug(
                "The %s radio still did not accept %s: %s", radio.name, command, err
            )

    @callback
    def _accepted(self, radio: _Radio, command: str) -> None:
        kind = f"{radio.name} {command}"
        if kind in self._rejecting:
            self._rejecting.discard(kind)
            _LOGGER.info("The %s radio accepted %s again", radio.name, command)

    # The connections

    @callback
    def _connect(self) -> None:
        if self._stopped:
            return
        self._rx.connection.start()
        self._tx.connection.start()

    @callback
    def _connection_changed(self) -> None:
        """Tune at once after a connect; update the entities after a loss."""
        if (
            self._enabled
            and not self._stopped
            and (self._rx.connection.reconnected or self._tx.connection.reconnected)
        ):
            self._core.async_request_tick()
        self._notify()

    async def _async_disconnect(self, signal_los: bool = False) -> None:
        """Stop tuning and close both connections, waiting for them.

        With signal_los, a pass in progress is ended with LOS first.
        """
        task = self._task
        los = (
            signal_los and self._settings.signal_aos_los and self._delivered is not None
        )
        if task is not None and not task.done():
            if los:  # let a command in flight finish, so the RX radio can hear LOS
                await asyncio.wait([task], timeout=2 * COMMAND_TIMEOUT)
            if not task.done():
                task.cancel()
                await asyncio.wait([task])
        if los and self._delivered is not None and self._rx.client.connected:
            try:
                await self._async_signals((("LOS", None),))
            except HamlibConnectionError as err:
                _LOGGER.debug("LOS was not sent to the RX radio: %s", err)
            except Exception:  # never fail a turn off or an unload
                _LOGGER.exception("Sending LOS to the RX radio failed")
        self._delivered = None
        await asyncio.gather(
            self._rx.connection.async_close(), self._tx.connection.async_close()
        )
        for radio in (self._rx, self._tx):
            radio.baseline = None
            radio.sent = None
            radio.pretuned = None
            radio.configured = None
            radio.toned = None
            radio.fresh = True
        self._rejecting.clear()


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)
