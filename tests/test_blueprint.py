"""Tests for the alert blueprint."""

import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint.models import Blueprint, DomainBlueprints
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import load_yaml
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    async_mock_service,
)

PATH = Path(__file__).parents[1] / "blueprints/automation/satpasses/pass_alert.yaml"
EVENT = {
    "satellite": "RS-44",
    "norad_id": 44909,
    "aos": "2026-12-17T18:04:00+00:00",
    "los": "2026-12-17T18:25:00+00:00",
    "max_elevation": 47,
    "max_elevation_time": "2026-12-17T18:14:00+00:00",
    "duration": 1260,
    "aos_azimuth": 212,
    "los_azimuth": 48,
    "station": "Satellite Passes",
    "minutes": 10,
    "title": "RS-44 in 10 min",
    "message": "AOS 18:04 (az 212°), max 47°, LOS 18:25 (az 48°)",
    "spoken": "RS-44 pass in 10 minutes, rising in the southwest, "
    "maximum elevation 47 degrees.",
}
NIGHT = {"active_start": "22:00:00", "active_end": "06:00:00"}
DAY = {"active_start": "08:00:00", "active_end": "22:00:00"}


async def set_up_automation(hass, inputs, extra_actions=()):
    """Create an automation from the blueprint and return its speak calls."""

    def load(self, path):
        return Blueprint(
            load_yaml(PATH),
            expected_domain="automation",
            path=path,
            schema=AUTOMATION_BLUEPRINT_SCHEMA,
        )

    await hass.config.async_set_time_zone("UTC")
    calls = async_mock_service(hass, "tts", "speak")
    with patch.object(DomainBlueprints, "_load_blueprint", load):
        assert await async_setup_component(
            hass,
            "automation",
            {
                "automation": {
                    "use_blueprint": {
                        "path": "satpasses/pass_alert.yaml",
                        "input": {
                            **inputs,
                            "actions": [
                                {
                                    "action": "tts.speak",
                                    "target": {"entity_id": "tts.example"},
                                    "data": {
                                        "media_player_entity_id": "media_player.office",
                                        "message": "{{ spoken }}",
                                    },
                                },
                                *extra_actions,
                            ],
                        },
                    }
                }
            },
        )
        await hass.async_block_till_done()
    assert len(hass.states.async_entity_ids("automation")) == 1
    return calls


async def let_actions_run():
    """Let the automation run until it waits for a delay.

    The frozen clock stops asyncio.sleep, and async_block_till_done would wait
    for the delay itself.
    """
    for _ in range(200):
        await asyncio.sleep(0)


@pytest.mark.parametrize(
    ("inputs", "at", "runs"),
    [
        ({}, "12:00:00", True),
        ({"min_elevation": 47}, "12:00:00", True),
        ({"min_elevation": 48}, "12:00:00", False),
        ({"satellites": ["rs-44 "]}, "12:00:00", True),
        ({"satellites": ["44909"]}, "12:00:00", True),
        ({"satellites": ["ISS"]}, "12:00:00", False),
        ({"satellites": [""]}, "12:00:00", True),
        ({"satellites": [" ", "ISS"]}, "12:00:00", False),
        (NIGHT, "21:59:59", False),
        (NIGHT, "22:00:00", True),
        (NIGHT, "03:00:00", True),
        (NIGHT, "06:00:00", False),
        (DAY, "07:59:59", False),
        (DAY, "08:00:00", True),
    ],
)
async def test_blueprint(hass, freezer, inputs, at, runs):
    freezer.move_to(f"2026-12-17 {at}+00:00")
    calls = await set_up_automation(hass, inputs)
    hass.bus.async_fire("satpasses_pass_soon", EVENT)
    await hass.async_block_till_done()
    assert len(calls) == int(runs)
    if runs:
        assert calls[0].data["message"] == EVENT["spoken"]
        assert calls[0].data["media_player_entity_id"] == "media_player.office"


async def test_two_passes_at_once_are_both_announced(hass, freezer):
    """The second alert waits for the first one's actions, then runs."""
    freezer.move_to("2026-12-17 12:00:00+00:00")
    calls = await set_up_automation(hass, {}, [{"delay": "00:00:10"}])
    other = EVENT | {"satellite": "ISS", "norad_id": 25544, "spoken": "ISS pass"}
    hass.bus.async_fire("satpasses_pass_soon", EVENT)
    hass.bus.async_fire("satpasses_pass_soon", other)
    await let_actions_run()
    assert [call.data["message"] for call in calls] == [EVENT["spoken"]]
    for second in (11, 22):
        freezer.move_to(f"2026-12-17 12:00:{second}+00:00")
        async_fire_time_changed(hass, dt_util.utcnow())
        await let_actions_run()
    await hass.async_block_till_done()
    assert [call.data["message"] for call in calls] == [EVENT["spoken"], "ISS pass"]


async def test_default_minimum_elevation_is_30(hass, freezer):
    calls = await set_up_automation(hass, {})
    hass.bus.async_fire("satpasses_pass_soon", EVENT | {"max_elevation": 29})
    await hass.async_block_till_done()
    assert len(calls) == 0
