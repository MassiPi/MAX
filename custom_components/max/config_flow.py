"""Config flow for the MAX! Cube, with automatic discovery on the LAN."""

from __future__ import annotations

import asyncio
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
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


MANAGEABLE_TYPES = {1: "Radiator thermostat", 2: "Radiator thermostat+", 3: "Wall thermostat", 4: "Window contact"}


class MaxOptionsFlow(OptionsFlow):
    """Integration "Configure": connection options and house management.

    Long operations (pairing, moving devices) use the standard Home Assistant
    progress step: the dialog shows a spinner while the task runs and moves on
    when it ends.
    """

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._result: Any = None
        self._error: str | None = None
        self._pair: dict[str, Any] = {}

    @property
    def _coordinator(self):
        return self.config_entry.runtime_data

    @property
    def _cube(self):
        return self._coordinator.cube

    def _rooms(self) -> dict[str, str]:
        return {str(r.id): r.name for r in self._cube.rooms}

    def _devices(self, types=MANAGEABLE_TYPES) -> dict[str, str]:
        rooms = {r.id: r.name for r in self._cube.rooms}
        return {
            d.rf_address: f"{d.name} · {rooms.get(d.room_id, '—')} ({d.serial})"
            for d in self._cube.devices
            if d.type in types
        }

    # ------------------------------------------------------------------ menu
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(
            step_id="init",
            menu_options=["connection", "pair", "move", "rename_device", "remove", "add_room",
                          "rename_room", "remove_room", "backup", "restore"],
        )

    # ----------------------------------------------------------- connection
    async def async_step_connection(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        o = self.config_entry.options
        return self.async_show_form(
            step_id="connection",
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

    # ---------------------------------------------------------------- backup
    async def async_step_backup(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Store a copy of the current Cube metadata (manual backup)."""
        try:
            stored = await self._coordinator._async_backup("manual backup", force=True)
        except HomeAssistantError as err:
            return self.async_abort(reason="operation_failed", description_placeholders={"error": str(err)})
        if not stored:
            return self.async_abort(reason="backup_nothing")
        return self.async_abort(
            reason="backup_done",
            description_placeholders={"path": f".storage/{DOMAIN}.{self.config_entry.entry_id}.metadata_backups"},
        )

    # -------------------------------------------------------------- helpers
    def _done(self) -> ConfigFlowResult:
        # Keep the connection options; the coordinator reloads the entry.
        return self.async_create_entry(data=dict(self.config_entry.options))

    async def _run(self, reason: str, factory) -> str | None:
        """Run a short house operation; return an error message or None."""
        try:
            self._result = await self._coordinator.async_house(reason, factory)
        except HomeAssistantError as err:
            return str(err)
        return None

    def _progress(self, step_id: str, progress_action: str, reason: str, factory) -> ConfigFlowResult:
        if self._task is None:
            async def _job():
                self._error = await self._run(reason, factory)
            self._task = self.hass.async_create_task(_job())
        if not self._task.done():
            return self.async_show_progress(
                step_id=step_id, progress_action=progress_action, progress_task=self._task
            )
        self._task = None
        return self.async_show_progress_done(next_step_id=f"{step_id}_done")

    # ----------------------------------------------------------------- pair
    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if not self._rooms():
            return self.async_abort(reason="no_rooms")
        if user_input is not None:
            self._pair = {"room": int(user_input["room"]), "name": user_input["name"]}
            return await self.async_step_pair_wait()
        return self.async_show_form(
            step_id="pair",
            data_schema=vol.Schema(
                {vol.Required("room"): vol.In(self._rooms()), vol.Required("name"): str}
            ),
        )

    async def async_step_pair_wait(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        p = self._pair
        return self._progress(
            "pair_wait", "pairing", f"pair {p['name']}",
            lambda: self._cube.pair_device(p["room"], p["name"], 60),
        )

    async def async_step_pair_wait_done(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._error:
            return self.async_abort(reason="operation_failed", description_placeholders={"error": self._error})
        if self._result is None:
            return self.async_abort(reason="no_device_found")
        return self._done()

    # ----------------------------------------------------------------- move
    async def async_step_move(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._pair = {"rf": user_input["device"], "room": int(user_input["room"])}
            return await self.async_step_move_wait()
        return self.async_show_form(
            step_id="move",
            data_schema=vol.Schema(
                {vol.Required("device"): vol.In(self._devices()), vol.Required("room"): vol.In(self._rooms())}
            ),
        )

    async def async_step_move_wait(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        p = self._pair
        return self._progress(
            "move_wait", "moving", f"move {p['rf']}",
            lambda: self._cube.move_device(p["rf"], p["room"]),
        )

    async def async_step_move_wait_done(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._error:
            return self.async_abort(reason="operation_failed", description_placeholders={"error": self._error})
        return self._done()

    # --------------------------------------------------------------- remove
    async def async_step_remove(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            self._pair = {"rf": user_input["device"], "force": user_input["force"]}
            return await self.async_step_remove_wait()
        return self.async_show_form(
            step_id="remove",
            data_schema=vol.Schema(
                {vol.Required("device"): vol.In(self._devices()), vol.Required("force", default=False): bool}
            ),
        )

    async def async_step_remove_wait(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        p = self._pair
        return self._progress(
            "remove_wait", "removing", f"remove {p['rf']}",
            lambda: self._cube.remove_device(p["rf"], force=p["force"]),
        )

    async def async_step_remove_wait_done(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._error:
            return self.async_abort(reason="operation_failed", description_placeholders={"error": self._error})
        return self._done()

    # ------------------------------------------------------------ names etc.
    async def _simple(self, step_id: str, schema: vol.Schema, reason: str, factory_of, user_input):
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {}
        if user_input is not None:
            err = await self._run(reason, lambda: factory_of(user_input))
            if err is None:
                return self._done()
            errors["base"] = "operation_failed"
            placeholders["error"] = err
        return self.async_show_form(
            step_id=step_id, data_schema=schema, errors=errors, description_placeholders=placeholders or {"error": ""}
        )

    async def async_step_rename_device(self, user_input=None) -> ConfigFlowResult:
        return await self._simple(
            "rename_device",
            vol.Schema({vol.Required("device"): vol.In(self._devices()), vol.Required("name"): str}),
            "rename device", lambda u: self._cube.rename_device(u["device"], u["name"]), user_input,
        )

    async def async_step_add_room(self, user_input=None) -> ConfigFlowResult:
        return await self._simple(
            "add_room", vol.Schema({vol.Required("name"): str}),
            "add room", lambda u: self._cube.add_room(u["name"]), user_input,
        )

    async def async_step_rename_room(self, user_input=None) -> ConfigFlowResult:
        if not self._rooms():
            return self.async_abort(reason="no_rooms")
        return await self._simple(
            "rename_room",
            vol.Schema({vol.Required("room"): vol.In(self._rooms()), vol.Required("name"): str}),
            "rename room", lambda u: self._cube.rename_room(int(u["room"]), u["name"]), user_input,
        )

    async def async_step_remove_room(self, user_input=None) -> ConfigFlowResult:
        empty = {k: v for k, v in self._rooms().items() if not self._cube.devices_by_room(int(k))}
        if not empty:
            return self.async_abort(reason="no_empty_rooms")
        return await self._simple(
            "remove_room", vol.Schema({vol.Required("room"): vol.In(empty)}),
            "remove room", lambda u: self._cube.remove_room(int(u["room"])), user_input,
        )

    # -------------------------------------------------------------- restore
    async def async_step_restore(self, user_input=None) -> ConfigFlowResult:
        backups = await self._coordinator.async_list_backups()
        if not backups:
            return self.async_abort(reason="no_backups")
        options = {str(i): f"{b['time']} – before: {b['reason']}" for i, b in reversed(list(enumerate(backups)))}
        return await self._simple(
            "restore", vol.Schema({vol.Required("backup"): vol.In(options)}),
            "restore backup",
            lambda u: self._cube.restore_metadata(backups[int(u["backup"])]["metadata"]),
            user_input,
        )
