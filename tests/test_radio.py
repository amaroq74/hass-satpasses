"""Tests for the radio controller: Doppler tuning and following the dials."""

import asyncio
import logging
from datetime import timedelta

import pytest
from homeassistant.util import dt as dt_util

from custom_components.satpasses.hamlib import RigctldClient
from custom_components.satpasses.radio import RadioState
from custom_components.satpasses.tuning import (
    Tuning,
    downlink_at,
    rx_dial,
    tx_dial,
    uplink_at,
)

from .conftest import (
    START,
    advance,
    enable,
    next_target,
    positions,
    setup_radios,
    tick,
    wait_until,
)

ISS = 25544
RS44 = 44909
SO50 = 27607
RS44_TRANSPONDER = "89NTmbqJEuTGW36fd386Fy"
RS44_BEACON = "YAiZ4rWyaGKZq93BXHYUEw"
SECOND = timedelta(seconds=1)


@pytest.fixture(autouse=True)
def _start_time(freezer):
    freezer.move_to(START)


async def start(hass, rx_radio, tx_radio, target=RS44, **options):
    """Set up the radios with Target set; return entry, controller and pass."""
    entry, radio = await setup_radios(hass, rx_radio, tx_radio, **options)
    await entry.runtime_data.core.async_set_target(target)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry, radio, next_target(entry, target)


def sets(server) -> list[str]:
    """Return the frequencies a fake radio was set to."""
    return [command for command in server.commands if command.startswith("F ")]


def rate(entry) -> float:
    """Return this second's range rate."""
    return entry.runtime_data.core.target_position.range_rate


async def in_pass(hass, freezer, radio, rx_radio, tx_radio, item, seconds=2):
    """Turn Radio control on and run the first seconds of the pass."""
    await enable(hass, radio)
    for second in range(1, seconds + 1):
        await advance(hass, freezer, item.aos + second * SECOND)
    rx_radio.commands.clear()
    tx_radio.commands.clear()


async def test_off_by_default_and_no_connection(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    _entry, radio, item = await start(hass, rx_radio, tx_radio)
    assert radio.enabled is False
    assert radio.linked is True
    assert radio.state is RadioState.OFF
    for second in range(1, 4):
        await advance(hass, freezer, item.aos + second * SECOND)
    assert rx_radio.connections == 0
    assert tx_radio.connections == 0
    assert radio.rx_connected is False
    assert radio.tx_connected is False
    assert radio.state is RadioState.OFF


async def test_pretunes_at_aos(hass, freezer, radio_feeds, rx_radio, tx_radio):
    entry, radio, item = await start(hass, rx_radio, tx_radio)
    core = entry.runtime_data.core
    now = dt_util.utcnow()
    assert item.aos > now + 10 * SECOND
    t = radio.transponder
    assert t.uuid == RS44_TRANSPONDER
    assert radio.satellite == RS44
    await enable(hass, radio)
    for second in range(1, 6):
        await advance(hass, freezer, now + second * SECOND)
    assert radio.state is RadioState.WAITING
    aos_rate = core.aos_range_rate
    rx = rx_dial(downlink_at(t, Tuning()), aos_rate)
    tx = tx_dial(uplink_at(t, Tuning()), aos_rate)
    assert rx_radio.commands == [f"F {rx}", "f"]
    assert tx_radio.commands == [f"F {tx}", "f"]
    assert radio.rx_hz == rx
    assert radio.tx_hz == tx
    assert radio.downlink_hz == t.downlink_centre
    assert radio.uplink_hz == t.uplink_centre


async def test_tunes_every_second_with_doppler(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    entry, radio, item = await start(hass, rx_radio, tx_radio)
    t = radio.transponder
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    assert radio.state is RadioState.TRACKING
    seen = set()
    for second in range(3, 6):
        await advance(hass, freezer, item.aos + second * SECOND)
        now_rate = rate(entry)
        seen.add(now_rate)
        rx = rx_dial(downlink_at(t, Tuning()), now_rate)
        tx = tx_dial(uplink_at(t, Tuning()), now_rate)
        assert rx_radio.commands == ["f", f"F {rx}", "f"]
        assert tx_radio.commands == [f"F {tx}", "f"]  # linked: TX is not read
        assert radio.rx_hz == rx
        assert radio.tx_hz == tx
        rx_radio.commands.clear()
        tx_radio.commands.clear()
    assert len(seen) == 3


async def test_rx_dial_moves_position_and_uplink(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    entry, radio, item = await start(hass, rx_radio, tx_radio)
    t = radio.transponder
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    before = radio.tuning
    rx_radio.frequency += 10_000
    await advance(hass, freezer, item.aos + 3 * SECOND)
    assert abs(radio.tuning.position - before.position - 10_000) <= 2
    assert radio.tuning.offset == before.offset
    unturned = tx_dial(uplink_at(t, before), rate(entry))
    (sent,) = sets(tx_radio)
    assert abs(int(sent.split()[1]) - (unturned - 10_000)) <= 2  # inverting


async def test_delinked_rx_dial_keeps_uplink(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    entry, radio, item = await start(hass, rx_radio, tx_radio)
    t = radio.transponder
    await radio.async_set_linked(False)
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    before = radio.tuning
    uplink = radio.uplink_hz
    rx_radio.frequency += 10_000
    await advance(hass, freezer, item.aos + 3 * SECOND)
    assert abs(radio.tuning.position - before.position - 10_000) <= 2
    assert abs(radio.tuning.offset - before.offset - 10_000) <= 2  # inverting
    assert abs(radio.uplink_hz - uplink) <= 2
    (sent,) = sets(tx_radio)
    assert abs(int(sent.split()[1]) - tx_dial(uplink, rate(entry))) <= 2
    assert t.inverting


async def test_delinked_tx_dial_sets_offset(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    _entry, radio, item = await start(hass, rx_radio, tx_radio)
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    tx_radio.frequency += 3_000
    await advance(hass, freezer, item.aos + 3 * SECOND)
    assert radio.tuning == Tuning()  # linked: Home Assistant's frequency wins
    assert tx_radio.commands[0].startswith("F ")
    await radio.async_set_linked(False)
    await advance(hass, freezer, item.aos + 4 * SECOND)
    assert radio.tuning == Tuning()
    tx_radio.commands.clear()
    tx_radio.frequency += 3_000
    await advance(hass, freezer, item.aos + 5 * SECOND)
    assert tx_radio.commands[0] == "f"
    assert radio.tuning.position == 0
    assert abs(radio.tuning.offset - 3_000) <= 2


async def test_quantising_radio_not_a_dial_turn(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    _entry, radio, item = await start(hass, rx_radio, tx_radio)
    rx_radio.step = 5_000
    tx_radio.step = 5_000
    await radio.async_set_linked(False)
    await enable(hass, radio)
    for second in range(1, 11):
        await advance(hass, freezer, item.aos + second * SECOND)
        assert radio.tuning == Tuning()
    assert len(sets(rx_radio)) >= 10
    assert rx_radio.frequency % 5_000 == 0


async def test_first_second_of_pass_ignores_dial(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    entry, radio, item = await start(hass, rx_radio, tx_radio)
    t = radio.transponder
    await radio.async_set_position(2_000)
    await enable(hass, radio)
    await advance(hass, freezer, item.aos - 2 * SECOND)
    await advance(hass, freezer, item.aos - SECOND)
    pretuned = rx_dial(
        downlink_at(t, Tuning(2_000, 0)), entry.runtime_data.core.aos_range_rate
    )
    assert rx_radio.commands == [f"F {pretuned}", "f"]  # no dial reads
    rx_radio.frequency += 1_000_000
    rx_radio.commands.clear()
    await advance(hass, freezer, item.aos + SECOND)
    assert radio.tuning.position == 2_000
    rx = rx_dial(downlink_at(t, Tuning(2_000, 0)), rate(entry))
    assert rx_radio.commands == [f"F {rx}", "f"]
    assert rx_radio.frequency == rx
    await advance(hass, freezer, item.aos + 2 * SECOND)
    assert radio.tuning.position == 2_000


async def test_set_position_retunes_and_skips_dial(
    hass, freezer, radio_feeds, rx_radio, tx_radio, hass_storage
):
    entry, radio, item = await start(hass, rx_radio, tx_radio)
    t = radio.transponder
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    await radio.async_set_position(5_000)
    saved = hass_storage[f"satpasses.{entry.entry_id}.radio"]["data"]
    assert saved["memory"][t.uuid]["position"] == 5_000
    rx_radio.frequency += 2_000  # not read in the second after the change
    await advance(hass, freezer, item.aos + 3 * SECOND)
    assert radio.tuning == Tuning(5_000, 0)
    rx = rx_dial(downlink_at(t, Tuning(5_000, 0)), rate(entry))
    assert rx_radio.commands == [f"F {rx}", "f"]
    await radio.async_set_position(1_000_000)  # clamped to the passband
    assert radio.tuning.position == radio.position_limit == 30_000


async def test_single_frequency_correction(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    entry, radio, item = await start(hass, rx_radio, tx_radio, target=SO50)
    t = radio.transponder
    assert t.single and t.has_uplink
    assert radio.position_limit == 10_000
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    rx_radio.frequency += 1_500
    await advance(hass, freezer, item.aos + 3 * SECOND)
    assert abs(radio.tuning.position - 1_500) <= 1
    assert radio.tuning.offset == 0
    (sent,) = sets(tx_radio)
    assert sent == f"F {tx_dial(uplink_at(t, Tuning()), rate(entry))}"


async def test_downlink_only_tunes_rx(hass, freezer, radio_feeds, rx_radio, tx_radio):
    entry, radio, _item = await start(hass, rx_radio, tx_radio)
    await radio.async_set_transponder(RS44_BEACON)
    t = radio.transponder
    assert not t.has_uplink
    assert radio.uplink_hz is None
    await enable(hass, radio)
    now = dt_util.utcnow()
    for second in range(1, 4):
        await advance(hass, freezer, now + second * SECOND)
    aos_rate = entry.runtime_data.core.aos_range_rate
    assert rx_radio.commands == [f"F {rx_dial(t.downlink_centre, aos_rate)}", "f"]
    assert tx_radio.commands == []
    assert radio.tx_hz is None


async def test_memory_per_transponder(hass, freezer, radio_feeds, rx_radio, tx_radio):
    entry, radio, _item = await start(hass, rx_radio, tx_radio)
    assert radio.transponder.uuid == RS44_TRANSPONDER
    await radio.async_set_position(1_234)
    await radio.async_set_offset(-56)
    await radio.async_set_transponder(RS44_BEACON)
    assert radio.transponder.uuid == RS44_BEACON
    assert radio.tuning == Tuning(0, 0)
    await radio.async_set_transponder(RS44_TRANSPONDER)
    assert radio.tuning == Tuning(1_234, -56)
    await radio.async_set_transponder(RS44_BEACON)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    radio = entry.runtime_data.radio
    assert radio.transponder.uuid == RS44_BEACON  # the choice is remembered
    await radio.async_set_transponder(RS44_TRANSPONDER)
    assert radio.tuning == Tuning(1_234, -56)


async def test_dial_change_survives_reload(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    entry, radio, item = await start(hass, rx_radio, tx_radio)
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    rx_radio.frequency += 10_000
    await advance(hass, freezer, item.aos + 3 * SECOND)
    turned = radio.tuning
    assert turned.position != 0
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    radio = entry.runtime_data.radio
    assert radio.enabled is True
    assert radio.tuning == turned


async def test_reset_offset_uses_default(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    _entry, radio, _item = await start(
        hass, rx_radio, tx_radio, radios={"default_offset": -250}
    )
    assert radio.tuning == Tuning(0, -250)
    await radio.async_set_offset(1_000)
    await radio.async_set_position(-3_000)
    assert radio.tuning == Tuning(-3_000, 1_000)
    await radio.async_reset_offset()
    assert radio.tuning == Tuning(-3_000, -250)
    await radio.async_reset_position()
    assert radio.tuning == Tuning(0, -250)


async def test_one_radio_down(hass, freezer, radio_feeds, rx_radio, tx_radio, caplog):
    _entry, radio, item = await start(hass, rx_radio, tx_radio)
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    await tx_radio.close()
    for second in range(3, 15):
        before = len(sets(rx_radio))
        await advance(hass, freezer, item.aos + second * SECOND)
        assert len(sets(rx_radio)) == before + 1
    assert radio.tx_connected is False
    assert radio.rx_connected is True
    assert radio.state is RadioState.DISCONNECTED
    warnings = [
        record
        for record in caplog.records
        if record.levelno == logging.WARNING and "TX radio" in record.getMessage()
    ]
    assert len(warnings) == 1


async def test_one_radio_down_antenna_keeps_tracking(
    hass, freezer, radio_feeds, rx_radio, tx_radio, rotator
):
    entry, radio, item = await start(
        hass, rx_radio, tx_radio, rotator={"host": "127.0.0.1", "port": rotator.port}
    )
    await enable(hass, entry.runtime_data.tracker)
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    await tx_radio.close()
    for second in range(3, 15):
        before_rx = len(sets(rx_radio))
        before_p = len(positions(rotator))
        await advance(hass, freezer, item.aos + second * SECOND)
        assert len(sets(rx_radio)) == before_rx + 1
        assert len(positions(rotator)) == before_p + 1
    assert radio.state is RadioState.DISCONNECTED


async def test_off_on_while_connecting_reconnects(
    hass, freezer, radio_feeds, rx_radio, tx_radio, monkeypatch
):
    _entry, radio, item = await start(hass, rx_radio, tx_radio)
    gate = asyncio.Event()  # holds the connect attempts
    release = asyncio.Event()  # holds their cancellation
    cancelled = []
    connect = RigctldClient.connect

    async def slow_connect(self):
        try:
            await gate.wait()
        except asyncio.CancelledError:
            cancelled.append(self)
            await release.wait()
            raise
        await connect(self)

    monkeypatch.setattr(RigctldClient, "connect", slow_connect)
    await radio.async_set_enabled(True)
    off = hass.async_create_task(radio.async_set_enabled(False))
    await wait_until(lambda: len(cancelled) == 2)  # off waits for the connects
    await radio.async_set_enabled(True)  # on again before off has finished
    gate.set()
    release.set()
    await off
    await hass.async_block_till_done(wait_background_tasks=True)
    assert radio.enabled is True
    assert radio.rx_connected is True
    assert radio.tx_connected is True
    assert len(sets(rx_radio)) == 1  # pretuned on connecting
    assert len(sets(tx_radio)) == 1
    await advance(hass, freezer, item.aos + SECOND)
    assert len(sets(rx_radio)) == 2
    assert len(sets(tx_radio)) == 2


async def test_reconnects_and_retunes(hass, freezer, radio_feeds, rx_radio, tx_radio):
    _entry, radio, item = await start(hass, rx_radio, tx_radio)
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    await rx_radio.drop()
    await advance(hass, freezer, item.aos + 3 * SECOND)
    assert radio.rx_connected is False
    assert rx_radio.connections == 1
    rx_radio.frequency += 50_000  # turned while disconnected: not a dial turn
    await advance(hass, freezer, item.aos + 8 * SECOND)
    assert rx_radio.connections == 2
    assert radio.rx_connected is True
    assert radio.state is RadioState.TRACKING
    await advance(hass, freezer, item.aos + 9 * SECOND)
    assert radio.tuning == Tuning()


async def test_disable_disconnects(hass, freezer, radio_feeds, rx_radio, tx_radio):
    _entry, radio, item = await start(hass, rx_radio, tx_radio)
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    assert rx_radio.open_connections == 1
    await radio.async_set_enabled(False)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert rx_radio.open_connections == 0
    assert tx_radio.open_connections == 0
    await advance(hass, freezer, item.aos + 3 * SECOND)
    assert rx_radio.commands == []
    assert radio.state is RadioState.OFF


async def test_no_transponders_is_idle(
    hass, freezer, radio_feeds, rx_radio, tx_radio, caplog
):
    _entry, radio, item = await start(hass, rx_radio, tx_radio, target=ISS)
    await enable(hass, radio)
    for second in (-2, -1, 1, 2):
        await advance(hass, freezer, item.aos + second * SECOND)
    assert radio.satellite == ISS
    assert radio.transponders == []
    assert radio.transponder is None
    assert radio.tuning is None
    assert radio.downlink_hz is None
    assert radio.state is RadioState.IDLE
    assert sets(rx_radio) == []
    assert sets(tx_radio) == []
    assert "Traceback" not in caplog.text
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)


async def test_skips_busy_tick(hass, freezer, radio_feeds, rx_radio, tx_radio):
    entry, radio, item = await start(hass, rx_radio, tx_radio)
    t = radio.transponder
    await in_pass(hass, freezer, radio, rx_radio, tx_radio, item)
    rx_radio.hold = asyncio.Event()
    await tick(hass, freezer, item.aos + 3 * SECOND)
    held_rate = rate(entry)
    await wait_until(lambda: len(rx_radio.commands) == 1)
    await tick(hass, freezer, item.aos + 4 * SECOND)
    for _ in range(100):
        await asyncio.sleep(0)
    assert rx_radio.commands == ["f"]
    assert tx_radio.commands == []
    rx_radio.hold.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    await advance(hass, freezer, item.aos + 5 * SECOND)
    first = rx_dial(downlink_at(t, Tuning()), held_rate)
    second = rx_dial(downlink_at(t, Tuning()), rate(entry))
    assert rx_radio.commands == ["f", f"F {first}", "f", "f", f"F {second}", "f"]
    assert len(sets(tx_radio)) == 2
