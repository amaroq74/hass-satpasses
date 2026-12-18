"""Tests for reading SatNOGS transponder records."""

import json
from pathlib import Path
from typing import Any

import pytest

from custom_components.satpasses.transponders import (
    CTCSS_TONES,
    Transponder,
    default_transponder,
    labels,
    parse_transmitters,
    tone_from_description,
)

FIXTURES = Path(__file__).parent / "fixtures"


def records(norad_id: int) -> list[dict[str, Any]]:
    """Return recorded SatNOGS records for a satellite."""
    return json.loads((FIXTURES / f"transmitters_{norad_id}.json").read_text())


def make(**fields: Any) -> Transponder:
    """Return a transponder with the given fields changed."""
    values: dict[str, Any] = {
        "uuid": "u1",
        "norad_id": 1,
        "description": "Beacon",
        "kind": "Transmitter",
        "downlink_low": 435_000_000,
        "downlink_high": 435_000_000,
        "uplink_low": None,
        "uplink_high": None,
        "downlink_mode": "CW",
        "uplink_mode": None,
        "inverting": False,
    }
    return Transponder(**{**values, **fields})


def test_parse_rs44():
    items = parse_transmitters(records(44909), 44909)
    assert [item.description for item in items] == [
        "Mode U - Beacon",
        "Mode U",
        "Mode V/U - Transponder",
        "Doka-B",
        "Mode U Audio",
    ]
    linear = items[2]
    assert linear.inverting
    assert linear.kind == "Transponder"
    assert linear.downlink_mode == "USB"
    assert linear.uplink_mode == "LSB"
    assert linear.downlink_centre == 435_640_000
    assert linear.half_width == 30_000
    assert not linear.single
    assert linear.has_uplink
    assert linear.uplink_centre == 145_965_000


def test_parse_so50_single_frequency():
    voice = parse_transmitters(records(27607), 27607)[0]
    assert voice.single
    assert voice.downlink_low == voice.downlink_high == 436_795_000
    assert voice.uplink_centre == 145_850_000
    assert voice.half_width == 0


def test_parse_beacon_has_no_uplink():
    beacon = parse_transmitters(records(44909), 44909)[0]
    assert not beacon.has_uplink
    assert beacon.uplink_centre is None


def test_parse_skips_bad_records():
    good = records(27607)[0]
    bad = [
        None,
        "text",
        {k: v for k, v in good.items() if k != "uuid"},
        {**good, "downlink_low": "abc"},
        {**good, "norad_cat_id": 99999},
        {**good, "downlink_low": None},
    ]
    assert parse_transmitters(None, 27607) == []
    assert parse_transmitters("text", 27607) == []
    assert parse_transmitters(bad, 27607) == []
    assert len(parse_transmitters([*bad, good], 27607)) == 1


def test_labels_disambiguate_duplicates():
    first = make(uuid="a", description="Voice", downlink_low=435_500_000)
    second = make(uuid="b", description="Voice", downlink_low=145_900_000)
    other = make(uuid="c", description="Beacon")
    assert labels([first, second, other]) == {
        "Voice (435.500 MHz)": first,
        "Voice (145.900 MHz)": second,
        "Beacon": other,
    }


def test_default_prefers_transponder_with_uplink():
    items = parse_transmitters(records(44909), 44909)
    chosen = default_transponder(items)
    assert chosen is not None
    assert chosen.description == "Mode V/U - Transponder"
    beacons = items[:2]
    assert default_transponder(beacons) is beacons[0]
    assert default_transponder([]) is None


@pytest.mark.parametrize(
    ("text", "tone"),
    [
        ("Mode V/U FM Voice CTCSS 67.0 Hz", 67.0),
        ("ctcss 254.1 hz", 254.1),
        ("Mode U/V FM Voice (no CTCSS any longer)", None),
        ("CTCSS 66.0 Hz", None),
    ],
)
def test_tone_from_description(text, tone):
    assert tone_from_description(text) == tone


def test_ctcss_tones():
    assert len(CTCSS_TONES) == 50
    assert CTCSS_TONES[0] == 67.0
    assert CTCSS_TONES[-1] == 254.1


def test_round_trip():
    for item in parse_transmitters(records(44909), 44909):
        assert Transponder.from_dict(item.as_dict()) == item


@pytest.mark.parametrize("damage", [None, "text", {}, {"uuid": "u"}])
def test_from_dict_rejects_damage(damage):
    with pytest.raises(ValueError):
        Transponder.from_dict(damage)
