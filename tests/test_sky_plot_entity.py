"""Tests for the Sky plot image entity."""

import xml.etree.ElementTree as ET
from datetime import timedelta
from itertools import pairwise

from homeassistant.components.image import async_get_image
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .conftest import (
    START,
    advance,
    enable,
    next_target,
    setup_entry,
    setup_station,
    wait_until,
)

SKY_PLOT = "image.satellite_passes_sky_plot"
SECOND = timedelta(seconds=1)


async def drawing(hass) -> dict[str, ET.Element]:
    """Return the plot's elements that have an id, by id."""
    image = await async_get_image(hass, SKY_PLOT)
    assert image.content_type == "image/svg+xml"
    root = ET.fromstring(image.content.decode())
    return {node.get("id"): node for node in root.iter() if node.get("id")}


async def test_no_sky_plot_without_rotator_or_radios(hass, mock_feeds):
    await setup_entry(hass)
    assert hass.states.get(SKY_PLOT) is None


async def test_sky_plot_follows_the_pass(hass, freezer, mock_feeds, rotator):
    freezer.move_to(START)
    now = dt_util.utcnow()
    entry, tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(SKY_PLOT) is not None

    # Waiting: the track and the antenna, but no satellite yet.
    await enable(hass, tracker)
    await advance(hass, freezer, now + 3 * SECOND)
    await wait_until(lambda: tracker.antenna_position is not None)
    await advance(hass, freezer, now + 6 * SECOND)
    found = await drawing(hass)
    assert "track" in found
    assert "antenna" in found
    assert "satellite" not in found
    assert found["title"].text == item.satellite
    assert "AOS" in found["subtitle"].text

    # In the pass: the satellite too.
    await advance(hass, freezer, item.aos + 30 * SECOND)
    await advance(hass, freezer, item.aos + 33 * SECOND)
    found = await drawing(hass)
    assert "satellite" in found
    assert "track" in found


async def test_sky_plot_without_a_pass(hass, freezer, mock_feeds, rotator):
    freezer.move_to(START)
    entry, _tracker = await setup_station(hass, rotator, min_elevation=89.9)
    assert entry.runtime_data.core.target_pass is None
    found = await drawing(hass)
    assert found["no-pass"].text == "No pass"
    assert "track" not in found


async def test_redrawn_at_most_every_two_seconds(hass, freezer, mock_feeds, rotator):
    freezer.move_to(START)
    entry, _tracker = await setup_station(hass, rotator)
    item = next_target(entry)
    await advance(hass, freezer, item.aos + 10 * SECOND)
    seen = []
    for second in range(11, 21):
        await advance(hass, freezer, item.aos + second * SECOND)
        seen.append(hass.states.get(SKY_PLOT).state)
    changes = sum(1 for a, b in pairwise(seen) if a != b)
    assert 3 <= changes <= 5  # the satellite moves every second, drawn every 2


async def test_removing_rotator_removes_sky_plot(hass, mock_feeds, rotator):
    entry, _tracker = await setup_station(hass, rotator)
    registry = er.async_get(hass)
    assert registry.async_get(SKY_PLOT) is not None
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, "rotator": {**entry.options["rotator"], "host": ""}},
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert registry.async_get(SKY_PLOT) is None
    assert hass.states.get(SKY_PLOT) is None
