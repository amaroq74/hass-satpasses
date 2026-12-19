"""Setup and options forms."""

from collections.abc import Iterable, Mapping
from typing import Any

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import CONF_HOST, CONF_NAME, CONF_PORT
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    LocationSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
)

from .const import (
    CONF_ALTITUDE,
    CONF_DEFAULT_OFFSET,
    CONF_LEAD_TIME,
    CONF_LOCATION,
    CONF_MIN_ELEVATION,
    CONF_PASS_COUNT,
    CONF_RADIOS,
    CONF_ROTATOR,
    CONF_RX_HOST,
    CONF_RX_PORT,
    CONF_SATELLITES,
    CONF_SIGNAL_AOS_LOS,
    CONF_TX_HOST,
    CONF_TX_PORT,
    DEFAULT_LEAD_TIME,
    DEFAULT_MIN_ELEVATION,
    DEFAULT_NAME,
    DEFAULT_PASS_COUNT,
    DEFAULT_RIG_PORT,
    DEFAULT_ROTATOR_PORT,
    DOMAIN,
    OFFSET_LIMIT,
)
from .elements import ElementSet
from .orbital_data import OrbitalDataError, fetch_amsat


def parse_satellites(values: list[str]) -> list[int]:
    """Convert chosen or typed NORAD IDs, dropping duplicates."""
    result = list(dict.fromkeys(int(value) for value in values))
    if any(norad_id <= 0 for norad_id in result):
        raise ValueError("NORAD IDs are positive")
    return result


async def _async_satellite_choices(
    hass: HomeAssistant, saved: Iterable[ElementSet] = ()
) -> list[SelectOptionDict]:
    """Return satellites to choose from; empty if there are no names at all."""
    names = {item.norad_id: item.name for item in saved}
    try:
        feed = await fetch_amsat(async_get_clientsession(hass))
    except OrbitalDataError:
        pass
    else:
        names.update((item.norad_id, item.name) for item in feed.values())
    return [
        SelectOptionDict(value=str(norad_id), label=f"{name} ({norad_id})")
        for norad_id, name in sorted(
            names.items(), key=lambda item: (item[1].casefold(), item[0])
        )
    ]


def _number(
    unit: str | None = None,
    *,
    minimum: float | None = None,
    maximum: float | None = None,
) -> NumberSelector:
    """Return a typed number field for whole numbers."""
    config = NumberSelectorConfig(mode=NumberSelectorMode.BOX, step=1)
    if unit is not None:
        config["unit_of_measurement"] = unit
    if minimum is not None:
        config["min"] = minimum
    if maximum is not None:
        config["max"] = maximum
    return NumberSelector(config)


def _schema(
    values: Mapping[str, Any], choices: list[SelectOptionDict]
) -> dict[probatio.Marker, Any]:
    """Return the fields shared by both forms, filled with values."""
    selectors = {
        CONF_LOCATION: LocationSelector(),
        CONF_ALTITUDE: _number("m"),
        CONF_SATELLITES: SelectSelector(
            SelectSelectorConfig(
                options=choices,
                multiple=True,
                custom_value=True,
                mode=SelectSelectorMode.DROPDOWN,
            )
        ),
        CONF_MIN_ELEVATION: _number("°", minimum=0, maximum=90),
        CONF_PASS_COUNT: _number(minimum=1, maximum=50),
        CONF_LEAD_TIME: _number("min", minimum=1, maximum=120),
    }
    rotator = values.get(CONF_ROTATOR) or {}
    radios = values.get(CONF_RADIOS) or {}
    fields: dict[probatio.Marker, Any] = {
        probatio.Required(key, default=values[key]): selector
        for key, selector in selectors.items()
    }
    rotator = {
        CONF_HOST: rotator.get(CONF_HOST, ""),
        CONF_PORT: rotator.get(CONF_PORT, DEFAULT_ROTATOR_PORT),
    }
    radios = {
        CONF_RX_HOST: radios.get(CONF_RX_HOST, ""),
        CONF_RX_PORT: radios.get(CONF_RX_PORT, DEFAULT_RIG_PORT),
        CONF_TX_HOST: radios.get(CONF_TX_HOST, ""),
        CONF_TX_PORT: radios.get(CONF_TX_PORT, DEFAULT_RIG_PORT),
        CONF_SIGNAL_AOS_LOS: radios.get(CONF_SIGNAL_AOS_LOS, False),
        CONF_DEFAULT_OFFSET: radios.get(CONF_DEFAULT_OFFSET, 0),
    }
    # The frontend fills a section from the section's own default, so that
    # default carries the saved values, not only the fields inside it.
    fields[probatio.Required(CONF_ROTATOR, default=rotator)] = section(
        probatio.Schema(
            {
                probatio.Required(
                    CONF_HOST, default=rotator[CONF_HOST]
                ): TextSelector(),
                probatio.Required(CONF_PORT, default=rotator[CONF_PORT]): _number(
                    minimum=1, maximum=65535
                ),
            }
        ),
        {"collapsed": True},
    )
    fields[probatio.Required(CONF_RADIOS, default=radios)] = section(
        probatio.Schema(
            {
                probatio.Required(
                    CONF_RX_HOST, default=radios[CONF_RX_HOST]
                ): TextSelector(),
                probatio.Required(CONF_RX_PORT, default=radios[CONF_RX_PORT]): _number(
                    minimum=1, maximum=65535
                ),
                probatio.Required(
                    CONF_TX_HOST, default=radios[CONF_TX_HOST]
                ): TextSelector(),
                probatio.Required(CONF_TX_PORT, default=radios[CONF_TX_PORT]): _number(
                    minimum=1, maximum=65535
                ),
                probatio.Required(
                    CONF_SIGNAL_AOS_LOS, default=radios[CONF_SIGNAL_AOS_LOS]
                ): BooleanSelector(),
                probatio.Required(
                    CONF_DEFAULT_OFFSET, default=radios[CONF_DEFAULT_OFFSET]
                ): _number("Hz", minimum=-OFFSET_LIMIT, maximum=OFFSET_LIMIT),
            }
        ),
        {"collapsed": True},
    )
    return fields


def _validate(user_input: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """Return the options to store, and any errors by field."""
    errors: dict[str, str] = {}
    satellites: list[int] = []
    try:
        satellites = parse_satellites(user_input[CONF_SATELLITES])
    except ValueError:
        errors[CONF_SATELLITES] = "invalid_norad_id"
    else:
        if not satellites:
            errors[CONF_SATELLITES] = "no_satellites"
    location = user_input[CONF_LOCATION]
    rotator = user_input[CONF_ROTATOR]
    radios = user_input[CONF_RADIOS]
    rx_host = radios[CONF_RX_HOST].strip()
    tx_host = radios[CONF_TX_HOST].strip()
    if bool(rx_host) != bool(tx_host):
        errors["base"] = "one_radio"
    return {
        CONF_LOCATION: {
            "latitude": location["latitude"],
            "longitude": location["longitude"],
        },
        CONF_ALTITUDE: float(user_input[CONF_ALTITUDE]),
        CONF_SATELLITES: satellites,
        CONF_MIN_ELEVATION: float(user_input[CONF_MIN_ELEVATION]),
        CONF_PASS_COUNT: int(user_input[CONF_PASS_COUNT]),
        CONF_LEAD_TIME: int(user_input[CONF_LEAD_TIME]),
        CONF_ROTATOR: {
            CONF_HOST: rotator[CONF_HOST].strip(),
            CONF_PORT: int(rotator[CONF_PORT]),
        },
        CONF_RADIOS: {
            CONF_RX_HOST: rx_host,
            CONF_RX_PORT: int(radios[CONF_RX_PORT]),
            CONF_TX_HOST: tx_host,
            CONF_TX_PORT: int(radios[CONF_TX_PORT]),
            CONF_SIGNAL_AOS_LOS: bool(radios[CONF_SIGNAL_AOS_LOS]),
            CONF_DEFAULT_OFFSET: int(radios[CONF_DEFAULT_OFFSET]),
        },
    }, errors


class SatPassesConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a station."""

    VERSION = 1

    _choices: list[SelectOptionDict] | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for all settings on one form."""
        errors: dict[str, str] = {}
        if user_input is not None:
            options, errors = _validate(user_input)
            if not errors:
                return self.async_create_entry(
                    title=user_input[CONF_NAME], data={}, options=options
                )
        if not self._choices:
            self._choices = await _async_satellite_choices(self.hass)
        if not self._choices:
            errors["base"] = "cannot_load_satellites"

        home = self.hass.config
        values = user_input or {
            CONF_NAME: DEFAULT_NAME,
            CONF_LOCATION: {"latitude": home.latitude, "longitude": home.longitude},
            CONF_ALTITUDE: home.elevation,
            CONF_SATELLITES: [],
            CONF_MIN_ELEVATION: DEFAULT_MIN_ELEVATION,
            CONF_PASS_COUNT: DEFAULT_PASS_COUNT,
            CONF_LEAD_TIME: DEFAULT_LEAD_TIME,
        }
        schema = {
            probatio.Required(CONF_NAME, default=values[CONF_NAME]): TextSelector(),
            **_schema(values, self._choices),
        }
        return self.async_show_form(
            step_id="user", data_schema=probatio.Schema(schema), errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> SatPassesOptionsFlow:
        """Return the form for changing settings later."""
        return SatPassesOptionsFlow()


class SatPassesOptionsFlow(OptionsFlowWithReload):
    """Change a station's settings."""

    _choices: list[SelectOptionDict] | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the current settings for editing."""
        errors: dict[str, str] = {}
        if user_input is not None:
            options, errors = _validate(user_input)
            if not errors:
                return self.async_create_entry(data=options)
        if not self._choices:
            self._choices = await _async_satellite_choices(
                self.hass, self._saved_elements()
            )
        if not self._choices:
            errors["base"] = "cannot_load_satellites"

        values = user_input or {
            **self.config_entry.options,
            CONF_SATELLITES: [
                str(item) for item in self.config_entry.options[CONF_SATELLITES]
            ],
        }
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(_schema(values, self._choices)),
            errors=errors,
        )

    def _saved_elements(self) -> Iterable[ElementSet]:
        """Return the station's saved elements, if it is running."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return ()
        return self.config_entry.runtime_data.orbital_data.elements.values()
