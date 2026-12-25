"""Line based messages of the MAX! Cube LAN protocol: ``x:payload\r\n``."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Message:
    """A protocol line: a one-letter command and its (optional) argument."""

    cmd: str
    arg: str = ""

    def reply_cmd(self) -> str:
        """The Cube answers a lower-case request with the same letter upper-cased."""
        return self.cmd.upper()

    def __str__(self) -> str:
        return f"{self.cmd}:{self.arg}"

    def encode(self) -> bytes:
        return f"{self.cmd}:{self.arg}\r\n".encode("ascii")

    @staticmethod
    def decode(line: bytes) -> Message:
        # Never crash on a malformed byte coming from the network.
        text = line.decode("utf-8", errors="replace").strip()
        cmd, _, arg = text.partition(":")
        return Message(cmd, arg)
