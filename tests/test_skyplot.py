"""Tests for the sky plot's track and drawing."""

import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from math import isclose

import pytest

from custom_components.satpasses.elements import parse_amsat
from custom_components.satpasses.pointing import position_at
from custom_components.satpasses.predictor import Station, predict
from custom_components.satpasses.skyplot import (
    CENTRE,
    RADIUS,
    pass_track,
    project,
    render,
)

STATION = Station(40.0, -100.0, 500)
START = datetime(2026, 12, 17, tzinfo=UTC)
SVG = "{http://www.w3.org/2000/svg}"


@pytest.fixture
def iss(amsat_text):
    """Return the ISS's elements and its first pass from START."""
    item = parse_amsat(amsat_text)[25544]
    passes = predict([item], STATION, START, START + timedelta(days=2)).passes
    return item, passes[0]


def ids(svg: str) -> dict[str, ET.Element]:
    """Return the drawing's elements that have an id, by id."""
    root = ET.fromstring(svg)
    return {node.get("id"): node for node in root.iter() if node.get("id")}


@pytest.mark.parametrize(
    ("azimuth", "elevation", "x", "y"),
    [
        (0, 90, CENTRE, CENTRE),  # zenith in the middle
        (0, 0, CENTRE, CENTRE - RADIUS),  # north at the top
        (90, 0, CENTRE + RADIUS, CENTRE),  # east on the right
        (180, 0, CENTRE, CENTRE + RADIUS),
        (270, 45, CENTRE - RADIUS / 2, CENTRE),
        (90, -5, CENTRE + RADIUS, CENTRE),  # below the horizon: on its ring
    ],
)
def test_project(azimuth, elevation, x, y):
    px, py = project(azimuth, elevation)
    assert isclose(px, x, abs_tol=1e-9)
    assert isclose(py, y, abs_tol=1e-9)


def test_pass_track_runs_from_aos_to_los(iss):
    item, target = iss
    track = pass_track(item, STATION, target)
    seconds = (target.los - target.aos).total_seconds()
    assert len(track) == int(seconds // 10) + 2  # every 10 s, plus LOS
    first, last = track[0], track[-1]
    assert abs(first[0] - target.aos_azimuth) < 0.5
    assert abs(last[0] - target.los_azimuth) < 0.5
    assert first[1] == pytest.approx(0, abs=0.2)
    assert last[1] == pytest.approx(0, abs=0.2)
    assert max(el for _, el in track) == pytest.approx(target.max_elevation, abs=0.5)
    assert all(0 <= az < 360 for az, _ in track)
    # It matches the satellite's position a minute into the pass.
    moment = target.aos + timedelta(minutes=1)
    position = position_at(item, STATION, moment)
    az, el = track[6]
    assert abs(az - position.azimuth) < 0.05
    assert abs(el - position.elevation) < 0.05


def test_render_a_pass_with_satellite_and_antenna():
    track = [(10.0, 0.0), (60.0, 40.0), (120.0, 10.0), (150.0, 0.0)]
    svg = render(
        track,
        satellite=(60.0, 40.0),
        antenna=(-120.0, 9.5),  # as a rotator reports it: -180 to 180
        title="ISS & friends",
        subtitle="AOS 14:03 · LOS 14:14 · max 40°",
    )
    found = ids(svg)
    points = found["track"].get("points").split()
    assert len(points) == len(track)
    assert points[0] == "{:.1f},{:.1f}".format(*project(10.0, 0.0))
    assert "aos" in found
    assert "los" in found
    satellite = found["satellite"]
    assert float(satellite.get("cx")) == pytest.approx(project(60.0, 40.0)[0], 0.1)
    antenna = found["antenna"]
    # -120 is drawn at 240, true azimuth
    assert float(antenna.get("cx")) == pytest.approx(project(240.0, 9.5)[0], abs=0.1)
    assert float(antenna.get("cy")) == pytest.approx(project(240.0, 9.5)[1], abs=0.1)
    assert found["title"].text == "ISS & friends"
    assert found["subtitle"].text == "AOS 14:03 · LOS 14:14 · max 40°"
    assert "no-pass" not in found


def test_render_waiting_shows_track_without_satellite():
    svg = render([(10.0, 0.0), (60.0, 40.0)], None, (10.0, 0.0), "RS-44", "AOS")
    found = ids(svg)
    assert "track" in found
    assert "satellite" not in found
    assert "antenna" in found


def test_render_no_pass():
    svg = render([], None, None, None, None)
    found = ids(svg)
    assert found["no-pass"].text == "No pass"
    for name in ("track", "aos", "los", "satellite", "antenna", "title"):
        assert name not in found


def test_render_is_a_transparent_svg():
    root = ET.fromstring(render([], None, None, None, None))
    assert root.tag == f"{SVG}svg"
    assert root.get("viewBox") == f"0 0 {2 * CENTRE:g} {2 * CENTRE + 60:g}"
    assert root.find(f"{SVG}rect") is None  # no background
