"""Download orbital data and keep the last good copy on disk."""

import logging
from datetime import datetime, timedelta
from typing import Any

from aiohttp import ClientError, ClientSession, ClientTimeout
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import AMSAT_URL, DOMAIN, DOWNLOAD_INTERVAL, SATNOGS_URL
from .elements import (
    ElementParseError,
    ElementSet,
    merge,
    parse_amsat,
    parse_satnogs,
)

_LOGGER = logging.getLogger(__name__)

_STORAGE_VERSION = 1
_TIMEOUT = ClientTimeout(total=30)


class OrbitalDataError(Exception):
    """A source could not be reached or returned no usable answer."""


async def fetch_amsat(session: ClientSession) -> dict[int, ElementSet]:
    """Download every element set AMSAT publishes."""
    try:
        async with session.get(AMSAT_URL, timeout=_TIMEOUT) as response:
            response.raise_for_status()
            text = await response.text()
    except (TimeoutError, ClientError, UnicodeDecodeError) as err:
        raise OrbitalDataError(f"AMSAT download failed: {err!r}") from err
    elements = parse_amsat(text)
    if not elements:
        raise OrbitalDataError("AMSAT returned no valid orbital data")
    return elements


async def fetch_satnogs(session: ClientSession, norad_id: int) -> ElementSet | None:
    """Ask SatNOGS DB for one satellite; None means it has no data."""
    params = {"format": "json", "norad_cat_id": str(norad_id)}
    try:
        async with session.get(
            SATNOGS_URL, params=params, timeout=_TIMEOUT
        ) as response:
            response.raise_for_status()
            records = await response.json(content_type=None)
    except (TimeoutError, ClientError, ValueError) as err:
        raise OrbitalDataError(
            f"SatNOGS download failed for {norad_id}: {err!r}"
        ) from err
    return parse_satnogs(records, norad_id)


class OrbitalData:
    """The newest known elements, saved between restarts."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Create an empty collection; call async_load before use."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(
            hass, _STORAGE_VERSION, f"{DOMAIN}.{entry_id}.elements"
        )
        self._checked: set[int] = set()
        self.elements: dict[int, ElementSet] = {}
        self.last_success: datetime | None = None

    async def async_load(self) -> None:
        """Load saved data, skipping anything damaged."""
        saved = await self._store.async_load()
        if not isinstance(saved, dict):
            return
        for record in _as_list(saved.get("elements")):
            try:
                item = ElementSet.from_dict(record)
            except ElementParseError as err:
                _LOGGER.warning("Ignoring damaged saved orbital data: %s", err)
                continue
            self.elements[item.norad_id] = item
        self._checked = {
            item for item in _as_list(saved.get("checked")) if isinstance(item, int)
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
        """Download new data if it is due. Failures keep the saved data."""
        if not self._is_due(tracked, now):
            return
        session = async_get_clientsession(self._hass)
        before = self.elements
        complete = True

        try:
            amsat = await fetch_amsat(session)
        except OrbitalDataError as err:
            _LOGGER.warning("%s; keeping saved data", err)
            complete = False
            missing = [item for item in tracked if item not in self.elements]
        else:
            self.elements = merge(self.elements, amsat, prefer_incoming_name=True)
            missing = [item for item in tracked if item not in amsat]

        for norad_id in missing:
            try:
                found = await fetch_satnogs(session, norad_id)
            except OrbitalDataError as err:
                _LOGGER.warning("%s", err)
                complete = False
                continue
            if found is not None:
                self.elements = merge(
                    self.elements, {norad_id: found}, prefer_incoming_name=False
                )

        if complete:
            self.last_success = now
            self._checked = set(tracked)
        if complete or self.elements != before:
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
                "elements": [item.as_dict() for item in self.elements.values()],
                "last_success": self.last_success and self.last_success.isoformat(),
                "checked": sorted(self._checked),
            }
        )


def _as_list(value: Any) -> list[Any]:
    """Return value if it is a list, otherwise an empty list."""
    return value if isinstance(value, list) else []
