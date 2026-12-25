"""Non-blocking TCP connection to the MAX! Cube, built on asyncio streams.

A background reader task consumes every line sent by the Cube, hands it to a
callback (the parser) and then wakes up whoever is waiting for that reply
letter. Requests are serialised with an ``asyncio.Lock`` because the protocol
has no request ids: only one command may be in flight at a time.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import contextlib
import logging

from .exceptions import MaxCubeConnectionError
from .message import Message

_LOGGER = logging.getLogger(__name__)

# L: and M: lines can be long (base64 of every device): raise the default 64 KiB.
STREAM_LIMIT = 1024 * 1024


class MaxConnection:
    """Persistent connection with a reader task and per-reply waiters."""

    def __init__(
        self, host: str, port: int, on_message: Callable[[Message], None]
    ) -> None:
        self._host = host
        self._port = port
        self._on_message = on_message
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._waiters: dict[str, list[asyncio.Future[Message]]] = {}
        self._lock = asyncio.Lock()
        self.on_state_change: Callable[[], None] | None = None

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    # ------------------------------------------------------------------ waiters
    def _add_waiter(self, reply_cmd: str) -> asyncio.Future[Message]:
        fut: asyncio.Future[Message] = asyncio.get_running_loop().create_future()
        self._waiters.setdefault(reply_cmd, []).append(fut)
        return fut

    def _remove_waiter(self, reply_cmd: str, fut: asyncio.Future[Message]) -> None:
        with contextlib.suppress(KeyError, ValueError):
            self._waiters[reply_cmd].remove(fut)

    def _fail_waiters(self, exc: Exception) -> None:
        for futures in self._waiters.values():
            for fut in futures:
                if not fut.done():
                    fut.set_exception(exc)
        self._waiters.clear()

    # ---------------------------------------------------------------- lifecycle
    async def connect(self, timeout: float) -> None:
        """Open the socket and wait for the greeting burst (H:, M:, C:..., L:)."""
        await self.close()
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self._host, self._port, limit=STREAM_LIMIT),
                timeout,
            )
        except (OSError, TimeoutError) as err:
            raise MaxCubeConnectionError(
                f"Cannot connect to {self._host}:{self._port}: {err}"
            ) from err
        _LOGGER.debug("Connected to %s:%d", self._host, self._port)

        # Register the waiter BEFORE starting the reader: no race on the greeting.
        greeting = self._add_waiter("L")
        self._reader_task = asyncio.get_running_loop().create_task(
            self._read_loop(), name=f"maxcube-reader-{self._host}"
        )
        try:
            await asyncio.wait_for(greeting, timeout)
        except (TimeoutError, MaxCubeConnectionError) as err:
            await self.close()
            raise MaxCubeConnectionError("The Cube did not send its initial status") from err

    async def close(self) -> None:
        """Close the socket (idempotent)."""
        task, self._reader_task = self._reader_task, None
        writer, self._writer = self._writer, None
        self._reader = None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        if writer is not None:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
        self._fail_waiters(MaxCubeConnectionError("Connection closed"))

    async def _read_loop(self) -> None:
        assert self._reader is not None
        try:
            while True:
                line = await self._reader.readuntil(b"\r\n")
                msg = Message.decode(line)
                if not msg.cmd:
                    continue
                _LOGGER.debug("received: %.120s", msg)
                # Parse first, so whoever awaits the reply already sees fresh state.
                try:
                    self._on_message(msg)
                except Exception:  # a malformed frame must not kill the reader
                    _LOGGER.exception("Error processing message %.120s", msg)
                for fut in self._waiters.pop(msg.cmd, []):
                    if not fut.done():
                        fut.set_result(msg)
        except asyncio.CancelledError:
            raise
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError) as err:
            _LOGGER.debug("Connection lost: %r", err)
        finally:
            # Mark as disconnected so the next request reconnects. (The old code
            # kept a socket that the peer had already closed and reused it.)
            if self._writer is not None:
                self._writer.close()
            self._writer = None
            self._fail_waiters(MaxCubeConnectionError("Connection lost"))
            if self.on_state_change:
                self.on_state_change()

    # ----------------------------------------------------------------- requests
    async def send_now(self, msg: Message) -> None:
        """Write a line bypassing the request lock (only for "x:" cancel)."""
        if not self.connected:
            raise MaxCubeConnectionError("Not connected")
        assert self._writer is not None
        self._writer.write(msg.encode())
        await self._writer.drain()
        _LOGGER.debug("sent (out of band): %s", msg)

    async def request(
        self, msg: Message, reply_cmd: str | None, timeout: float
    ) -> Message | None:
        """Send one line and wait for ``reply_cmd`` (``None`` = fire and forget)."""
        async with self._lock:
            if not self.connected:
                raise MaxCubeConnectionError("Not connected")
            assert self._writer is not None
            fut = self._add_waiter(reply_cmd) if reply_cmd else None
            try:
                self._writer.write(msg.encode())
                await self._writer.drain()
                _LOGGER.debug("sent: %s", msg)
                if fut is None:
                    return None
                return await asyncio.wait_for(fut, timeout)
            except TimeoutError as err:
                raise MaxCubeConnectionError(
                    f"No reply to '{msg.cmd}' within {timeout}s"
                ) from err
            except OSError as err:
                raise MaxCubeConnectionError(f"Write failed: {err}") from err
            finally:
                if fut is not None and reply_cmd is not None:
                    self._remove_waiter(reply_cmd, fut)
