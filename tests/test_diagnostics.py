"""Tests for diagnostics."""

import json

from custom_components.satpasses.diagnostics import async_get_config_entry_diagnostics

from .conftest import NEXT_PASS, START, setup_entry


async def test_diagnostics_hide_location(hass, freezer, mock_feeds):
    freezer.move_to(START)
    entry = await setup_entry(hass)
    result = await async_get_config_entry_diagnostics(hass, entry)
    text = json.dumps(result)
    assert "40.0" not in text
    assert "100.0" not in text
    assert "500.0" not in text
    assert "azimuth" not in text
    for item in hass.states.get(NEXT_PASS).attributes["passes"]:
        assert item["aos"] not in text
        assert item["los"] not in text

    assert {item["norad_id"] for item in result["satellites"]} == {25544, 44909}
    assert all(item["epoch"] for item in result["satellites"])
    assert result["last_success"] == "2026-12-17T00:00:00+00:00"
    assert result["pass_count"] == len(entry.runtime_data.data.passes)
