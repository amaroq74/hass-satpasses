"""Calculate a pass's track across the sky, and draw it as a polar SVG plot.

This module has no Home Assistant dependencies and does no network access.
pass_track is CPU-bound, so call it from an executor.
"""

from collections.abc import Sequence
from datetime import timedelta
from math import cos, radians, sin
from xml.sax.saxutils import escape

from skyfield.api import EarthSatellite, wgs84

from .elements import ElementSet
from .predictor import Pass, Station, _timescale

CENTRE = 200.0  # the plot's middle, in SVG units from the top left
RADIUS = 170.0  # the horizon ring
TRACK_STEP = timedelta(seconds=10)
_TEXT_HEIGHT = 60.0  # below the plot, for the title and subtitle

_GRID = "#8a8a8a"  # mid grey reads on light and dark dashboards
_TRACK = "#2196f3"
_SATELLITE = "#ff9800"
_ANTENNA = "#e91e63"

type Point = tuple[float, float]  # azimuth 0-360 (or -180 to 180), elevation


def pass_track(item: ElementSet, station: Station, target: Pass) -> list[Point]:
    """Return the azimuth and elevation every TRACK_STEP from AOS, and at LOS."""
    moments = []
    moment = target.aos
    while moment < target.los:
        moments.append(moment)
        moment += TRACK_STEP
    moments.append(target.los)
    timescale = _timescale()
    satellite = EarthSatellite(item.line1, item.line2, item.name, timescale)
    ground = wgs84.latlon(
        station.latitude, station.longitude, elevation_m=station.altitude
    )
    times = timescale.from_datetimes(moments)
    elevation, azimuth, _ = (satellite - ground).at(times).altaz()
    return [
        (float(az) % 360.0, float(el))
        for az, el in zip(azimuth.degrees, elevation.degrees, strict=True)
    ]


def project(azimuth: float, elevation: float) -> Point:
    """Return where a direction is drawn: north up, east right, zenith in the middle.

    A direction below the horizon is drawn on the horizon ring.
    """
    distance = RADIUS * (90.0 - min(max(elevation, 0.0), 90.0)) / 90.0
    angle = radians(azimuth)
    return CENTRE + distance * sin(angle), CENTRE - distance * cos(angle)


def render(
    track: Sequence[Point],
    satellite: Point | None,
    antenna: Point | None,
    title: str | None,
    subtitle: str | None,
) -> str:
    """Return the plot as an SVG document with a transparent background.

    The track is the pass from AOS to LOS; an empty track means no pass.
    The satellite and the antenna are drawn when given.
    """
    size = 2 * CENTRE
    parts = [
        (
            '<svg xmlns="http://www.w3.org/2000/svg" '
            f'viewBox="0 0 {size:g} {size + _TEXT_HEIGHT:g}" '
            'font-family="sans-serif">'
        ),
        *_grid(),
    ]
    if track:
        points = " ".join(f"{x:.1f},{y:.1f}" for x, y in (project(*p) for p in track))
        parts.append(
            f'<polyline id="track" points="{points}" fill="none" '
            f'stroke="{_TRACK}" stroke-width="3" stroke-linejoin="round"/>'
        )
        x, y = project(*track[0])
        parts.append(
            f'<circle id="aos" cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{_TRACK}"/>'
        )
        x, y = project(*track[-1])
        parts.append(
            f'<rect id="los" x="{x - 5:.1f}" y="{y - 5:.1f}" width="10" '
            f'height="10" fill="none" stroke="{_TRACK}" stroke-width="2"/>'
        )
    elif title is None:
        parts.append(_text("no-pass", CENTRE, size + 25, "No pass", 18, _GRID))
    if antenna is not None:
        x, y = project(antenna[0] % 360.0, antenna[1])
        parts.append(
            f'<circle id="antenna" cx="{x:.1f}" cy="{y:.1f}" r="11" fill="none" '
            f'stroke="{_ANTENNA}" stroke-width="3"/>'
        )
    if satellite is not None:
        x, y = project(satellite[0] % 360.0, satellite[1])
        parts.append(
            f'<circle id="satellite" cx="{x:.1f}" cy="{y:.1f}" r="7" '
            f'fill="{_SATELLITE}"/>'
        )
    if title:
        parts.append(_text("title", CENTRE, size + 22, title, 18, _GRID, bold=True))
    if subtitle:
        parts.append(_text("subtitle", CENTRE, size + 46, subtitle, 14, _GRID))
    parts.append("</svg>")
    return "".join(parts)


def _grid() -> list[str]:
    """Return the horizon and elevation rings, the cross and the compass points."""
    parts = []
    for elevation in (0, 30, 60):
        radius = RADIUS * (90 - elevation) / 90
        parts.append(
            f'<circle cx="{CENTRE:g}" cy="{CENTRE:g}" r="{radius:.1f}" fill="none" '
            f'stroke="{_GRID}" stroke-opacity="0.6" stroke-width="1"/>'
        )
        if elevation:
            parts.append(
                _text(
                    None, CENTRE + 4, CENTRE - radius + 12, f"{elevation}°", 11, _GRID
                )
            )
    for start, end in (((0, 0), (180, 0)), ((90, 0), (270, 0))):
        (x1, y1), (x2, y2) = project(*start), project(*end)
        parts.append(
            f'<line x1="{x1:g}" y1="{y1:g}" x2="{x2:g}" y2="{y2:g}" '
            f'stroke="{_GRID}" stroke-opacity="0.4" stroke-width="1"/>'
        )
    for label, azimuth in (("N", 0), ("E", 90), ("S", 180), ("W", 270)):
        angle = radians(azimuth)
        x = CENTRE + (RADIUS + 16) * sin(angle)
        y = CENTRE - (RADIUS + 16) * cos(angle) + 5
        parts.append(_text(None, x, y, label, 14, _GRID, bold=True))
    return parts


def _text(
    ident: str | None,
    x: float,
    y: float,
    content: str,
    size: int,
    colour: str,
    *,
    bold: bool = False,
) -> str:
    """Return a centred line of text, escaped."""
    ident_attr = f' id="{ident}"' if ident else ""
    weight = ' font-weight="bold"' if bold else ""
    return (
        f'<text{ident_attr} x="{x:.1f}" y="{y:.1f}" font-size="{size}"{weight} '
        f'fill="{colour}" text-anchor="middle">{escape(content)}</text>'
    )
