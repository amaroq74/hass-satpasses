"""Tests for the rotctld client."""

import asyncio
import socket

import pytest

from custom_components.satpasses.rotctld import (
    RotctldClient,
    RotctldConnectionError,
    RotctldReplyError,
    RotctldReportError,
)


@pytest.fixture
async def client(rotator):
    """Return a connected client, closed after the test."""
    client = RotctldClient("127.0.0.1", rotator.port)
    await client.connect()
    yield client
    await client.close()


async def test_set_position(rotator, client):
    assert client.connected
    await client.set_position(-90.04, 12.3)
    assert rotator.commands == ["P -90.04 12.30"]


async def test_get_position(rotator, client):
    rotator.position = (211.5, 30.25)
    assert await client.get_position() == (211.5, 30.25)
    assert rotator.commands == ["p"]


async def test_stop(rotator, client):
    await client.stop()
    assert rotator.commands == ["S"]


async def test_report_error_keeps_connection(rotator, client):
    rotator.report = -1
    with pytest.raises(RotctldReportError) as err:
        await client.set_position(10.0, 20.0)
    assert err.value.code == -1
    assert client.connected


async def test_garbage_readback(rotator, client):
    rotator.garbage = True
    with pytest.raises(RotctldReplyError):
        await client.get_position()
    assert client.connected
    rotator.garbage = False
    await client.set_position(1.0, 2.0)


async def test_report_on_readback(rotator, client):
    rotator.report = -6
    with pytest.raises(RotctldReportError) as err:
        await client.get_position()
    assert err.value.code == -6


async def test_timeout(rotator):
    rotator.hold = asyncio.Event()
    client = RotctldClient("127.0.0.1", rotator.port, timeout=0.1)
    await client.connect()
    with pytest.raises(RotctldConnectionError):
        await client.set_position(1.0, 2.0)
    assert not client.connected


async def test_server_closes(rotator, client):
    await rotator.drop()
    with pytest.raises(RotctldConnectionError):
        await client.set_position(1.0, 2.0)
    assert not client.connected


async def test_not_connected():
    client = RotctldClient("127.0.0.1", 1)
    with pytest.raises(RotctldConnectionError):
        await client.stop()


async def test_refused(socket_enabled):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    client = RotctldClient("127.0.0.1", port)
    with pytest.raises(RotctldConnectionError):
        await client.connect()
    assert not client.connected


async def test_busy(rotator, client):
    rotator.hold = asyncio.Event()
    assert not client.busy
    task = asyncio.create_task(client.set_position(1.0, 2.0))
    await asyncio.sleep(0.05)
    assert client.busy
    rotator.hold.set()
    await task
    assert not client.busy


async def test_second_client_refused(rotator, client):
    second = RotctldClient("127.0.0.1", rotator.port)
    await second.connect()
    with pytest.raises(RotctldConnectionError):
        await second.stop()
    assert rotator.connections == 2
    assert rotator.open_connections == 1


async def test_cancel_closes(rotator, client):
    rotator.hold = asyncio.Event()
    task = asyncio.create_task(client.set_position(1.0, 2.0))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not client.connected
