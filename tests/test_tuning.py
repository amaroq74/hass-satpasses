"""Tests for Doppler and transponder tuning arithmetic."""

import json
from dataclasses import replace
from pathlib import Path

from custom_components.satpasses.transponders import parse_transmitters
from custom_components.satpasses.tuning import (
    SPEED_OF_LIGHT,
    Tuning,
    after_rx_dial,
    after_tx_dial,
    clamp,
    downlink_at,
    downlink_from_rx,
    position_limit,
    rx_dial,
    tx_dial,
    uplink_at,
    uplink_from_tx,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _load(norad_id: int, description: str):
    records = json.loads((FIXTURES / f"transmitters_{norad_id}.json").read_text())
    return next(
        t for t in parse_transmitters(records, norad_id) if t.description == description
    )


T = _load(44909, "Mode V/U - Transponder")
S = _load(27607, "Mode V/U FM Voice CTCSS 67.0 Hz")
N = replace(T, inverting=False)
BEACON = _load(44909, "Mode U - Beacon")


def test_inverting_link_moves_uplink_down():
    assert uplink_at(T, Tuning(position=10_000)) == 145_965_000 - 10_000


def test_non_inverting_uplink_moves_up():
    assert uplink_at(N, Tuning(position=10_000, offset=5)) == 145_965_000 + 10_005


def test_downlink_at():
    assert downlink_at(T, Tuning(position=-2_000)) == 435_638_000


def test_delinked_rx_turn_keeps_uplink_inverting():
    before = Tuning(position=0, offset=0)
    after = after_rx_dial(T, before, 435_650_000, linked=False)
    assert after.position == 10_000
    assert after.offset == 10_000
    assert uplink_at(T, after) == uplink_at(T, before)


def test_delinked_rx_turn_keeps_uplink_non_inverting():
    after = after_rx_dial(N, Tuning(), N.downlink_centre + 5_000, linked=False)
    assert after.offset == -5_000


def test_linked_rx_turn_moves_uplink():
    after = after_rx_dial(T, Tuning(offset=300), 435_650_000, linked=True)
    assert after == Tuning(position=10_000, offset=300)


def test_single_frequency_correction_never_moves_uplink():
    for linked in (True, False):
        after = after_rx_dial(S, Tuning(offset=200), 436_796_500, linked)
        assert after == Tuning(position=1_500, offset=200)
        assert uplink_at(S, after) == 145_850_200


def test_position_clamped():
    assert position_limit(T) == 30_000
    assert position_limit(S) == 10_000
    assert after_rx_dial(T, Tuning(), 435_700_000, linked=True).position == 30_000
    assert after_rx_dial(S, Tuning(), S.downlink_centre + 20_000, True).position == (
        10_000
    )


def test_offset_clamped():
    assert after_tx_dial(T, Tuning(), 146_500_000).offset == 100_000
    assert after_tx_dial(T, Tuning(), 145_000_000).offset == -100_000
    assert clamp(T, Tuning(position=99_999, offset=-1e9)) == Tuning(30_000, -100_000)


def test_after_tx_dial_sets_uplink():
    after = after_tx_dial(T, Tuning(position=1_000), 145_963_500)
    assert uplink_at(T, after) == 145_963_500


def test_doppler_round_trip():
    v = 5_000.0
    c = SPEED_OF_LIGHT
    assert rx_dial(435_640_000, v) == round(435_640_000 * (1 - v / c))
    assert tx_dial(145_965_000, v) == round(145_965_000 * (1 + v / c))
    assert abs(downlink_from_rx(rx_dial(435_640_000, v), v) - 435_640_000) < 1
    assert abs(uplink_from_tx(tx_dial(145_965_000, v), v) - 145_965_000) < 1


def test_doppler_sign():
    assert rx_dial(435_640_000, -5_000) > 435_640_000
    assert tx_dial(145_965_000, -5_000) < 145_965_000


def test_beacon_has_no_uplink():
    tuning = Tuning(position=5)
    assert uplink_at(BEACON, tuning) is None
    assert after_tx_dial(BEACON, tuning, 145_000_000) is tuning
    assert after_rx_dial(BEACON, tuning, BEACON.downlink_centre, False).offset == 0
