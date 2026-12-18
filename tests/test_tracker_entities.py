"""Tests for the antenna tracking entities."""

import asyncio
from datetime import timedelta

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_component import async_update_entity
from homeassistant.util import dt as dt_util

from custom_components.satpasses.const import AMSAT_URL, SATNOGS_URL
from custom_components.satpasses.coordinator import pass_as_dict
from custom_components.satpasses.diagnostics import async_get_config_entry_diagnostics
from custom_components.satpasses.pointing import (
    position_at,
    rotator_azimuth,
)
from custom_components.satpasses.tracker import TrackingState, tracker_store

from .conftest import (
    START,
    advance,
    enable,
    next_target,
    renumber,
    setup_entry,
    setup_station,
    wait_until,
)

SWITCH = "switch.satellite_passes_auto_track"
SELECT = "select.satellite_passes_target"
BUTTON = "button.satellite_passes_stop"
CONNECTED = "binary_sensor.satellite_passes_rotator_connected"
STATE = "sensor.satellite_passes_tracking_state"
TARGET_AZ = "sensor.satellite_passes_target_azimuth"
TARGET_EL = "sensor.satellite_passes_target_elevation"
ANTENNA_AZ = "sensor.satellite_passes_antenna_azimuth"
ANTENNA_EL = "sensor.satellite_passes_antenna_elevation"
TRACKED = "sensor.satellite_passes_tracked_satellite"
ALL = [
    SWITCH,
    SELECT,
    BUTTON,
    CONNECTED,
    STATE,
    TARGET_AZ,
    TARGET_EL,
    ANTENNA_AZ,
    ANTENNA_EL,
]
SECOND = timedelta(seconds=1)
MISSING_SATELLITE = 99999


def registry_precision(hass, entity_id: str) -> int:
    options = er.async_get(hass).async_get(entity_id).options
    return options["sensor"]["suggested_display_precision"]


@pytest.fixture(autouse=True)
def _start_time(freezer):
    freezer.move_to(START)


async def test_no_tracker_entities_without_host(hass, mock_feeds):
    await setup_entry(hass)
    for entity_id in ALL:
        assert hass.states.get(entity_id) is None


async def test_entities_exist_with_host(hass, mock_feeds, rotator):
    await setup_station(hass, rotator)
    for entity_id in ALL:
        assert hass.states.get(entity_id) is not None


async def test_switch_turns_tracking_on_and_off(hass, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    assert hass.states.get(SWITCH).state == STATE_OFF
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": SWITCH}, blocking=True
    )
    assert tracker.enabled
    assert hass.states.get(SWITCH).state == STATE_ON
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )
    assert not tracker.enabled
    assert hass.states.get(SWITCH).state == STATE_OFF


async def test_target_options(hass, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    core = entry.runtime_data.core
    state = hass.states.get(SELECT)
    assert state.attributes["options"] == ["Next pass", "ISS", "RS-44"]
    assert state.state == "Next pass"
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": SELECT, "option": "RS-44"},
        blocking=True,
    )
    assert core.target_satellite == 44909
    assert hass.states.get(SELECT).state == "RS-44"
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": SELECT, "option": "Next pass"},
        blocking=True,
    )
    assert core.target_satellite is None


async def test_target_options_follow_orbital_data(
    hass, mock_feeds, rotator, monkeypatch
):
    entry, _tracker = await setup_station(hass, rotator)
    coordinator = entry.runtime_data
    found = coordinator.elements_for
    monkeypatch.setattr(
        coordinator, "elements_for", lambda n: None if n == 44909 else found(n)
    )
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert hass.states.get(SELECT).attributes["options"] == ["Next pass", "ISS"]


async def test_target_duplicate_names(hass, aioclient_mock, amsat_text, rotator):
    lines = amsat_text.splitlines()
    index = lines.index("RS-44")
    copy = [
        "RS-44",
        renumber(lines[index + 1], 44910),
        renumber(lines[index + 2], 44910),
    ]
    aioclient_mock.get(AMSAT_URL, text=amsat_text + "\n".join(copy) + "\n")
    aioclient_mock.get(SATNOGS_URL, json=[])
    entry, _tracker = await setup_station(
        hass, rotator, satellites=[25544, 44909, 44910]
    )
    core = entry.runtime_data.core
    options = hass.states.get(SELECT).attributes["options"]
    assert options == ["Next pass", "ISS", "RS-44 (44909)", "RS-44 (44910)"]
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": SELECT, "option": "RS-44 (44910)"},
        blocking=True,
    )
    assert core.target_satellite == 44910


async def test_stop_button(hass, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    await enable(hass, tracker)
    assert hass.states.get(SWITCH).state == STATE_ON
    await hass.services.async_call(
        "button", "press", {"entity_id": BUTTON}, blocking=True
    )
    assert "S" in rotator.commands
    assert hass.states.get(SWITCH).state == STATE_OFF


async def test_stop_button_unreachable(hass, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    await tracker.async_set_enabled(True)
    await hass.async_block_till_done(wait_background_tasks=True)
    await rotator.close()
    with pytest.raises(HomeAssistantError) as err:
        await hass.services.async_call(
            "button", "press", {"entity_id": BUTTON}, blocking=True
        )
    assert err.value.translation_key == "stop_failed"
    assert hass.states.get(SWITCH).state == STATE_OFF


async def test_antenna_sensors_unavailable_during_stop(hass, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    rotator.hold = asyncio.Event()
    press = hass.async_create_task(
        hass.services.async_call(
            "button", "press", {"entity_id": BUTTON}, blocking=True
        )
    )
    await wait_until(lambda: "S" in rotator.commands)
    assert tracker.connected
    assert not tracker.enabled
    for entity_id in (ANTENNA_AZ, ANTENNA_EL, CONNECTED):
        await async_update_entity(hass, entity_id)
    assert hass.states.get(ANTENNA_AZ).state == STATE_UNAVAILABLE
    assert hass.states.get(ANTENNA_EL).state == STATE_UNAVAILABLE
    assert hass.states.get(CONNECTED).state == STATE_OFF
    rotator.hold.set()
    await press


async def test_tracking_state_sensor(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    state = hass.states.get(STATE)
    assert state.state == "off"
    assert state.attributes["options"] == [
        "off",
        "idle",
        "waiting",
        "tracking",
        "disconnected",
    ]
    assert state.attributes["device_class"] == "enum"
    await enable(hass, tracker)
    state = hass.states.get(STATE)
    assert state.state == "waiting"
    assert state.attributes["target"] == pass_as_dict(item)
    await advance(hass, freezer, item.aos + SECOND)
    state = hass.states.get(STATE)
    assert state.state == "tracking"
    target = entry.runtime_data.core.target_pass
    assert state.attributes["target"] == pass_as_dict(target)
    assert tracker.state is TrackingState.TRACKING


async def test_position_sensors(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    # Waiting: the AOS position requested from the antenna.
    assert hass.states.get(STATE).state == "waiting"
    assert rotator.commands[0] == f"P {rotator_azimuth(item.aos_azimuth):.2f} 0.00"
    assert float(hass.states.get(TARGET_AZ).state) == rotator_azimuth(item.aos_azimuth)
    assert hass.states.get(TARGET_EL).state == "0.0"
    moment = item.aos + 30 * SECOND
    await advance(hass, freezer, moment)
    coordinator = entry.runtime_data
    position = position_at(
        coordinator.elements_for(item.norad_id), coordinator.station, moment
    )
    az = hass.states.get(TARGET_AZ)
    el = hass.states.get(TARGET_EL)
    assert az.state == str(rotator_azimuth(position.azimuth))
    assert -180.0 < float(az.state) <= 180.0
    assert el.state == str(round(position.elevation, 2))
    for state in (az, el):
        assert state.attributes["unit_of_measurement"] == "°"
        assert registry_precision(hass, state.entity_id) == 2
    await advance(hass, freezer, item.los + 5 * SECOND)
    following = next_target(entry)
    assert float(hass.states.get(TARGET_AZ).state) == rotator_azimuth(
        following.aos_azimuth
    )
    assert hass.states.get(TARGET_EL).state == "0.0"


async def test_target_sensors_unknown_when_idle(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(
        hass, rotator, satellites=[25544, MISSING_SATELLITE]
    )
    await entry.runtime_data.core.async_set_target(MISSING_SATELLITE)
    await enable(hass, tracker)
    await advance(hass, freezer, dt_util.utcnow() + SECOND)
    assert hass.states.get(STATE).state == "idle"
    assert hass.states.get(TARGET_AZ).state == STATE_UNKNOWN
    assert hass.states.get(TARGET_EL).state == STATE_UNKNOWN


async def test_only_elevations_have_statistics(hass, mock_feeds, rotator):
    # Averaging azimuths across north would be wrong: 1° and 359° give 180°.
    await setup_station(hass, rotator)
    registry = er.async_get(hass)
    for entity_id in (TARGET_AZ, ANTENNA_AZ):
        assert registry.async_get(entity_id).capabilities is None
    for entity_id in (TARGET_EL, ANTENNA_EL):
        assert registry.async_get(entity_id).capabilities == {
            "state_class": "measurement"
        }


async def test_entities_write_only_on_change(hass, freezer, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await enable(hass, tracker)
    await advance(hass, freezer, item.aos + SECOND)
    unchanged = (SWITCH, SELECT, CONNECTED, STATE, ANTENNA_AZ, ANTENNA_EL)
    before = {entity_id: hass.states.get(entity_id).last_reported for entity_id in ALL}
    await advance(hass, freezer, item.aos + 2 * SECOND)
    for entity_id in unchanged:
        assert hass.states.get(entity_id).last_reported == before[entity_id], entity_id


async def test_antenna_sensors(hass, freezer, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    assert hass.states.get(ANTENNA_AZ).state == STATE_UNAVAILABLE
    assert hass.states.get(ANTENNA_EL).state == STATE_UNAVAILABLE
    rotator.position = (-90.004, 30.456)
    await enable(hass, tracker)
    await advance(hass, freezer, dt_util.utcnow() + SECOND)
    assert tracker.antenna_position == (-90.004, 30.456)
    assert hass.states.get(ANTENNA_AZ).state == "-90.0"
    assert hass.states.get(ANTENNA_EL).state == "30.46"
    assert hass.states.get(ANTENNA_AZ).attributes["unit_of_measurement"] == "°"
    for entity_id in (ANTENNA_AZ, ANTENNA_EL):
        assert registry_precision(hass, entity_id) == 2
    rotator.position = (-180.0, 10.0)  # due south is shown as 180
    await advance(hass, freezer, dt_util.utcnow() + 10 * SECOND)
    assert hass.states.get(ANTENNA_AZ).state == "180.0"
    await tracker.async_set_enabled(False)
    await hass.async_block_till_done()
    assert hass.states.get(ANTENNA_AZ).state == STATE_UNAVAILABLE
    assert hass.states.get(ANTENNA_EL).state == STATE_UNAVAILABLE


async def test_connected_sensor(hass, mock_feeds, rotator):
    _entry, tracker = await setup_station(hass, rotator)
    state = hass.states.get(CONNECTED)
    assert state.state == STATE_OFF
    assert state.attributes["device_class"] == "connectivity"
    await enable(hass, tracker)
    assert hass.states.get(CONNECTED).state == STATE_ON
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": SWITCH}, blocking=True
    )
    assert hass.states.get(CONNECTED).state == STATE_OFF


async def test_diagnostics_tracker(hass, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    await enable(hass, tracker)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["tracker"] == {
        "state": tracker.state.value,
        "enabled": True,
        "connected": True,
    }


async def test_diagnostics_without_rotator(hass, mock_feeds):
    entry = await setup_entry(hass)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["tracker"] is None


async def test_diagnostics_core(hass, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    await entry.runtime_data.core.async_set_target(44909)
    await hass.async_block_till_done()
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["core"] == {"target_satellite": 44909, "in_pass": False}
    entry = await setup_entry(hass)
    result = await async_get_config_entry_diagnostics(hass, entry)
    assert result["core"] is None


async def test_unload_removes_entities(hass, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH).state == STATE_UNAVAILABLE


async def test_removing_host_forgets_tracker(hass, hass_storage, mock_feeds, rotator):
    entry, tracker = await setup_station(hass, rotator)
    await enable(hass, tracker)
    rotator_options = entry.options["rotator"]
    registry = er.async_get(hass)
    assert all(registry.async_get(entity_id) for entity_id in ALL)

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "rotator": {**rotator_options, "host": ""}}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert tracker_store(hass, entry.entry_id).key not in hass_storage
    for entity_id in ALL:
        assert registry.async_get(entity_id) is None
        assert hass.states.get(entity_id) is None
    assert registry.async_get(TRACKED) is None
    assert hass.states.get("sensor.satellite_passes_next_pass") is not None

    hass.config_entries.async_update_entry(
        entry, options={**entry.options, "rotator": rotator_options}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert entry.runtime_data.tracker.enabled is False
    assert hass.states.get(SWITCH).state == STATE_OFF
    assert rotator.connections == 1


async def test_tracked_satellite_sensor(hass, freezer, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    other = 25544 if item.norad_id == 44909 else 44909
    assert hass.states.get(TRACKED).state == item.satellite
    await advance(hass, freezer, item.aos + SECOND)
    assert hass.states.get(TRACKED).state == item.satellite
    await entry.runtime_data.core.async_set_target(other)
    await hass.async_block_till_done()
    expected = next_target(entry, other)
    assert expected.satellite != item.satellite
    assert hass.states.get(TRACKED).state == expected.satellite


async def test_tracked_satellite_unknown_without_target(
    hass, freezer, mock_feeds, rotator
):
    entry, _tracker = await setup_station(
        hass, rotator, satellites=[25544, MISSING_SATELLITE]
    )
    await entry.runtime_data.core.async_set_target(MISSING_SATELLITE)
    await hass.async_block_till_done()
    assert hass.states.get(TRACKED).state == STATE_UNKNOWN


async def test_entity_ids_unchanged(hass, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    registry = er.async_get(hass)
    keys = {
        SWITCH: "auto_track",
        SELECT: "target",
        BUTTON: "stop",
        CONNECTED: "rotator_connected",
        STATE: "tracking_state",
        TARGET_AZ: "target_azimuth",
        TARGET_EL: "target_elevation",
        ANTENNA_AZ: "antenna_azimuth",
        ANTENNA_EL: "antenna_elevation",
    }
    assert set(keys) == set(ALL)
    for entity_id, key in keys.items():
        item = registry.async_get(entity_id)
        assert item is not None, entity_id
        assert item.unique_id == f"{entry.entry_id}_{key}"
        assert hass.states.get(entity_id) is not None
