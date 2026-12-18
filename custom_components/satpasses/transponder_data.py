"""Download transponder lists and keep the last good copy on disk."""

import logging
from datetime import datetime, timedelta
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN, DOWNLOAD_INTERVAL, TRANSMITTERS_URL
from .orbital_data import OrbitalDataError
from .transponders import Transponder, parse_transmitters

_LOGGER = logging.getLogger(__name__)

_STORAGE_VERSION = 1
_TIMEOUT = ClientTimeout(total=30)


async def fetch_transmitters(
    session: ClientSession, norad_id: int
) -> list[Transponder]:
    """Ask SatNOGS DB for one satellite's transponders."""
    params = {"format": "json", "satellite__norad_cat_id": str(norad_id)}
    try:
        async with session.get(
            TRANSMITTERS_URL, params=params, timeout=_TIMEOUT
        ) as response:
            response.raise_for_status()
            records = await response.json(content_type=None)
    except (TimeoutError, ClientError, ValueError) as err:
        raise OrbitalDataError(
            f"Transmitter download failed for {norad_id}: {err!r}"
        ) from err
    return parse_transmitters(records, norad_id)


class TransponderData:
    """The newest known transponders, saved between restarts."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create an empty collection; call async_load before use."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(
            hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}.transponders"
        )
        self._checked: set[int] = set()
        self.by_satellite: dict[int, list[Transponder]] = {}
        self.last_success: datetime | None = None

    async def async_load(self) -> None:
        """Load saved data, skipping anything damaged."""
        saved = await self._store.async_load()
        if not isinstance(saved, dict):
            return
        satellites = saved.get("satellites")
        for key, records in (
            satellites if isinstance(satellites, dict) else {}
        ).items():
            try:
                norad_id = int(key)
                items = [Transponder.from_dict(record) for record in records]
            except (TypeError, ValueError) as err:
                _LOGGER.warning("Ignoring damaged saved transponders: %s", err)
                continue
            self.by_satellite[norad_id] = items
        checked = saved.get("checked")
        self._checked = {
            item
            for item in (checked if isinstance(checked, list) else [])
            if isinstance(item, int)
        }
        last_success = saved.get("last_success")
        if isinstance(last_success, str):
            try:
                parsed = dt_util.parse_datetime(last_success)
            except ValueError:  # Well formed but impossible, such as month 13
                parsed = None
            if parsed is not None and parsed.tzinfo is not None:
                self.last_success = parsed

    async def async_refresh(self, tracked: list[int], now: datetime) -> None:
        """Download new lists if due. Failures keep the saved lists."""
        if not self._is_due(tracked, now):
            return
        session = async_get_clientsession(self._hass)
        before = self.by_satellite
        complete = True
        for norad_id in tracked:
            try:
                items = await fetch_transmitters(session, norad_id)
            except OrbitalDataError as err:
                _LOGGER.warning("%s; keeping saved data", err)
                complete = False
                continue
            self.by_satellite = {**self.by_satellite, norad_id: items}
        if complete:
            self.last_success = now
            self._checked = set(tracked)
        if complete or self.by_satellite != before:
            await self._async_save()

    async def async_remove(self) -> None:
        """Delete the saved data."""
        await self._store.async_remove()

    def _is_due(self, tracked: list[int], now: datetime) -> bool:
        """Return whether a download is needed."""
        return (
            self.last_success is None
            or not timedelta(0) <= now - self.last_success < DOWNLOAD_INTERVAL
            or not self._checked.issuperset(tracked)
        )

    async def _async_save(self) -> None:
        """Write the current data to disk."""
        await self._store.async_save(
            {
                "satellites": {
                    str(norad_id): [item.as_dict() for item in items]
                    for norad_id, items in self.by_satellite.items()
                },
                "last_success": self.last_success and self.last_success.isoformat(),
                "checked": sorted(self._checked),
            }
        )
