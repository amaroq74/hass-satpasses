"""A small asyncio client for the rotctld protocol."""

import asyncio


class RotctldError(Exception):
    """Base class for rotctld errors."""


class RotctldConnectionError(RotctldError):
    """The server could not be reached or stopped answering.

    The client is closed when this is raised.
    """


class RotctldReportError(RotctldError):
    """The server answered with a non-zero RPRT code; the connection stays open."""

    def __init__(self, code: int) -> None:
        super().__init__(f"rotctld reported error {code}")
        self.code = code


class RotctldReplyError(RotctldError):
    """The server's reply could not be understood; the connection stays open."""


class RotctldClient:
    """Talk to one rotctld server."""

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
            raise RotctldConnectionError(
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

    async def set_position(self, azimuth: float, elevation: float) -> None:
        """Point the rotator."""
        await self._report(f"P {azimuth:.1f} {elevation:.1f}\n")

    async def stop(self) -> None:
        """Stop the rotator."""
        await self._report("S\n")

    async def get_position(self) -> tuple[float, float]:
        """Return the rotator's azimuth and elevation."""
        async with self._lock:
            first = await self._exchange("p\n", 1)
            if first[0].startswith("RPRT"):
                raise self._report_error(first[0])
            try:
                azimuth = float(first[0])
            except ValueError as err:
                raise RotctldReplyError(f"bad azimuth {first[0]!r}") from err
            (second,) = await self._exchange(None, 1)
        try:
            return azimuth, float(second)
        except ValueError as err:
            raise RotctldReplyError(f"bad elevation {second!r}") from err

    async def _report(self, command: str) -> None:
        async with self._lock:
            (line,) = await self._exchange(command, 1)
        if line.strip() != "RPRT 0":
            raise self._report_error(line)

    @staticmethod
    def _report_error(line: str) -> RotctldError:
        try:
            return RotctldReportError(int(line.split()[1]))
        except IndexError, ValueError:
            return RotctldReplyError(f"bad reply {line!r}")

    async def _exchange(self, command: str | None, lines: int) -> list[str]:
        """Send a command, if any, and read reply lines. Hold the lock."""
        if self._reader is None or self._writer is None:
            raise RotctldConnectionError("not connected")
        try:
            async with asyncio.timeout(self._timeout):
                if command is not None:
                    self._writer.write(command.encode())
                    await self._writer.drain()
                replies = []
                for _ in range(lines):
                    line = await self._reader.readline()
                    if not line:
                        raise RotctldConnectionError("connection closed by server")
                    replies.append(line.decode(errors="replace").strip())
                return replies
        except RotctldConnectionError:
            await self.close()
            raise
        except (OSError, TimeoutError) as err:
            await self.close()
            raise RotctldConnectionError(f"rotctld command failed: {err!r}") from err
