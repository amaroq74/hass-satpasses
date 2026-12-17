"""Tests for setup, repairs and removal."""

import asyncio
from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from sgp4.io import fix_checksum

from custom_components.satpasses.const import AMSAT_URL, DOMAIN, SATNOGS_URL
from custom_components.satpasses.elements import parse_amsat

from .conftest import NEXT_PASS, START, advance, renumber, setup_entry

DECAYED = "2 25544  51.6312 117.5429 0006924 134.8710 225.2842 16.60000000600020"


@pytest.fixture(autouse=True)
def _start_time(freezer):
    freezer.move_to(START)


def issue(hass, key: str):
    """Return one of this integration's repairs."""
    return ir.async_get(hass).async_get_issue(DOMAIN, key)


async def test_missing_satellite_raises_and_clears_repair(
    hass, freezer, mock_feeds, amsat_text
):
    entry = await setup_entry(hass, satellites=[25544, 44909, 63492])
    key = f"no_data_{entry.entry_id}_63492"
    assert issue(hass, key).translation_placeholders["satellite"] == "63492"
    assert issue(hass, f"no_data_{entry.entry_id}_25544") is None
    assert hass.states.get(NEXT_PASS).state != "unavailable"

    rs44 = parse_amsat(amsat_text)[44909]
    mock_feeds.clear_requests()
    mock_feeds.get(AMSAT_URL, text=amsat_text)
    mock_feeds.get(
        SATNOGS_URL,
        json=[
            {
                "tle0": "0 HADES-ICM",
                "tle1": renumber(rs44.line1, 63492),
                "tle2": renumber(rs44.line2, 63492),
                "norad_cat_id": 63492,
            }
        ],
    )
    await advance(hass, freezer, dt_util.utcnow() + timedelta(days=1, minutes=1))
    assert issue(hass, key) is None


async def test_reentered_satellite_raises_no_data_repair(
    hass, aioclient_mock, amsat_text
):
    iss = parse_amsat(amsat_text)[25544]
    aioclient_mock.get(
        AMSAT_URL, text=amsat_text.replace(iss.line2, fix_checksum(DECAYED[:68]))
    )
    entry = await setup_entry(hass)
    assert issue(hass, f"no_data_{entry.entry_id}_25544") is not None
    assert hass.states.get(NEXT_PASS).state != "unavailable"


async def test_old_elements_raise_repair_but_passes_continue(
    hass, freezer, mock_feeds, amsat_text
):
    freezer.move_to(parse_amsat(amsat_text)[25544].epoch + timedelta(days=15))
    entry = await setup_entry(hass)
    found = issue(hass, f"old_data_{entry.entry_id}_25544")
    assert found.translation_placeholders["satellite"] == "ISS"
    assert hass.states.get(NEXT_PASS).attributes["passes"]


async def test_unload_clears_timers_and_issues(hass, mock_feeds):
    entry = await setup_entry(hass, satellites=[25544, 63492])
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert issue(hass, f"no_data_{entry.entry_id}_63492") is None
    # The test framework itself fails this test if a timer is left running.


async def test_remove_deletes_saved_data(hass, hass_storage, mock_feeds):
    entry = await setup_entry(hass)
    key = f"satpasses.{entry.entry_id}.elements"
    assert key in hass_storage
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_saved_passes_do_not_wait_for_a_slow_download(
    hass, freezer, mock_feeds, amsat_text
):
    """Passes are shown at startup even if the internet hangs."""
    entry = await setup_entry(hass, satellites=[25544, 44909, 63492])
    assert await hass.config_entries.async_unload(entry.entry_id)

    freezer.move_to(dt_util.utcnow() + timedelta(days=2))
    online = asyncio.Event()

    async def hang(method, url, data):
        await online.wait()
        raise TimeoutError

    mock_feeds.clear_requests()
    mock_feeds.get(AMSAT_URL, side_effect=hang)
    mock_feeds.get(SATNOGS_URL, json=[])
    async with asyncio.timeout(5):
        assert await hass.config_entries.async_setup(entry.entry_id)
    assert hass.states.get(NEXT_PASS).attributes["passes"]

    online.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert mock_feeds.call_count == 2
    assert issue(hass, f"no_data_{entry.entry_id}_63492") is not None
