"""Tests for the pass core."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.satpasses.core import core_store
from custom_components.satpasses.pointing import aos_position, position_at
from custom_components.satpasses.tracker import TrackingState, tracker_store

from .conftest import (
    START,
    advance,
    enable,
    make_entry,
    next_target,
    position_command,
    positions,
    setup_station,
)

ISS = 25544
RS44 = 44909
SECOND = timedelta(seconds=1)


@pytest.fixture(autouse=True)
def _start_time(freezer):
    freezer.move_to(START)


def saved(key: str, data: dict) -> dict:
    return {"version": 1, "minor_version": 1, "key": key, "data": data}


async def test_target_pass_and_position(hass, freezer, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    coordinator = entry.runtime_data
    item = next_target(entry)
    elements = coordinator.elements_for(item.norad_id)
    assert core.target_pass == item
    assert core.in_pass is False
    assert core.target_position == aos_position(item)
    assert isinstance(core.aos_range_rate, float)
    assert core.aos_range_rate == (
        position_at(elements, coordinator.station, item.aos).range_rate
    )
    moment = item.aos + 30 * SECOND
    await advance(hass, freezer, moment)
    assert core.in_pass is True
    position = position_at(elements, coordinator.station, moment)
    assert core.target_position == position
    assert core.target_position.range_rate == position.range_rate
    assert position.range_rate != 0.0


async def test_aos_range_rate_follows_aos(hass, freezer, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    coordinator = entry.runtime_data
    item = next_target(entry)
    elements = coordinator.elements_for(item.norad_id)
    first = core.aos_range_rate
    moved = replace(item, aos=item.aos + 20 * SECOND)
    coordinator.async_set_updated_data(
        replace(
            coordinator.data,
            passes=[moved if p == item else p for p in coordinator.data.passes],
        )
    )
    await advance(hass, freezer, dt_util.utcnow() + SECOND)
    assert core.target_pass == moved
    expected = position_at(elements, coordinator.station, moved.aos).range_rate
    assert core.aos_range_rate == expected
    assert core.aos_range_rate != first


async def test_aos_range_rate_none_without_target(hass, freezer, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator, satellites=[ISS, 99999])
    core = entry.runtime_data.core
    await core.async_set_target(99999)
    await hass.async_block_till_done()
    assert core.target_pass is None
    assert core.target_position is None
    assert core.aos_range_rate is None


async def test_tick_listener_called_each_second(hass, freezer, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    coordinator = entry.runtime_data
    item = next_target(entry)
    calls: list[tuple[datetime, object]] = []
    remove = core.async_add_tick_listener(
        lambda now: calls.append((now, core.target_position))
    )
    moments = [item.aos + seconds * SECOND for seconds in range(1, 4)]
    for moment in moments:
        await advance(hass, freezer, moment)
    assert [now for now, _ in calls] == moments
    elements = coordinator.elements_for(item.norad_id)
    for now, position in calls:  # the geometry was current when called
        assert position == position_at(elements, coordinator.station, now)
    remove()
    await advance(hass, freezer, item.aos + 4 * SECOND)
    assert len(calls) == 3


async def test_failing_tick_listener_does_not_stop_others(
    hass, freezer, mock_feeds, rotator, caplog
):
    entry, _tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    calls = []

    def broken(_now):
        raise RuntimeError("follower broke")

    core.async_add_tick_listener(broken)
    core.async_add_tick_listener(calls.append)
    start = dt_util.utcnow()
    for seconds in range(1, 3):
        await advance(hass, freezer, start + seconds * SECOND)
    assert calls == [start + SECOND, start + 2 * SECOND]
    assert "follower broke" in caplog.text


async def test_listeners_only_on_change(hass, freezer, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    item = next_target(entry)
    updates = []
    core.async_add_listener(lambda: updates.append(core.target_position))
    start = dt_util.utcnow()
    assert item.aos > start + 5 * SECOND
    for seconds in range(1, 4):
        await advance(hass, freezer, start + seconds * SECOND)
    assert updates == []
    await advance(hass, freezer, item.aos + SECOND)
    await advance(hass, freezer, item.aos + 2 * SECOND)
    assert len(updates) == 2


async def test_saved_target_migrates_from_tracker_store(
    hass, hass_storage, mock_feeds, rotator
):
    entry = make_entry(rotator={"host": "127.0.0.1", "port": rotator.port})
    entry.add_to_hass(hass)
    key = tracker_store(hass, entry.entry_id).key
    hass_storage[key] = saved(key, {"enabled": False, "target": RS44})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    core = entry.runtime_data.core
    assert core.target_satellite == RS44
    assert core.target_pass.norad_id == RS44
    stored = hass_storage[core_store(hass, entry.entry_id).key]["data"]
    assert stored == {"target": RS44}
    assert hass.states.get("select.satellite_passes_target").state == "RS-44"


async def test_core_store_wins_over_tracker_store(
    hass, hass_storage, mock_feeds, rotator
):
    entry = make_entry(rotator={"host": "127.0.0.1", "port": rotator.port})
    entry.add_to_hass(hass)
    old = tracker_store(hass, entry.entry_id).key
    hass_storage[old] = saved(old, {"enabled": False, "target": RS44})
    new = core_store(hass, entry.entry_id).key
    hass_storage[new] = saved(new, {"target": None})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.core.target_satellite is None


async def test_overlap_keeps_current_until_los(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    coordinator = entry.runtime_data
    item = next_target(entry)
    other = ISS if item.norad_id == RS44 else RS44
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + SECOND)
    item = next_target(entry)  # perhaps newly predicted
    # A new prediction brings another satellite's pass, in progress, which
    # rose earlier, peaks higher and sets later.
    rival = replace(
        item,
        norad_id=other,
        satellite=str(other),
        aos=item.aos - 30 * SECOND,
        los=item.los + 60 * SECOND,
        max_elevation=89.0,
    )
    coordinator.async_set_updated_data(
        replace(coordinator.data, passes=[*coordinator.data.passes, rival])
    )
    await advance(hass, freezer, item.aos + 2 * SECOND)
    assert core.target_pass == item
    assert positions(rotator)[-1] == position_command(
        entry, item, item.aos + 2 * SECOND
    )
    await advance(hass, freezer, item.los - SECOND)
    assert core.target_pass == item
    await advance(hass, freezer, item.los + SECOND)
    assert core.target_pass == rival
    assert tracker.state is TrackingState.TRACKING
    assert positions(rotator)[-1] == position_command(entry, rival, item.los + SECOND)
