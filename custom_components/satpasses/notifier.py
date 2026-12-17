"""Fire one event shortly before each pass."""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .alerts import HandledPass, alert_text, pending
from .const import CONF_LEAD_TIME, DOMAIN, EVENT_PASS_SOON
from .coordinator import SatPassesConfigEntry, SatPassesCoordinator, pass_as_dict
from .predictor import Pass

_LOGGER = logging.getLogger(__name__)

_STORAGE_VERSION = 1


def handled_store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    """Return the store that remembers announced passes across restarts."""
    return Store(hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}.handled")


class PassNotifier:
    """Watch the predictions and announce each pass once."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SatPassesConfigEntry,
        coordinator: SatPassesCoordinator,
    ) -> None:
        """Create the notifier; call async_start to begin."""
        self._hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._lead_time = timedelta(minutes=entry.options[CONF_LEAD_TIME])
        self._store = handled_store(hass, entry.entry_id)
        self._handled: list[HandledPass] = []
        self._lock = asyncio.Lock()
        self._stopped = False
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._unsubscribe: list[CALLBACK_TYPE] = []

    async def async_start(self) -> None:
        """Load announced passes, then begin once Home Assistant has started."""
        self._handled = _parse_handled(await self._store.async_load())
        self._unsubscribe.append(async_at_started(self._hass, self._async_started))

    @callback
    def async_stop(self) -> None:
        """Stop watching."""
        self._stopped = True
        self._unschedule()
        while self._unsubscribe:
            self._unsubscribe.pop()()

    async def _async_started(self, _hass: HomeAssistant) -> None:
        """Begin watching the predictions."""
        if self._stopped:
            return
        self._unsubscribe.append(
            self._coordinator.async_add_listener(self._handle_update)
        )
        await self._async_check()

    @callback
    def _handle_update(self) -> None:
        """Check again, because the predictions may have changed."""
        self._entry.async_create_task(
            self._hass, self._async_check(), f"{DOMAIN} alert check"
        )

    async def _handle_timer(self, _now: datetime) -> None:
        """Check because an alert is due."""
        self._cancel_timer = None
        await self._async_check()

    async def _async_check(self) -> None:
        """Announce the passes that are due, then wait for the next one."""
        async with self._lock:
            if self._stopped:
                return
            now = dt_util.utcnow()
            self._handled = [item for item in self._handled if item.los > now]
            waiting = pending(
                self._coordinator.data.passes,
                self._handled,
                self._coordinator.min_elevation,
                now,
            )
            due = [item for item in waiting if item.aos - self._lead_time <= now]
            for item in due:
                # Save first: after a crash, a missed alert is better than two.
                self._handled.append(HandledPass(item.norad_id, item.aos, item.los))
                await self._async_save()
                self._fire(item, now)
            self._schedule([item for item in waiting if item not in due])

    def _fire(self, item: Pass, now: datetime) -> None:
        """Fire the event for one pass."""
        self._hass.bus.async_fire(
            EVENT_PASS_SOON,
            pass_as_dict(item)
            | alert_text(item, now, dt_util.get_default_time_zone())
            | {"station": self._entry.title},
        )

    @callback
    def _schedule(self, waiting: list[Pass]) -> None:
        """Wake up when the next alert is due."""
        self._unschedule()
        if waiting and not self._stopped:
            self._cancel_timer = async_track_point_in_utc_time(
                self._hass, self._handle_timer, waiting[0].aos - self._lead_time
            )

    @callback
    def _unschedule(self) -> None:
        """Cancel the timer."""
        if self._cancel_timer is not None:
            self._cancel_timer()
            self._cancel_timer = None

    async def _async_save(self) -> None:
        """Remember the announced passes on disk."""
        await self._store.async_save(
            {
                "handled": [
                    {
                        "norad_id": item.norad_id,
                        "aos": item.aos.isoformat(),
                        "los": item.los.isoformat(),
                    }
                    for item in self._handled
                ]
            }
        )


def _parse_handled(saved: Any) -> list[HandledPass]:
    """Read saved passes, skipping anything damaged."""
    records = saved.get("handled") if isinstance(saved, dict) else None
    result: list[HandledPass] = []
    for record in records if isinstance(records, list) else []:
        try:
            item = HandledPass(
                int(record["norad_id"]),
                datetime.fromisoformat(record["aos"]),
                datetime.fromisoformat(record["los"]),
            )
            if item.aos.tzinfo is None or item.los.tzinfo is None:
                raise ValueError("missing timezone")
        except (KeyError, TypeError, ValueError) as err:
            _LOGGER.warning("Ignoring damaged saved alert record: %r", err)
            continue
        result.append(item)
    return result
