"""A fake rotctld server for tests."""

import asyncio


class FakeRotctld:
    """Speak enough of the rotctld protocol to test a client."""

    def __init__(self) -> None:
        self.port = 0
        self.commands: list[str] = []
        self.connections = 0
        self.open_connections = 0
        self.report = 0
        self.position: tuple[float, float] = (0.0, 0.0)
        self.garbage = False
        self.hold: asyncio.Event | None = None
        self.max_clients = 1
        self._server: asyncio.Server | None = None
        self._writers: set[asyncio.StreamWriter] = set()
        self._tasks: set[asyncio.Task] = set()

    async def start(self) -> None:
        """Listen on a free port on 127.0.0.1."""
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def drop(self) -> None:
        """Close every client connection."""
        for writer in list(self._writers):
            writer.close()
        for writer in list(self._writers):
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def close(self) -> None:
        """Stop listening and end every connection and handler."""
        if self._server is None:
            return
        self._server.close()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.drop()
        await self._server.wait_closed()
        self._server = None

    async def _handle(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        self.connections += 1
        if self.open_connections >= self.max_clients:
            writer.close()
            return
        self.open_connections += 1
        self._writers.add(writer)
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        try:
            while line := await reader.readline():
                command = line.decode().rstrip("\n")
                self.commands.append(command)
                if self.hold is not None and not self.hold.is_set():
                    await self.hold.wait()
                writer.write(self._reply(command).encode())
                await writer.drain()
        except OSError, asyncio.CancelledError:
            pass
        finally:
            self.open_connections -= 1
            self._writers.discard(writer)
            self._tasks.discard(task)
            writer.close()

    def _reply(self, command: str) -> str:
        if command == "p":
            if self.garbage:
                return "nonsense\n12.0\n"
            if self.report:
                return f"RPRT {self.report}\n"
            return f"{self.position[0]}\n{self.position[1]}\n"
        return f"RPRT {self.report}\n"
