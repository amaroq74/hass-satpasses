"""Tests for the setup and options forms."""

import json
from pathlib import Path

import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType, section

from custom_components.satpasses.config_flow import parse_satellites
from custom_components.satpasses.const import (
    AMSAT_URL,
    DOMAIN,
    SATNOGS_URL,
    rotator_settings,
)

from .conftest import NEXT_PASS, START, setup_entry

TRANSLATIONS = (
    Path(__file__).parents[1] / "custom_components/satpasses/translations/en.json"
)
OPTION_FIELDS = {
    "location",
    "altitude",
    "satellites",
    "min_elevation",
    "pass_count",
    "lead_time",
    "rotator",
}


@pytest.fixture(autouse=True)
def _start_time(hass, freezer):
    freezer.move_to(START)
    hass.config.latitude = 40.0
    hass.config.longitude = -100.0
    hass.config.elevation = 500


async def open_form(hass):
    """Start adding a station."""
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


def fields(result) -> dict:
    """Return the form's fields and selectors by name."""
    return {str(key): value for key, value in result["data_schema"].schema.items()}


def defaults(result) -> dict:
    """Return the form's prefilled values."""
    return {
        str(key): (
            {str(inner): inner.default() for inner in value.schema.schema}
            if isinstance(value, section)
            else key.default()
        )
        for key, value in result["data_schema"].schema.items()
    }


async def test_full_setup(hass, mock_feeds):
    result = await open_form(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert not result["errors"]
    assert set(fields(result)) == OPTION_FIELDS | {"name"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "Home station", "satellites": ["44909", "25544"], "pass_count": 5.0},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Home station"
    assert result["data"] == {}
    options = result["options"]
    assert options == {
        "location": {"latitude": 40.0, "longitude": -100.0},
        "altitude": 500.0,
        "satellites": [44909, 25544],
        "min_elevation": 10.0,
        "pass_count": 5,
        "lead_time": 10,
        "rotator": {"host": "", "port": 4533},
    }
    assert isinstance(options["altitude"], float)
    assert isinstance(options["min_elevation"], float)
    assert isinstance(options["pass_count"], int)
    assert isinstance(options["lead_time"], int)


async def test_satellite_choices_come_from_amsat(hass, mock_feeds):
    result = await open_form(hass)
    assert fields(result)["satellites"].config["options"] == [
        {"value": "25544", "label": "ISS (25544)"},
        {"value": "43700", "label": "QO-100 (43700)"},
        {"value": "44909", "label": "RS-44 (44909)"},
        {"value": "27607", "label": "SO-50 (27607)"},
    ]


async def test_feed_down_still_allows_typed_ids(hass, aioclient_mock):
    aioclient_mock.get(AMSAT_URL, status=500)
    aioclient_mock.get(SATNOGS_URL, json=[])
    result = await open_form(hass)
    assert result["errors"] == {"base": "cannot_load_satellites"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"satellites": ["25544"]}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["satellites"] == [25544]


@pytest.mark.parametrize(
    ("satellites", "error"),
    [
        (["abc"], "invalid_norad_id"),
        (["0"], "invalid_norad_id"),
        (["-5"], "invalid_norad_id"),
        ([], "no_satellites"),
    ],
)
async def test_invalid_satellites(hass, mock_feeds, satellites, error):
    result = await open_form(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"name": "Portable", "satellites": satellites, "lead_time": 30},
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"satellites": error}
    assert defaults(result)["name"] == "Portable"
    assert defaults(result)["lead_time"] == 30

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"satellites": ["25544"]}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Portable"


def test_parse_satellites_removes_duplicates_and_keeps_order():
    assert parse_satellites(["44909", " 25544 ", "44909"]) == [44909, 25544]


async def test_options_are_prefilled_and_reload(hass, mock_feeds):
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    assert defaults(result) == {
        **entry.options,
        "satellites": ["25544", "44909"],
        "rotator": {"host": "", "port": 4533},
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"min_elevation": 45}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass.states.get(NEXT_PASS).attributes["min_elevation"] == 45
    assert entry.options["satellites"] == [25544, 44909]


async def test_options_use_saved_names_when_feed_is_down(hass, mock_feeds):
    entry = await setup_entry(hass)
    mock_feeds.clear_requests()
    mock_feeds.get(AMSAT_URL, status=500)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert not result["errors"]
    assert {"value": "44909", "label": "RS-44 (44909)"} in fields(result)[
        "satellites"
    ].config["options"]


async def test_options_reject_invalid_satellites(hass, mock_feeds):
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"satellites": ["abc"]}
    )
    assert result["errors"] == {"satellites": "invalid_norad_id"}


async def test_setup_with_rotator(hass, mock_feeds):
    result = await open_form(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "name": "Home",
            "satellites": ["44909"],
            "rotator": {"host": " 127.0.0.1 ", "port": 4533},
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["options"]["rotator"] == {"host": "127.0.0.1", "port": 4533}
    assert isinstance(result["options"]["rotator"]["port"], int)


async def test_setup_without_rotator(hass, mock_feeds):
    result = await open_form(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"name": "Home", "satellites": ["44909"]}
    )
    assert result["options"]["rotator"] == {"host": "", "port": 4533}


async def test_rotator_section_is_collapsed(hass, mock_feeds):
    result = await open_form(hass)
    assert fields(result)["rotator"].options["collapsed"] is True
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert fields(result)["rotator"].options["collapsed"] is True


async def test_options_form_defaults_for_old_entry(hass, mock_feeds):
    entry = await setup_entry(hass)
    assert "rotator" not in entry.options
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert defaults(result)["rotator"] == {"host": "", "port": 4533}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"min_elevation": 45}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["rotator"] == {"host": "", "port": 4533}


def test_rotator_settings():
    assert rotator_settings({}) is None
    assert rotator_settings({"rotator": {"host": "", "port": 4533}}) is None
    assert rotator_settings({"rotator": {"host": "10.0.0.5", "port": 4533}}) == (
        "10.0.0.5",
        4533,
    )


def test_every_error_and_field_has_text():
    text = json.loads(TRANSLATIONS.read_text())
    errors = {"cannot_load_satellites", "invalid_norad_id", "no_satellites"}
    assert set(text["config"]["error"]) == errors
    assert set(text["options"]["error"]) == errors
    assert set(text["config"]["step"]["user"]["data"]) == (
        OPTION_FIELDS - {"rotator"} | {"name"}
    )
    assert set(text["options"]["step"]["init"]["data"]) == OPTION_FIELDS - {"rotator"}
    section = text["config"]["step"]["user"]["sections"]["rotator"]
    assert set(section["data"]) == {"host", "port"}
    assert set(section["data_description"]) == {"port"}
    assert text["options"]["step"]["init"]["sections"]["rotator"] == section
