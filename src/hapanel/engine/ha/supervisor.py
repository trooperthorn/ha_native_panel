"""Reconnect supervisor: runs HAConnection in a loop (PLAN.md 4.1, 4.3, 4.10).

Backoff is 0, 1, 2, 3 and 4 s, then 5 s for every later attempt. It resets only once a connection
has authenticated and stayed up for STABLE_SECONDS; an earlier drop counts as a failure. The auth
latch is checked before every attempt. `auth_invalid` and an HTTP 401 latch and stop with no
retry; an admin or owner token stops with no retry. HTTP 403 on the upgrade means the address is
banned and is retried every 300 s while the state stays BANNED. Every attempt builds a new
HAConnection, so message ids restart at 1.

The sleep function and the clock are injected so tests never wait on the wall clock.

`on_closed` is called once for every ended connection and every failed attempt with a fixed reason
code, never message text: a close reason of `HAConnection` (`closed`, `bad_frame`, `send_failed`,
`ping_failed`, `ping_timeout`, `connect_failed`), an exception class name (`AuthInvalid`,
`AdminTokenRefused`, ...), `CommandError:<code>` with the code cut to 64 characters (a code outside
[A-Za-z0-9_.-] folds to `CommandError:invalid`), or `http_<status>` for a refused upgrade. The
startup latch check is not an attempt and reports nothing.
"""

import asyncio
import enum
import logging
import re
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import aiohttp

from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import (
    AdminTokenRefused,
    AuthInvalid,
    CommandError,
    ConnectionClosed,
    HAConnection,
    HAConnectionError,
    HandshakeError,
)

log = logging.getLogger(__name__)

BACKOFF_SECONDS = (0.0, 1.0, 2.0, 3.0, 4.0, 5.0)
BAN_RETRY_SECONDS = 300.0
HTTP_FORBIDDEN = 403
HTTP_UNAUTHORIZED = 401
STABLE_SECONDS = 10.0


class ConnState(enum.Enum):
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    LATCHED = "latched"
    BANNED = "banned"
    ADMIN_REFUSED = "admin_refused"


StateCallback = Callable[[ConnState], None]
ClosedCallback = Callable[[str], None]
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
        on_closed: ClosedCallback | None = None,
        sleep: Sleep = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        ping_interval: float | None = None,
        ping_timeout: float | None = None,
        ping_sleep: Sleep | None = None,
    ) -> None:
        self._url = url
        self._token = token
        self._latch = latch
        self._session_factory = session_factory
        self._clock = clock
        self._on_state = on_state
        self._on_connected = on_connected
        self._on_closed = on_closed
        self._sleep = sleep
        self._monotonic = monotonic
        self._stop_event = asyncio.Event()
        self._conn_kwargs: dict[str, Any] = {}
        if ping_interval is not None:
            self._conn_kwargs["ping_interval"] = ping_interval
        if ping_timeout is not None:
            self._conn_kwargs["ping_timeout"] = ping_timeout
        if ping_sleep is not None:
            # Kept apart from `sleep`: a fake backoff sleep that returns at once would make the
            # keepalive fire continuously.
            self._conn_kwargs["sleep"] = ping_sleep
        self._state: ConnState | None = None
        self._stopping = False
        self._current: HAConnection | None = None
        self._forced_latch = False

    def __repr__(self) -> str:
        return f"ConnectionSupervisor(url={self._url!r}, state={self._state})"

    @property
    def state(self) -> ConnState | None:
        return self._state

    async def stop(self) -> None:
        """Ask the loop to end, wake any sleep in progress and close the live connection."""
        self._stopping = True
        self._stop_event.set()
        current = self._current
        if current is not None:
            await current.close()

    async def latch_and_stop(self) -> None:
        """Latch the token, set LATCHED, close the connection and end run() with no retry.

        For a rejection seen outside the WebSocket (the stills fetcher's HTTP 401). The shadow
        never calls it.
        """
        try:
            self._latch.latch(self._token, self._clock())
        except Exception as exc:  # any failure here must still stop the connection below
            log.error("could not persist the auth latch: %s", type(exc).__name__)
        self._forced_latch = True
        try:
            self._set_state(ConnState.LATCHED)
        finally:
            await self.stop()

    async def _wait(self, delay: float) -> None:
        """Sleep for `delay`, returning early when stop() is called."""
        sleeper = asyncio.ensure_future(self._sleep(delay))
        stopper = asyncio.ensure_future(self._stop_event.wait())
        try:
            await asyncio.wait({sleeper, stopper}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (sleeper, stopper):
                if not task.done():
                    task.cancel()
            await asyncio.gather(sleeper, stopper, return_exceptions=True)
        # A failing sleep must not turn the backoff and the ban retry into a tight loop.
        if sleeper.done() and not sleeper.cancelled():
            error = sleeper.exception()
            if error is not None:
                raise error

    async def run(self) -> None:
        """Run until stopped or a terminal state (LATCHED, ADMIN_REFUSED) is reached."""
        failures = 0
        delay = BACKOFF_SECONDS[0]
        first = True
        banned = False
        while True:
            await self._wait(delay)
            if self._stopping:
                return
            if self._latch.is_latched_for(self._token):
                self._set_state(ConnState.LATCHED)
                return
            if not banned:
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
                self._report_closed("AuthInvalid")
                self._set_state(ConnState.LATCHED)
                return
            except AdminTokenRefused:
                self._report_closed("AdminTokenRefused")
                self._set_state(ConnState.ADMIN_REFUSED)
                return
            except HandshakeError as exc:
                self._report_closed(_connect_reason(exc))
                if exc.status == HTTP_UNAUTHORIZED:
                    # HA counts every 401 toward its IP ban (PLAN.md 4.10): latch and stop.
                    log.error("upgrade answered HTTP 401; latching and stopping")
                    try:
                        self._latch.latch(self._token, self._clock())
                    except OSError as latch_exc:
                        log.error("could not persist the auth latch: %s", type(latch_exc).__name__)
                    self._set_state(ConnState.LATCHED)
                    return
                if exc.status == HTTP_FORBIDDEN:
                    log.warning("upgrade refused with HTTP 403; banned, retry in 300 s")
                    self._set_state(ConnState.BANNED)
                    banned = True
                    failures = 0
                    delay = BAN_RETRY_SECONDS
                else:
                    banned = False
                    failures += 1
                    delay = _backoff(failures)
                    log.info("connect failed: %s; retry in %.0f s", exc, delay)
                    self._set_state(ConnState.RECONNECTING)
                continue
            except HAConnectionError as exc:
                self._report_closed(_connect_reason(exc))
                banned = False
                failures += 1
                delay = _backoff(failures)
                log.info("connect failed: %s; retry in %.0f s", type(exc).__name__, delay)
                self._set_state(ConnState.RECONNECTING)
                continue
            banned = False
            if self._forced_latch:
                # latch_and_stop() ran while this attempt was in flight.
                await conn.close()
                self._report_closed("closed")
                return
            connected_at = self._monotonic()
            self._current = conn
            self._set_state(ConnState.CONNECTED)
            closed_reason = "closed"
            try:
                if self._on_connected is not None:
                    await self._on_connected(conn)
                if not self._stopping:
                    reason = await conn.wait_closed()
                    closed_reason = reason
                    log.info("connection closed: %s", reason)
            except HAConnectionError as exc:
                closed_reason = _connect_reason(exc)
                if isinstance(exc, CommandError):
                    log.info("connection lost: CommandError %r", exc.code[:64])
                else:
                    log.info("connection lost: %s", type(exc).__name__)
            except Exception as exc:
                closed_reason = "on_connected_failed"
                log.error("on_connected raised %s; reconnecting", type(exc).__name__)
            finally:
                self._current = None
                await conn.close()
            self._report_closed(closed_reason)
            if self._stopping:
                return
            # Reset the backoff only after a session stayed up; an early drop is a failure.
            if self._monotonic() - connected_at >= STABLE_SECONDS:
                failures = 0
            else:
                failures += 1
            delay = _backoff(failures)

    def _report_closed(self, reason: str) -> None:
        if self._on_closed is None:
            return
        try:
            self._on_closed(reason)
        except Exception as exc:
            log.error("on_closed raised %s", type(exc).__name__)

    def _set_state(self, state: ConnState) -> None:
        if self._forced_latch and state is not ConnState.LATCHED:
            return
        if state is not self._state:
            self._state = state
            self._on_state(state)


_SAFE_CODE = re.compile(r"[A-Za-z0-9_.-]+")


def _connect_reason(exc: HAConnectionError) -> str:
    """The fixed reason code for a failed attempt or a lost connection; never message text."""
    if isinstance(exc, HandshakeError):
        return "connect_failed" if exc.status is None else f"http_{exc.status}"
    if isinstance(exc, CommandError):
        code = exc.code[:64]
        if not _SAFE_CODE.fullmatch(code):
            code = "invalid"
        return f"CommandError:{code}"
    if isinstance(exc, ConnectionClosed):
        return exc.reason
    return type(exc).__name__


def _backoff(failures: int) -> float:
    return BACKOFF_SECONDS[min(failures, len(BACKOFF_SECONDS) - 1)]
