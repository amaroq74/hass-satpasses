"""Tests for the Tracked AOS sensor."""

from datetime import timedelta

from homeassistant.const import STATE_UNKNOWN
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.satpasses.coordinator import pass_as_dict

from .conftest import advance, next_target, setup_entry, setup_station

TRACKED_AOS = "sensor.satellite_passes_tracked_aos"
NEXT_PASS = "sensor.satellite_passes_next_pass"
SECOND = timedelta(seconds=1)


def shown(hass):
    """Return the sensor's AOS as a datetime."""
    return dt_util.parse_datetime(hass.states.get(TRACKED_AOS).state)


def in_seconds(moment):
    return moment.replace(microsecond=0)


async def test_matches_next_pass(hass, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    state = hass.states.get(TRACKED_AOS)
    assert state.attributes["device_class"] == "timestamp"
    assert shown(hass) == in_seconds(item.aos)
    assert hass.states.get(TRACKED_AOS).state == hass.states.get(NEXT_PASS).state
    attributes = pass_as_dict(item)
    for key in ("satellite", "los", "max_elevation", "aos_azimuth", "los_azimuth"):
        assert state.attributes[key] == attributes[key]


async def test_follows_a_chosen_satellite(hass, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    soonest = next_target(entry)
    other = 25544 if soonest.norad_id == 44909 else 44909
    await entry.runtime_data.core.async_set_target(other)
    await hass.async_block_till_done()
    chosen = next_target(entry, other)
    assert chosen.aos > soonest.aos  # Next pass would show the other one
    assert shown(hass) == in_seconds(chosen.aos)
    assert hass.states.get(TRACKED_AOS).attributes["satellite"] == chosen.satellite
    assert hass.states.get(TRACKED_AOS).state != hass.states.get(NEXT_PASS).state


async def test_during_the_pass_then_the_next(hass, freezer, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await advance(hass, freezer, item.aos + 30 * SECOND)
    assert shown(hass) == in_seconds(item.aos)  # AOS stays: "minutes ago"
    await advance(hass, freezer, item.los + SECOND)
    following = next_target(entry)
    assert following.aos > item.los
    assert shown(hass) == in_seconds(following.aos)


async def test_unknown_without_a_pass(hass, mock_feeds, rotator):
    await setup_station(hass, rotator, min_elevation=89.9)
    assert hass.states.get(TRACKED_AOS).state == STATE_UNKNOWN


async def test_only_with_rotator_or_radios(hass, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    registry = er.async_get(hass)
    assert registry.async_get(TRACKED_AOS) is not None
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "rotator": {**entry.options["rotator"], "host": ""}},
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert registry.async_get(TRACKED_AOS) is None
    assert hass.states.get(TRACKED_AOS) is None


async def test_none_without_rotator_or_radios(hass, mock_feeds):
    await setup_entry(hass)
    assert hass.states.get(TRACKED_AOS) is None
