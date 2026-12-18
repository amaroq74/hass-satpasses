"""A small asyncio client for the Hamlib hamlib and rigctld protocols."""

import asyncio
from typing import Literal


class HamlibError(Exception):
    """Base class for Hamlib errors."""


class HamlibConnectionError(HamlibError):
    """The server could not be reached or stopped answering.

    The client is closed when this is raised.
    """


class HamlibReportError(HamlibError):
    """The server answered with a non-zero RPRT code; the connection stays open."""

    def __init__(self, code: int) -> None:
        super().__init__(f"hamlib server reported error {code}")
        self.code = code


class HamlibReplyError(HamlibError):
    """The server's reply could not be understood; the connection stays open."""


class HamlibClient:
    """Talk to one rotctld or rigctld server."""

    def __init__(self, host: str, port: int, timeout: float = 2.0) -> None:
        self._host = host
        self._port = port
        self._timeout = timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        """Return whether a connection is open."""
        return self._writer is not None

    @property
    def busy(self) -> bool:
        """Return whether a command is in progress."""
        return self._lock.locked()

    async def connect(self) -> None:
        """Open the connection."""
        await self.close()
        try:
            async with asyncio.timeout(self._timeout):
                self._reader, self._writer = await asyncio.open_connection(
                    self._host, self._port
                )
        except (OSError, TimeoutError) as err:
            raise HamlibConnectionError(
                f"cannot connect to {self._host}:{self._port}: {err!r}"
            ) from err

    async def close(self) -> None:
        """Close the connection, if open."""
        writer = self._writer
        self._reader = self._writer = None
        if writer is None:
            return
        writer.close()
        try:
            async with asyncio.timeout(self._timeout):
                await writer.wait_closed()
        except OSError, TimeoutError:
            pass

    async def _report(self, command: str) -> None:
        async with self._lock:
            (line,) = await self._exchange(command, 1)
        if line.strip() != "RPRT 0":
            raise self._report_error(line)

    @staticmethod
    def _report_error(line: str) -> HamlibError:
        try:
            return HamlibReportError(int(line.split()[1]))
        except IndexError, ValueError:
            return HamlibReplyError(f"bad reply {line!r}")

    async def _exchange(
        self, command: str, lines: int, early_stop: str | None = None
    ) -> list[str]:
        """Send a command and read reply lines. Hold the lock.

        Stop after the first line if it starts with early_stop. Any abnormal
        exit, including cancellation, closes the connection, because a reply
        may still be on its way.
        """
        if self._reader is None or self._writer is None:
            raise HamlibConnectionError("not connected")
        try:
            async with asyncio.timeout(self._timeout):
                self._writer.write(command.encode())
                await self._writer.drain()
                replies: list[str] = []
                while len(replies) < lines:
                    line = await self._reader.readline()
                    if not line:
                        raise HamlibConnectionError("connection closed by server")
                    replies.append(line.decode(errors="replace").strip())
                    if early_stop and replies[0].startswith(early_stop):
                        break
                return replies
        except BaseException as err:
            self._abort()
            if isinstance(err, HamlibConnectionError):
                raise
            if isinstance(err, OSError | TimeoutError):
                raise HamlibConnectionError(f"hamlib command failed: {err!r}") from err
            raise

    def _abort(self) -> None:
        """Drop the connection at once."""
        writer = self._writer
        self._reader = self._writer = None
        if writer is not None:
            writer.close()


class RigctldClient(HamlibClient):
    """Talk to one rigctld server."""

    async def set_frequency(self, hz: int) -> None:
        """Set the dial frequency in whole hertz."""
        await self._report(f"F {hz}\n")

    async def get_frequency(self) -> int:
        """Return the dial frequency in hertz."""
        async with self._lock:
            (line,) = await self._exchange("f\n", 1)
        if line.startswith("RPRT"):
            raise self._report_error(line)
        try:
            return int(line)
        except ValueError as err:
            raise HamlibReplyError(f"bad frequency {line!r}") from err

    async def set_mode(self, mode: str) -> None:
        """Set the mode, leaving the passband to the radio."""
        await self._report(f"M {mode} 0\n")

    async def set_tone(self, tone: float | None) -> None:
        """Set the CTCSS tone in Hz and turn it on, or turn it off."""
        if tone is None:
            await self._report("U TONE 0\n")
            return
        await self._report(f"C {round(tone * 10)}\n")
        await self._report("U TONE 1\n")

    async def signal(self, word: Literal["AOS", "LOS"]) -> None:
        """Send the AOS or LOS signal."""
        await self._report(f"{word}\n")
