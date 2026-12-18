"""A small asyncio client for the rotctld protocol."""

from .hamlib import (
    HamlibClient,
    HamlibConnectionError,
    HamlibError,
    HamlibReplyError,
    HamlibReportError,
)

RotctldError = HamlibError
RotctldConnectionError = HamlibConnectionError
RotctldReportError = HamlibReportError
RotctldReplyError = HamlibReplyError


class RotctldClient(HamlibClient):
    """Talk to one rotctld server."""

    async def set_position(self, azimuth: float, elevation: float) -> None:
        """Point the rotator."""
        await self._report(f"P {azimuth:.2f} {elevation:.2f}\n")

    async def stop(self) -> None:
        """Stop the rotator."""
        await self._report("S\n")

    async def get_position(self) -> tuple[float, float]:
        """Return the rotator's azimuth and elevation."""
        async with self._lock:
            lines = await self._exchange("p\n", 2, early_stop="RPRT")
        if lines[0].startswith("RPRT"):
            raise self._report_error(lines[0])
        try:
            return float(lines[0]), float(lines[1])
        except ValueError as err:
            raise RotctldReplyError(f"bad position {lines!r}") from err
