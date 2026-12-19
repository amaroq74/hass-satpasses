"""Tests for the setup and options forms."""

import json
from pathlib import Path

import probatio
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType, section
from homeassistant.helpers import config_validation as cv

from custom_components.satpasses.config_flow import parse_satellites
from custom_components.satpasses.const import (
    AMSAT_URL,
    DOMAIN,
    SATNOGS_URL,
    RadioSettings,
    radio_settings,
    rotator_settings,
)

from .conftest import NEXT_PASS, START, make_entry, setup_entry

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
    "radios",
}

RADIOS = {
    "rx_host": "",
    "rx_port": 4532,
    "tx_host": "",
    "tx_port": 4532,
    "signal_aos_los": False,
    "default_offset": 0,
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
        "radios": RADIOS,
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
        "radios": RADIOS,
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
    assert defaults(result)["radios"] == RADIOS
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"min_elevation": 45}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["rotator"] == {"host": "", "port": 4533}
    assert entry.options["radios"] == RADIOS


def test_rotator_settings():
    assert rotator_settings({}) is None
    assert rotator_settings({"rotator": {"host": "", "port": 4533}}) is None
    assert rotator_settings({"rotator": {"host": "10.0.0.5", "port": 4533}}) == (
        "10.0.0.5",
        4533,
    )


def test_every_error_and_field_has_text():
    text = json.loads(TRANSLATIONS.read_text())
    errors = {
        "cannot_load_satellites",
        "invalid_norad_id",
        "no_satellites",
        "one_radio",
    }
    assert set(text["config"]["error"]) == errors
    assert set(text["options"]["error"]) == errors
    assert set(text["config"]["step"]["user"]["data"]) == (
        OPTION_FIELDS - {"rotator", "radios"} | {"name"}
    )
    assert set(text["options"]["step"]["init"]["data"]) == OPTION_FIELDS - {
        "rotator",
        "radios",
    }
    section = text["config"]["step"]["user"]["sections"]["rotator"]
    assert set(section["data"]) == {"host", "port"}
    assert set(section["data_description"]) == {"port"}
    assert text["options"]["step"]["init"]["sections"]["rotator"] == section
    radios = text["config"]["step"]["user"]["sections"]["radios"]
    assert set(radios["data"]) == {
        "rx_host",
        "rx_port",
        "tx_host",
        "tx_port",
        "signal_aos_los",
        "default_offset",
    }
    assert set(radios["data_description"]) <= set(radios["data"])
    assert text["options"]["step"]["init"]["sections"]["radios"] == radios
    assert text["config"]["error"]["one_radio"] == (
        "Fill in both the RX and TX radio, or neither."
    )


async def test_radios_section_is_collapsed_with_defaults(hass, mock_feeds):
    result = await open_form(hass)
    assert fields(result)["radios"].options["collapsed"] is True
    assert defaults(result)["radios"] == RADIOS
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert fields(result)["radios"].options["collapsed"] is True


async def test_setup_with_radios(hass, mock_feeds):
    result = await open_form(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "name": "Home",
            "satellites": ["44909"],
            "radios": {
                "rx_host": " 127.0.0.1 ",
                "rx_port": 4532.0,
                "tx_host": "127.0.0.1\t",
                "tx_port": 4533.0,
                "signal_aos_los": True,
                "default_offset": -1500.0,
            },
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    radios = result["options"]["radios"]
    assert radios == {
        "rx_host": "127.0.0.1",
        "rx_port": 4532,
        "tx_host": "127.0.0.1",
        "tx_port": 4533,
        "signal_aos_los": True,
        "default_offset": -1500,
    }
    assert isinstance(radios["rx_port"], int)
    assert isinstance(radios["default_offset"], int)


@pytest.mark.parametrize(("rx", "tx"), [("127.0.0.1", " "), ("", "127.0.0.1")])
async def test_one_radio_is_an_error(hass, mock_feeds, rx, tx):
    result = await open_form(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "name": "Home",
            "satellites": ["44909"],
            "radios": {**RADIOS, "rx_host": rx, "tx_host": tx},
        },
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "one_radio"}


async def test_options_one_radio_is_an_error(hass, mock_feeds):
    entry = await setup_entry(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"radios": {**RADIOS, "rx_host": "127.0.0.1"}}
    )
    assert result["errors"] == {"base": "one_radio"}


def test_radio_settings():
    assert radio_settings({}) is None
    assert radio_settings({"radios": RADIOS}) is None
    assert radio_settings({"radios": {**RADIOS, "rx_host": "10.0.0.5"}}) is None
    assert radio_settings({"radios": {**RADIOS, "tx_host": "10.0.0.5"}}) is None
    assert radio_settings(
        {
            "radios": {
                **RADIOS,
                "rx_host": "10.0.0.5",
                "tx_host": "10.0.0.6",
                "tx_port": 4534,
                "signal_aos_los": True,
                "default_offset": 200,
            }
        }
    ) == RadioSettings("10.0.0.5", 4532, "10.0.0.6", 4534, True, 200)


async def test_radios_without_rotator_have_core_entities(hass, mock_feeds):
    radios = {**RADIOS, "rx_host": "127.0.0.1", "tx_host": "127.0.0.1"}
    await setup_entry(hass, radios=radios)
    assert hass.states.get("select.satellite_passes_target") is not None
    assert hass.states.get("sensor.satellite_passes_tracked_satellite") is not None
    assert hass.states.get("switch.satellite_passes_auto_track") is None


async def test_options_form_sends_saved_sections_to_the_frontend(hass, mock_feeds):
    """The frontend fills a section from the section's own default, not its fields."""
    rotator = {"host": "192.0.2.10", "port": 4533}
    radios = {
        **RADIOS,
        "rx_host": "192.0.2.20",
        "rx_port": 7356,
        "tx_host": "192.0.2.21",
        "signal_aos_los": True,
        "default_offset": -1200,
    }
    entry = make_entry(rotator=rotator, radios=radios)
    entry.add_to_hass(hass)  # not set up, so nothing connects
    result = await hass.config_entries.options.async_init(entry.entry_id)
    sent = {
        field["name"]: field
        for field in probatio.to_field_list(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    }
    assert sent["rotator"]["default"] == rotator
    assert sent["radios"]["default"] == radios
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"min_elevation": 45}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["rotator"] == rotator
    assert entry.options["radios"] == radios
