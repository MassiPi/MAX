"""Find MAX! Cubes on the LAN with the UDP broadcast "eQ3Max*" (port 23272)."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
import socket

_LOGGER = logging.getLogger(__name__)

DISCOVERY_PORT = 23272
# "eQ3Max*\0" + "**********" (any serial) + "I" (identify)
DISCOVERY_REQUEST = b"eQ3Max*\x00" + b"*" * 10 + b"I"


@dataclass(frozen=True)
class DiscoveredCube:
    host: str
    serial: str
    rf_address: str | None = None
    firmware: str | None = None


class _Protocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.found: dict[str, DiscoveredCube] = {}

    def datagram_received(self, data: bytes, addr) -> None:
        # Answer: "eQ3MaxAp" + serial(10) + ">I" + ... rf(3) + firmware(2)
        if not data.startswith(b"eQ3MaxAp") or len(data) < 18:
            return
        serial = data[8:18].decode("ascii", errors="replace")
        rf = data[21:24].hex().upper() if len(data) >= 24 else None
        fw = f"{data[24]:02X}.{data[25]:02X}" if len(data) >= 26 else None
        self.found[serial] = DiscoveredCube(addr[0], serial, rf, fw)


async def async_discover(timeout: float = 3.0, target: str = "255.255.255.255") -> list[DiscoveredCube]:
    """Broadcast a discovery request and collect the answers for ``timeout`` s."""
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("", DISCOVERY_PORT))
    sock.setblocking(False)
    transport, protocol = await loop.create_datagram_endpoint(_Protocol, sock=sock)
    try:
        transport.sendto(DISCOVERY_REQUEST, (target, DISCOVERY_PORT))
        await asyncio.sleep(timeout)
    finally:
        transport.close()
    _LOGGER.debug("Discovered cubes: %s", list(protocol.found.values()))
    return list(protocol.found.values())
