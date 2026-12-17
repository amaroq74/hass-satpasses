"""Setup and options forms."""

from homeassistant.config_entries import ConfigFlow

from .const import DOMAIN


class SatPassesConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a station."""

    VERSION = 1
