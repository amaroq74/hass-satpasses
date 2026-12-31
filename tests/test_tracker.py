"""Tests for the antenna tracker."""

import asyncio
import logging
import time
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.satpasses import core as core_module
from custom_components.satpasses.const import READBACK_IDLE
from custom_components.satpasses.core import core_store
from custom_components.satpasses.pointing import (
    aos_position,
    position_at,
    rotator_azimuth,
    same_pass,
)
from custom_components.satpasses.predictor import Pass
from custom_components.satpasses.tracker import (
    TrackingState,
    tracker_store,
)

from .conftest import (
    START,
    advance,
    aos_command,
    enable,
    next_target,
    position_command,
    positions,
    setup_entry,
    setup_station,
    tick,
    wait_until,
)

ISS = 25544
RS44 = 44909
MISSING = 99999
SECOND = timedelta(seconds=1)


@pytest.fixture(autouse=True)
def _start_time(freezer):
    freezer.move_to(START)


async def test_off_by_default(hass, freezer, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    assert tracker.enabled is False
    assert tracker.state is TrackingState.OFF
    assert tracker.connected is False
    assert tracker.antenna_position is None
    await advance(hass, freezer, dt_util.utcnow() + 3 * SECOND)
    assert rotator.connections == 0


async def test_no_station_without_host(hass, freezer, mock_feeds):
    entry = await setup_entry(hass)
    assert entry.runtime_data.tracker is None


async def test_empty_host_means_no_rotator(hass, freezer, mock_feeds):
    entry = await setup_entry(hass, rotator={"host": "", "port": 4533})
    assert entry.runtime_data.tracker is None


async def test_waits_at_aos_azimuth(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    item = next_target(entry)
    await enable(hass, tracker)
    assert rotator.commands[0] == aos_command(item)
    assert tracker.state is TrackingState.WAITING
    assert core.target_pass == item
    assert core.target_position == aos_position(item)
    start = dt_util.utcnow()
    for seconds in range(1, int(READBACK_IDLE.total_seconds()) + 1):
        await advance(hass, freezer, start + seconds * SECOND)
    assert positions(rotator) == [aos_command(item)]
    assert "p" in rotator.commands
    assert tracker.state is TrackingState.WAITING


async def test_idle_readback_every_ten_seconds(hass, freezer, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    await enable(hass, tracker)
    start = dt_util.utcnow()
    for seconds in range(1, 32):
        await advance(hass, freezer, start + seconds * SECOND)
    assert rotator.commands.count("p") == 4  # after connect, then every 10 s


async def test_one_position_per_second(hass, freezer, mock_feeds, rotator):
    rotator.position = (12.0, 34.0)
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    item = next_target(entry)
    await enable(hass, tracker)
    rotator.commands.clear()
    expected = []
    for seconds in range(1, 6):
        moment = item.aos + seconds * SECOND
        await advance(hass, freezer, moment)
        expected += [position_command(entry, item, moment), "p"]
    assert rotator.commands == expected
    assert tracker.state is TrackingState.TRACKING
    assert tracker.antenna_position == (12.0, 34.0)
    coordinator = entry.runtime_data
    assert core.target_position == position_at(
        coordinator.elements_for(item.norad_id),
        coordinator.station,
        item.aos + 5 * SECOND,
    )


async def test_joins_pass_in_progress(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    moment = item.aos + 60 * SECOND
    await advance(hass, freezer, moment)
    await enable(hass, tracker)
    assert rotator.commands[0] == position_command(entry, item, moment)
    assert aos_command(item) not in rotator.commands
    assert tracker.state is TrackingState.TRACKING


async def test_after_los_moves_to_next_aos(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    item = next_target(entry)
    await enable(hass, tracker)
    await advance(hass, freezer, item.los - SECOND)
    assert tracker.state is TrackingState.TRACKING
    await advance(hass, freezer, item.los + SECOND)
    following = next_target(entry)
    assert following != item
    assert positions(rotator)[-1] == aos_command(following)
    assert core.target_pass == following
    assert core.target_position == aos_position(following)
    assert tracker.state is TrackingState.WAITING


async def test_disable_disconnects(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    item = next_target(entry)
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + SECOND)
    assert rotator.open_connections == 1
    await tracker.async_set_enabled(False)
    await hass.async_block_till_done(wait_background_tasks=True)
    await wait_until(lambda: rotator.open_connections == 0)
    sent = list(rotator.commands)
    for seconds in range(2, 5):
        await advance(hass, freezer, item.aos + seconds * SECOND)
    assert rotator.commands == sent
    assert tracker.state is TrackingState.OFF
    assert tracker.connected is False
    assert tracker.antenna_position is None
    assert core.target_position is not None


async def test_skips_busy_second(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    rotator.commands.clear()
    rotator.hold = asyncio.Event()
    await tick(hass, freezer, item.aos + SECOND)
    await wait_until(lambda: len(rotator.commands) == 1)
    await tick(hass, freezer, item.aos + 2 * SECOND)
    for _ in range(100):
        await asyncio.sleep(0)
    assert rotator.commands == [position_command(entry, item, item.aos + SECOND)]
    rotator.hold.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    await advance(hass, freezer, item.aos + 3 * SECOND)
    assert rotator.commands == [
        position_command(entry, item, item.aos + SECOND),
        "p",
        position_command(entry, item, item.aos + 3 * SECOND),
        "p",
    ]


async def test_reconnects_with_backoff(hass, freezer, mock_feeds, rotator, caplog):
    _entry, tracker = await setup_station(hass, rotator)
    await enable(hass, tracker)
    await rotator.drop()
    lost = dt_util.utcnow() + READBACK_IDLE
    await advance(hass, freezer, lost)  # the readback finds the connection gone
    assert tracker.state is TrackingState.DISCONNECTED
    assert tracker.connected is False
    assert tracker.antenna_position is None
    assert rotator.connections == 1

    rotator.max_clients = 0  # the next attempt is turned away
    await advance(hass, freezer, lost + 4 * SECOND)
    assert rotator.connections == 1
    await advance(hass, freezer, lost + 5 * SECOND)
    assert rotator.connections == 2
    assert tracker.state is TrackingState.DISCONNECTED

    rotator.max_clients = 1
    again = lost + 5 * SECOND
    await advance(hass, freezer, again + 9 * SECOND)
    assert rotator.connections == 2
    assert tracker.state is TrackingState.DISCONNECTED
    await advance(hass, freezer, again + 10 * SECOND)
    assert rotator.connections == 3
    assert tracker.connected is True
    assert tracker.state is TrackingState.WAITING

    warnings = [
        record
        for record in caplog.records
        if record.levelno == logging.WARNING and "rotator" in record.getMessage()
    ]
    assert len(warnings) == 1
    assert any(
        record.levelno == logging.INFO and "reconnected" in record.getMessage()
        for record in caplog.records
    )


async def test_resumes_after_reconnect(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + 10 * SECOND)
    await rotator.drop()
    await advance(hass, freezer, item.aos + 11 * SECOND)
    assert tracker.state is TrackingState.DISCONNECTED
    sent = len(rotator.commands)
    await advance(hass, freezer, item.aos + 16 * SECOND)
    assert tracker.state is TrackingState.TRACKING
    assert rotator.commands[sent:] == [
        position_command(entry, item, item.aos + 16 * SECOND),
        "p",
    ]


async def test_sends_once_after_reconnect_during_slow_tick(
    hass, freezer, mock_feeds, rotator, monkeypatch
):
    """The connection opens while the position is still being calculated."""
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + 10 * SECOND)
    await rotator.drop()
    await advance(hass, freezer, item.aos + 11 * SECOND)
    sent = len(rotator.commands)

    def slow_position_at(*args):
        time.sleep(0.1)  # in the executor, longer than connecting and sending
        return position_at(*args)

    monkeypatch.setattr(core_module, "position_at", slow_position_at)
    await advance(hass, freezer, item.aos + 16 * SECOND)
    assert tracker.state is TrackingState.TRACKING
    assert rotator.commands[sent:] == [
        position_command(entry, item, item.aos + 16 * SECOND),
        "p",
    ]


async def test_resends_aos_after_reconnect(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    start = dt_util.utcnow()
    await rotator.drop()
    lost = start + READBACK_IDLE  # the readback finds the connection gone
    await advance(hass, freezer, lost)
    assert tracker.state is TrackingState.DISCONNECTED
    sent = len(rotator.commands)
    await advance(hass, freezer, lost + 5 * SECOND)
    assert tracker.state is TrackingState.WAITING
    assert rotator.commands[sent] == aos_command(item)


async def test_resends_aos_when_prediction_moves(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    coordinator = entry.runtime_data
    item = next_target(entry)
    await enable(hass, tracker)
    start = dt_util.utcnow()

    def move(by: float) -> Pass:
        moved = replace(item, aos_azimuth=item.aos_azimuth + by)
        coordinator.async_set_updated_data(
            replace(
                coordinator.data,
                passes=[moved if p == item else p for p in coordinator.data.passes],
            )
        )
        return moved

    moved = move(1.5)
    await advance(hass, freezer, start + SECOND)
    assert positions(rotator) == [aos_command(item), aos_command(moved)]
    move(2.0)
    await advance(hass, freezer, start + 2 * SECOND)
    assert positions(rotator) == [aos_command(item), aos_command(moved)]


async def test_target_satellite(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    item = next_target(entry)
    other = ISS if item.norad_id == RS44 else RS44
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + 5 * SECOND)
    assert core.target_pass == item
    await core.async_set_target(other)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert core.target_satellite == other
    expected = next_target(entry, other)
    assert core.target_pass == expected
    assert positions(rotator)[-1] == aos_command(expected)
    assert tracker.state is TrackingState.WAITING
    await core.async_set_target(None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert core.target_satellite is None
    assert same_pass(core.target_pass, item)  # perhaps newly predicted
    assert tracker.state is TrackingState.TRACKING


async def test_removed_target_falls_back(hass, freezer, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    await core.async_set_target(RS44)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "satellites": [ISS]}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    core = entry.runtime_data.core
    assert core.target_satellite is None
    assert core.target_pass == next_target(entry)
    assert core.target_pass.norad_id == ISS


async def test_satellite_without_data_is_idle(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator, satellites=[ISS, MISSING])
    core = entry.runtime_data.core
    assert entry.runtime_data.elements_for(MISSING) is None
    await core.async_set_target(MISSING)
    await enable(hass, tracker)
    await advance(hass, freezer, dt_util.utcnow() + SECOND)
    assert core.target_pass is None
    assert tracker.state is TrackingState.IDLE
    assert positions(rotator) == []


async def test_position_error_does_not_stop_timer(
    hass, freezer, mock_feeds, rotator, monkeypatch, caplog
):
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    item = next_target(entry)
    await enable(hass, tracker)
    rotator.commands.clear()

    def broken(*_args):
        raise ValueError("bad element lines")

    monkeypatch.setattr(core_module, "position_at", broken)
    await advance(hass, freezer, item.aos + SECOND)
    assert core.target_position is None
    assert tracker.state is TrackingState.TRACKING
    assert positions(rotator) == []
    assert "bad element lines" in caplog.text
    monkeypatch.undo()
    await advance(hass, freezer, item.aos + 2 * SECOND)
    assert positions(rotator) == [position_command(entry, item, item.aos + 2 * SECOND)]


async def test_stop_rotator(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + SECOND)
    await tracker.async_stop_rotator()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert rotator.commands[-1] == "S"
    assert tracker.enabled is False
    assert tracker.connected is False
    await wait_until(lambda: rotator.open_connections == 0)
    assert rotator.connections == 1


async def test_stop_rotator_while_off(hass, freezer, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    await tracker.async_stop_rotator()
    assert rotator.commands == ["S"]
    assert tracker.enabled is False
    assert tracker.connected is False
    await wait_until(lambda: rotator.open_connections == 0)


async def test_enable_during_stop_reconnects(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    rotator.hold = asyncio.Event()
    stop = hass.async_create_task(tracker.async_stop_rotator())
    await wait_until(lambda: rotator.commands == ["S"])
    await tracker.async_set_enabled(True)  # while S is unanswered
    rotator.hold.set()
    await stop
    await hass.async_block_till_done(wait_background_tasks=True)
    assert tracker.enabled is True
    assert tracker.connected is True
    assert tracker.state is TrackingState.WAITING
    assert rotator.commands[1:2] == [aos_command(item)]


async def test_stop_unreachable(hass, freezer, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    await enable(hass, tracker)
    await rotator.close()
    with pytest.raises(HomeAssistantError):
        await tracker.async_stop_rotator()
    assert tracker.enabled is False
    assert tracker.state is TrackingState.OFF
    with pytest.raises(HomeAssistantError):
        await tracker.async_stop_rotator()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert tracker.enabled is False


async def test_stop_rejected(hass, freezer, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    await enable(hass, tracker)
    rotator.report = -1
    with pytest.raises(HomeAssistantError):
        await tracker.async_stop_rotator()
    assert tracker.enabled is False


async def test_report_error_logged(hass, freezer, mock_feeds, rotator, caplog):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    rotator.report = -1
    await advance(hass, freezer, item.aos + SECOND)
    assert any(
        record.levelno == logging.WARNING and "-1" in record.getMessage()
        for record in caplog.records
    )
    assert tracker.connected is True
    assert tracker.state is TrackingState.TRACKING


async def test_bad_readback_keeps_last_value(hass, freezer, mock_feeds, rotator):
    rotator.position = (12.0, 34.0)
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + SECOND)
    assert tracker.antenna_position == (12.0, 34.0)
    rotator.garbage = True
    await advance(hass, freezer, item.aos + 2 * SECOND)
    assert tracker.antenna_position == (12.0, 34.0)
    assert tracker.connected is True


async def test_target_position_while_off(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    item = next_target(entry)
    coordinator = entry.runtime_data
    updates = []
    tracker.async_add_listener(lambda: updates.append(tracker.state))
    await advance(hass, freezer, item.aos + 5 * SECOND)
    assert core.target_position == position_at(
        coordinator.elements_for(item.norad_id),
        coordinator.station,
        item.aos + 5 * SECOND,
    )
    assert tracker.state is TrackingState.OFF
    assert updates
    assert rotator.connections == 0
    await advance(hass, freezer, item.los + SECOND)
    following = next_target(entry)
    assert following != item
    assert core.target_position == aos_position(following)


async def test_settings_restored(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    await enable(hass, tracker)
    await core.async_set_target(RS44)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    tracker = entry.runtime_data.tracker
    assert tracker.enabled is True
    assert entry.runtime_data.core.target_satellite == RS44


async def test_reload_closes_first(hass, freezer, mock_feeds, rotator):
    assert rotator.max_clients == 1
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + SECOND)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    sent = len(rotator.commands)
    await advance(hass, freezer, item.aos + 2 * SECOND)
    tracker = entry.runtime_data.tracker
    assert tracker.state is TrackingState.TRACKING
    assert rotator.open_connections == 1
    assert rotator.commands[-2:] == [
        position_command(entry, item, item.aos + 2 * SECOND),
        "p",
    ]
    assert len(rotator.commands) > sent


async def test_unload_disconnects(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    await enable(hass, tracker)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    await wait_until(lambda: rotator.open_connections == 0)
    assert tracker.connected is False


async def test_remove_deletes_settings(
    hass, hass_storage, freezer, mock_feeds, rotator
):
    entry, tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    await core.async_set_target(RS44)
    await enable(hass, tracker)
    stores = [
        tracker_store(hass, entry.entry_id),
        core_store(hass, entry.entry_id),
    ]
    for store in stores:
        assert store.key in hass_storage
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    for store in stores:
        assert store.key not in hass_storage


def warnings_with(caplog, text: str) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.levelno == logging.WARNING and text in record.getMessage()
    ]


async def test_rejections_logged_once(hass, freezer, mock_feeds, rotator, caplog):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    rotator.report = -1
    for seconds in range(1, 6):
        await advance(hass, freezer, item.aos + seconds * SECOND)
    assert len(warnings_with(caplog, "did not accept")) == 1
    rotator.report = 0
    await advance(hass, freezer, item.aos + 6 * SECOND)
    assert any(
        record.levelno == logging.INFO and "accepted" in record.getMessage()
        for record in caplog.records
    )
    rotator.report = -1
    await advance(hass, freezer, item.aos + 7 * SECOND)
    assert len(warnings_with(caplog, "did not accept")) == 2


async def test_rejected_aos_is_retried(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    rotator.report = -1
    await enable(hass, tracker)
    assert positions(rotator) == [aos_command(item)]
    rotator.report = 0
    start = dt_util.utcnow()
    await advance(hass, freezer, start + SECOND)
    assert positions(rotator) == [aos_command(item), aos_command(item)]
    await advance(hass, freezer, start + 2 * SECOND)
    assert positions(rotator) == [aos_command(item), aos_command(item)]


@pytest.mark.parametrize("missing", ["elements", "position"])
async def test_no_position_logged_once(
    hass, freezer, mock_feeds, rotator, monkeypatch, caplog, missing
):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    if missing == "elements":
        monkeypatch.setattr(entry.runtime_data, "elements_for", lambda _id: None)
    else:
        monkeypatch.setattr(core_module, "position_at", lambda *_args: None)
    for seconds in range(1, 4):
        await advance(hass, freezer, item.aos + seconds * SECOND)
    assert tracker.state is TrackingState.TRACKING
    assert positions(rotator) == [aos_command(item)]
    assert len(warnings_with(caplog, item.satellite)) == 1


async def test_notifies_only_on_change(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    updates = []
    tracker.async_add_listener(lambda: updates.append(tracker.state))
    start = dt_util.utcnow()
    assert item.aos > start + 15 * SECOND
    for seconds in range(1, 13):  # includes an idle readback
        await advance(hass, freezer, start + seconds * SECOND)
    assert updates == []
    await advance(hass, freezer, item.aos + SECOND)
    assert updates == [TrackingState.TRACKING]
    await advance(hass, freezer, item.aos + 2 * SECOND)
    assert len(updates) == 2  # the target position moved


@pytest.mark.parametrize("azimuth", [0.0, 179.995, 180.005, 270.125, 359.996])
def test_aos_position_is_what_is_sent(azimuth):
    aos = datetime.fromisoformat(START)
    item = Pass(ISS, "ISS", aos, aos + SECOND, 40.0, aos, azimuth, 90.0)
    shown = aos_position(item)
    assert shown.elevation == 0.0
    assert 0.0 <= shown.azimuth < 360.0
    assert (shown.azimuth - rotator_azimuth(azimuth)) % 360.0 == 0.0
