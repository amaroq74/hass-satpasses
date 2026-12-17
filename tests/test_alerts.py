"""Tests for alert decisions and text."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.satpasses.alerts import (
    HandledPass,
    alert_text,
    compass,
    pending,
)
from custom_components.satpasses.predictor import Pass

NOW = datetime(2026, 12, 17, 17, 54, tzinfo=UTC)
AOS = datetime(2026, 12, 17, 18, 4, tzinfo=UTC)
LOS = datetime(2026, 12, 17, 18, 25, tzinfo=UTC)


def make_pass(norad_id=44909, aos=AOS, los=LOS, max_elevation=47.2) -> Pass:
    """Return an RS-44 pass unless told otherwise."""
    middle = aos + (los - aos) / 2
    return Pass(norad_id, "RS-44", aos, los, max_elevation, middle, 212.4, 47.6)


def test_alert_text():
    assert alert_text(make_pass(), NOW, UTC) == {
        "minutes": 10,
        "title": "RS-44 in 10 min",
        "message": "AOS 18:04 (az 212°), max 47°, LOS 18:25 (az 48°)",
        "spoken": "RS-44 pass in 10 minutes, rising in the southwest, "
        "maximum elevation 47 degrees.",
    }


def test_compass():
    assert [compass(a) for a in (0, 22.4, 22.6, 90, 212, 337.6, 359.9)] == [
        "north",
        "north",
        "northeast",
        "east",
        "southwest",
        "north",
        "north",
    ]


def test_text_uses_actual_minutes():
    text = alert_text(make_pass(), AOS - timedelta(minutes=4), UTC)
    assert text["minutes"] == 4
    assert text["title"] == "RS-44 in 4 min"
    text = alert_text(make_pass(), AOS - timedelta(seconds=20), UTC)
    assert text["minutes"] == 1
    assert "in 1 minute," in text["spoken"]


def test_text_uses_local_time():
    text = alert_text(make_pass(), NOW, ZoneInfo("America/Denver"))
    assert text["message"] == "AOS 11:04 (az 212°), max 47°, LOS 11:25 (az 48°)"


def test_pending_filters():
    exact = make_pass(1, max_elevation=10.0)
    low = make_pass(2, max_elevation=9.99)
    started = make_pass(3, aos=NOW)
    sooner = make_pass(4, aos=AOS - timedelta(minutes=1))
    assert pending([exact, low, started, sooner], [], 10, NOW) == [sooner, exact]


def test_handled_matches_overlap():
    handled = [HandledPass(44909, AOS, LOS)]
    shifted = make_pass(
        aos=AOS + timedelta(seconds=40), los=LOS + timedelta(seconds=40)
    )
    later = make_pass(aos=AOS + timedelta(hours=2), los=LOS + timedelta(hours=2))
    other = make_pass(25544)
    assert pending([shifted, later, other], handled, 10, NOW) == [other, later]
