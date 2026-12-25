import base64

from maxcube.topology import (
    MetaDevice, MetaRoom, Metadata, TopologyError, decode_metadata, encode_metadata,
    metadata_lines, plan_associate, plan_disassociate,
)
import pytest


def house():
    m = Metadata()
    m.rooms = [MetaRoom(1, "Sala", "0A0001"), MetaRoom(2, "Camera")]
    m.devices = [
        MetaDevice(1, "0A0001", "KEQ0000001", "Valv1", 1),
        MetaDevice(3, "0A0003", "KEQ0000003", "Muro", 1),
        MetaDevice(4, "0A0004", "KEQ0000004", "Finestra", 1),
    ]
    return m


def test_metadata_roundtrip():
    raw = encode_metadata(house())
    assert base64.b64decode(raw)[:2] == b"V\x02"
    back = decode_metadata(raw)
    assert [(r.id, r.name) for r in back.rooms] == [(1, "Sala"), (2, "Camera")]
    assert [(d.name, d.room_id) for d in back.devices] == [("Valv1", 1), ("Muro", 1), ("Finestra", 1)]


def test_metadata_lines_split():
    lines = metadata_lines("A" * 4000)
    assert [l[:3] for l in lines] == ["00,", "01,", "02,"]


def test_room_names():
    m = house()
    with pytest.raises(TopologyError):
        m.add_room("sala")
    assert m.add_room("Studio").id == 3
    with pytest.raises(TopologyError):
        m.remove_room(1)  # not empty


def test_associate_plan():
    m = house()
    new = MetaDevice(1, "0A0009", "KEQ0000009", "Nuova")
    steps = [s.payload for s in plan_associate(m, new, 1)]
    assert steps[0] == "0004200000000A0001010A000901"     # room climate devices add the new one
    assert "0000200000000A0004000A000901" in steps         # window contact -> new valve
    assert steps[-1] == "0000220000000A00090001"           # join group of room 1


def test_disassociate_is_reverse():
    m = house()
    steps = [s.payload[4:6] for s in plan_disassociate(m, m.devices[0])]
    assert steps[0] == "23" and set(steps[1:]) == {"21"}
