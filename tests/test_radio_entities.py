"""Tests for the radio control entities."""

from datetime import timedelta

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers import entity_registry as er

from custom_components.satpasses.diagnostics import async_get_config_entry_diagnostics
from custom_components.satpasses.radio import radio_store
from custom_components.satpasses.transponders import labels

from .conftest import START, advance, enable, next_target, setup_entry, setup_radios

RS44 = 44909
SO50 = 27607
RS44_TRANSPONDER = "89NTmbqJEuTGW36fd386Fy"
RS44_BEACON = "YAiZ4rWyaGKZq93BXHYUEw"
SECOND = timedelta(seconds=1)
P = "satellite_passes_"
RADIO_CONTROL = f"switch.{P}radio_control"
LINK = f"switch.{P}link_rx_tx"
TRANSPONDER = f"select.{P}transponder"
TONE = f"select.{P}ctcss_tone"
POSITION = f"number.{P}passband_position"
OFFSET = f"number.{P}uplink_offset"
RESET_POSITION = f"button.{P}reset_position"
RESET_OFFSET = f"button.{P}reset_offset"
STATE = f"sensor.{P}radio_state"
DOWNLINK = f"sensor.{P}downlink_frequency"
UPLINK = f"sensor.{P}uplink_frequency"
QSO_UPLINK = f"sensor.{P}qso_uplink"
RX_FREQ = f"sensor.{P}rx_frequency"
TX_FREQ = f"sensor.{P}tx_frequency"
RX_CONNECTED = f"binary_sensor.{P}rx_connected"
TX_CONNECTED = f"binary_sensor.{P}tx_connected"
RADIO_ENTITIES = [
    RADIO_CONTROL,
    LINK,
    TRANSPONDER,
    TONE,
    POSITION,
    OFFSET,
    RESET_POSITION,
    RESET_OFFSET,
    STATE,
    DOWNLINK,
    UPLINK,
    QSO_UPLINK,
    RX_FREQ,
    TX_FREQ,
    RX_CONNECTED,
    TX_CONNECTED,
]


@pytest.fixture(autouse=True)
def _start_time(freezer):
    freezer.move_to(START)


async def start(hass, rx_radio, tx_radio, target=RS44, **options):
    entry, radio = await setup_radios(hass, rx_radio, tx_radio, **options)
    await entry.runtime_data.core.async_set_target(target)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry, radio


async def call(hass, domain, service, entity_id, **data):
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done()


async def test_entities_exist(hass, radio_feeds, rx_radio, tx_radio):
    await start(hass, rx_radio, tx_radio)
    for entity_id in RADIO_ENTITIES:
        assert hass.states.get(entity_id) is not None, entity_id


async def test_no_radio_entities_without_radios(hass, mock_feeds):
    await setup_entry(hass)
    for entity_id in RADIO_ENTITIES:
        assert hass.states.get(entity_id) is None


async def test_radios_without_rotator(hass, radio_feeds, rx_radio, tx_radio):
    await start(hass, rx_radio, tx_radio)
    assert hass.states.get(f"select.{P}target") is not None
    assert hass.states.get(f"sensor.{P}tracked_satellite") is not None
    assert hass.states.get(f"switch.{P}auto_track") is None
    assert hass.states.get(f"button.{P}stop") is None


async def test_radio_control_switch_connects(hass, radio_feeds, rx_radio, tx_radio):
    _entry, radio = await start(hass, rx_radio, tx_radio)
    assert hass.states.get(RADIO_CONTROL).state == STATE_OFF
    assert hass.states.get(LINK).state == STATE_ON
    await call(hass, "switch", "turn_on", RADIO_CONTROL)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert radio.enabled
    assert rx_radio.connections == 1
    assert tx_radio.connections == 1
    assert hass.states.get(RADIO_CONTROL).state == STATE_ON
    assert hass.states.get(RX_CONNECTED).state == STATE_ON
    assert hass.states.get(TX_CONNECTED).state == STATE_ON
    await call(hass, "switch", "turn_off", RADIO_CONTROL)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert not radio.enabled
    assert hass.states.get(RX_CONNECTED).state == STATE_OFF
    assert hass.states.get(TX_CONNECTED).state == STATE_OFF
    await call(hass, "switch", "turn_off", LINK)
    assert radio.linked is False
    assert hass.states.get(LINK).state == STATE_OFF


async def test_transponder_select(hass, radio_feeds, rx_radio, tx_radio):
    entry, radio = await start(hass, rx_radio, tx_radio)
    names = list(labels(radio.transponders))
    state = hass.states.get(TRANSPONDER)
    assert state.attributes["options"] == names
    assert "Mode V/U - Transponder" in names
    assert state.state == "Mode V/U - Transponder"
    await call(hass, "select", "select_option", TRANSPONDER, option="Mode U - Beacon")
    assert radio.transponder.description == "Mode U - Beacon"
    assert hass.states.get(TRANSPONDER).state == "Mode U - Beacon"

    await entry.runtime_data.core.async_set_target(SO50)
    await hass.async_block_till_done()
    state = hass.states.get(TRANSPONDER)
    assert state.attributes["options"] == list(labels(radio.transponders))
    assert state.attributes["options"] != names
    assert state.state == radio.transponder.description


async def test_transponder_unavailable_without_one(
    hass, radio_feeds, rx_radio, tx_radio
):
    await start(hass, rx_radio, tx_radio, target=25544)
    for entity_id in (TRANSPONDER, POSITION, OFFSET):
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE


async def test_position_number(hass, radio_feeds, rx_radio, tx_radio):
    entry, radio = await start(hass, rx_radio, tx_radio)
    state = hass.states.get(POSITION)
    assert state.attributes["min"] == -30_000
    assert state.attributes["max"] == 30_000
    assert state.attributes["step"] == 1
    assert state.attributes["mode"] == "box"
    assert state.attributes["unit_of_measurement"] == "Hz"
    assert float(state.state) == 0
    await call(hass, "number", "set_value", POSITION, value=5000)
    assert radio.tuning.position == 5000
    assert float(hass.states.get(POSITION).state) == 5000
    await entry.runtime_data.core.async_set_target(SO50)
    await hass.async_block_till_done()
    state = hass.states.get(POSITION)
    assert state.attributes["min"] == -10_000
    assert state.attributes["max"] == 10_000


async def test_position_follows_dial(hass, freezer, radio_feeds, rx_radio, tx_radio):
    entry, radio = await start(hass, rx_radio, tx_radio)
    item = next_target(entry, RS44)
    await enable(hass, radio)
    for second in range(1, 3):
        await advance(hass, freezer, item.aos + second * SECOND)
    rx_radio.frequency += 10_000
    await advance(hass, freezer, item.aos + 3 * SECOND)
    assert abs(float(hass.states.get(POSITION).state) - 10_000) <= 2


async def test_offset_and_tone_round_trip(hass, radio_feeds, rx_radio, tx_radio):
    _entry, radio = await start(hass, rx_radio, tx_radio)
    state = hass.states.get(OFFSET)
    assert state.attributes["min"] == -100_000
    assert state.attributes["max"] == 100_000
    await call(hass, "number", "set_value", OFFSET, value=-2500)
    assert radio.tuning.offset == -2500
    assert float(hass.states.get(OFFSET).state) == -2500

    state = hass.states.get(TONE)
    assert state.attributes["options"][:3] == ["None", "67.0", "69.3"]
    assert len(state.attributes["options"]) == 51
    assert state.state == "None"
    await call(hass, "select", "select_option", TONE, option="67.0")
    assert radio.tone == 67.0
    assert hass.states.get(TONE).state == "67.0"
    await call(hass, "select", "select_option", TONE, option="None")
    assert radio.tone is None
    assert hass.states.get(TONE).state == "None"


async def test_reset_buttons(hass, radio_feeds, rx_radio, tx_radio):
    _entry, radio = await start(
        hass, rx_radio, tx_radio, radios={"default_offset": 700}
    )
    await radio.async_set_position(4000)
    await radio.async_set_offset(-3000)
    await call(hass, "button", "press", RESET_POSITION)
    assert radio.tuning.position == 0
    assert radio.tuning.offset == -3000
    await call(hass, "button", "press", RESET_OFFSET)
    assert radio.tuning.offset == 700
    assert float(hass.states.get(OFFSET).state) == 700


async def test_frequency_sensors(hass, freezer, radio_feeds, rx_radio, tx_radio):
    entry, radio = await start(hass, rx_radio, tx_radio)
    t = radio.transponder
    state = hass.states.get(DOWNLINK)
    assert state.attributes["device_class"] == "frequency"
    assert state.attributes["unit_of_measurement"] == "Hz"
    assert "state_class" not in state.attributes
    assert float(state.state) == t.downlink_centre
    assert float(hass.states.get(UPLINK).state) == radio.uplink_hz
    assert hass.states.get(RX_FREQ).state == STATE_UNKNOWN
    registry = er.async_get(hass)
    assert (
        registry.async_get(RX_FREQ).options["sensor"]["suggested_display_precision"]
        == 0
    )
    item = next_target(entry, RS44)
    await enable(hass, radio)
    for second in range(1, 4):
        await advance(hass, freezer, item.aos + second * SECOND)
    assert radio.rx_hz is not None
    assert float(hass.states.get(RX_FREQ).state) == radio.rx_hz
    assert float(hass.states.get(TX_FREQ).state) == radio.tx_hz
    await radio.async_set_position(2000)
    await hass.async_block_till_done()
    assert float(hass.states.get(DOWNLINK).state) == radio.downlink_hz


async def test_qso_uplink_is_the_nominal_uplink(
    hass, freezer, radio_feeds, rx_radio, tx_radio
):
    entry, radio = await start(hass, rx_radio, tx_radio, radios={"default_offset": 700})
    nominal = radio.transponder.uplink_centre
    state = hass.states.get(QSO_UPLINK)
    assert state.attributes["device_class"] == "frequency"
    assert state.attributes["unit_of_measurement"] == "Hz"
    assert float(state.state) == nominal

    # Position, offset and Doppler move the uplink and the dial, but not this.
    item = next_target(entry, RS44)
    await enable(hass, radio)
    await radio.async_set_position(5000)
    await radio.async_set_offset(-3000)
    for second in range(1, 4):
        await advance(hass, freezer, item.aos + second * SECOND)
    assert float(hass.states.get(UPLINK).state) != nominal
    assert float(hass.states.get(TX_FREQ).state) != nominal
    assert float(hass.states.get(QSO_UPLINK).state) == nominal

    # It follows the transponder, and a beacon has no uplink.
    await call(hass, "select", "select_option", TRANSPONDER, option="Mode U - Beacon")
    assert hass.states.get(QSO_UPLINK).state == STATE_UNKNOWN
    await entry.runtime_data.core.async_set_target(SO50)
    await hass.async_block_till_done()
    assert float(hass.states.get(QSO_UPLINK).state) == radio.transponder.uplink_centre


async def test_radio_state_and_connected(hass, radio_feeds, rx_radio, tx_radio):
    _entry, radio = await start(hass, rx_radio, tx_radio)
    state = hass.states.get(STATE)
    assert state.state == "off"
    assert state.attributes["options"] == [
        "off",
        "idle",
        "waiting",
        "tracking",
        "disconnected",
    ]
    await rx_radio.close()
    await radio.async_set_enabled(True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(STATE).state == "disconnected"
    assert hass.states.get(RX_CONNECTED).state == STATE_OFF
    assert hass.states.get(TX_CONNECTED).state == STATE_ON


async def test_clearing_hosts_forgets_radios(
    hass, hass_storage, radio_feeds, rx_radio, tx_radio
):
    entry, radio = await start(hass, rx_radio, tx_radio)
    await radio.async_set_position(1000)
    registry = er.async_get(hass)
    assert all(registry.async_get(entity_id) for entity_id in RADIO_ENTITIES)
    assert radio_store(hass, entry.entry_id).key in hass_storage
    radios = {**entry.options["radios"], "rx_host": "", "tx_host": ""}
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "radios": radios}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert radio_store(hass, entry.entry_id).key not in hass_storage
    for entity_id in RADIO_ENTITIES:
        assert registry.async_get(entity_id) is None
        assert hass.states.get(entity_id) is None


async def test_diagnostics_show_radio_summary(hass, radio_feeds, rx_radio, tx_radio):
    entry, _radio = await start(hass, rx_radio, tx_radio)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["radio"] == {
        "state": "off",
        "enabled": False,
        "rx_connected": False,
        "tx_connected": False,
    }
    assert result["options"]["radios"]["rx_host"] == "**REDACTED**"
    assert "127.0.0.1" not in str(result)
