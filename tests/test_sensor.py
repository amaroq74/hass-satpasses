"""Tests for the sensors."""

from datetime import UTC, datetime, timedelta

import pytest
from custom_components.satpasses.sensor import NextPassSensor
from homeassistant.helpers import entity_registry as er

from custom_components.satpasses.const import AMSAT_URL, SATNOGS_URL
from custom_components.satpasses.elements import parse_amsat

from .conftest import DATA_AGE, NEXT_PASS, START, advance, setup_entry

PASS_KEYS = {
    "satellite",
    "norad_id",
    "aos",
    "los",
    "max_elevation",
    "max_elevation_time",
    "duration",
    "aos_azimuth",
    "los_azimuth",
}


@pytest.fixture(autouse=True)
def _start_time(freezer):
    freezer.move_to(START)


def assert_near(value: str, clock: str) -> None:
    """Check a timestamp is within 5 s of a time on the reference date."""
    expected = datetime.fromisoformat(f"2026-12-17T{clock}+00:00")
    assert abs(datetime.fromisoformat(value) - expected) < timedelta(seconds=5)


async def test_next_pass_state(hass, mock_feeds):
    await setup_entry(hass)
    state = hass.states.get(NEXT_PASS)
    assert_near(state.state, "01:07:40")
    assert state.attributes["min_elevation"] == 10
    passes = state.attributes["passes"]
    assert len(passes) == 10
    assert all(item["max_elevation"] >= 10 for item in passes)
    first = passes[0]
    assert set(first) == PASS_KEYS
    assert first["satellite"] == "RS-44"
    assert first["norad_id"] == 44909
    assert first["max_elevation"] == 17
    assert isinstance(first["aos_azimuth"], int)
    assert first["aos_azimuth"] in (6, 7)
    assert abs(first["duration"] - 1042) <= 5
    assert isinstance(first["duration"], int)
    assert datetime.fromisoformat(first["aos"]).utcoffset() == timedelta(0)
    assert_near(first["los"], "01:25:02")


async def test_list_changes_at_aos_and_los(hass, freezer, mock_feeds):
    await setup_entry(hass)
    await advance(hass, freezer, "2026-12-17 01:08:00+00:00")
    state = hass.states.get(NEXT_PASS)
    assert_near(state.state, "03:00:24")
    assert_near(state.attributes["passes"][0]["aos"], "01:07:40")

    await advance(hass, freezer, "2026-12-17 01:25:30+00:00")
    state = hass.states.get(NEXT_PASS)
    assert_near(state.state, "03:00:24")
    assert_near(state.attributes["passes"][0]["aos"], "03:00:24")


async def test_pass_count_limits_the_list(hass, mock_feeds):
    await setup_entry(hass, pass_count=3)
    assert len(hass.states.get(NEXT_PASS).attributes["passes"]) == 3


def test_passes_attribute_is_not_recorded():
    assert "passes" in NextPassSensor._unrecorded_attributes


async def test_no_passes_is_unknown_not_unavailable(hass, mock_feeds):
    await setup_entry(hass, satellites=[43700])
    state = hass.states.get(NEXT_PASS)
    assert state.state == "unknown"
    assert state.attributes["passes"] == []


async def test_data_age_sensor(hass, mock_feeds, amsat_text):
    await setup_entry(hass)
    epoch = parse_amsat(amsat_text)[44909].epoch
    state = hass.states.get(DATA_AGE)
    assert datetime.fromisoformat(state.state) == epoch.replace(microsecond=0)
    registry_entry = er.async_get(hass).async_get(DATA_AGE)
    assert registry_entry.entity_category == "diagnostic"


async def test_no_data_at_all_is_unavailable_then_recovers(
    hass, freezer, aioclient_mock, amsat_text
):
    aioclient_mock.get(AMSAT_URL, status=500)
    aioclient_mock.get(SATNOGS_URL, status=500)
    await setup_entry(hass)
    assert hass.states.get(NEXT_PASS).state == "unavailable"
    assert hass.states.get(DATA_AGE).state == "unavailable"

    aioclient_mock.clear_requests()
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    await advance(hass, freezer, datetime(2026, 12, 17, 1, 0, 5, tzinfo=UTC))
    assert_near(hass.states.get(NEXT_PASS).state, "01:07:40")
    assert hass.states.get(DATA_AGE).state != "unavailable"
