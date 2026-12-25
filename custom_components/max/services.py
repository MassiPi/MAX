"""Actions: read/write the weekly programme and send raw commands to the Cube."""

from __future__ import annotations

import asyncio
from datetime import datetime
import logging
import re

import voluptuous as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er

from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .maxcube.exceptions import MaxCubeCommandError, MaxCubeConnectionError

_LOGGER = logging.getLogger(__name__)

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MAX_SLOTS = 7          # set_programme sends 7 set-points per day
MIN_TEMP, MAX_TEMP = 4.5, 30.5  # 4.5 = off, 30.5 = on
DAY_DELAY = 1.0        # pause between days, to be gentle with the Cube radio
TIME_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$|^24:00$")

SLOT = vol.Schema({vol.Required("until"): cv.string, vol.Required("temp"): vol.Coerce(float)})
GET_SCHEMA = vol.Schema({vol.Required("entity_id"): cv.entity_id})
SET_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Optional("whole_room", default=False): cv.boolean,
        vol.Required("program"): vol.Schema({vol.Required(d): [SLOT] for d in DAYS}),
    }
)
VACATION_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_id,
        vol.Required("temperature"): vol.All(vol.Coerce(float), vol.Range(min=4.5, max=30.5)),
        vol.Required("until"): cv.datetime,
    }
)
SEND_SCHEMA = vol.Schema(
    {
        vol.Optional("entry_id"): cv.string,
        vol.Required("command"): vol.All(cv.string, vol.Match(r"^[A-Za-z]$")),
        vol.Optional("argument", default=""): cv.string,
    }
)


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def _loaded_coordinator(hass: HomeAssistant, entry_id: str):
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN or entry.state is not ConfigEntryState.LOADED:
        raise ServiceValidationError(f"Entry '{entry_id}' not found or not loaded")
    return entry.runtime_data


def _target(hass: HomeAssistant, entity_id: str):
    """entity_id -> (coordinator, device or Cube, room_id or None)."""
    ent = er.async_get(hass).async_get(entity_id)
    if ent is None or ent.platform != DOMAIN or ent.config_entry_id is None:
        raise ServiceValidationError(f"{entity_id} does not belong to the {DOMAIN} integration")
    coordinator = _loaded_coordinator(hass, ent.config_entry_id)
    cube = coordinator.cube
    if ent.unique_id == cube.serial:
        return coordinator, cube, None
    device = cube.device_by_serial(ent.unique_id)
    if device is None:
        raise ServiceValidationError(f"No MAX! device behind {entity_id}")
    return coordinator, device, None


def _resolve(hass: HomeAssistant, entity_id: str):
    """entity_id -> (coordinator, programmable MAX! device, room_id or None)."""
    coordinator, device, room_id = _target(hass, entity_id)
    if device.is_cube():
        raise ServiceValidationError("The Cube entity has no weekly programme: use a thermostat")
    if device is None:
        raise ServiceValidationError(f"No MAX! device with serial '{ent.unique_id}'")
    if not getattr(device, "programme", None):
        raise ServiceValidationError(f"{entity_id}: the device has no weekly programme")
    return coordinator, device, room_id


def _day_keys(device) -> dict[str, str]:
    """mon..sun -> key used in device.programme (saturday, sunday, ...)."""
    keymap = {str(k)[:3].lower(): k for k in device.programme}
    if any(d not in keymap for d in DAYS):
        raise HomeAssistantError(f"Unknown programme day keys: {list(device.programme)}")
    return keymap


def _normalize(program: dict) -> dict:
    out = {}
    for day in DAYS:
        slots = program[day]
        if not 1 <= len(slots) <= MAX_SLOTS:
            raise ServiceValidationError(f"{day}: 1 to {MAX_SLOTS} slots are required")
        prev, clean = -1, []
        for s in slots:
            until, temp = s["until"], float(s["temp"])
            if not TIME_RE.match(until):
                raise ServiceValidationError(f"{day}: invalid time '{until}'")
            mins = _minutes(until)
            if mins % 5:
                raise ServiceValidationError(f"{day}: times must be multiples of 5 minutes")
            if mins <= prev:
                raise ServiceValidationError(f"{day}: times must be increasing")
            if not MIN_TEMP <= temp <= MAX_TEMP or (temp * 2) % 1:
                raise ServiceValidationError(
                    f"{day}: temperature {temp} not valid ({MIN_TEMP}-{MAX_TEMP}, 0.5 steps)"
                )
            prev = mins
            clean.append({"temp": temp, "until": until})
        if clean[-1]["until"] != "24:00":
            raise ServiceValidationError(f"{day}: the last slot must end at 24:00")
        out[day] = clean
    return out


def _read(device) -> dict:
    keymap = _day_keys(device)
    return {
        day: [{"until": s["until"], "temp": float(s["temp"])} for s in device.programme[keymap[day]]]
        for day in DAYS
    }


async def _get_program(call: ServiceCall) -> ServiceResponse:
    coordinator, device, room_id = _resolve(call.hass, call.data["entity_id"])
    cube = coordinator.cube
    program = _read(device)
    rid = room_id if room_id is not None else device.room_id
    room = cube.room_by_id(rid) if rid is not None else None
    members = []
    for dev in cube.room_climate_devices(rid) if room else []:
        try:
            same = _read(dev) == program
        except HomeAssistantError:
            same = False
        members.append({"name": dev.name, "serial": dev.serial, "same": same})
    return {
        "program": program,
        "target": {
            "kind": "device",
            "name": device.name,
            "room_id": rid,
            "room_name": room.name if room else None,
            "members": members,
        },
    }


async def _set_program(call: ServiceCall) -> None:
    coordinator, device, room_id = _resolve(call.hass, call.data["entity_id"])
    if room_id is None and call.data["whole_room"]:
        room_id = device.room_id
    program = _normalize(call.data["program"])
    cube = coordinator.cube
    keymap = _day_keys(device)
    # A room entity (or whole_room) writes all thermostats of the room with
    # ONE radio message per day.
    devices = cube.room_climate_devices(room_id) if room_id is not None else [device]
    sent: list[str] = []
    try:
        for day in DAYS:
            if room_id is not None:
                result = await cube.set_room_programme(room_id, keymap[day], program[day])
            else:
                result = await cube.set_programme(device, keymap[day], program[day])
            if result:
                sent.append(day)
                await asyncio.sleep(DAY_DELAY)
    except MaxCubeCommandError as err:
        raise HomeAssistantError(
            f"The Cube refused the programme of '{day}' (already written: "
            f"{', '.join(sent) or 'none'}). Probably the radio duty cycle limit: retry later."
        ) from err
    except MaxCubeConnectionError as err:
        raise HomeAssistantError(f"Writing to the Cube failed: {err}") from err
    if not sent:
        return

    # Instead of a fixed 2 s pause: re-read the configuration until it matches.
    def _applied() -> bool:
        return all(
            (dev.programme or {}).get(keymap[d]) == program[d] for dev in devices for d in sent
        )

    async def _refresh() -> None:
        for dev in devices:
            await cube.update_config(dev.rf_address)

    if not await cube.wait_until(_applied, _refresh):
        _LOGGER.warning("Programme written but not yet confirmed by %s", device.name)
    coordinator.async_set_updated_data(coordinator._snapshot())


async def _set_vacation(call: ServiceCall) -> None:
    coordinator, device, _room = _target(call.hass, call.data["entity_id"])
    if not (device.is_cube() or device.is_thermostat() or device.is_wallthermostat()):
        raise ServiceValidationError("Vacation needs a climate entity of the integration")
    until: datetime = call.data["until"]
    # The devices keep local wall-clock time: convert to HA's time zone, naive.
    if until.tzinfo is None:
        until = until.replace(tzinfo=dt_util.get_default_time_zone())
    until = dt_util.as_local(until).replace(tzinfo=None)
    if until <= dt_util.now().replace(tzinfo=None):
        raise ServiceValidationError("'until' must be in the future")
    await coordinator.async_set_vacation(device, call.data["temperature"], until)


def _get_coordinator(hass: HomeAssistant, entry_id: str | None):
    if entry_id is not None:
        return _loaded_coordinator(hass, entry_id)
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if len(entries) != 1:
        raise ServiceValidationError(
            f"Specify 'entry_id': {len(entries)} MAX! Cubes are loaded, not exactly one"
        )
    return entries[0].runtime_data


BACKUP_SCHEMA = vol.Schema({vol.Optional("entry_id"): cv.string})


async def _backup_metadata(call: ServiceCall) -> ServiceResponse:
    """Return (and store) the current metadata block of the Cube."""
    coordinator = _get_coordinator(call.hass, call.data.get("entry_id"))
    await coordinator._async_backup("manual backup")
    cube = coordinator.cube
    return {
        "metadata": cube.metadata_raw,
        "rooms": [{"id": r.id, "name": r.name} for r in cube.rooms],
        "devices": [
            {"rf_address": d.rf_address, "serial": d.serial, "name": d.name, "room_id": d.room_id}
            for d in cube.devices
        ],
    }


async def _cube_send_command(call: ServiceCall) -> ServiceResponse:
    coordinator = _get_coordinator(call.hass, call.data.get("entry_id"))
    try:
        reply = await coordinator.cube.send_raw_command(call.data["command"], call.data["argument"])
    except MaxCubeConnectionError as err:
        raise HomeAssistantError(f"Sending to the Cube failed: {err}") from err
    return {"reply": reply}


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN, "get_program", _get_program, schema=GET_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, "set_program", _set_program, schema=SET_SCHEMA)
    hass.services.async_register(
        DOMAIN, "backup_metadata", _backup_metadata, schema=BACKUP_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(DOMAIN, "set_vacation", _set_vacation, schema=VACATION_SCHEMA)
    hass.services.async_register(
        DOMAIN, "cube_send_command", _cube_send_command, schema=SEND_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
