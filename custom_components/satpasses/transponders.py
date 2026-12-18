"""Read satellite transponders from SatNOGS DB records."""

import re
from dataclasses import dataclass
from typing import Any

# The 50 standard EIA CTCSS tones, in Hz.
CTCSS_TONES: tuple[float, ...] = (
    67.0, 69.3, 71.9, 74.4, 77.0, 79.7, 82.5, 85.4, 88.5, 91.5,
    94.8, 97.4, 100.0, 103.5, 107.2, 110.9, 114.8, 118.8, 123.0, 127.3,
    131.8, 136.5, 141.3, 146.2, 151.4, 156.7, 159.8, 162.2, 165.5, 167.9,
    171.3, 173.8, 177.3, 179.9, 183.5, 186.2, 189.9, 192.8, 196.6, 199.5,
    203.5, 206.5, 210.7, 218.1, 225.7, 229.1, 233.6, 241.8, 250.3, 254.1,
)  # fmt: skip

_TONE = re.compile(r"CTCSS\s+(\d+(?:\.\d+)?)\s*Hz", re.IGNORECASE)
_PREFERRED_KINDS = ("Transponder", "Transceiver")


@dataclass(frozen=True, slots=True)
class Transponder:
    """One transmitter or transponder of a satellite. Frequencies are in Hz."""

    uuid: str
    norad_id: int
    description: str
    kind: str
    downlink_low: int
    downlink_high: int
    uplink_low: int | None
    uplink_high: int | None
    downlink_mode: str | None
    uplink_mode: str | None
    inverting: bool

    @property
    def downlink_centre(self) -> float:
        """Return the middle of the downlink passband."""
        return (self.downlink_low + self.downlink_high) / 2

    @property
    def half_width(self) -> float:
        """Return half the downlink passband width."""
        return (self.downlink_high - self.downlink_low) / 2

    @property
    def single(self) -> bool:
        """Return whether the downlink is one frequency."""
        return self.downlink_low == self.downlink_high

    @property
    def has_uplink(self) -> bool:
        """Return whether there is an uplink to transmit on."""
        return self.uplink_low is not None and self.uplink_high is not None

    @property
    def uplink_centre(self) -> float | None:
        """Return the middle of the uplink passband, if there is an uplink."""
        if self.uplink_low is None or self.uplink_high is None:
            return None
        return (self.uplink_low + self.uplink_high) / 2

    def as_dict(self) -> dict[str, Any]:
        """Return the transponder as plain data for saving."""
        return {
            "uuid": self.uuid,
            "norad_id": self.norad_id,
            "description": self.description,
            "kind": self.kind,
            "downlink_low": self.downlink_low,
            "downlink_high": self.downlink_high,
            "uplink_low": self.uplink_low,
            "uplink_high": self.uplink_high,
            "downlink_mode": self.downlink_mode,
            "uplink_mode": self.uplink_mode,
            "inverting": self.inverting,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Transponder:
        """Rebuild a transponder from saved data; raise ValueError if damaged."""
        try:
            return cls(
                uuid=_text(data["uuid"]),
                norad_id=_int(data["norad_id"]),
                description=_text(data["description"]),
                kind=_text(data["kind"]),
                downlink_low=_int(data["downlink_low"]),
                downlink_high=_int(data["downlink_high"]),
                uplink_low=_optional_int(data["uplink_low"]),
                uplink_high=_optional_int(data["uplink_high"]),
                downlink_mode=_optional_text(data["downlink_mode"]),
                uplink_mode=_optional_text(data["uplink_mode"]),
                inverting=_flag(data["inverting"]),
            )
        except (KeyError, TypeError) as err:
            raise ValueError(f"damaged transponder: {err!r}") from err


def parse_transmitters(records: Any, norad_id: int) -> list[Transponder]:
    """Return the usable transponders of one satellite, in the order given.

    Inactive records, records with no downlink and records of another
    satellite are skipped, as is anything malformed.
    """
    if not isinstance(records, list):
        return []
    found: list[Transponder] = []
    for record in records:
        try:
            item = _parse_record(record, norad_id)
        except KeyError, TypeError, ValueError:
            continue
        if item is not None:
            found.append(item)
    return found


def _parse_record(record: Any, norad_id: int) -> Transponder | None:
    """Return one record as a Transponder, or None if it is not wanted."""
    if record["status"] != "active" or record["norad_cat_id"] != norad_id:
        return None
    if record["downlink_low"] is None:
        return None
    downlink_low = _int(record["downlink_low"])
    uplink_low = _optional_int(record.get("uplink_low"))
    uplink_high = _optional_int(record.get("uplink_high"))
    if uplink_high is None:
        uplink_high = uplink_low
    downlink_high = _optional_int(record.get("downlink_high"))
    return Transponder(
        uuid=_text(record["uuid"]),
        norad_id=norad_id,
        description=_text(record["description"]),
        kind=_text(record["type"]),
        downlink_low=downlink_low,
        downlink_high=downlink_low if downlink_high is None else downlink_high,
        uplink_low=uplink_low,
        uplink_high=uplink_high,
        downlink_mode=_optional_text(record.get("mode")),
        uplink_mode=_optional_text(record.get("uplink_mode")),
        inverting=bool(record.get("invert")),
    )


def labels(transponders: list[Transponder]) -> dict[str, Transponder]:
    """Return option labels: the description, plus the downlink if repeated."""
    counts: dict[str, int] = {}
    for item in transponders:
        counts[item.description] = counts.get(item.description, 0) + 1
    return {
        (
            item.description
            if counts[item.description] == 1
            else f"{item.description} ({item.downlink_low / 1e6:.3f} MHz)"
        ): item
        for item in transponders
    }


def default_transponder(transponders: list[Transponder]) -> Transponder | None:
    """Return the transponder to start with, or None if there are none."""
    for item in transponders:
        if item.kind in _PREFERRED_KINDS and item.has_uplink:
            return item
    return transponders[0] if transponders else None


def tone_from_description(text: str) -> float | None:
    """Return the CTCSS tone a description names, if it is a standard one."""
    match = _TONE.search(text)
    if match is None:
        return None
    tone = float(match.group(1))
    return tone if tone in CTCSS_TONES else None


def _text(value: Any) -> str:
    """Return value if it is a non-empty string."""
    if not isinstance(value, str) or not value:
        raise ValueError("expected text")
    return value


def _optional_text(value: Any) -> str | None:
    """Return value if it is text, or None if it is missing."""
    return None if value is None else _text(value)


def _int(value: Any) -> int:
    """Return value if it is a whole number, but not a bool."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("expected a whole number")
    return value


def _optional_int(value: Any) -> int | None:
    """Return value if it is a whole number, or None if it is missing."""
    return None if value is None else _int(value)


def _flag(value: Any) -> bool:
    """Return value if it is a bool."""
    if not isinstance(value, bool):
        raise TypeError("expected true or false")
    return value
