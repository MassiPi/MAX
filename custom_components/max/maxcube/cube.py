"""Asynchronous, non-blocking client for the eQ-3 / ELV MAX! Cube.

Design
------
* One persistent TCP connection (the Cube accepts a single LAN client).
* A background reader task parses every line as soon as it arrives
  (H:, M:, C:, L:, S: ...), so the in-memory model is always the freshest
  thing the Cube has said, including unsolicited pushes.
* Every public coroutine reconnects transparently when the socket dropped.
* Write methods do not "sleep and hope": with ``confirm=True`` they poll the
  Cube (every ``poll_interval`` seconds) until the device reports the value
  that was written, or ``confirm_timeout`` expires, and they tell the caller
  which of the two happened.
* No Home Assistant import: the library is reusable and testable on its own.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable, Iterable
from datetime import datetime
import json
import logging
import struct
from typing import Any

from .connection import MaxConnection
from .device import (
    MAX_CUBE,
    MAX_DEVICE_MODE_AUTOMATIC,
    MAX_DEVICE_MODE_BOOST,
    MAX_DEVICE_MODE_MANUAL,
    MAX_DEVICE_MODE_VACATION,
    MAX_THERMOSTAT,
    MAX_THERMOSTAT_PLUS,
    MAX_WALL_THERMOSTAT,
    MAX_WINDOW_SHUTTER,
    MaxDevice,
)
from .exceptions import (
    MaxCubeCommandError,
    MaxCubeConnectionError,
    MaxCubeDutyCycleError,
    MaxCubeOperationError,
)
from . import topology as topo
from .topology import Metadata, MetaDevice, RadioStep, TopologyError
from .message import Message
from .protocol import (
    PROTOCOL_DAYS,
    b64decode,
    b64encode_hex,
    day_index,
    decode_boost,
    decode_decalc,
    decode_programme,
    decode_until,
    encode_until,
    encode_boost,
    encode_decalc,
    percent_to_byte,
    rf_to_str,
    temp_and_time,
    temp_to_byte,
    to_hex,
    byte_to_percent,
)
from .room import MaxRoom
from .thermostat import MaxThermostat
from .wallthermostat import MaxWallThermostat
from .windowshutter import MaxWindowShutter

_LOGGER = logging.getLogger(__name__)

DEFAULT_PORT = 62910

CONNECT_TIMEOUT = 10.0      # TCP connect + greeting burst
REPLY_TIMEOUT = 5.0         # reply to l:/c:/s:
POLL_INTERVAL = 0.5         # confirm loop period
CONFIRM_TIMEOUT = 15.0      # how long to wait for a device to report the new value
RADIO_RETRIES = 2           # retries when the Cube discards a radio message
RADIO_RETRY_DELAY = 1.5
DUTY_WAIT_INTERVAL = 30.0   # how often to re-check a full duty cycle
DUTY_MAX_WAIT = 600.0       # give up after 10 minutes in the queue

# Radio command codes (MAX! "s:" payload, byte 3)
CMD_SET_PROG = "10"
CMD_SET_TEMP_CFG = "11"
CMD_SET_VALVE_CFG = "12"
CMD_SET_TEMP = "40"
CMD_SET_DISPLAY = "82"
RF_FLAG_IS_DEVICE = "00"
RF_FLAG_IS_ROOM = "04"
RF_NULL_ADDRESS = "000000"

# Kept for backwards compatibility with code importing it from here.
DAYS = PROTOCOL_DAYS

Listener = Callable[[], None]


class MaxCube(MaxDevice):
    """The MAX! Cube and the model of every device paired with it."""

    def __init__(
        self,
        host: str,
        port: int = DEFAULT_PORT,
        now: Callable[[], datetime] = datetime.now,
        *,
        poll_interval: float = POLL_INTERVAL,
        confirm_timeout: float = CONFIRM_TIMEOUT,
    ) -> None:
        # NOTE: no I/O here (the old constructor opened a blocking socket).
        super().__init__()
        self.host = host
        self.port = port
        self.name = "Cube"
        self.type = MAX_CUBE
        self.firmware_version: str | None = None
        self.duty: int | None = None
        self.memory: int | None = None
        self.devices: list[MaxDevice] = []
        self.rooms: list[MaxRoom] = []
        self.poll_interval = poll_interval
        self.confirm_timeout = confirm_timeout
        self._now = now
        self._listeners: list[Listener] = []
        self._connect_lock = asyncio.Lock()
        self._conn = MaxConnection(host, port, self._handle_message)
        # Radio queue: one radio command at a time, waiting for the duty cycle.
        self._radio_lock = asyncio.Lock()
        self._conn.on_state_change = self._notify
        self.pending_commands = 0
        self.duty_max_wait = DUTY_MAX_WAIT
        self.duty_wait_interval = DUTY_WAIT_INTERVAL
        # Topology (metadata) state
        self.metadata: Metadata | None = None
        self.metadata_raw: str | None = None
        self._m_chunks: dict[int, str] = {}
        self.inclusion_mode = False
        self._topology_lock = asyncio.Lock()

        # "Virtual" whole-house thermostat state used by the Cube climate entity.
        self.mode: int = MAX_DEVICE_MODE_AUTOMATIC
        self.target_temperature: float | None = None
        self.comfort_temperature: float = 0.0
        self.eco_temperature: float = 0.0
        self.temperature_window_open: float = 0.0
        self.min_temperature: float = 5.0
        self.max_temperature: float = 30.5
        self.vacation_until: datetime | None = None

    # ======================================================== connection mgmt
    @property
    def connected(self) -> bool:
        return self._conn.connected

    async def connect(self) -> None:
        """Connect and receive the full initial state."""
        async with self._connect_lock:
            if not self._conn.connected:
                await self._conn.connect(CONNECT_TIMEOUT)
                self._derive_cube_state()
                self.log()

    async def reconnect(self) -> None:
        """Drop the socket and connect again (fresh full state)."""
        await self._conn.close()
        await self.connect()

    async def disconnect(self) -> None:
        if self._conn.connected:
            try:
                await self._conn.request(Message("q"), None, REPLY_TIMEOUT)
            except MaxCubeConnectionError:
                pass
        await self._conn.close()

    async def _request(self, msg: Message, reply: str | None) -> Message | None:
        """Send a request, reconnecting (once) if the socket is gone."""
        for attempt in (1, 2):
            if not self._conn.connected:
                await self.connect()
            try:
                return await self._conn.request(msg, reply, REPLY_TIMEOUT)
            except MaxCubeConnectionError:
                await self._conn.close()
                if attempt == 2:
                    raise
                _LOGGER.debug("Request %s failed, reconnecting and retrying", msg.cmd)
        return None  # pragma: no cover

    # =============================================================== listeners
    def add_listener(self, listener: Listener) -> Callable[[], None]:
        """Call ``listener`` every time a state line (L:/C:) is parsed.

        Returns a function that removes the listener.
        """
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    def _notify(self) -> None:
        for listener in list(self._listeners):
            try:
                listener()
            except Exception:
                _LOGGER.exception("Error in MAX! Cube listener")

    # ================================================================== reads
    async def update(self) -> None:
        """Refresh live state (target, mode, valve, temperatures, battery...)."""
        if not self._conn.connected:
            await self.connect()  # the greeting already contains a fresh L:
            return
        await self._request(Message("l"), "L")

    async def update_config(self, rf_address: str) -> None:
        """Re-read the configuration (C:) of one device."""
        await self._request(Message("c", rf_address.upper()), "C")

    async def send_raw_command(self, cmd: str, arg: str = "") -> str:
        """Send an arbitrary LAN command and return the reply line."""
        reply = await self._request(Message(cmd, arg), cmd.upper())
        return str(reply) if reply else ""

    # ================================================================ helpers
    def get_devices(self) -> list[MaxDevice]:
        return self.devices

    def get_rooms(self) -> list[MaxRoom]:
        return self.rooms

    def device_by_rf(self, rf: str) -> MaxDevice | None:
        rf = rf.upper()
        return next((d for d in self.devices if d.rf_address == rf), None)

    def device_by_serial(self, serial: str) -> MaxDevice | None:
        return next((d for d in self.devices if d.serial == serial), None)

    def room_by_id(self, room_id: int) -> MaxRoom | None:
        return next((r for r in self.rooms if r.id == room_id), None)

    def devices_by_room(self, room: MaxRoom | int) -> list[MaxDevice]:
        room_id = room if isinstance(room, int) else room.id
        return [d for d in self.devices if d.room_id == room_id]

    def climate_devices(self) -> list[MaxDevice]:
        return [d for d in self.devices if d.is_thermostat() or d.is_wallthermostat()]

    def room_climate_devices(self, room_id: int) -> list[MaxDevice]:
        return [d for d in self.climate_devices() if d.room_id == room_id]

    def room_leader(self, room_id: int) -> MaxDevice | None:
        """Device whose state represents the room: wall thermostat first."""
        devs = self.room_climate_devices(room_id)
        return next((d for d in devs if d.is_wallthermostat()), devs[0] if devs else None)

    def devices_as_json(self) -> str:
        return json.dumps([d.to_dict() for d in self.devices], indent=2, default=str)

    def __str__(self) -> str:
        return self.describe("CUBE", f"firmware={self.firmware_version}")

    def log(self) -> None:
        _LOGGER.info("%s", self)
        for room in self.rooms:
            _LOGGER.info(" * ROOM %s", room.name)
            for device in self.devices_by_room(room):
                _LOGGER.info(" --- %s", device)

    # ================================================================ parsing
    def _handle_message(self, msg: Message) -> None:
        """Called by the reader task for every line received."""
        handler = {
            "H": self.parse_h_message,
            "M": self.parse_m_message,
            "C": self.parse_c_message,
            "L": self.parse_l_message,
            "S": self.parse_s_message,
            "N": self._noop,
            "A": self._noop,
        }.get(msg.cmd)
        if handler is None:
            _LOGGER.debug("Ignored unsupported message: %.80s", msg)
            return
        handler(msg.arg)
        if msg.cmd in ("L", "C"):
            self._derive_cube_state()
            self._notify()

    def _noop(self, message: str) -> None:
        """Replies (A:, N:) handled by the waiting request."""

    def parse_h_message(self, message: str) -> None:
        tokens = message.split(",")
        self.serial = tokens[0]
        self.rf_address = tokens[1].upper()
        self.firmware_version = f"{tokens[2][0:2]}.{tokens[2][2:4]}"
        self.duty = int(tokens[5], 16)
        self.memory = int(tokens[6], 16)

    def parse_s_message(self, message: str) -> None:
        duty, _status, free = message.split(",")[:3]
        self.duty = int(duty, 16)
        self.memory = int(free, 16)

    @staticmethod
    def _decode_name(raw: bytes) -> str:
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:  # German Cubes store names in latin-1
            return raw.decode("latin-1")

    def parse_m_message(self, message: str) -> None:
        """M:<index>,<count>,<base64 chunk>  (large houses use several chunks)."""
        parts = message.split(",", 2)
        if len(parts) < 3:
            return
        index, count = int(parts[0], 16), int(parts[1], 16)
        self._m_chunks[index] = parts[2]
        if len(self._m_chunks) < count:
            return
        raw = "".join(self._m_chunks[i] for i in sorted(self._m_chunks))
        self._m_chunks = {}
        if not raw:
            return
        self.metadata_raw = raw
        try:
            self.metadata = topo.decode_metadata(raw)
        except Exception:  # keep the legacy parser below as the source of truth
            _LOGGER.exception("Cannot decode metadata block")
        self._parse_m_payload(raw)

    def _parse_m_payload(self, raw: str) -> None:
        data = b64decode(raw)
        pos = 3
        num_rooms = data[2]
        for _ in range(num_rooms):
            room_id, name_len = data[pos], data[pos + 1]  # unsigned (was signed "bb")
            pos += 2
            name = self._decode_name(data[pos : pos + name_len])
            pos += name_len
            room_rf = rf_to_str(data[pos : pos + 3])
            pos += 3
            room = self.room_by_id(room_id)
            if room is None:
                self.rooms.append(MaxRoom(room_id, name, room_rf))
            else:
                room.name, room.rf_address = name, room_rf

        num_devices = data[pos]
        pos += 1
        for _ in range(num_devices):
            device_type = data[pos]
            rf = rf_to_str(data[pos + 1 : pos + 4])
            serial = data[pos + 4 : pos + 14].decode("ascii", errors="replace")
            name_len = data[pos + 14]
            name = self._decode_name(data[pos + 15 : pos + 15 + name_len])
            room_id = data[pos + 15 + name_len]
            pos += 1 + 3 + 10 + 1 + name_len + 1

            device = self.device_by_rf(rf)
            if device is None:
                device = _new_device(device_type)
                if device is None:
                    continue
                self.devices.append(device)
            device.type = device_type
            device.rf_address = rf
            device.room_id = room_id
            device.name = name
            device.serial = serial

    def parse_c_message(self, message: str) -> None:
        params = message.strip().split(",")
        if len(params) != 2:
            _LOGGER.error("Ignoring malformed device config: %.80r", message)
            return
        device = self.device_by_rf(params[0])
        if device is None:
            return
        data = b64decode(params[1])

        if device.is_thermostat() and len(data) >= 29:
            device.comfort_temperature = data[18] / 2.0
            device.eco_temperature = data[19] / 2.0
            device.max_temperature = data[20] / 2.0
            device.min_temperature = data[21] / 2.0
            device.temperature_offset = data[22] / 2.0 - 3.5
            device.temperature_window_open = data[23] / 2.0
            device.window_open_duration = data[24] * 5
            device.boost_duration, device.boost_value = decode_boost(data[25])
            device.decalc_day, device.decalc_time = decode_decalc(data[26])
            device.max_valve = byte_to_percent(data[27])
            device.valve_offset = byte_to_percent(data[28])
            device.programme = decode_programme(data[29:])
        elif device.is_wallthermostat() and len(data) >= 22:
            device.comfort_temperature = data[18] / 2.0
            device.eco_temperature = data[19] / 2.0
            device.max_temperature = data[20] / 2.0
            device.min_temperature = data[21] / 2.0
            device.programme = decode_programme(data[22:204])
        elif device.is_windowshutter() and len(data) > 5:
            device.initialized = data[5]

    def parse_l_message(self, message: str) -> None:
        data = b64decode(message)
        pos = 0
        while pos < len(data):
            length = data[pos]
            chunk = data[pos : pos + length + 1]
            pos += length + 1
            if len(chunk) < 7:
                continue
            device = self.device_by_rf(rf_to_str(chunk[1:4]))
            if device is None:
                continue
            bits1, bits2 = struct.unpack("BB", chunk[5:7])
            device.battery = bits2 >> 7
            device.link_error = 1 if bits2 & 0b01000000 else 0
            device.initialized = 1 if bits1 & 0b00000010 else 0
            device.error = 1 if bits1 & 0b00001000 else 0

            if device.is_windowshutter():
                device.is_open = (bits2 & 0x03) > 0
                continue
            if len(chunk) < 9:
                continue

            # Radiator or wall thermostat
            device.mode = bits2 & 0x03
            device.panel_locked = 1 if bits2 & 0b00100000 else 0
            device.target_temperature = (chunk[8] & 0x7F) / 2.0

            if device.is_thermostat():
                device.valve_position = chunk[7]
                if device.mode in (MAX_DEVICE_MODE_MANUAL, MAX_DEVICE_MODE_AUTOMATIC):
                    if len(chunk) >= 11:
                        actual = ((chunk[9] & 0x01) << 8 | chunk[10]) / 10.0
                        if actual != 0:
                            device.actual_temperature = actual
                # in boost/vacation bytes 9-11 carry the end date: keep last reading
            elif device.is_wallthermostat() and len(chunk) >= 13:
                device.actual_temperature = (((chunk[8] & 0x80) << 1) + chunk[12]) / 10.0

            if device.mode == MAX_DEVICE_MODE_VACATION and len(chunk) >= 12:
                device.vacation_until = decode_until(chunk[9], chunk[10], chunk[11])
            else:
                device.vacation_until = None

    # --------------------------------------------------------------- derived
    def _derive_cube_state(self) -> None:
        """Whole-house values for the Cube entity + wall thermostat window fix."""
        climate = self.climate_devices()
        self.eco_temperature = max((d.eco_temperature or 0.0 for d in climate), default=0.0)
        self.comfort_temperature = max(
            (d.comfort_temperature or 0.0 for d in climate), default=0.0
        )
        self.temperature_window_open = max(
            (getattr(d, "temperature_window_open", None) or 0.0 for d in climate),
            default=0.0,
        )
        # Wall thermostats do not expose the window-open temperature: copy it
        # from a radiator thermostat in the same room.
        for wall in (d for d in climate if d.is_wallthermostat()):
            for dev in self.devices_by_room(wall.room_id):
                if dev.is_thermostat() and (dev.temperature_window_open or 0) > 0:
                    wall.temperature_window_open = dev.temperature_window_open
                    break
        if self.target_temperature is None:
            self.target_temperature = self.comfort_temperature or 20.0
        # Whole-house mode / vacation: meaningful only when every device agrees.
        modes = {d.mode for d in climate if d.mode is not None}
        if len(modes) == 1:
            self.mode = modes.pop()
        untils = {getattr(d, "vacation_until", None) for d in climate}
        self.vacation_until = untils.pop() if len(untils) == 1 else None

    # ================================================================= radio
    async def _send_radio(self, hex_payload: str) -> None:
        """Queue an ``s:`` radio message.

        Commands are sent one at a time. When the Cube reports that the 1 %
        airtime budget is exhausted the command waits in the queue (checking
        every ``duty_wait_interval`` s) instead of failing straight away; after
        ``duty_max_wait`` s it raises MaxCubeDutyCycleError.
        """
        request = Message("s", b64encode_hex(hex_payload))
        self.pending_commands += 1
        self._notify()
        try:
            async with self._radio_lock:
                loop = asyncio.get_running_loop()
                give_up = loop.time() + self.duty_max_wait
                retries = 0
                while True:
                    reply = await self._request(request, "S")
                    assert reply is not None
                    duty, status, free = reply.arg.split(",")[:3]
                    self.duty, self.memory = int(duty, 16), int(free, 16)
                    if status == "0":
                        _LOGGER.debug(
                            "Radio message %s sent [duty=%d%%, free=%d]",
                            hex_payload, self.duty, self.memory,
                        )
                        return
                    if self.duty >= 100 or self.memory == 0:
                        if loop.time() + self.duty_wait_interval > give_up:
                            raise MaxCubeDutyCycleError(
                                "Radio duty cycle exhausted: the command waited "
                                f"{self.duty_max_wait:.0f}s and was dropped. Retry later."
                            )
                        _LOGGER.info(
                            "Duty cycle exhausted (%d%%), command queued (%d pending)",
                            self.duty, self.pending_commands,
                        )
                        self._notify()
                        await asyncio.sleep(self.duty_wait_interval)
                        continue
                    retries += 1
                    _LOGGER.warning(
                        "Radio message %s discarded [duty=%d%%, free=%d] (attempt %d)",
                        hex_payload, self.duty, self.memory, retries,
                    )
                    if retries > RADIO_RETRIES:
                        raise MaxCubeCommandError("The Cube discarded the radio message.")
                    await asyncio.sleep(RADIO_RETRY_DELAY)
        finally:
            self.pending_commands -= 1
            self._notify()

    async def wait_until(
        self,
        predicate: Callable[[], bool],
        refresh: Callable[[], Any],
        timeout: float | None = None,
    ) -> bool:
        """Poll the Cube until ``predicate()`` is true. Return False on timeout."""
        timeout = self.confirm_timeout if timeout is None else timeout
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            if predicate():
                return True
            if loop.time() >= deadline:
                return False
            await asyncio.sleep(self.poll_interval)
            try:
                await refresh()
            except MaxCubeConnectionError as err:
                _LOGGER.debug("Refresh while confirming failed: %s", err)

    # ============================================================ temperature
    async def set_target_temperature(self, device: MaxDevice, temperature: float, **kw) -> bool:
        return await self.set_temperature_mode(device, temperature, None, **kw)

    async def set_mode(self, device: MaxDevice, mode: int, **kw) -> bool:
        return await self.set_temperature_mode(device, None, mode, **kw)

    async def set_temperature_mode(
        self,
        device: MaxDevice,
        temperature: float | None,
        mode: int | None,
        *,
        until: datetime | None = None,
        confirm: bool = True,
    ) -> bool:
        """Set mode and/or target temperature.

        ``mode`` is a MAX_DEVICE_MODE_* integer (mapping from Home Assistant
        HVAC modes belongs to the integration, not to this library).
        Returns True when the new state was confirmed by the device(s), False
        when the command was sent but the confirmation timed out.
        """
        if device.is_cube():
            if mode is None:
                mode = self.mode
            if temperature is None:
                temperature = 0 if mode == MAX_DEVICE_MODE_AUTOMATIC else self.target_temperature
            rf, room, targets = device.rf_address, 0, self.climate_devices()
        elif device.is_thermostat() or device.is_wallthermostat():
            if mode is None:
                mode = device.mode if device.mode is not None else MAX_DEVICE_MODE_MANUAL
            if temperature is None:
                temperature = (
                    0 if mode == MAX_DEVICE_MODE_AUTOMATIC else device.target_temperature
                )
            # The command is addressed to the whole room (RF flag 04), so every
            # thermostat of the room must report the new state.
            rf, room = device.rf_address, device.room_id or 0
            targets = self.room_climate_devices(room) or [device]
        else:
            raise ValueError(f"{device.rf_address} is not a (wall) thermostat or the cube")

        if mode not in (0, 1, 2, 3):
            raise ValueError(f"Invalid MAX! mode: {mode!r}")
        temperature = float(temperature or 0)
        payload = (
            "00" + RF_FLAG_IS_ROOM + CMD_SET_TEMP + RF_NULL_ADDRESS
            + rf + to_hex(room) + to_hex(temp_to_byte(temperature) | (mode << 6))
        )
        if mode == MAX_DEVICE_MODE_VACATION:
            if until is None or temperature <= 0:
                raise ValueError("Vacation mode needs a temperature and an end date")
            payload += encode_until(until)
        _LOGGER.debug("Set temp=%s mode=%s on %s room=%s (%s)", temperature, mode, rf, room, payload)
        await self._send_radio(payload)

        if device.is_cube():
            self.mode = mode
            if temperature > 0:
                self.target_temperature = temperature

        if not confirm:
            return True

        expected_temp = round(temperature * 2) / 2 if temperature > 0 else None

        def _applied() -> bool:
            for dev in targets:
                if dev.mode != mode:
                    return False
                if expected_temp is not None and mode != MAX_DEVICE_MODE_BOOST:
                    if dev.target_temperature != expected_temp:
                        return False
            return True

        ok = await self.wait_until(_applied, self.update)
        if not ok:
            _LOGGER.info("Device(s) did not confirm the new setpoint within %ss", self.confirm_timeout)
        return ok

    async def set_room_temperature_mode(
        self, room_id: int, temperature: float | None, mode: int | None, **kw: Any
    ) -> bool:
        """Same as set_temperature_mode, addressed to a room."""
        leader = self.room_leader(room_id)
        if leader is None:
            raise ValueError(f"Room {room_id} has no thermostat")
        return await self.set_temperature_mode(leader, temperature, mode, **kw)

    async def set_vacation(
        self, device: MaxDevice, temperature: float, until: datetime, **kw: Any
    ) -> bool:
        """Hold ``temperature`` until ``until`` (local time), then back to auto.

        ``device`` may be a thermostat (its whole room) or the Cube (whole house).
        """
        if until <= self._now().replace(tzinfo=until.tzinfo):
            raise ValueError("The vacation end must be in the future")
        return await self.set_temperature_mode(
            device, temperature, MAX_DEVICE_MODE_VACATION, until=until, **kw
        )

    async def set_display_actual(self, device: MaxDevice, show_actual: bool) -> None:
        """Wall thermostat display: measured (True) or target (False) temperature.

        The Cube does not report this setting, so it cannot be confirmed.
        """
        if not device.is_wallthermostat():
            raise ValueError(f"{device.rf_address} is not a wall thermostat")
        payload = (
            "00" + RF_FLAG_IS_DEVICE + CMD_SET_DISPLAY + RF_NULL_ADDRESS
            + device.rf_address + "00" + ("04" if show_actual else "00")
        )
        await self._send_radio(payload)
        device.display_actual = show_actual
        self._notify()

    # ========================================================= configuration
    async def set_temp_config(
        self,
        device: MaxDevice,
        comfortTemp: float,
        ecoTemp: float,
        maxTemp: float,
        minTemp: float,
        offsetTemp: float = 0.0,
        windowTemp: float = 12.0,
        windowDuration: int = 15,
        *,
        confirm: bool = True,
    ) -> bool:
        if not (device.is_thermostat() or device.is_wallthermostat()):
            raise ValueError(f"{device.rf_address} is not a (wall) thermostat")

        temps = {
            "comfortTemp": comfortTemp,
            "ecoTemp": ecoTemp,
            "maxTemp": maxTemp,
            "minTemp": minTemp,
        }
        if device.is_wallthermostat():
            # Wall thermostats have no offset / window settings: send neutral bytes
            # (same as the original integration did).
            offsetTemp, windowTemp, windowDuration = 0.0, 0.0, 0
        else:
            temps["windowTemp"] = windowTemp
            # The offset can be NEGATIVE: the old check (0..40) rejected -3.5..-0.5.
            _check_number("offsetTemp", offsetTemp)
            if not -3.5 <= offsetTemp <= 3.5 or (offsetTemp * 2) % 1:
                raise ValueError(f"offsetTemp: {offsetTemp} not in -3.5–3.5 (0.5 steps)")
            _check_number("windowDuration", windowDuration)
            if not 0 <= windowDuration <= 60 or windowDuration % 5:
                raise ValueError(f"windowDuration: {windowDuration} not in 0–60 (5 min steps)")
        for name, value in temps.items():
            _check_number(name, value)
            if not 4.5 <= value <= 30.5 or (value * 2) % 1:
                raise ValueError(f"{name}: {value} °C not in 4.5–30.5 (0.5 steps)")
        if minTemp > maxTemp:
            raise ValueError("minTemp must be <= maxTemp")

        payload = (
            "0000" + CMD_SET_TEMP_CFG + RF_NULL_ADDRESS + device.rf_address
            + to_hex(device.room_id or 0)
            + to_hex(temp_to_byte(comfortTemp)) + to_hex(temp_to_byte(ecoTemp))
            + to_hex(temp_to_byte(maxTemp)) + to_hex(temp_to_byte(minTemp))
            + to_hex(temp_to_byte(offsetTemp + 3.5)) + to_hex(temp_to_byte(windowTemp))
            + to_hex(int(windowDuration) // 5)
        )
        _LOGGER.debug("Set temp config on %s (%s)", device.rf_address, payload)
        await self._send_radio(payload)
        if not confirm:
            return True

        def _applied() -> bool:
            same = (
                device.comfort_temperature == comfortTemp
                and device.eco_temperature == ecoTemp
                and device.max_temperature == maxTemp
                and device.min_temperature == minTemp
            )
            if device.is_thermostat():
                same = same and (
                    device.temperature_offset == offsetTemp
                    and device.temperature_window_open == windowTemp
                    and device.window_open_duration == windowDuration
                )
            return same

        return await self.wait_until(
            _applied, lambda: self.update_config(device.rf_address)
        )

    async def set_valve_config(
        self,
        device: MaxDevice,
        boostValve: int,
        boostDuration: int,
        maxValve: int,
        valveOffset: int,
        decalcDay: int,
        decalcTime: int,
        *,
        confirm: bool = True,
    ) -> bool:
        if not device.is_thermostat():
            raise ValueError(f"{device.rf_address} is not a radiator thermostat")
        for name, value in {
            "boostValve": boostValve, "boostDuration": boostDuration,
            "maxValve": maxValve, "valveOffset": valveOffset,
            "decalcDay": decalcDay, "decalcTime": decalcTime,
        }.items():
            _check_number(name, value)
        for name, value in (("maxValve", maxValve), ("valveOffset", valveOffset)):
            if not 0 <= value <= 100:
                raise ValueError(f"{name}: {value} not in 0–100 %")

        payload = (
            "0004" + CMD_SET_VALVE_CFG + RF_NULL_ADDRESS + device.rf_address
            + to_hex(device.room_id or 0)
            + to_hex(encode_boost(boostDuration, boostValve))
            + to_hex(encode_decalc(decalcDay, decalcTime))
            + to_hex(percent_to_byte(maxValve)) + to_hex(percent_to_byte(valveOffset))
        )
        _LOGGER.debug("Set valve config on %s (%s)", device.rf_address, payload)
        await self._send_radio(payload)
        if not confirm:
            return True

        exp_max = byte_to_percent(percent_to_byte(maxValve))
        exp_off = byte_to_percent(percent_to_byte(valveOffset))

        def _applied() -> bool:
            return (
                device.boost_value == int(boostValve)
                and device.boost_duration == int(boostDuration)
                and device.decalc_day == int(decalcDay)
                and device.decalc_time == int(decalcTime)
                and device.max_valve == exp_max
                and device.valve_offset == exp_off
            )

        return await self.wait_until(
            _applied, lambda: self.update_config(device.rf_address)
        )

    # ============================================================= programme
    async def set_programme(
        self, device: MaxDevice, day: str, metadata: list[dict]
    ) -> bool | None:
        """Write one day of the weekly programme.

        Returns None if the day is unchanged (nothing sent), True if sent.
        Raises MaxCubeCommandError if the Cube refused it.
        """
        current = (device.programme or {}).get(day)
        if current == metadata:
            _LOGGER.debug("Skipping unchanged programme for %s", day)
            return None
        if len(metadata) > 13:
            raise ValueError("A day can hold at most 13 set-points")

        points = [(p["temp"], p["until"]) for p in metadata]
        points += [(0, "00:00")] * max(0, 7 - len(points))  # pad to 7

        payload = (
            "00" + RF_FLAG_IS_DEVICE + CMD_SET_PROG + RF_NULL_ADDRESS
            + device.rf_address + to_hex(device.room_id or 0) + to_hex(day_index(day))
            + "".join(temp_and_time(t, u) for t, u in points)
        )
        await self._send_radio(payload)
        return True

    async def set_room_programme(
        self, room_id: int, day: str, metadata: list[dict]
    ) -> bool | None:
        """Write one day to every thermostat of a room with ONE radio message."""
        devices = [d for d in self.room_climate_devices(room_id) if d.programme is not None]
        if not devices:
            raise ValueError(f"Room {room_id} has no programmable thermostat")
        if all((d.programme or {}).get(day) == metadata for d in devices):
            return None
        points = [(p["temp"], p["until"]) for p in metadata]
        points += [(0, "00:00")] * max(0, 7 - len(points))
        payload = (
            "00" + RF_FLAG_IS_ROOM + CMD_SET_PROG + RF_NULL_ADDRESS
            + devices[0].rf_address + to_hex(room_id) + to_hex(day_index(day))
            + "".join(temp_and_time(t, u) for t, u in points)
        )
        await self._send_radio(payload)
        return True

    async def set_programmes_from_config(self, config: Iterable[dict]) -> None:
        for device_config in config:
            device = self.device_by_rf(device_config["rf_address"])
            programme = device_config.get("programme")
            if device is None or not programme:
                continue
            for day, metadata in programme.items():
                await self.set_programme(device, day, metadata)


    # ============================================================== topology
    # LAN commands of the eQ-3 software that manage the house. Each operation:
    #   wake the room -> radio steps (links / group) -> LAN step (t:) -> m:
    # The metadata block is always written LAST and as a whole.

    async def _ack(self, msg: Message, timeout: float = REPLY_TIMEOUT) -> None:
        if self.inclusion_mode:
            raise TopologyError("The Cube is waiting for a new device (pairing mode)")
        for attempt in (1, 2):
            if not self._conn.connected:
                await self.connect()
            try:
                await self._conn.request(msg, "A", timeout)
                return
            except MaxCubeConnectionError:
                await self._conn.close()
                if attempt == 2:
                    raise

    async def wake_room(self, room_id: int, minutes: int = 30) -> None:
        """Ask every device of a room to stay awake (radio) before configuring it."""
        await self._ack(Message("z", f"{to_hex(minutes)},G,{to_hex(room_id)}"))

    async def wake_device(self, rf: str, minutes: int = 30) -> None:
        await self._ack(Message("z", f"{to_hex(minutes)},D,{rf.upper()}"))

    def _require_metadata(self) -> Metadata:
        if self.metadata is None:
            raise TopologyError("The Cube metadata has not been received yet")
        return self.metadata

    async def write_metadata(self, meta: Metadata) -> str:
        """Send the whole metadata block (m:) and apply it locally.

        Returns the base64 of the PREVIOUS block, so callers can keep a backup.
        """
        if len(meta.rooms) > topo.MAX_ROOMS or len(meta.devices) > topo.MAX_DEVICES:
            raise TopologyError("Too many rooms or devices for the Cube")
        previous = self.metadata_raw or ""
        raw = topo.encode_metadata(meta)
        lines = topo.metadata_lines(raw)
        # Like the eQ-3 software: all blocks back to back, ONE acknowledge at the end.
        if not self._conn.connected:
            await self.connect()
        for line in lines[:-1]:
            await self._conn.request(Message("m", line), None, REPLY_TIMEOUT)
        await self._ack(Message("m", lines[-1]))
        self.metadata_raw = raw
        self.metadata = topo.decode_metadata(raw)
        self._apply_metadata(self.metadata)
        return previous

    async def restore_metadata(self, raw: str) -> str:
        return await self.write_metadata(topo.decode_metadata(raw))

    def _apply_metadata(self, meta: Metadata) -> None:
        """Bring rooms/devices in line with a metadata block written by us."""
        self.rooms = [MaxRoom(r.id, r.name, r.master_rf) for r in meta.rooms]
        keep = {d.rf for d in meta.devices}
        self.devices = [d for d in self.devices if d.rf_address in keep]
        for md in meta.devices:
            dev = self.device_by_rf(md.rf)
            if dev is None:
                dev = _new_device(md.type)
                if dev is None:
                    continue
                self.devices.append(dev)
            dev.type, dev.rf_address, dev.serial = md.type, md.rf, md.serial
            dev.name, dev.room_id = md.name, md.room_id
        self._derive_cube_state()
        self._notify()

    async def _run_steps(self, title: str, steps: list[RadioStep], done: list[str]) -> None:
        for i, step in enumerate(steps):
            try:
                await self._send_radio(step.payload)
            except (MaxCubeCommandError, MaxCubeConnectionError) as err:
                raise MaxCubeOperationError(
                    f"{title}: '{step.description}' failed ({err})",
                    done, step.description, [s.description for s in steps[i + 1 :]],
                ) from err
            done.append(step.description)

    # ---- rooms and names (metadata only)
    async def add_room(self, name: str) -> int:
        async with self._topology_lock:
            meta = self._require_metadata().copy()
            room = meta.add_room(name)
            await self.write_metadata(meta)
            return room.id

    async def rename_room(self, room_id: int, name: str) -> None:
        async with self._topology_lock:
            meta = self._require_metadata().copy()
            meta.room(room_id).name = meta.check_name(name, room=True, ignore_id=room_id)
            await self.write_metadata(meta)

    async def remove_room(self, room_id: int) -> None:
        async with self._topology_lock:
            meta = self._require_metadata().copy()
            meta.remove_room(room_id)
            await self.write_metadata(meta)

    async def rename_device(self, rf: str, name: str) -> None:
        async with self._topology_lock:
            meta = self._require_metadata().copy()
            meta.device(rf).name = meta.check_name(name, room=False)
            await self.write_metadata(meta)

    # ---- pairing
    async def wait_new_device(self, timeout: int = 60) -> MetaDevice | None:
        """Pairing mode: return the device that announced itself, or None.

        Cancelling the coroutine sends "x:" and leaves pairing mode.
        """
        if not self._conn.connected:
            await self.connect()
        self.inclusion_mode = True
        try:
            reply = await self._conn.request(Message("n", f"{timeout:04X}"), "N", timeout + 10)
        except asyncio.CancelledError:
            await self._cancel_inclusion()
            raise
        except MaxCubeConnectionError:
            await self._cancel_inclusion()
            return None
        finally:
            self.inclusion_mode = False
        return _parse_new_device(reply.arg if reply else "")

    async def _cancel_inclusion(self) -> None:
        try:
            await self._conn.send_now(Message("x"))
        except MaxCubeConnectionError:
            pass

    async def pair_device(self, room_id: int, name: str, timeout: int = 60) -> MetaDevice | None:
        """Pair a new device and put it in ``room_id``. None = nothing found."""
        async with self._topology_lock:
            meta = self._require_metadata().copy()
            meta.room(room_id)
            name = meta.check_name(name, room=False)
            new = await self.wait_new_device(timeout)
            if new is None:
                return None
            existing = next((d for d in meta.devices if d.rf == new.rf), None)
            if existing is not None:
                meta.devices.remove(existing)
            new.name = name
            meta.devices.append(new)
            await self._associate(meta, new, room_id)
            await self.write_metadata(meta)
            await self._adopt_room_config(new.rf, room_id)
            return new

    # ---- moving and removing
    async def move_device(self, rf: str, room_id: int) -> None:
        async with self._topology_lock:
            meta = self._require_metadata().copy()
            dev = meta.device(rf)
            meta.room(room_id)
            if dev.room_id == room_id:
                return
            done: list[str] = []
            if dev.room_id:
                await self.wake_room(dev.room_id)
                await self._run_steps("Move", topo.plan_disassociate(meta, dev), done)
                meta.set_device_room(dev, 0)
            await self._associate(meta, dev, room_id, done)
            await self.write_metadata(meta)
            await self._adopt_room_config(rf, room_id)

    async def remove_device(self, rf: str, *, force: bool = False) -> None:
        """Unlink from its room, delete from the Cube (t:), update the metadata.

        ``force`` skips the radio steps (device broken or out of range) and
        deletes it from the Cube anyway.
        """
        async with self._topology_lock:
            meta = self._require_metadata().copy()
            dev = meta.device(rf)
            done: list[str] = []
            if dev.room_id and not force:
                await self.wake_room(dev.room_id)
                await self._run_steps("Remove", topo.plan_disassociate(meta, dev), done)
            meta.set_device_room(dev, 0)
            rf_b64 = base64.b64encode(bytes.fromhex(dev.rf)).decode("ascii")
            await self._ack(Message("t", f"01,{'1' if force else '0'},{rf_b64}"))
            meta.devices.remove(dev)
            await self.write_metadata(meta)

    async def _associate(self, meta: Metadata, dev: MetaDevice, room_id: int, done: list[str] | None = None) -> None:
        done = [] if done is None else done
        if meta.room_devices(room_id, exclude=dev.rf):
            await self.wake_room(room_id)
        await self._run_steps("Associate", topo.plan_associate(meta, dev, room_id), done)
        meta.set_device_room(dev, room_id)

    async def _adopt_room_config(self, rf: str, room_id: int) -> None:
        """New member of a room: copy temperatures and programme from a peer."""
        dev = self.device_by_rf(rf)
        if dev is None or not (dev.is_thermostat() or dev.is_wallthermostat()):
            return
        peer = next(
            (d for d in self.room_climate_devices(room_id) if d is not dev and d.comfort_temperature is not None),
            None,
        )
        try:
            await self.update_config(rf)
        except MaxCubeConnectionError:
            pass
        if peer is None:
            return
        try:
            values = {
                "comfortTemp": peer.comfort_temperature, "ecoTemp": peer.eco_temperature,
                "maxTemp": peer.max_temperature, "minTemp": peer.min_temperature,
            }
            if dev.is_thermostat():
                values |= {
                    "offsetTemp": dev.temperature_offset if dev.temperature_offset is not None else 0.0,
                    "windowTemp": getattr(peer, "temperature_window_open", None) or 12.0,
                    "windowDuration": getattr(peer, "window_open_duration", None) or 15,
                }
            await self.set_temp_config(dev, **values, confirm=False)
            for day, points in (peer.programme or {}).items():
                await self.set_programme(dev, day, points)
        except Exception as err:  # best effort: the device works with defaults too
            _LOGGER.warning("Could not copy the room configuration to %s: %s", dev.name, err)


# ====================================================================== utils
def _parse_new_device(payload: str) -> MetaDevice | None:
    """N:<base64>  -> type (1), RF (3), serial (10, ISO-8859-1)."""
    if not payload:
        return None
    data = b64decode(payload)
    if len(data) < 14:
        return None
    serial = data[4:14].decode("latin-1")
    return MetaDevice(data[0], data[1:4].hex().upper(), serial, serial)

def _new_device(device_type: int) -> MaxDevice | None:
    if device_type in (MAX_THERMOSTAT, MAX_THERMOSTAT_PLUS):
        return MaxThermostat()
    if device_type == MAX_WALL_THERMOSTAT:
        return MaxWallThermostat()
    if device_type == MAX_WINDOW_SHUTTER:
        return MaxWindowShutter()
    return None


def _check_number(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name}: not a number ({value!r})")
