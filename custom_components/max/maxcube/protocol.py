"""Pure encode/decode helpers for the MAX! LAN and radio protocol (no I/O)."""

from __future__ import annotations

import base64
from datetime import datetime

# Day order used by the MAX! protocol (0 = Saturday ... 6 = Friday).
PROTOCOL_DAYS = (
    "saturday",
    "sunday",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
)

BOOST_DURATION_CODES = {0: 0, 5: 1, 10: 2, 15: 3, 20: 4, 25: 5, 30: 6, 60: 7}
BOOST_DURATION_VALUES = {code: minutes for minutes, code in BOOST_DURATION_CODES.items()}


def to_hex(value: int) -> str:
    """One byte as two upper-case hex digits."""
    value = int(value)
    if not 0 <= value <= 0xFF:
        raise ValueError(f"Byte out of range: {value}")
    return f"{value:02X}"


def rf_to_str(raw: bytes | bytearray) -> str:
    return "".join(f"{b:02X}" for b in raw)


def day_index(day: str) -> int:
    return PROTOCOL_DAYS.index(day)


def temp_to_byte(temp: float) -> int:
    return int(round(float(temp) * 2))


def percent_to_byte(value: float) -> int:
    # round() instead of int(): int() truncated and every write drifted by -1%.
    return int(round(float(value) * 255 / 100))


def byte_to_percent(value: int) -> int:
    return int(round(value * 100 / 255))


def encode_boost(duration: int, value: int) -> int:
    duration, value = int(duration), int(value)
    if duration not in BOOST_DURATION_CODES:
        raise ValueError(f"Invalid boost duration: {duration}")
    if not 0 <= value <= 100 or value % 5:
        raise ValueError(f"Invalid boost value: {value}")
    return (BOOST_DURATION_CODES[duration] << 5) | (value // 5)


def decode_boost(byte: int) -> tuple[int, int]:
    """Return (duration in minutes, valve position in %)."""
    return BOOST_DURATION_VALUES[(byte & 0xE0) >> 5], (byte & 0x1F) * 5


def encode_decalc(day: int, hour: int) -> int:
    day, hour = int(day), int(hour)
    if not 0 <= day <= 6:
        raise ValueError(f"Invalid decalcification day: {day}")
    if not 0 <= hour <= 23:
        raise ValueError(f"Invalid decalcification hour: {hour}")
    return (day << 5) | hour


def decode_decalc(byte: int) -> tuple[int, int]:
    """Return (protocol day 0=Saturday, hour)."""
    return (byte & 0xE0) >> 5, byte & 0x1F


def temp_and_time(temp: float, until: str) -> str:
    """Encode one programme set-point: 7 bits temp*2, 9 bits minutes/5."""
    temp = float(temp)
    if not 0 <= temp <= 31.5 or (temp * 2) % 1:
        raise ValueError(f"Invalid programme temperature: {temp}")
    hours, mins = (int(x) for x in until.split(":"))
    total = hours * 60 + mins
    if total % 5 or not 0 <= total <= 1440:
        raise ValueError(f"Invalid programme time: {until}")
    return f"{(int(temp * 2) << 9) | (total // 5):04X}"


def decode_programme(raw: bytes | bytearray) -> dict[str, list[dict]]:
    """Weekly programme from a C: payload (26 bytes per day, protocol order)."""
    programme: dict[str, list[dict]] = {}
    for j in range(min(7, len(raw) // 26)):
        day = raw[j * 26 : (j + 1) * 26]
        points: list[dict] = []
        for i in range(0, 26, 2):
            word = (day[i] << 8) | day[i + 1]
            minutes = (word & 0x1FF) * 5
            until = f"{minutes // 60:02d}:{minutes % 60:02d}"
            points.append({"temp": (word >> 9) / 2, "until": until})
            if until == "24:00":  # end marker of the used set-points
                break
        programme[PROTOCOL_DAYS[j]] = points
    return programme


def encode_until(until: datetime) -> str:
    """Vacation end (local time) -> 3 bytes: date (2) + time in half hours (1).

    Byte 1: month bits 3..1 (3 MSB) + day (5 LSB)
    Byte 2: month bit 0 (MSB) + year - 2000 (5 LSB)
    """
    if not 2000 <= until.year <= 2031:
        raise ValueError(f"Vacation year out of range: {until.year}")
    b1 = ((until.month >> 1) << 5) | until.day
    b2 = ((until.month & 1) << 7) | (until.year - 2000)
    half_hours = until.hour * 2 + (1 if until.minute >= 30 else 0)
    return f"{b1:02X}{b2:02X}{half_hours:02X}"


def decode_until(b1: int, b2: int, b3: int) -> datetime | None:
    month = ((b1 & 0xE0) >> 4) | (b2 >> 7)
    try:
        return datetime(2000 + (b2 & 0x1F), month, b1 & 0x1F, (b3 // 2) % 24, 30 * (b3 % 2))
    except ValueError:
        return None


def b64encode_hex(hex_payload: str) -> str:
    return base64.b64encode(bytes.fromhex(hex_payload)).decode("ascii")


def b64decode(payload: str) -> bytes:
    return base64.b64decode(payload)
