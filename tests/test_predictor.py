"""Tests for pass prediction."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.satpasses.elements import make_element_set, parse_amsat
from custom_components.satpasses.predictor import (
    Pass,
    Prediction,
    Station,
    list_passes,
    predict,
)

STATION = Station(40.0, -100.0, 500)
START = datetime(2026, 12, 17, tzinfo=UTC)
END = START + timedelta(days=1)
REFERENCE = {  # (aos, aos_az, los, los_az, max_el, max_time)
    25544: [
        ("09:21:21", 170.0, "09:28:52", 81.2, 6.59, "09:25:06"),
        ("10:55:50", 225.7, "11:06:40", 54.9, 68.69, "11:01:14"),
        ("12:33:13", 269.3, "12:43:19", 46.6, 20.58, "12:38:16"),
        ("14:11:30", 301.6, "14:20:31", 54.8, 11.32, "14:16:00"),
        ("15:48:55", 313.5, "15:58:44", 84.0, 17.30, "15:53:49"),
        ("17:25:35", 307.5, "17:36:24", 126.3, 81.10, "17:31:00"),
        ("19:02:59", 285.4, "19:11:34", 178.7, 10.35, "19:07:16"),
    ],
    44909: [
        ("01:07:40", 6.5, "01:25:02", 124.3, 17.49, "01:16:10"),
        ("03:00:24", 350.8, "03:21:11", 177.6, 83.03, "03:10:25"),
        ("04:55:14", 331.2, "05:10:35", 232.4, 12.87, "05:02:43"),
        ("13:48:35", 128.3, "14:03:33", 28.4, 12.89, "13:56:11"),
        ("15:38:13", 184.0, "15:58:20", 8.8, 86.83, "15:48:29"),
        ("17:34:35", 239.1, "17:51:00", 352.6, 15.58, "17:42:51"),
        ("23:42:06", 35.9, "23:45:47", 58.0, 0.44, "23:43:56"),
    ],
}


def at(clock: str) -> datetime:
    """Return a time of day on the reference date."""
    return datetime.fromisoformat(f"2026-12-17T{clock}+00:00")


def make_pass(norad_id: int, aos: float, los: float, max_elevation: float) -> Pass:
    """Build a pass from minutes relative to START."""
    rise, fall = START + timedelta(minutes=aos), START + timedelta(minutes=los)
    middle = rise + (fall - rise) / 2
    return Pass(norad_id, str(norad_id), rise, fall, max_elevation, middle, 0.0, 180.0)


@pytest.mark.parametrize("norad_id", REFERENCE)
def test_matches_independent_reference(amsat_text, norad_id):
    passes = predict([parse_amsat(amsat_text)[norad_id]], STATION, START, END).passes
    assert len(passes) == len(REFERENCE[norad_id])
    for item, expected in zip(passes, REFERENCE[norad_id], strict=True):
        aos, aos_az, los, los_az, max_el, max_time = expected
        assert abs(item.aos - at(aos)) < timedelta(seconds=5)
        assert abs(item.los - at(los)) < timedelta(seconds=5)
        assert abs(item.max_elevation - max_el) < 0.5
        assert abs(item.max_elevation_time - at(max_time)) < timedelta(seconds=15)
        assert abs(item.aos_azimuth - aos_az) < 1.0
        assert abs(item.los_azimuth - los_az) < 1.0


def test_pass_in_progress_keeps_true_aos(amsat_text):
    start = datetime(2026, 12, 17, 11, 0, tzinfo=UTC)
    first = predict([parse_amsat(amsat_text)[25544]], STATION, start, END).passes[0]
    assert abs(first.aos - datetime(2026, 12, 17, 10, 55, 50, tzinfo=UTC)) < timedelta(
        seconds=5
    )
    assert abs(first.max_elevation - 68.69) < 0.5


def test_satellites_that_never_rise_or_never_set(amsat_text):
    qo100 = parse_amsat(amsat_text)[43700]
    for longitude in (-100.0, 26.0):  # always below, always above
        assert predict([qo100], Station(0.0, longitude, 0), START, END) == Prediction(
            [], frozenset()
        )


def test_reentered_satellite_is_reported_and_others_survive(amsat_text):
    sets = parse_amsat(amsat_text)
    dead = make_element_set(
        "DEAD",
        sets[25544].line1,
        "2 25544  51.6312 117.5429 0006924 134.8710 225.2842 16.60000000600020",
    )
    result = predict([dead, sets[44909]], STATION, START, END)
    assert result.unusable == {25544}
    assert len(result.passes) == 7


def test_decay_with_finite_positions_is_unusable(amsat_text):
    """SGP4 can report decay while still returning a position."""
    decayed = make_element_set(
        "DECAYED",
        "1 25544U 98067A   26349.50000000  .00005842  00000-0  10000-1 0  9990",
        "2 25544  51.6312 117.5429 0006924 134.8710 225.2842 16.10000000600025",
    )
    assert predict([decayed], STATION, START, END).unusable == {25544}


def test_list_passes_filters_sorts_and_limits():
    ended, active = make_pass(1, -20, -5, 80), make_pass(2, -5, 5, 10.0)
    low, later = make_pass(3, 10, 20, 9.99), make_pass(4, 15, 25, 45)
    passes = [later, low, active, ended]
    assert list_passes(passes, START, 10, 10) == [active, later]
    assert list_passes(passes, START, 10, 1) == [active]
    assert list_passes(passes, START, 0, None) == [active, low, later]
    assert list_passes([active], active.los, 10, 10) == []  # gone at LOS
