"""Config flow for the MAX! Cube, with automatic discovery on the LAN."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import NumberSelector, NumberSelectorConfig, NumberSelectorMode

from .const import (
    CONF_CONFIRM_TIMEOUT,
    CONF_HOST,
    CONF_PORT,
    CONF_QUEUE_MAX_WAIT,
    CONF_SCAN_INTERVAL,
    DEFAULT_CONFIRM_TIMEOUT,
    DEFAULT_PORT,
    DEFAULT_QUEUE_MAX_WAIT,
    DOMAIN,
    SCAN_INTERVAL_SECONDS,
)
from .maxcube.cube import MaxCube
from .maxcube.discovery import DiscoveredCube, async_discover
from .maxcube.exceptions import MaxCubeError

MANUAL = "manual"


def _box(minimum: int, maximum: int, unit: str):
    """Number input box with unit: shows the current value (a slider does not)."""
    return vol.All(
        NumberSelector(NumberSelectorConfig(min=minimum, max=maximum, step=1,
                                            unit_of_measurement=unit, mode=NumberSelectorMode.BOX)),
        vol.Coerce(int),
    )


def _schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    defaults = defaults or {}
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
            vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=65535)
            ),
        }
    )


async def _probe(host: str, port: int) -> str:
    """Connect once and return the Cube serial (used as unique id)."""
    cube = MaxCube(host, port)
    try:
        await cube.connect()
        return cube.serial or f"{host}:{port}"
    finally:
        await cube.disconnect()


class MaxConfigFlow(ConfigFlow, domain=DOMAIN):
    """Discovery -> pick a Cube, or enter the address by hand."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return MaxOptionsFlow()

    def __init__(self) -> None:
        self._found: dict[str, DiscoveredCube] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        try:
            cubes = await async_discover()
        except OSError:
            cubes = []
        configured = self._async_current_ids()
        self._found = {c.serial: c for c in cubes if c.serial not in configured}
        if not self._found:
            return await self.async_step_manual()
        return await self.async_step_pick()

    async def async_step_pick(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            if user_input["cube"] == MANUAL:
                return await self.async_step_manual()
            cube = self._found[user_input["cube"]]
            return await self.async_step_manual({CONF_HOST: cube.host, CONF_PORT: DEFAULT_PORT})
        options = {s: f"{s} ({c.host})" for s, c in self._found.items()}
        options[MANUAL] = "Manual / Manuale…"
        return self.async_show_form(
            step_id="pick", data_schema=vol.Schema({vol.Required("cube"): vol.In(options)})
        )

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                serial = await _probe(user_input[CONF_HOST], user_input[CONF_PORT])
            except MaxCubeError:
                errors["base"] = "cannot_connect"
            else:
                await self.async_set_unique_id(serial)
                self._abort_if_unique_id_configured(updates=user_input)
                return self.async_create_entry(title=f"ELV MAX! ({serial})", data=user_input)
        return self.async_show_form(
            step_id="manual", data_schema=_schema(user_input), errors=errors
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            # No probe: the Cube accepts a single LAN client and the running
            # entry is still connected. The reload reports connection problems.
            return self.async_update_reload_and_abort(entry, data=user_input)
        return self.async_show_form(step_id="reconfigure", data_schema=_schema(entry.data))


class MaxOptionsFlow(OptionsFlow):
    """Connection behaviour (Configure button of the integration)."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        o = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_SCAN_INTERVAL, default=o.get(CONF_SCAN_INTERVAL, SCAN_INTERVAL_SECONDS)):
                        _box(10, 600, "s"),
                    vol.Required(CONF_CONFIRM_TIMEOUT, default=o.get(CONF_CONFIRM_TIMEOUT, DEFAULT_CONFIRM_TIMEOUT)):
                        _box(3, 120, "s"),
                    vol.Required(CONF_QUEUE_MAX_WAIT, default=o.get(CONF_QUEUE_MAX_WAIT, DEFAULT_QUEUE_MAX_WAIT)):
                        _box(0, 60, "min"),
                }
            ),
        )
