"""Parse and merge orbital element sets.

This module has no Home Assistant dependencies and does no network access.
"""

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Self

from sgp4.api import Satrec
from sgp4.io import verify_checksum

_LINE_LENGTH = 69
_UNIX_EPOCH_JD = 2440587.5
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


class ElementParseError(ValueError):
    """An element set is malformed."""


@dataclass(frozen=True, slots=True)
class ElementSet:
    """Orbital elements of one satellite."""

    norad_id: int
    name: str
    line1: str
    line2: str
    epoch: datetime

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-serialisable form."""
        return {"name": self.name, "line1": self.line1, "line2": self.line2}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Rebuild from as_dict output, validating it again."""
        try:
            return make_element_set(data["name"], data["line1"], data["line2"])
        except (KeyError, TypeError, AttributeError) as err:
            raise ElementParseError(f"Invalid saved element set: {err!r}") from err


def make_element_set(name: str, line1: str, line2: str) -> ElementSet:
    """Validate two element lines and build an element set."""
    line1, line2 = line1.strip(), line2.strip()
    if len(line1) != _LINE_LENGTH or len(line2) != _LINE_LENGTH:
        raise ElementParseError(f"Wrong line length for {name!r}")
    if not line1.startswith("1 ") or not line2.startswith("2 "):
        raise ElementParseError(f"Wrong line numbers for {name!r}")
    if line1[2:7] != line2[2:7]:
        raise ElementParseError(f"Lines for {name!r} are of different satellites")
    try:
        verify_checksum(line1, line2)
        satrec = Satrec.twoline2rv(line1, line2)
        days = (satrec.jdsatepoch - _UNIX_EPOCH_JD) + satrec.jdsatepochF
        epoch = _UNIX_EPOCH + timedelta(days=days)
    except (ValueError, OverflowError) as err:
        raise ElementParseError(f"Invalid elements for {name!r}: {err}") from err
    return ElementSet(satrec.satnum, name.strip(), line1, line2, epoch)


def _parse_each(records: Iterable[tuple[str, str, str]]) -> dict[int, ElementSet]:
    """Build the valid records, keeping the newest for each satellite."""
    result: dict[int, ElementSet] = {}
    for name, line1, line2 in records:
        try:
            item = make_element_set(name, line1, line2)
        except ElementParseError:
            continue
        current = result.get(item.norad_id)
        if current is None or item.epoch > current.epoch:
            result[item.norad_id] = item
    return result


def parse_amsat(text: str) -> dict[int, ElementSet]:
    """Parse a file of name lines, each followed by two element lines."""
    records: list[tuple[str, str, str]] = []
    name = line1 = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("1 ") and len(line) == _LINE_LENGTH:
            line1 = line
        elif line.startswith("2 ") and len(line) == _LINE_LENGTH:
            if name and line1:
                records.append((name, line1, line))
            name = line1 = ""
        else:
            name, line1 = line, ""
    return _parse_each(records)


def parse_satnogs(records: list[dict[str, Any]], norad_id: int) -> ElementSet | None:
    """Return the requested satellite from a SatNOGS DB response."""
    if not isinstance(records, list):
        return None
    triples = []
    for record in records:
        if not isinstance(record, dict):
            continue
        triple = tuple(record.get(key) for key in ("tle0", "tle1", "tle2"))
        if all(isinstance(value, str) for value in triple):
            triples.append((triple[0].removeprefix("0 "), triple[1], triple[2]))
    return _parse_each(triples).get(norad_id)


def merge(
    saved: dict[int, ElementSet],
    incoming: dict[int, ElementSet],
    *,
    prefer_incoming_name: bool,
) -> dict[int, ElementSet]:
    """Combine element sets, keeping the newest epoch of each satellite.

    The name is chosen separately from the elements, because the source with
    the newest elements may not have the best-known name.
    """
    result = dict(saved)
    for norad_id, new in incoming.items():
        old = saved.get(norad_id)
        if old is None:
            result[norad_id] = new
            continue
        newest = new if new.epoch >= old.epoch else old
        name = new.name if prefer_incoming_name else old.name
        result[norad_id] = replace(newest, name=name)
    return result
