"""A fake rigctld server for tests."""

from tests.fake_rotctld import FakeRotctld


class FakeRigctld(FakeRotctld):
    """Speak enough of the rigctld protocol to test a client."""

    def __init__(self) -> None:
        super().__init__()
        self.max_clients = 4
        self.frequency = 0
        self.step = 1
        self.reject: set[str] = set()

    def _reply(self, command: str) -> str:
        word = command.split(" ", 1)[0]
        if word in self.reject:
            return "RPRT -11\n"
        if word == "f":
            if self.garbage:
                return "nonsense\n"
            if self.report:
                return f"RPRT {self.report}\n"
            return f"{self.frequency}\n"
        if word == "F":
            hz = int(command.split()[1])
            self.frequency = round(hz / self.step) * self.step
        return f"RPRT {self.report}\n"
