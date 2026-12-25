"""MAX! device models: plain state containers filled by the Cube parser."""

from __future__ import annotations

from datetime import datetime
from typing import Any

MAX_CUBE = 0
MAX_THERMOSTAT = 1
MAX_THERMOSTAT_PLUS = 2
MAX_WALL_THERMOSTAT = 3
MAX_WINDOW_SHUTTER = 4
MAX_PUSH_BUTTON = 5

MAX_DEVICE_MODE_AUTOMATIC = 0
MAX_DEVICE_MODE_MANUAL = 1
MAX_DEVICE_MODE_VACATION = 2
MAX_DEVICE_MODE_BOOST = 3

MAX_DEVICE_BATTERY_OK = 0
MAX_DEVICE_BATTERY_LOW = 1

MODE_NAMES = {
    MAX_DEVICE_MODE_AUTOMATIC: "auto",
    MAX_DEVICE_MODE_MANUAL: "manual",
    MAX_DEVICE_MODE_VACATION: "away",
    MAX_DEVICE_MODE_BOOST: "boost",
}

# Python weekday() order, used to look up the programme for "now".
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class MaxDevice:
    """Attributes shared by every MAX! device."""

    def __init__(self) -> None:
        self.type: int | None = None
        self.rf_address: str | None = None
        self.room_id: int | None = None
        self.name: str | None = None
        self.serial: str | None = None
        self.battery: int | None = None
        self.link_error: int | None = None
        self.initialized: int | None = None
        self.error: int | None = None
        self.programme: dict[str, list[dict]] | None = None

    def is_cube(self) -> bool:
        return self.type == MAX_CUBE

    def is_thermostat(self) -> bool:
        return self.type in (MAX_THERMOSTAT, MAX_THERMOSTAT_PLUS)

    def is_wallthermostat(self) -> bool:
        return self.type == MAX_WALL_THERMOSTAT

    def is_windowshutter(self) -> bool:
        return self.type == MAX_WINDOW_SHUTTER

    def is_room(self) -> bool:
        return False

    @property
    def model(self) -> str:
        if self.is_cube():
            return "MAX! Cube"
        if self.is_thermostat():
            return "MAX! Radiator Thermostat"
        if self.is_wallthermostat():
            return "MAX! Wall Thermostat"
        if self.is_windowshutter():
            return "MAX! Window Contact"
        return "MAX! Device"

    def describe(self, kind: str, *args: str) -> str:
        state = "".join("," + s for s in args if s)
        if self.battery == MAX_DEVICE_BATTERY_LOW:
            state = ",LOW_BATT" + state
        return f"{kind} sn={self.serial},rf={self.rf_address},name={self.name}" + state

    def __str__(self) -> str:
        return self.describe(str(self.type))

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in vars(self).items() if not k.startswith("_")}


class ProgrammableMixin:
    """Weekly programme helpers shared by radiator and wall thermostats."""

    programme: dict[str, list[dict]] | None

    def get_programmed_temp_at(self, dt: datetime | None = None) -> float | None:
        dt = dt or datetime.now()
        now = f"{dt.hour:02}:{dt.minute:02}"
        for point in (self.programme or {}).get(WEEKDAYS[dt.weekday()], []):
            if now < point["until"]:
                return point["temp"]
        return None
