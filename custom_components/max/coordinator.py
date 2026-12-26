"""DataUpdateCoordinator for the MAX! Cube (fully async, no executor threads)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.dt import now

from .const import (
    CONF_CONFIRM_TIMEOUT,
    CONF_HOST,
    CONF_PORT,
    CONF_QUEUE_MAX_WAIT,
    CONF_SCAN_INTERVAL,
    DEFAULT_CONFIRM_TIMEOUT,
    DEFAULT_QUEUE_MAX_WAIT,
    DOMAIN,
    SCAN_INTERVAL_SECONDS,
)
from .maxcube.cube import MaxCube
from .maxcube.device import MaxDevice
from .maxcube.exceptions import (
    MaxCubeCommandError,
    MaxCubeConnectionError,
    MaxCubeDutyCycleError,
    MaxCubeError,
    MaxCubeOperationError,
)
from .maxcube.topology import TopologyError
from .maxcube.room import MaxRoom

_LOGGER = logging.getLogger(__name__)

type MaxConfigEntry = ConfigEntry["MaxCoordinator"]

# Device attribute -> keyword of MaxCube.set_temp_config / set_valve_config
TEMP_PARAMS = {
    "comfort_temperature": "comfortTemp",
    "eco_temperature": "ecoTemp",
    "max_temperature": "maxTemp",
    "min_temperature": "minTemp",
    "temperature_offset": "offsetTemp",
    "temperature_window_open": "windowTemp",
    "window_open_duration": "windowDuration",
}
COMMON_TEMP_ATTRS = ("comfort_temperature", "eco_temperature", "max_temperature", "min_temperature")
VALVE_PARAMS = {
    "boost_value": "boostValve",
    "boost_duration": "boostDuration",
    "max_valve": "maxValve",
    "valve_offset": "valveOffset",
    "decalc_day": "decalcDay",
    "decalc_time": "decalcTime",
}


def current_temp_config(device: MaxDevice) -> dict:
    values = {TEMP_PARAMS[a]: getattr(device, a) for a in COMMON_TEMP_ATTRS}
    if device.is_thermostat():
        for attr in ("temperature_offset", "temperature_window_open", "window_open_duration"):
            values[TEMP_PARAMS[attr]] = getattr(device, attr)
    return values


def current_valve_config(device: MaxDevice) -> dict:
    return {param: getattr(device, attr) for attr, param in VALVE_PARAMS.items()}


@dataclass
class MaxData:
    """Snapshot handed to the entities."""

    cube: MaxCube
    devices: list[MaxDevice]
    rooms_by_id: dict[int, MaxRoom] = field(default_factory=dict)
    devices_by_room: dict[int, list[MaxDevice]] = field(default_factory=dict)

    # dict-style access kept for backwards compatibility (services, card, ...)
    def __getitem__(self, key: str) -> Any:
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        return getattr(self, key, default)


class MaxCoordinator(DataUpdateCoordinator[MaxData]):
    """Polls the Cube every 30 s and also pushes every state line it receives."""

    config_entry: MaxConfigEntry

    def __init__(self, hass: HomeAssistant, entry: MaxConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=SCAN_INTERVAL_SECONDS),
        )
        self.cube_device_id: str | None = None
        self.cube = MaxCube(entry.data[CONF_HOST], entry.data[CONF_PORT], now=now)
        self._remove_listener = self.cube.add_listener(self._on_cube_push)
        self._backups: Store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.metadata_backups")
        opts = entry.options
        self.cube.duty_max_wait = opts.get(CONF_QUEUE_MAX_WAIT, DEFAULT_QUEUE_MAX_WAIT) * 60
        self.cube.confirm_timeout = opts.get(CONF_CONFIRM_TIMEOUT, DEFAULT_CONFIRM_TIMEOUT)
        self.update_interval = timedelta(seconds=opts.get(CONF_SCAN_INTERVAL, SCAN_INTERVAL_SECONDS))

    # ------------------------------------------------------------- snapshot
    def _snapshot(self) -> MaxData:
        by_room: dict[int, list[MaxDevice]] = {}
        for dev in self.cube.devices:
            by_room.setdefault(dev.room_id, []).append(dev)
        return MaxData(
            cube=self.cube,
            devices=self.cube.devices,
            rooms_by_id={r.id: r for r in self.cube.rooms},
            devices_by_room=by_room,
        )

    @callback
    def _on_cube_push(self) -> None:
        """A fresh L:/C: line was parsed: update the entities immediately."""
        if self.data is not None:
            self.async_set_updated_data(self._snapshot())

    # ---------------------------------------------------------------- polling
    async def _async_update_data(self) -> MaxData:
        try:
            await self.cube.update()
        except MaxCubeError as err:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                "cube_unavailable",
                is_fixable=False,
                is_persistent=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key="cube_unavailable",
            )
            raise UpdateFailed(f"MAX! Cube connection failed: {err}") from err
        ir.async_delete_issue(self.hass, DOMAIN, "cube_unavailable")
        return self._snapshot()

    async def async_reconnect(self) -> None:
        try:
            await self.cube.reconnect()
        except MaxCubeError as err:
            raise HomeAssistantError(f"MAX! Cube unreachable: {err}") from err
        self.async_set_updated_data(self._snapshot())

    # ---------------------------------------------------------- house management
    BACKUPS_KEPT = 20

    async def async_list_backups(self) -> list[dict]:
        return (await self._backups.async_load()) or []

    async def _async_backup(self, reason: str, *, force: bool = False) -> bool:
        """Store the current metadata; ``force`` stores it even if unchanged.

        Returns False when there is no metadata to store (or it is unchanged
        and ``force`` is False).
        """
        raw = self.cube.metadata_raw
        if not raw:
            return False
        backups = await self.async_list_backups()
        if backups and backups[-1]["metadata"] == raw and not force:
            return False
        backups.append({"time": dt_util.now().isoformat(timespec="seconds"), "reason": reason, "metadata": raw})
        await self._backups.async_save(backups[-self.BACKUPS_KEPT :])
        return True

    async def async_house(self, reason: str, coro_factory) -> Any:
        """Run one house operation: backup, execute, reload the entities.

        ``coro_factory`` is a zero-argument callable returning the coroutine,
        so nothing is sent before the backup is safely stored.
        """
        await self._async_backup(reason)
        try:
            result = await coro_factory()
        except MaxCubeOperationError as err:
            raise HomeAssistantError(
                f"{err}. Already done: {', '.join(err.done) or 'nothing'}. "
                f"Not done: {', '.join(err.remaining) or 'nothing'}. "
                "Retry the operation, or restore the last metadata backup."
            ) from err
        except MaxCubeDutyCycleError as err:
            raise HomeAssistantError(translation_domain=DOMAIN, translation_key="duty_cycle") from err
        except (TopologyError, ValueError) as err:
            raise HomeAssistantError(str(err)) from err
        except MaxCubeError as err:
            raise HomeAssistantError(f"MAX! Cube: {err}") from err
        finally:
            self.async_set_updated_data(self._snapshot())
        # New / removed devices and rooms need new / removed entities.
        self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
        return result

    async def async_close(self) -> None:
        self._remove_listener()
        await self.cube.disconnect()

    # ------------------------------------------------------------------ writes
    async def _run(self, what: str, coro) -> bool:
        """Await a cube write, translating library errors into HA errors."""
        try:
            confirmed = await coro
        except MaxCubeDutyCycleError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="duty_cycle"
            ) from err
        except MaxCubeCommandError as err:
            raise HomeAssistantError(f"{what}: {err}") from err
        except MaxCubeConnectionError as err:
            raise HomeAssistantError(f"{what}: MAX! Cube unreachable ({err})") from err
        except ValueError as err:
            raise HomeAssistantError(f"{what}: {err}") from err
        if not confirmed:
            _LOGGER.warning("%s: sent, but not yet confirmed by the device", what)
        # Entities already got pushed updates; publish the final snapshot anyway.
        self.async_set_updated_data(self._snapshot())
        return bool(confirmed)

    async def async_set_temperature(self, device: MaxDevice, temp: float | None, mode: int | None) -> bool:
        return await self._run(
            "Set temperature", self.cube.set_temperature_mode(device, temp, mode)
        )

    async def async_set_room_temperature(self, room_id: int, temp: float | None, mode: int | None) -> bool:
        return await self._run(
            "Set room temperature", self.cube.set_room_temperature_mode(room_id, temp, mode)
        )

    async def async_set_vacation(self, device: MaxDevice, temp: float, until) -> bool:
        return await self._run("Set vacation", self.cube.set_vacation(device, temp, until))

    async def async_set_display(self, device: MaxDevice, show_actual: bool) -> None:
        await self._run("Set display", _true(self.cube.set_display_actual(device, show_actual)))

    async def async_set_temp_config(self, device: MaxDevice, **values: Any) -> bool:
        return await self._run(
            "Set temperature configuration", self.cube.set_temp_config(device, **values)
        )

    async def async_set_valve_config(self, device: MaxDevice, **values: Any) -> bool:
        return await self._run(
            "Set valve configuration", self.cube.set_valve_config(device, **values)
        )


async def _true(coro) -> bool:
    await coro
    return True
