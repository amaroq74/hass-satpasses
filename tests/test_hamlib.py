"""Tests for the rigctld client."""

import pytest

from custom_components.satpasses.hamlib import (
    HamlibReplyError,
    HamlibReportError,
    RigctldClient,
)
from tests.fake_rigctld import FakeRigctld


@pytest.fixture
async def rig(socket_enabled):
    """Run a fake rigctld and a connected client."""
    server = FakeRigctld()
    await server.start()
    client = RigctldClient("127.0.0.1", server.port)
    await client.connect()
    yield server, client
    await client.close()
    await server.close()


async def test_set_and_get_frequency(rig) -> None:
    server, client = rig
    await client.set_frequency(145850000)
    assert server.commands == ["F 145850000"]
    assert server.frequency == 145850000
    assert await client.get_frequency() == 145850000


async def test_step_rounds(rig) -> None:
    server, client = rig
    server.step = 5000
    await client.set_frequency(145851234)
    assert await client.get_frequency() == 145850000


async def test_set_mode(rig) -> None:
    server, client = rig
    await client.set_mode("USB")
    assert server.commands == ["M USB 0"]


async def test_set_tone(rig) -> None:
    server, client = rig
    await client.set_tone(67.0)
    assert server.commands == ["C 670", "U TONE 1"]
    server.commands.clear()
    await client.set_tone(None)
    assert server.commands == ["U TONE 0"]


async def test_signal(rig) -> None:
    server, client = rig
    await client.signal("AOS")
    assert server.commands == ["AOS"]


async def test_rejected_command_keeps_connection(rig) -> None:
    server, client = rig
    server.reject = {"C"}
    with pytest.raises(HamlibReportError) as err:
        await client.set_tone(67.0)
    assert err.value.code == -11
    assert client.connected
    await client.set_mode("FM")


async def test_get_frequency_report_error(rig) -> None:
    server, client = rig
    server.report = -1
    with pytest.raises(HamlibReportError):
        await client.get_frequency()
    assert client.connected


async def test_garbage_frequency(rig) -> None:
    server, client = rig
    server.garbage = True
    with pytest.raises(HamlibReplyError):
        await client.get_frequency()
    assert client.connected
