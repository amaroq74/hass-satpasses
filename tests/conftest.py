"""Shared fixtures and helpers."""

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
from sgp4.io import fix_checksum

from custom_components.satpasses.const import (
    AMSAT_URL,
    DOMAIN,
    SATNOGS_URL,
    TRANSMITTERS_URL,
)
from custom_components.satpasses.pointing import (
    choose_target,
    position_at,
    rotator_azimuth,
    rotator_elevation,
)
from custom_components.satpasses.predictor import Pass
from tests.fake_rigctld import FakeRigctld
from tests.fake_rotctld import FakeRotctld

START = "2026-12-17 00:00:00+00:00"
FIXTURES = Path(__file__).parent / "fixtures"
NEXT_PASS = "sensor.satellite_passes_next_pass"
DATA_AGE = "sensor.satellite_passes_orbital_data_age"


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """Let Home Assistant load this integration in every test."""


@pytest.fixture
def amsat_text() -> str:
    """Return a recorded AMSAT download."""
    return (Path(__file__).parent / "fixtures" / "nasabare.txt").read_text()


@pytest.fixture
def mock_feeds(aioclient_mock, amsat_text):
    """Serve the recorded AMSAT download, and no data from SatNOGS."""
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    aioclient_mock.get(SATNOGS_URL, json=[])
    aioclient_mock.get(TRANSMITTERS_URL, json=[])
    return aioclient_mock


def serve_transmitters(
    aioclient_mock, amsat_text: str, records: dict[int, list[dict[str, Any]]]
) -> None:
    """Serve transmitter records per satellite, and the usual feeds.

    The mock uses the first matching registration, so the specific URLs go
    in before the generic ones.
    """
    aioclient_mock.clear_requests()
    for norad_id, items in records.items():
        aioclient_mock.get(
            TRANSMITTERS_URL,
            params={"format": "json", "satellite__norad_cat_id": str(norad_id)},
            json=items,
        )
    aioclient_mock.get(AMSAT_URL, text=amsat_text)
    aioclient_mock.get(SATNOGS_URL, json=[])
    aioclient_mock.get(TRANSMITTERS_URL, json=[])


def make_entry(**options: Any) -> MockConfigEntry:
    """Return a config entry for a made-up station."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Satellite Passes",
        data={},
        options={
            "location": {"latitude": 40.0, "longitude": -100.0},
            "altitude": 500.0,
            "satellites": [25544, 44909],
            "min_elevation": 10.0,
            "pass_count": 10,
            "lead_time": 10,
            **options,
        },
    )


async def setup_entry(hass: HomeAssistant, **options: Any) -> MockConfigEntry:
    """Add and set up a config entry."""
    entry = make_entry(**options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def advance(hass: HomeAssistant, freezer, moment: str | datetime) -> None:
    """Move the clock and run every timer that is due."""
    freezer.move_to(moment)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done(wait_background_tasks=True)


def renumber(line: str, norad_id: int) -> str:
    """Return an element line changed to belong to another satellite."""
    return fix_checksum(f"{line[:2]}{norad_id:05d}{line[7:68]}")


@pytest.fixture
async def rotator(socket_enabled):
    """Run a fake rotctld server for the test."""
    server = FakeRotctld()
    await server.start()
    yield server
    await server.close()


@pytest.fixture
async def rx_radio(socket_enabled):
    """Run a fake rigctld server for the RX radio."""
    server = FakeRigctld()
    await server.start()
    yield server
    await server.close()


@pytest.fixture
async def tx_radio(socket_enabled):
    """Run a fake rigctld server for the TX radio."""
    server = FakeRigctld()
    await server.start()
    yield server
    await server.close()


@pytest.fixture
def radio_feeds(mock_feeds, amsat_text):
    """Serve the usual feeds, and transmitters for RS-44 and SO-50."""
    serve_transmitters(
        mock_feeds,
        amsat_text,
        {
            norad_id: json.loads(
                (FIXTURES / f"transmitters_{norad_id}.json").read_text()
            )
            for norad_id in (44909, 27607)
        },
    )
    return mock_feeds


async def setup_radios(
    hass,
    rx_radio,
    tx_radio,
    satellites: tuple[int, ...] = (25544, 44909, 27607),
    **options,
):
    """Set up a station with the fake radios; return it and its controller.

    Use the radio_feeds fixture so that the transponders are served.
    """
    radios = {
        "rx_host": "127.0.0.1",
        "rx_port": rx_radio.port,
        "tx_host": "127.0.0.1",
        "tx_port": tx_radio.port,
        "signal_aos_los": False,
        "default_offset": 0,
        **options.pop("radios", {}),
    }
    entry = await setup_entry(
        hass, satellites=list(satellites), radios=radios, **options
    )
    return entry, entry.runtime_data.radio


async def setup_station(hass, rotator, **options):
    """Set up a station with the fake rotator; return it and its tracker."""
    entry = await setup_entry(
        hass, rotator={"host": "127.0.0.1", "port": rotator.port}, **options
    )
    return entry, entry.runtime_data.tracker


async def enable(hass, tracker) -> None:
    """Turn Auto track on and wait until it has connected and sent."""
    await tracker.async_set_enabled(True)
    await hass.async_block_till_done(wait_background_tasks=True)


async def tick(hass, freezer, moment: datetime) -> None:
    """Fire the timer at moment without waiting for commands to finish."""
    freezer.move_to(moment)
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


async def wait_until(condition) -> None:
    """Let real loopback I/O run until condition() is true.

    The frozen clock stops timed sleeps, so poll the loop instead.
    """
    for _ in range(10000):
        if condition():
            return
        await asyncio.sleep(0)
    raise AssertionError("condition not met")


def next_target(entry, norad_id: int | None = None) -> Pass:
    """Return the pass the core should follow now."""
    coordinator = entry.runtime_data
    found = choose_target(
        coordinator.data.passes,
        dt_util.utcnow(),
        coordinator.min_elevation,
        norad_id,
        None,
    )
    assert found is not None
    return found


def aos_command(item: Pass) -> str:
    """Return the command that points the antenna at a pass's AOS."""
    return f"P {rotator_azimuth(item.aos_azimuth):.2f} 0.00"


def position_command(entry, item: Pass, moment: datetime) -> str:
    """Return the command that points the antenna at a pass at moment."""
    coordinator = entry.runtime_data
    position = position_at(
        coordinator.elements_for(item.norad_id), coordinator.station, moment
    )
    assert position is not None
    azimuth = rotator_azimuth(position.azimuth)
    elevation = rotator_elevation(position.elevation)
    return f"P {azimuth:.2f} {elevation:.2f}"


def positions(rotator) -> list[str]:
    """Return the position commands the fake rotator received."""
    return [command for command in rotator.commands if command.startswith("P ")]
