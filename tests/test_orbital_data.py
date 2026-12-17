"""Tests for downloading and saving orbital data."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from custom_components.satpasses.const import AMSAT_URL, SATNOGS_URL
from custom_components.satpasses.elements import parse_amsat
from custom_components.satpasses.orbital_data import OrbitalData

NOW = datetime(2026, 12, 17, tzinfo=UTC)
HOUR = timedelta(hours=1)
STORE_KEY = "satpasses.e1.elements"


def without_rs44(text: str) -> str:
    """Return the AMSAT text with the RS-44 record removed."""
    lines = text.splitlines()
    return "\n".join(lines[:3] + lines[6:])


def satnogs_rs44(text: str) -> list[dict[str, Any]]:
    """Return RS-44 as SatNOGS serves it."""
    rs44 = parse_amsat(text)[44909]
    return [
        {
            "tle0": "0 BREEZE-KM R/B",
            "tle1": rs44.line1,
            "tle2": rs44.line2,
            "norad_cat_id": 44909,
        }
    ]


async def loaded(hass) -> OrbitalData:
    """Return orbital data as it is after a start."""
    data = OrbitalData(hass, "e1")
    await data.async_load()
    return data


async def test_amsat_satellites_need_no_fallback(hass, aioclient_mock, amsat_text):
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    data = await loaded(hass)
    await data.async_refresh([25544], NOW)
    assert set(data.elements) == {25544, 44909, 27607, 43700}
    assert data.last_success == NOW
    assert aioclient_mock.call_count == 1


async def test_missing_satellite_comes_from_satnogs(hass, aioclient_mock, amsat_text):
    aioclient_mock.get(AMSAT_URL, text=without_rs44(amsat_text))
    aioclient_mock.get(SATNOGS_URL, json=satnogs_rs44(amsat_text))
    data = await loaded(hass)
    await data.async_refresh([25544, 44909], NOW)
    assert data.elements[44909].name == "BREEZE-KM R/B"
    assert aioclient_mock.call_count == 2
    url = aioclient_mock.mock_calls[1][1]
    assert dict(url.query) == {"format": "json", "norad_cat_id": "44909"}


async def test_known_amsat_name_survives_fallback(hass, aioclient_mock, amsat_text):
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    data = await loaded(hass)
    await data.async_refresh([44909], NOW)

    aioclient_mock.clear_requests()
    aioclient_mock.get(AMSAT_URL, text=without_rs44(amsat_text))
    aioclient_mock.get(SATNOGS_URL, json=satnogs_rs44(amsat_text))
    await data.async_refresh([44909], NOW + timedelta(days=1))
    assert aioclient_mock.call_count == 2
    assert data.elements[44909].name == "RS-44"


async def test_refresh_is_skipped_within_a_day(hass, aioclient_mock, amsat_text):
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    data = await loaded(hass)
    await data.async_refresh([25544], NOW)
    await data.async_refresh([25544], NOW + 23 * HOUR)
    assert aioclient_mock.call_count == 1
    await data.async_refresh([25544], NOW + 24 * HOUR)
    assert aioclient_mock.call_count == 2


async def test_newly_tracked_satellite_forces_refresh(hass, aioclient_mock, amsat_text):
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    aioclient_mock.get(SATNOGS_URL, json=[])
    data = await loaded(hass)
    await data.async_refresh([25544], NOW)
    assert aioclient_mock.call_count == 1
    await data.async_refresh([25544, 63492], NOW + HOUR)
    assert aioclient_mock.call_count == 3
    await data.async_refresh([25544, 63492], NOW + HOUR)
    assert aioclient_mock.call_count == 3
    assert 63492 not in data.elements


@pytest.mark.parametrize(
    "failure",
    [
        {"exc": TimeoutError()},
        {"status": 500},
        {"text": "<html><body>Maintenance</body></html>"},
    ],
    ids=["timeout", "http-500", "web-page"],
)
async def test_failure_keeps_saved_data_and_retries(
    hass, aioclient_mock, amsat_text, failure
):
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    data = await loaded(hass)
    await data.async_refresh([25544], NOW)
    before = dict(data.elements)

    aioclient_mock.clear_requests()
    aioclient_mock.get(AMSAT_URL, **failure)
    await data.async_refresh([25544], NOW + 24 * HOUR)
    assert aioclient_mock.call_count == 1
    assert data.elements == before
    assert data.last_success == NOW
    await data.async_refresh([25544], NOW + 25 * HOUR)
    assert aioclient_mock.call_count == 2


async def test_fallback_still_runs_when_amsat_is_down(hass, aioclient_mock, amsat_text):
    aioclient_mock.get(AMSAT_URL, status=500)
    aioclient_mock.get(SATNOGS_URL, json=satnogs_rs44(amsat_text))
    data = await loaded(hass)
    await data.async_refresh([44909], NOW)
    assert 44909 in data.elements
    assert data.last_success is None


@pytest.mark.parametrize(
    "failure",
    [{"exc": TimeoutError()}, {"status": 500}, {"text": "<html>not json</html>"}],
    ids=["timeout", "http-500", "invalid-json"],
)
async def test_failed_fallback_is_retried(hass, aioclient_mock, amsat_text, failure):
    aioclient_mock.get(AMSAT_URL, text=without_rs44(amsat_text))
    aioclient_mock.get(SATNOGS_URL, **failure)
    data = await loaded(hass)
    await data.async_refresh([25544, 44909], NOW)
    assert 25544 in data.elements
    assert data.last_success is None

    aioclient_mock.clear_requests()
    aioclient_mock.get(AMSAT_URL, text=without_rs44(amsat_text))
    aioclient_mock.get(SATNOGS_URL, json=satnogs_rs44(amsat_text))
    await data.async_refresh([25544, 44909], NOW + HOUR)
    assert 44909 in data.elements
    assert data.last_success == NOW + HOUR


async def test_saved_data_is_loaded_after_restart(hass, aioclient_mock, amsat_text):
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    first = await loaded(hass)
    await first.async_refresh([25544], NOW)

    second = await loaded(hass)
    assert second.elements == first.elements
    assert second.last_success == NOW
    await second.async_refresh([25544], NOW + HOUR)
    assert aioclient_mock.call_count == 1


async def test_corrupt_saved_record_is_ignored(
    hass, hass_storage, aioclient_mock, amsat_text
):
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    first = await loaded(hass)
    await first.async_refresh([25544], NOW)
    records = hass_storage[STORE_KEY]["data"]["elements"]
    del next(item for item in records if item["name"] == "SO-50")["line1"]

    assert set((await loaded(hass)).elements) == {25544, 44909, 43700}


@pytest.mark.parametrize(
    "damaged",
    [
        [],
        {"elements": None, "last_success": 5, "checked": None},
        {"elements": ["x", None], "last_success": "not a time", "checked": [[]]},
        {"last_success": "2026-12-17T00:00:00"},
        {"last_success": "2026-13-45T00:00:00+00:00"},
    ],
)
async def test_damaged_store_starts_empty(hass, hass_storage, damaged):
    hass_storage[STORE_KEY] = {"version": 1, "key": STORE_KEY, "data": damaged}
    data = await loaded(hass)
    assert data.elements == {}
    assert data.last_success is None


async def test_remove_deletes_saved_data(
    hass, hass_storage, aioclient_mock, amsat_text
):
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    data = await loaded(hass)
    await data.async_refresh([25544], NOW)
    assert STORE_KEY in hass_storage
    await data.async_remove()
    assert STORE_KEY not in hass_storage


async def test_future_last_success_does_not_stop_downloads(
    hass, aioclient_mock, amsat_text
):
    """A clock that was once wrong must not block downloads until that date."""
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    data = await loaded(hass)
    await data.async_refresh([25544], NOW + timedelta(days=365))
    await data.async_refresh([25544], NOW)
    assert aioclient_mock.call_count == 2
    assert data.last_success == NOW
