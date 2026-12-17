"""Tests for the pass-soon event."""

import json
from datetime import timedelta

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import CoreState
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_capture_events
from sgp4.io import fix_checksum

from custom_components.satpasses.elements import make_element_set

from .conftest import START, advance, make_entry, setup_entry
from .test_sensor import PASS_KEYS

EVENT = "satpasses_pass_soon"
DAY = "2026-12-17 "


@pytest.fixture(autouse=True)
def _start_time(freezer):
    freezer.move_to(START)


@pytest.fixture
def events(hass):
    """Collect the pass-soon events."""
    return async_capture_events(hass, EVENT)


async def test_one_event_at_lead_time(hass, freezer, mock_feeds, events):
    await setup_entry(hass)
    await advance(hass, freezer, DAY + "00:57:00+00:00")
    assert len(events) == 0
    await advance(hass, freezer, DAY + "00:57:45+00:00")
    assert len(events) == 1
    await advance(hass, freezer, DAY + "01:08:00+00:00")
    assert len(events) == 1


async def test_event_data(hass, freezer, mock_feeds, events):
    await hass.config.async_set_time_zone("America/Denver")
    await setup_entry(hass)
    await advance(hass, freezer, DAY + "00:57:45+00:00")
    data = events[0].data
    assert set(data) == PASS_KEYS | {
        "station",
        "minutes",
        "title",
        "message",
        "spoken",
    }
    assert data["station"] == "Satellite Passes"
    assert data["satellite"] == "RS-44"
    assert data["title"] == "RS-44 in 10 min"
    assert data["message"].startswith("AOS 18:07 ")
    json.dumps(dict(data))


async def test_minimum_elevation_applies(hass, freezer, mock_feeds, events):
    await setup_entry(hass, min_elevation=20.0)
    await advance(hass, freezer, DAY + "01:07:00+00:00")
    assert len(events) == 0
    await advance(hass, freezer, DAY + "02:50:30+00:00")
    assert len(events) == 1


async def test_events_are_not_limited_to_the_listed_passes(
    hass, freezer, mock_feeds, events
):
    await setup_entry(hass, pass_count=1, lead_time=120)
    await advance(hass, freezer, DAY + "01:01:00+00:00")
    assert [event.data["aos"][11:16] for event in events] == ["01:07", "03:00"]


async def test_restart_inside_lead_window_fires_late(hass, freezer, mock_feeds, events):
    freezer.move_to(DAY + "01:03:00+00:00")
    await setup_entry(hass)
    assert [event.data["title"] for event in events] == ["RS-44 in 5 min"]


async def test_no_event_after_aos(hass, freezer, mock_feeds, events):
    freezer.move_to(DAY + "01:08:00+00:00")
    await setup_entry(hass)
    assert len(events) == 0


async def test_waits_for_home_assistant_to_start(hass, freezer, mock_feeds, events):
    freezer.move_to(DAY + "01:03:00+00:00")
    hass.set_state(CoreState.starting)
    await setup_entry(hass)
    await advance(hass, freezer, DAY + "01:03:30+00:00")
    assert len(events) == 0
    hass.set_state(CoreState.running)
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert len(events) == 1


async def test_no_duplicate_after_reload_or_new_elements(
    hass, freezer, mock_feeds, events
):
    entry = await setup_entry(hass)
    await advance(hass, freezer, DAY + "00:57:45+00:00")
    assert len(events) == 1

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(events) == 1

    coordinator = entry.runtime_data
    before = coordinator.data.passes
    old = coordinator.orbital_data.elements[44909]
    line1 = fix_checksum(old.line1.replace("26350.16475411", "26350.16510000")[:68])
    coordinator.orbital_data.elements[44909] = make_element_set(
        old.name, line1, old.line2
    )
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    def aos(passes):
        return next(item.aos for item in passes if item.norad_id == 44909)

    assert aos(coordinator.data.passes) - aos(before) > timedelta(seconds=10)
    assert len(events) == 1
    await advance(hass, freezer, DAY + "01:07:00+00:00")
    assert len(events) == 1


@pytest.mark.parametrize(
    "damaged",
    [
        [],
        {"handled": None},
        {"handled": ["x", {"norad_id": 44909}, {"norad_id": 1, "aos": 5, "los": 6}]},
        {
            "handled": [
                {
                    "norad_id": 44909,
                    "aos": "2026-12-17T01:07:40",
                    "los": "2026-12-17T01:25:02",
                }
            ]
        },
    ],
)
async def test_corrupt_handled_store_is_ignored(
    hass, hass_storage, freezer, mock_feeds, events, damaged
):
    entry = make_entry()
    key = f"satpasses.{entry.entry_id}.handled"
    hass_storage[key] = {"version": 1, "key": key, "data": damaged}
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await advance(hass, freezer, DAY + "00:57:45+00:00")
    assert len(events) == 1


async def test_remove_deletes_saved_state(
    hass, hass_storage, freezer, mock_feeds, events
):
    entry = await setup_entry(hass)
    await advance(hass, freezer, DAY + "00:57:45+00:00")
    key = f"satpasses.{entry.entry_id}.handled"
    assert len(hass_storage[key]["data"]["handled"]) == 1
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


async def test_handled_passes_are_forgotten_after_los(
    hass, hass_storage, freezer, mock_feeds, events
):
    entry = await setup_entry(hass)
    await advance(hass, freezer, DAY + "00:57:45+00:00")
    await advance(hass, freezer, DAY + "02:51:00+00:00")
    assert len(events) == 2
    stored = hass_storage[f"satpasses.{entry.entry_id}.handled"]["data"]["handled"]
    assert len(stored) == 1
    assert dt_util.parse_datetime(stored[0]["los"]) > dt_util.utcnow()
