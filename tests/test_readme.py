"""Tests for the README's dashboard card."""

import re
from pathlib import Path

from homeassistant.helpers.template import Template

README = Path(__file__).parents[1] / "README.md"


async def test_readme_card_renders(hass):
    await hass.config.async_set_time_zone("UTC")
    blocks = re.findall(r"```jinja\n(.*?)```", README.read_text(), re.DOTALL)
    assert len(blocks) == 1
    rs44 = {
        "satellite": "RS-44",
        "aos": "2026-12-17T18:04:00+00:00",
        "los": "2026-12-17T18:25:00+00:00",
        "max_elevation": 47,
    }
    so50 = {
        "satellite": "SO-50",
        "aos": "2026-12-17T18:41:00+00:00",
        "los": "2026-12-17T18:54:00+00:00",
        "max_elevation": 23,
    }
    hass.states.async_set(
        "sensor.satellite_passes_next_pass", "x", {"passes": [rs44, so50]}
    )
    lines = Template(blocks[0], hass).async_render(parse_result=False).splitlines()
    assert lines[0] == "| Satellite | AOS | LOS | Max El |"
    assert set(lines[1]) <= set("|:- ")
    assert lines[2:] == [
        "| RS-44 | 18:04 | 18:25 | 47° |",
        "| SO-50 | 18:41 | 18:54 | 23° |",
    ]
