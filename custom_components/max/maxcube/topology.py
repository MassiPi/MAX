"""House topology: rooms, device membership, radio links.

This module is pure (no I/O): it models the Cube metadata block (``M:`` /
``m:``) and plans the radio messages needed to add a device to a room or to
remove it from one. The Cube client (cube.py) executes the plans.

Metadata block (base64 in M:/m:)
--------------------------------
    'V' (0x56), version (0x02)
    room count (1)        then per room:   id (1), name length (1), name (UTF-8), master RF (3)
    device count (1)      then per device: type (1), RF (3), serial (10, ASCII),
                                           name length (1), name (UTF-8), room id (1)
    daylight saving flag (1, optional)

Room membership
---------------
A room exists in three places that must stay consistent:
  1. the metadata block (names, room of each device, master device);
  2. the group address stored in each device (radio command 0x22 / 0x23);
  3. the direct links between devices of the room (radio command 0x20 / 0x21),
     which let thermostats, wall thermostats and window contacts talk to each
     other without the Cube.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import base64

from .device import MAX_THERMOSTAT, MAX_THERMOSTAT_PLUS, MAX_WALL_THERMOSTAT, MAX_WINDOW_SHUTTER
from .protocol import to_hex

METADATA_MAGIC = 0x56  # 'V'
METADATA_VERSION = 2
METADATA_BLOCK_SIZE = 1900   # characters of base64 per "m:" line
MAX_NAME_LENGTH = 32
MAX_ROOMS = 20
MAX_DEVICES = 140
NULL_RF = "000000"

# Radio frame types
FRAME_ADD_LINK = "20"
FRAME_REMOVE_LINK = "21"
FRAME_SET_GROUP = "22"
FRAME_REMOVE_GROUP = "23"

CLIMATE_TYPES = (MAX_THERMOSTAT, MAX_THERMOSTAT_PLUS, MAX_WALL_THERMOSTAT)
ASSIGNABLE_TYPES = (*CLIMATE_TYPES, MAX_WINDOW_SHUTTER)


class TopologyError(ValueError):
    """Invalid topology operation (unknown room, duplicate name, limits...)."""


@dataclass
class MetaRoom:
    id: int
    name: str
    master_rf: str = NULL_RF


@dataclass
class MetaDevice:
    type: int
    rf: str
    serial: str
    name: str
    room_id: int = 0

    @property
    def is_thermostat(self) -> bool:
        return self.type in (MAX_THERMOSTAT, MAX_THERMOSTAT_PLUS)

    @property
    def is_climate(self) -> bool:
        return self.type in CLIMATE_TYPES

    @property
    def link_type(self) -> int:
        # The "plus" radiator thermostat is announced to partners as a radiator thermostat.
        return MAX_THERMOSTAT if self.type == MAX_THERMOSTAT_PLUS else self.type


@dataclass
class Metadata:
    rooms: list[MetaRoom] = field(default_factory=list)
    devices: list[MetaDevice] = field(default_factory=list)
    daylight_saving: int | None = 1

    # ---------------------------------------------------------------- lookup
    def room(self, room_id: int) -> MetaRoom:
        for room in self.rooms:
            if room.id == room_id:
                return room
        raise TopologyError(f"Unknown room {room_id}")

    def device(self, rf: str) -> MetaDevice:
        rf = rf.upper()
        for dev in self.devices:
            if dev.rf == rf:
                return dev
        raise TopologyError(f"Unknown device {rf}")

    def room_devices(self, room_id: int, *, exclude: str | None = None) -> list[MetaDevice]:
        return [d for d in self.devices if d.room_id == room_id and d.rf != exclude]

    def copy(self) -> Metadata:
        return Metadata(
            [replace(r) for r in self.rooms],
            [replace(d) for d in self.devices],
            self.daylight_saving,
        )

    # ----------------------------------------------------------- validation
    def check_name(self, name: str, *, room: bool, ignore_id: int | str | None = None) -> str:
        name = name.strip()
        if not name:
            raise TopologyError("The name cannot be empty")
        if len(name.encode("utf-8")) > MAX_NAME_LENGTH:
            raise TopologyError(f"The name is longer than {MAX_NAME_LENGTH} bytes")
        if room and any(r.name.casefold() == name.casefold() and r.id != ignore_id for r in self.rooms):
            raise TopologyError(f"A room called '{name}' already exists")
        return name

    # ------------------------------------------------------------- mutation
    def add_room(self, name: str) -> MetaRoom:
        if len(self.rooms) >= MAX_ROOMS:
            raise TopologyError(f"The Cube supports at most {MAX_ROOMS} rooms")
        name = self.check_name(name, room=True)
        used = {r.id for r in self.rooms}
        room = MetaRoom(next(i for i in range(1, 256) if i not in used), name)
        self.rooms.append(room)
        return room

    def remove_room(self, room_id: int) -> None:
        if self.room_devices(room_id):
            raise TopologyError("The room is not empty: move or remove its devices first")
        self.rooms.remove(self.room(room_id))

    def set_device_room(self, dev: MetaDevice, room_id: int) -> None:
        """Move ``dev`` in the metadata and keep the room master consistent."""
        old = dev.room_id
        dev.room_id = room_id
        if old:
            old_room = self.room(old)
            if old_room.master_rf == dev.rf:
                nxt = next((d for d in self.room_devices(old) if d.is_thermostat), None)
                old_room.master_rf = nxt.rf if nxt else NULL_RF
        if room_id:
            room = self.room(room_id)
            if room.master_rf == NULL_RF and dev.is_thermostat:
                room.master_rf = dev.rf


# ======================================================================= codec
def _name(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def decode_metadata(b64: str) -> Metadata:
    data = base64.b64decode(b64)
    if len(data) < 3:
        return Metadata()
    meta = Metadata()
    pos = 2  # skip 'V' + version
    for _ in range(data[pos] if pos < len(data) else 0):
        if pos == 2:
            pos += 1
        room_id, ln = data[pos], data[pos + 1]
        pos += 2
        name = _name(data[pos : pos + ln])
        pos += ln
        meta.rooms.append(MetaRoom(room_id, name, data[pos : pos + 3].hex().upper()))
        pos += 3
    if not meta.rooms:
        pos = 3
    count = data[pos]
    pos += 1
    for _ in range(count):
        dtype = data[pos]
        rf = data[pos + 1 : pos + 4].hex().upper()
        serial = data[pos + 4 : pos + 14].decode("latin-1")
        ln = data[pos + 14]
        name = _name(data[pos + 15 : pos + 15 + ln])
        room_id = data[pos + 15 + ln]
        meta.devices.append(MetaDevice(dtype, rf, serial, name, room_id))
        pos += 16 + ln
    meta.daylight_saving = data[pos] if pos < len(data) else None
    return meta


def encode_metadata(meta: Metadata) -> str:
    out = bytearray([METADATA_MAGIC, METADATA_VERSION, len(meta.rooms)])
    for room in meta.rooms:
        name = room.name.encode("utf-8")
        out += bytes([room.id, len(name)]) + name + bytes.fromhex(room.master_rf)
    out.append(len(meta.devices))
    for dev in meta.devices:
        name = dev.name.encode("utf-8")
        serial = dev.serial.encode("latin-1")[:10].ljust(10, b"0")
        out += bytes([dev.type]) + bytes.fromhex(dev.rf) + serial + bytes([len(name)]) + name
        out.append(dev.room_id)
    if meta.daylight_saving is not None:
        out.append(meta.daylight_saving)
    return base64.b64encode(bytes(out)).decode("ascii")


def metadata_lines(b64: str) -> list[str]:
    """Split the base64 block in numbered "m:" lines (arguments only)."""
    return [
        f"{i:02d},{b64[off : off + METADATA_BLOCK_SIZE]}"
        for i, off in enumerate(range(0, len(b64), METADATA_BLOCK_SIZE))
    ] or ["00,"]


# ===================================================================== planning
@dataclass(frozen=True)
class RadioStep:
    description: str
    payload: str          # hex payload of the "s:" command
    target_rf: str        # device that must receive it (for error reports)


def _direct(frame: str, to: MetaDevice, partner: MetaDevice) -> RadioStep:
    verb = "Link" if frame == FRAME_ADD_LINK else "Unlink"
    return RadioStep(
        f"{verb} {to.name} ↔ {partner.name}",
        "00" + "00" + frame + NULL_RF + to.rf + "00" + partner.rf + to_hex(partner.link_type),
        to.rf,
    )


def _group_link(frame: str, room_id: int, header_rf: str, partner: MetaDevice) -> RadioStep:
    verb = "Link room to" if frame == FRAME_ADD_LINK else "Unlink room from"
    return RadioStep(
        f"{verb} {partner.name}",
        "00" + "04" + frame + NULL_RF + header_rf + to_hex(room_id) + partner.rf + to_hex(partner.link_type),
        header_rf,
    )


def _group(frame: str, dev: MetaDevice, room_id: int) -> RadioStep:
    verb = "Join" if frame == FRAME_SET_GROUP else "Leave"
    return RadioStep(
        f"{dev.name}: {verb.lower()} room group",
        "00" + "00" + frame + NULL_RF + dev.rf + "00" + to_hex(room_id),
        dev.rf,
    )


def plan_associate(meta: Metadata, dev: MetaDevice, room_id: int) -> list[RadioStep]:
    """Radio messages that make ``dev`` a member of ``room_id``.

    Order (same logic as the original eQ-3 software):
      1. tell the climate devices already in the room (group message) to add ``dev``;
      2. window contacts of the room add ``dev`` (they send to their partners);
      3. ``dev`` adds every device of the room;
      4. ``dev`` joins the room group.
    A window contact links only to climate devices.
    """
    if dev.type not in ASSIGNABLE_TYPES:
        raise TopologyError("This device type cannot be assigned to a room")
    others = meta.room_devices(room_id, exclude=dev.rf)
    climate = [d for d in others if d.is_climate]
    shutters = [d for d in others if d.type == MAX_WINDOW_SHUTTER]
    steps: list[RadioStep] = []
    if climate:
        steps.append(_group_link(FRAME_ADD_LINK, room_id, climate[0].rf, dev))
    if dev.is_climate:
        steps += [_direct(FRAME_ADD_LINK, s, dev) for s in shutters]
        steps += [_direct(FRAME_ADD_LINK, dev, o) for o in others]
    else:
        steps += [_direct(FRAME_ADD_LINK, dev, o) for o in climate]
    steps.append(_group(FRAME_SET_GROUP, dev, room_id))
    return steps


def plan_disassociate(meta: Metadata, dev: MetaDevice) -> list[RadioStep]:
    """Radio messages that take ``dev`` out of its room (reverse of plan_associate)."""
    room_id = dev.room_id
    if not room_id:
        return []
    others = meta.room_devices(room_id, exclude=dev.rf)
    climate = [d for d in others if d.is_climate]
    shutters = [d for d in others if d.type == MAX_WINDOW_SHUTTER]
    steps = [_group(FRAME_REMOVE_GROUP, dev, room_id)]
    if dev.is_climate:
        steps += [_direct(FRAME_REMOVE_LINK, dev, o) for o in others]
    else:
        steps += [_direct(FRAME_REMOVE_LINK, dev, o) for o in climate]
    if climate:
        steps.append(_group_link(FRAME_REMOVE_LINK, room_id, climate[0].rf, dev))
    if dev.is_climate:
        steps += [_direct(FRAME_REMOVE_LINK, s, dev) for s in shutters]
    return steps
