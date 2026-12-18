"""Tests for downloading and saving transponder lists."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.satpasses.const import AMSAT_URL, TRANSMITTERS_URL
from custom_components.satpasses.orbital_data import OrbitalDataError
from custom_components.satpasses.transponder_data import (
    TransponderData,
    fetch_transmitters,
)
from tests.conftest import serve_transmitters, setup_entry

NOW = datetime(2026, 12, 17, tzinfo=UTC)
HOUR = timedelta(hours=1)
FIXTURES = Path(__file__).parent / "fixtures"
RADIOS = {
    "rx_host": "127.0.0.1",
    "rx_port": 4532,
    "tx_host": "127.0.0.1",
    "tx_port": 4533,
    "signal_aos_los": False,
    "default_offset": 0,
}  # Radio control stays off, so nothing connects


def served(norad_id: int) -> list:
    """Return recorded SatNOGS records."""
    return json.loads((FIXTURES / f"transmitters_{norad_id}.json").read_text())


async def loaded(hass) -> TransponderData:
    """Return transponder data as it is after a start."""
    data = TransponderData(hass, "e1")
    await data.async_load()
    return data


async def test_fetch_sends_the_satellite(hass, aioclient_mock):
    aioclient_mock.get(TRANSMITTERS_URL, json=served(27607))
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    items = await fetch_transmitters(async_get_clientsession(hass), 27607)
    assert len(items) == 2
    url = aioclient_mock.mock_calls[0][1]
    assert dict(url.query) == {"format": "json", "satellite__norad_cat_id": "27607"}


@pytest.mark.parametrize("failure", [{"status": 500}, {"text": "not json"}])
async def test_fetch_failure_raises(hass, aioclient_mock, failure):
    aioclient_mock.get(TRANSMITTERS_URL, **failure)
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    with pytest.raises(OrbitalDataError):
        await fetch_transmitters(async_get_clientsession(hass), 27607)


async def test_download_is_saved_and_loaded(hass, aioclient_mock):
    aioclient_mock.get(TRANSMITTERS_URL, json=served(27607))
    data = await loaded(hass)
    await data.async_refresh([27607], NOW)
    assert data.by_satellite[27607][0].description.startswith("Mode V/U")
    restarted = await loaded(hass)
    assert restarted.by_satellite == data.by_satellite


async def test_failed_download_keeps_saved_list(hass, aioclient_mock, caplog):
    aioclient_mock.get(TRANSMITTERS_URL, json=served(27607))
    data = await loaded(hass)
    await data.async_refresh([27607], NOW)
    saved = data.by_satellite[27607]
    aioclient_mock.clear_requests()
    aioclient_mock.get(TRANSMITTERS_URL, status=500)
    await data.async_refresh([27607], NOW + timedelta(days=2))
    assert data.by_satellite[27607] == saved
    assert "Transmitter download failed" in caplog.text
    restarted = await loaded(hass)
    assert restarted.by_satellite[27607] == saved


async def test_nothing_fetched_again_within_a_day(hass, aioclient_mock):
    aioclient_mock.get(TRANSMITTERS_URL, json=served(27607))
    data = await loaded(hass)
    await data.async_refresh([27607], NOW)
    await data.async_refresh([27607], NOW + HOUR)
    assert aioclient_mock.call_count == 1
    restarted = await loaded(hass)
    await restarted.async_refresh([27607], NOW + HOUR)
    assert aioclient_mock.call_count == 1
    await restarted.async_refresh([27607], NOW + timedelta(days=1, hours=1))
    assert aioclient_mock.call_count == 2


async def test_new_satellite_is_fetched_at_once(hass, aioclient_mock):
    aioclient_mock.get(TRANSMITTERS_URL, json=served(27607))
    data = await loaded(hass)
    await data.async_refresh([27607], NOW)
    await data.async_refresh([27607, 44909], NOW + HOUR)
    assert aioclient_mock.call_count == 3
    assert 44909 in data.by_satellite


async def test_damaged_save_is_ignored(hass, hass_storage, caplog):
    hass_storage["satpasses.e1.transponders"] = {
        "version": 1,
        "key": "satpasses.e1.transponders",
        "data": {"satellites": {"27607": [{"uuid": "x"}], "bad": []}},
    }
    data = await loaded(hass)
    assert data.by_satellite == {}
    assert "damaged" in caplog.text


async def test_coordinator_serves_transponders(hass, mock_feeds, amsat_text):
    serve_transmitters(mock_feeds, amsat_text, {44909: served(44909)})
    entry = await setup_entry(hass, radios=RADIOS)
    items = entry.runtime_data.transponders_for(44909)
    assert len(items) == 5
    assert entry.runtime_data.transponders_for(25544) == []
    assert entry.runtime_data.transponders_for(1) == []


async def test_failed_transponder_download_does_not_fail_update(
    hass, mock_feeds, amsat_text
):
    mock_feeds.clear_requests()
    mock_feeds.get(AMSAT_URL, text=amsat_text)
    mock_feeds.get(TRANSMITTERS_URL, status=500)
    entry = await setup_entry(hass, radios=RADIOS)
    assert entry.runtime_data.last_update_success
    assert entry.runtime_data.transponders_for(44909) == []


async def test_station_without_radios_downloads_no_transponders(hass, mock_feeds):
    entry = await setup_entry(hass)
    assert entry.runtime_data.last_update_success
    urls = [str(call[1]) for call in mock_feeds.mock_calls]
    assert urls  # the orbital data was downloaded
    assert not any(url.startswith(TRANSMITTERS_URL) for url in urls)
