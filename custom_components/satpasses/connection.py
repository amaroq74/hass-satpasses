"""Keep one Hamlib server connected, with backoff and quiet logging."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from .const import DOMAIN, RECONNECT_MAX, RECONNECT_MIN
from .coordinator import SatPassesConfigEntry
from .hamlib import HamlibClient, HamlibConnectionError

_LOGGER = logging.getLogger(__name__)


class ServerConnection:
    """Connect to one server in the background and reconnect when it is lost.

    The first failure is logged as a warning and the recovery as info;
    retries back off from RECONNECT_MIN to RECONNECT_MAX. The owner sends
    the commands, reporting each outcome with lost() or works().
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry: SatPassesConfigEntry,
        client: HamlibClient,
        label: str,
        on_change: Callable[[], None],
    ) -> None:
        """Create the connection; label names the server in the log."""
        self._hass = hass
        self._entry = entry
        self._client = client
        self._label = label
        self._on_change = on_change
        self._active = False
        self._failing = False
        self._retry_delay = RECONNECT_MIN
        self._cancel_retry: CALLBACK_TYPE | None = None
        self._connect_task: asyncio.Task[None] | None = None
        self._reconnected = False

    @property
    def connected(self) -> bool:
        """Return whether the connection is open."""
        return self._client.connected

    @property
    def reconnected(self) -> bool:
        """Return whether a new connection has opened since take_reconnected."""
        return self._reconnected

    @callback
    def take_reconnected(self) -> bool:
        """Return reconnected and clear it."""
        reconnected = self._reconnected
        self._reconnected = False
        return reconnected

    @callback
    def start(self) -> None:
        """Connect in the background, and keep reconnecting until closed."""
        self._active = True
        if self._client.connected or self._cancel_retry is not None:
            return
        if self._connect_task is not None and not self._connect_task.done():
            return
        self._connect_task = self._entry.async_create_background_task(
            self._hass, self._async_connect(), f"{DOMAIN} {self._label} connect"
        )

    async def _async_connect(self) -> None:
        try:
            await self._client.connect()
        except HamlibConnectionError as err:
            self.lost(err)
            return
        if not self._active:
            await self._client.close()
            return
        self._reconnected = True
        self._on_change()

    @callback
    def works(self) -> None:
        """Note that the server answered."""
        self._retry_delay = RECONNECT_MIN
        if self._failing:
            self._failing = False
            _LOGGER.info("The %s reconnected", self._label)

    @callback
    def lost(self, err: HamlibConnectionError) -> None:
        """Log the first failure and retry later, backing off."""
        if not self._active:
            return
        if not self._failing:
            self._failing = True
            _LOGGER.warning("Cannot reach the %s, retrying: %s", self._label, err)
        else:
            _LOGGER.debug("The %s is still unreachable: %s", self._label, err)
        delay = self._retry_delay
        self._retry_delay = min(delay * 2, RECONNECT_MAX)
        self._cancel_reconnect()
        self._cancel_retry = async_call_later(self._hass, delay, self._handle_retry)
        self._on_change()

    @callback
    def _handle_retry(self, _now: datetime) -> None:
        self._cancel_retry = None
        if self._active:
            self.start()

    @callback
    def _cancel_reconnect(self) -> None:
        if self._cancel_retry is not None:
            self._cancel_retry()
            self._cancel_retry = None

    async def async_close(self) -> None:
        """Stop reconnecting and close the connection, waiting for it."""
        self._active = False
        self._cancel_reconnect()
        task = self._connect_task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait([task])
        await self._client.close()
        self._failing = False
        self._retry_delay = RECONNECT_MIN
        self._reconnected = False
        if self._active:
            # start() ran while this waited, and found the old connection
            # or connect attempt still there: connect now in its place.
            self.start()
