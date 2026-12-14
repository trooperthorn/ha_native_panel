"""Reconnect supervisor: runs HAConnection in a loop (PLAN.md 4.1, 4.3, 4.10).

Backoff is 0, 1, 2, 3 and 4 s, then 5 s for every later attempt, and resets after a connection
authenticates. The auth latch is checked before every attempt. `auth_invalid` latches and stops
with no retry; an admin or owner token stops with no retry. HTTP 403 on the upgrade means the
address is banned and is retried every 300 s. Every attempt builds a new HAConnection, so message
ids restart at 1.

The sleep function and the clock are injected so tests never wait on the wall clock.
"""

import asyncio
import enum
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime

import aiohttp

from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import (
    AdminTokenRefused,
    AuthInvalid,
    HAConnection,
    HAConnectionError,
    HandshakeError,
)

log = logging.getLogger(__name__)

BACKOFF_SECONDS = (0.0, 1.0, 2.0, 3.0, 4.0, 5.0)
BAN_RETRY_SECONDS = 300.0
HTTP_FORBIDDEN = 403


class ConnState(enum.Enum):
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    LATCHED = "latched"
    BANNED = "banned"
    ADMIN_REFUSED = "admin_refused"


StateCallback = Callable[[ConnState], None]
ConnectedCallback = Callable[[HAConnection], Awaitable[None]]
Sleep = Callable[[float], Awaitable[None]]


class ConnectionSupervisor:
    """Keeps one HAConnection alive until stopped or a terminal state is reached."""

    def __init__(
        self,
        url: str,
        token: str,
        latch: AuthLatch,
        session_factory: Callable[[], aiohttp.ClientSession],
        clock: Callable[[], datetime],
        on_state: StateCallback,
        *,
        on_connected: ConnectedCallback | None = None,
        sleep: Sleep = asyncio.sleep,
        ping_interval: float | None = None,
        ping_timeout: float | None = None,
    ) -> None:
        self._url = url
        self._token = token
        self._latch = latch
        self._session_factory = session_factory
        self._clock = clock
        self._on_state = on_state
        self._on_connected = on_connected
        self._sleep = sleep
        self._conn_kwargs: dict[str, float] = {}
        if ping_interval is not None:
            self._conn_kwargs["ping_interval"] = ping_interval
        if ping_timeout is not None:
            self._conn_kwargs["ping_timeout"] = ping_timeout
        self._state: ConnState | None = None
        self._stopping = False
        self._current: HAConnection | None = None

    def __repr__(self) -> str:
        return f"ConnectionSupervisor(url={self._url!r}, state={self._state})"

    @property
    def state(self) -> ConnState | None:
        return self._state

    async def stop(self) -> None:
        """Ask the loop to end and close the live connection, if any."""
        self._stopping = True
        current = self._current
        if current is not None:
            await current.close()

    async def run(self) -> None:
        """Run until stopped or a terminal state (LATCHED, ADMIN_REFUSED) is reached."""
        failures = 0
        delay = BACKOFF_SECONDS[0]
        first = True
        while True:
            await self._sleep(delay)
            if self._stopping:
                return
            if self._latch.is_latched_for(self._token):
                self._set_state(ConnState.LATCHED)
                return
            self._set_state(ConnState.CONNECTING if first else ConnState.RECONNECTING)
            first = False
            conn = HAConnection(
                self._url,
                self._token,
                self._latch,
                self._session_factory,
                self._clock,
                **self._conn_kwargs,
            )
            try:
                await conn.connect()
            except AuthInvalid:
                self._set_state(ConnState.LATCHED)
                return
            except AdminTokenRefused:
                self._set_state(ConnState.ADMIN_REFUSED)
                return
            except HandshakeError as exc:
                if exc.status == HTTP_FORBIDDEN:
                    log.warning("upgrade refused with HTTP 403; banned, retry in 300 s")
                    self._set_state(ConnState.BANNED)
                    delay = BAN_RETRY_SECONDS
                else:
                    failures += 1
                    delay = _backoff(failures)
                continue
            except HAConnectionError:
                failures += 1
                delay = _backoff(failures)
                continue
            failures = 0
            delay = BACKOFF_SECONDS[0]
            self._current = conn
            self._set_state(ConnState.CONNECTED)
            try:
                if self._on_connected is not None:
                    await self._on_connected(conn)
                if not self._stopping:
                    reason = await conn.wait_closed()
                    log.info("connection closed: %s", reason)
            except HAConnectionError as exc:
                log.info("connection lost: %s", type(exc).__name__)
            finally:
                self._current = None
                await conn.close()
            if self._stopping:
                return

    def _set_state(self, state: ConnState) -> None:
        if state is not self._state:
            self._state = state
            self._on_state(state)


def _backoff(failures: int) -> float:
    return BACKOFF_SECONDS[min(failures, len(BACKOFF_SECONDS) - 1)]
