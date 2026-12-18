"""Tests for the antenna tracker."""

import asyncio
import logging
from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.satpasses import tracker as tracker_module
from custom_components.satpasses.const import READBACK_IDLE
from custom_components.satpasses.pointing import (
    position_at,
    rotator_azimuth,
    rotator_elevation,
    same_pass,
)
from custom_components.satpasses.predictor import Pass
from custom_components.satpasses.tracker import (
    TrackingState,
    aos_position,
    tracker_store,
)

from .conftest import (
    START,
    advance,
    enable,
    next_target,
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


def aos_command(item: Pass) -> str:
    return f"P {rotator_azimuth(item.aos_azimuth):.2f} 0.00"


def position_command(entry, item: Pass, moment: datetime) -> str:
    coordinator = entry.runtime_data
    position = position_at(
        coordinator.elements_for(item.norad_id), coordinator.station, moment
    )
    assert position is not None
    azimuth = rotator_azimuth(position.azimuth)
    elevation = rotator_elevation(position.elevation)
    return f"P {azimuth:.2f} {elevation:.2f}"


def positions(rotator) -> list[str]:
    return [command for command in rotator.commands if command.startswith("P ")]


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
    item = next_target(entry)
    await enable(hass, tracker)
    assert rotator.commands[0] == aos_command(item)
    assert tracker.state is TrackingState.WAITING
    assert tracker.target_pass == item
    assert tracker.target_position == aos_position(item)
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
    assert tracker.target_position == position_at(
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
    item = next_target(entry)
    await enable(hass, tracker)
    await advance(hass, freezer, item.los - SECOND)
    assert tracker.state is TrackingState.TRACKING
    await advance(hass, freezer, item.los + SECOND)
    following = next_target(entry)
    assert following != item
    assert positions(rotator)[-1] == aos_command(following)
    assert tracker.target_pass == following
    assert tracker.target_position == aos_position(following)
    assert tracker.state is TrackingState.WAITING


async def test_disable_disconnects(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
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
    assert tracker.target_position is not None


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
    item = next_target(entry)
    other = ISS if item.norad_id == RS44 else RS44
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + 5 * SECOND)
    assert tracker.target_pass == item
    await tracker.async_set_target(other)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert tracker.target_satellite == other
    expected = next_target(entry, other)
    assert tracker.target_pass == expected
    assert positions(rotator)[-1] == aos_command(expected)
    assert tracker.state is TrackingState.WAITING
    await tracker.async_set_target(None)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert tracker.target_satellite is None
    assert same_pass(tracker.target_pass, item)  # perhaps newly predicted
    assert tracker.state is TrackingState.TRACKING


async def test_removed_target_falls_back(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    await tracker.async_set_target(RS44)
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "satellites": [ISS]}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    tracker = entry.runtime_data.tracker
    assert tracker.target_satellite is None
    assert tracker.target_pass == next_target(entry)
    assert tracker.target_pass.norad_id == ISS


async def test_satellite_without_data_is_idle(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator, satellites=[ISS, MISSING])
    assert entry.runtime_data.elements_for(MISSING) is None
    await tracker.async_set_target(MISSING)
    await enable(hass, tracker)
    await advance(hass, freezer, dt_util.utcnow() + SECOND)
    assert tracker.target_pass is None
    assert tracker.state is TrackingState.IDLE
    assert positions(rotator) == []


async def test_position_error_does_not_stop_timer(
    hass, freezer, mock_feeds, rotator, monkeypatch, caplog
):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    rotator.commands.clear()

    def broken(*_args):
        raise ValueError("bad element lines")

    monkeypatch.setattr(tracker_module, "position_at", broken)
    await advance(hass, freezer, item.aos + SECOND)
    assert tracker.target_position is None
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
    item = next_target(entry)
    coordinator = entry.runtime_data
    updates = []
    tracker.async_add_listener(lambda: updates.append(tracker.state))
    await advance(hass, freezer, item.aos + 5 * SECOND)
    assert tracker.target_position == position_at(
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
    assert tracker.target_position == aos_position(following)


async def test_settings_restored(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    await enable(hass, tracker)
    await tracker.async_set_target(RS44)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    tracker = entry.runtime_data.tracker
    assert tracker.enabled is True
    assert tracker.target_satellite == RS44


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
    await tracker.async_set_target(RS44)
    await hass.async_block_till_done()
    store = tracker_store(hass, entry.entry_id)
    assert store.key in hass_storage
    assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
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
        monkeypatch.setattr(tracker_module, "position_at", lambda *_args: None)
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


async def test_overlap_keeps_current_until_los(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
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
    assert tracker.target_pass == item
    assert positions(rotator)[-1] == position_command(
        entry, item, item.aos + 2 * SECOND
    )
    await advance(hass, freezer, item.los - SECOND)
    assert tracker.target_pass == item
    await advance(hass, freezer, item.los + SECOND)
    assert tracker.target_pass == rival
    assert tracker.state is TrackingState.TRACKING
    assert positions(rotator)[-1] == position_command(entry, rival, item.los + SECOND)


@pytest.mark.parametrize("azimuth", [0.0, 179.995, 180.005, 270.125, 359.996])
def test_aos_position_is_what_is_sent(azimuth):
    aos = datetime.fromisoformat(START)
    item = Pass(ISS, "ISS", aos, aos + SECOND, 40.0, aos, azimuth, 90.0)
    shown = aos_position(item)
    assert shown.elevation == 0.0
    assert 0.0 <= shown.azimuth < 360.0
    assert (shown.azimuth - rotator_azimuth(azimuth)) % 360.0 == 0.0
