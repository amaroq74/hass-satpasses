"""Shared fixtures."""

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _custom_integrations(enable_custom_integrations):
    """Let Home Assistant load this integration in every test."""


@pytest.fixture
def amsat_text() -> str:
    """Return a recorded AMSAT download."""
    return (Path(__file__).parent / "fixtures" / "nasabare.txt").read_text()
