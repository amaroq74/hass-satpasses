"""Doppler correction and transponder tuning arithmetic.

This module has no Home Assistant dependencies. All values are in Hz, and
range rates are in m/s, positive when the satellite is receding.
"""

from dataclasses import dataclass

from .transponders import Transponder

SPEED_OF_LIGHT = 299_792_458.0
DIAL_TOLERANCE = 50  # Hz a dial may differ from its baseline before it counts as turned
SINGLE_POSITION_LIMIT = 10_000  # Hz, passband position limit when single-frequency
OFFSET_LIMIT = 100_000  # Hz, uplink offset limit


def rx_dial(downlink: float, range_rate: float) -> int:
    """Return the receiver dial for a downlink frequency at the satellite."""
    return round(downlink * (1 - range_rate / SPEED_OF_LIGHT))


def tx_dial(uplink: float, range_rate: float) -> int:
    """Return the transmitter dial for an uplink frequency at the satellite."""
    return round(uplink * (1 + range_rate / SPEED_OF_LIGHT))


def downlink_from_rx(dial: int, range_rate: float) -> float:
    """Return the downlink at the satellite for a receiver dial."""
    return dial / (1 - range_rate / SPEED_OF_LIGHT)


def uplink_from_tx(dial: int, range_rate: float) -> float:
    """Return the uplink at the satellite for a transmitter dial."""
    return dial / (1 + range_rate / SPEED_OF_LIGHT)


@dataclass(frozen=True, slots=True)
class Tuning:
    """Passband position and uplink offset, in Hz."""

    position: float = 0.0
    offset: float = 0.0


def position_limit(t: Transponder) -> float:
    """Return how far the passband position may move either way."""
    return SINGLE_POSITION_LIMIT if t.single else t.half_width


def clamp(t: Transponder, tuning: Tuning) -> Tuning:
    """Return the tuning with both fields held within their limits."""
    limit = position_limit(t)
    return Tuning(
        min(max(tuning.position, -limit), limit),
        min(max(tuning.offset, -OFFSET_LIMIT), OFFSET_LIMIT),
    )


def downlink_at(t: Transponder, tuning: Tuning) -> float:
    """Return the downlink at the satellite."""
    return t.downlink_centre + tuning.position


def uplink_at(t: Transponder, tuning: Tuning) -> float | None:
    """Return the uplink at the satellite, or None without an uplink."""
    centre = t.uplink_centre
    if centre is None:
        return None
    if t.single:
        shift = 0.0
    else:
        shift = -tuning.position if t.inverting else tuning.position
    return centre + shift + tuning.offset


def after_rx_dial(
    t: Transponder, tuning: Tuning, downlink: float, linked: bool
) -> Tuning:
    """Return the tuning after the receiver dial was turned to a downlink.

    When not linked, the offset changes so that the uplink does not move.
    """
    new = clamp(t, Tuning(downlink - t.downlink_centre, tuning.offset))
    if linked or not t.has_uplink:
        return new
    before = uplink_at(t, tuning)
    moved = uplink_at(t, new)
    assert before is not None and moved is not None
    return clamp(t, Tuning(new.position, new.offset + before - moved))


def after_tx_dial(t: Transponder, tuning: Tuning, uplink: float) -> Tuning:
    """Return the tuning after the transmitter dial was turned to an uplink."""
    current = uplink_at(t, tuning)
    if current is None:
        return tuning
    return clamp(t, Tuning(tuning.position, tuning.offset + uplink - current))
