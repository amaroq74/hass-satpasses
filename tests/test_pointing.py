"""Tests for antenna pointing."""

from datetime import UTC, datetime, timedelta

import pytest
from skyfield.api import EarthSatellite, wgs84

from custom_components.satpasses.elements import make_element_set, parse_amsat
from custom_components.satpasses.pointing import (
    Position,
    choose_target,
    position_at,
    rotator_azimuth,
    rotator_elevation,
    same_pass,
)
from custom_components.satpasses.predictor import Pass, Station, _timescale

STATION = Station(40.0, -100.0, 500)
NOW = datetime(2026, 12, 17, tzinfo=UTC)


def make_pass(norad_id: int, aos: float, los: float, max_elevation: float) -> Pass:
    """Build a pass from minutes relative to NOW."""
    rise, fall = NOW + timedelta(minutes=aos), NOW + timedelta(minutes=los)
    middle = rise + (fall - rise) / 2
    return Pass(norad_id, str(norad_id), rise, fall, max_elevation, middle, 0.0, 180.0)


@pytest.mark.parametrize(
    ("true", "sent"),
    [
        (0, 0.0),
        (90, 90.0),
        (179.99, 179.99),
        (180, 180.0),
        (180.004, 180.0),
        (180.01, -179.99),
        (270, -90.0),
        (12.345678, 12.35),
        (359.99, -0.01),
        (359.997, 0.0),
        (360, 0.0),
    ],
)
def test_rotator_azimuth(true, sent):
    result = rotator_azimuth(true)
    assert result == sent
    assert str(result) != "-0.0"


@pytest.mark.parametrize(
    ("true", "sent"),
    [(-1, 0.0), (0, 0.0), (42.256, 42.26), (84.999, 85.0), (85, 85.0), (89, 85.0)],
)
def test_rotator_elevation(true, sent):
    assert rotator_elevation(true) == sent


def test_position_matches_skyfield(amsat_text):
    item = parse_amsat(amsat_text)[44909]
    moment = datetime(2026, 12, 17, 1, 16, 10, tzinfo=UTC)
    position = position_at(item, STATION, moment)
    satellite = EarthSatellite(item.line1, item.line2, item.name, _timescale())
    ground = wgs84.latlon(40.0, -100.0, elevation_m=500)
    el, az, _ = (satellite - ground).at(_timescale().from_datetime(moment)).altaz()
    assert isinstance(position, Position)
    assert abs(position.azimuth - az.degrees) < 0.1
    assert abs(position.elevation - el.degrees) < 0.1
    assert position.elevation > 10


def test_position_at_range_rate(amsat_text):
    item = parse_amsat(amsat_text)[44909]
    moment = datetime(2026, 12, 17, 1, 16, 10, tzinfo=UTC)
    position = position_at(item, STATION, moment)
    satellite = EarthSatellite(item.line1, item.line2, item.name, _timescale())
    ground = wgs84.latlon(40.0, -100.0, elevation_m=500)
    rates = (satellite - ground).at(_timescale().from_datetime(moment))
    expected = rates.frame_latlon_and_rates(ground)[5].km_per_s * 1000
    assert abs(position.range_rate - expected) < 1
    assert abs(position.range_rate) < 8_000
    assert position.range_rate != 0


def test_position_of_decayed_satellite_is_none():
    decayed = make_element_set(
        "DECAYED",
        "1 25544U 98067A   26349.50000000  .00005842  00000-0  10000-1 0  9990",
        "2 25544  51.6312 117.5429 0006924 134.8710 225.2842 16.10000000600025",
    )
    assert position_at(decayed, STATION, NOW) is None


def test_same_pass():
    a = make_pass(1, 0, 10, 50)
    assert same_pass(a, make_pass(1, 0.1, 10.1, 50))
    assert not same_pass(a, make_pass(2, 0, 10, 50))
    assert not same_pass(a, make_pass(1, 10, 20, 50))


def test_choose_next_pass():
    active, soon, later = (
        make_pass(1, -5, 5, 30),
        make_pass(2, 10, 20, 30),
        make_pass(3, 30, 40, 30),
    )
    assert choose_target([later, soon, active], NOW, 10, None, None) == active
    assert choose_target([later, soon], NOW, 10, None, None) == soon


def test_choose_skips_low_passes():
    low, high = make_pass(1, 5, 15, 9.9), make_pass(2, 20, 30, 10)
    assert choose_target([low, high], NOW, 10, None, None) == high


def test_choose_keeps_current_on_overlap():
    # The rival rose earlier and peaks higher; the current pass still wins.
    current, other = make_pass(44909, -5, 15, 20), make_pass(27607, -8, 12, 80)
    assert choose_target([current, other], NOW, 10, None, current) == current
    assert choose_target([other, current], NOW, 10, None, current) == current


def test_choose_current_matches_new_prediction():
    current = make_pass(44909, -5, 15, 20)
    other = make_pass(27607, -6, 12, 80)
    new = Pass(
        44909,
        "x",
        current.aos + timedelta(seconds=5),
        current.los,
        21.0,
        current.max_elevation_time,
        0.0,
        180.0,
    )
    assert choose_target([other, new], NOW, 10, None, current) is new


def test_choose_current_dropped_when_ended_or_unwanted():
    current, other = make_pass(1, -10, -1, 50), make_pass(2, 5, 15, 50)
    assert choose_target([current, other], NOW, 10, None, current) == other
    live = make_pass(1, -5, 5, 50)
    assert choose_target([live, other], NOW, 10, 2, live) == other


def test_choose_satellite():
    active, wanted = make_pass(1, -5, 5, 50), make_pass(44909, 30, 40, 20)
    assert choose_target([active, wanted], NOW, 10, 44909, active) == wanted
    assert choose_target([active, wanted], NOW, 10, 44909, None) == wanted


def test_choose_none():
    ended = make_pass(1, -20, -10, 50)
    assert choose_target([ended], NOW, 10, None, None) is None
    assert choose_target([make_pass(1, 5, 15, 50)], NOW, 10, 2, None) is None
    assert choose_target([], NOW, 10, None, None) is None
