"""Home Assistant WebSocket connection: handshake, ids, commands, subscriptions, ping.

PLAN.md 4.1 to 4.3, 4.8 and ha-protocol.md 2. One HAConnection is one socket. Message ids are
integers from 1, strictly increasing on that socket. A reconnect makes a new HAConnection, so
the ids restart at 1. At most 8 commands are outstanding; ping is outside that cap so a full
queue cannot hide a dead socket.

The token is sent once in the auth message. It is never logged, never part of an exception
message and never shown by repr.
"""

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

import aiohttp

from hapanel.engine.ha.auth import AuthLatch

log = logging.getLogger(__name__)

HANDSHAKE_TIMEOUT = 10.0
SETUP_TIMEOUT = 30.0  # for the two commands after authentication
MAX_OUTSTANDING = 8
PING_INTERVAL = 30.0
PING_TIMEOUT = 10.0

EventCallback = Callable[[Any], None]


class HAConnectionError(Exception):
    """Base class for failures of this connection."""


class HandshakeError(HAConnectionError):
    """The socket could not be opened or the auth exchange did not complete.

    `status` is the HTTP status of a refused upgrade, or None for any other failure.
    """

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class AuthInvalid(HAConnectionError):
    """Home Assistant rejected the token. The latch has been set."""


class AdminTokenRefused(HAConnectionError):
    """The token belongs to an admin or owner user; the panel refuses to run with it."""


class ConnectionClosed(HAConnectionError):
    """The connection closed. `reason` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"connection closed: {reason}")
        self.reason = reason


class CommandError(HAConnectionError):
    """Home Assistant answered a command with success false."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class HAConnection:
    """One authenticated WebSocket connection to Home Assistant."""

    def __init__(
        self,
        url: str,
        token: str,
        latch: AuthLatch,
        session_factory: Callable[[], aiohttp.ClientSession],
        clock: Callable[[], datetime],
        *,
        ping_interval: float = PING_INTERVAL,
        ping_timeout: float = PING_TIMEOUT,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._url = url
        self._token = token
        self._latch = latch
        self._session_factory = session_factory
        self._clock = clock
        self._ping_interval = ping_interval
        self._ping_timeout = ping_timeout
        self._sleep = sleep
        self._session: aiohttp.ClientSession | None = None
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._next_id = 1
        self._send_lock = asyncio.Lock()
        self._slots = asyncio.Semaphore(MAX_OUTSTANDING)
        self._results: dict[int, asyncio.Future[Any]] = {}
        self._pongs: dict[int, asyncio.Future[None]] = {}
        self._subs: dict[int, EventCallback] = {}
        self._abandoned: set[int] = set()  # subscribes given up on before their answer came
        self._drops: set[asyncio.Task[None]] = set()
        self._reader: asyncio.Task[None] | None = None
        self._pinger: asyncio.Task[None] | None = None
        self._closed = asyncio.Event()
        self._reason: str | None = None
        self._torn_down = False
        self._user_name: str | None = None
        self._user_id: str | None = None

    def __repr__(self) -> str:
        return f"HAConnection(url={self._url!r}, closed={self._closed.is_set()})"

    @property
    def close_reason(self) -> str | None:
        """Why the connection closed, or None while it is open."""
        return self._reason

    @property
    def user_name(self) -> str | None:
        """The `name` of the token's user from auth/current_user; None before connect.

        Never logged and not part of repr.
        """
        return self._user_name

    @property
    def user_id(self) -> str | None:
        """The `id` of the token's user from auth/current_user; None before connect.

        Read from the same reply as `user_name`; no extra command. Never logged and not part of
        repr. Visibility conditions compare it with a `user` condition.
        """
        return self._user_id

    async def wait_closed(self) -> str:
        """Wait until the connection is closed and return the reason."""
        await self._closed.wait()
        return self._reason or "closed"

    async def connect(self) -> None:
        """Open the socket, authenticate, negotiate coalescing and check the user is not admin."""
        try:
            await self._handshake()
            self._reader = asyncio.create_task(self._read_loop())
            try:
                # No ping runs yet, so nothing else would notice a host that falls silent here.
                async with asyncio.timeout(SETUP_TIMEOUT):
                    await self.send_command("supported_features", features={"coalesce_messages": 1})
                    user = await self.send_command("auth/current_user")
            except TimeoutError:
                raise HandshakeError("no answer after authentication") from None
            if isinstance(user, dict) and (user.get("is_admin") or user.get("is_owner")):
                raise AdminTokenRefused("the token belongs to an admin or owner user")
            name = user.get("name") if isinstance(user, dict) else None
            self._user_name = name if isinstance(name, str) else None
            user_id = user.get("id") if isinstance(user, dict) else None
            self._user_id = user_id if isinstance(user_id, str) else None
            self._pinger = asyncio.create_task(self._ping_loop())
        except BaseException:
            await self._teardown("connect_failed")
            raise

    async def close(self) -> None:
        """Close the connection. Safe to call more than once."""
        await self._teardown("closed")

    async def send_command(self, type_: str, **fields: Any) -> Any:
        """Send one command and return its result. Raises CommandError on a result error."""
        async with self._slots:
            future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
            msg_id = await self._send(type_, fields, future)
            try:
                return await future
            finally:
                self._results.pop(msg_id, None)  # a caller that timed out leaves nothing behind

    async def subscribe(self, type_: str, callback: EventCallback, **fields: Any) -> int:
        """Send a subscribing command; return its id. Events go to `callback(event)`.

        The callback is registered before the command is sent, so an event that arrives in the
        same coalesced frame as the result is delivered. An error result removes it.
        A caller that gives up first (a timeout) leaves nothing behind: its callback is dropped,
        and if Home Assistant accepts the subscription later it is unsubscribed then.
        """
        async with self._slots:
            future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
            sub_id = await self._send(type_, fields, future, callback)
            try:
                await future
            except asyncio.CancelledError:
                self._subs.pop(sub_id, None)
                if self._results.pop(sub_id, None) is not None:
                    self._abandoned.add(sub_id)
                elif not future.cancelled() and future.exception() is None:
                    self._drop_late(sub_id)  # accepted at the moment the caller gave up
                raise
            return sub_id

    async def send_only(self, type_: str, **fields: Any) -> None:
        """Send a command that Home Assistant never answers; an answer would be ignored."""
        await self._send(type_, fields, None)

    async def unsubscribe(self, sub_id: int) -> None:
        """Stop a subscription: drop its callback, then send unsubscribe_events.

        A not_found answer counts as done, because the subscription is already gone (P7).
        """
        self._subs.pop(sub_id, None)
        try:
            await self.send_command("unsubscribe_events", subscription=sub_id)
        except CommandError as exc:
            if exc.code != "not_found":
                raise

    def _drop_late(self, sub_id: int) -> None:
        """End a subscription nobody waits for; its answer is not read."""

        async def drop() -> None:
            with contextlib.suppress(ConnectionClosed):
                await self._send("unsubscribe_events", {"subscription": sub_id}, None)

        if not self._torn_down:
            task = asyncio.get_running_loop().create_task(drop())
            self._drops.add(task)
            task.add_done_callback(self._drops.discard)

    async def ping(self) -> None:
        """Send a ping and wait for its pong. Ping is not counted against the command cap."""
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        await self._send("ping", {}, None, pong=future)
        await future

    async def _handshake(self) -> None:
        try:
            self._session = self._session_factory()
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                self._ws = await self._session.ws_connect(self._url, max_msg_size=0)
                first = await self._receive_handshake()
            if first.get("type") != "auth_required":
                raise HandshakeError("expected auth_required")
            async with asyncio.timeout(HANDSHAKE_TIMEOUT):
                await self._ws.send_json({"type": "auth", "access_token": self._token})
                answer = await self._receive_handshake()
        except aiohttp.WSServerHandshakeError as exc:
            raise HandshakeError(f"upgrade refused: HTTP {exc.status}", exc.status) from None
        except (TimeoutError, aiohttp.ClientError, OSError) as exc:
            raise HandshakeError(f"handshake failed: {type(exc).__name__}") from None
        kind = answer.get("type")
        if kind == "auth_invalid":
            try:
                self._latch.latch(self._token, self._clock())
            except OSError as exc:
                log.error("could not persist the auth latch: %s", type(exc).__name__)
            raise AuthInvalid("Home Assistant rejected the token") from None
        if kind != "auth_ok":
            raise HandshakeError("expected auth_ok or auth_invalid")

    async def _receive_handshake(self) -> dict[str, Any]:
        assert self._ws is not None  # noqa: S101
        msg = await self._ws.receive()
        if msg.type != aiohttp.WSMsgType.TEXT:
            raise HandshakeError("socket closed during handshake")
        try:
            data = json.loads(msg.data)
        except ValueError:
            raise HandshakeError("handshake message is not JSON") from None
        if not isinstance(data, dict):
            raise HandshakeError("handshake message is not an object")
        return data

    async def _send(
        self,
        type_: str,
        fields: dict[str, Any],
        future: asyncio.Future[Any] | None,
        callback: EventCallback | None = None,
        pong: asyncio.Future[None] | None = None,
    ) -> int:
        async with self._send_lock:
            if self._ws is None or self._torn_down:
                raise ConnectionClosed(self._reason or "closed")
            msg_id = self._next_id
            self._next_id += 1
            if future is not None:
                self._results[msg_id] = future
            if pong is not None:
                self._pongs[msg_id] = pong
            if callback is not None:
                self._subs[msg_id] = callback
            try:
                await self._ws.send_json({**fields, "id": msg_id, "type": type_})
            except (aiohttp.ClientError, OSError, RuntimeError):
                self._results.pop(msg_id, None)
                self._pongs.pop(msg_id, None)
                self._subs.pop(msg_id, None)
                raise ConnectionClosed(self._reason or "send_failed") from None
            return msg_id

    async def _read_loop(self) -> None:
        assert self._ws is not None  # noqa: S101
        reason = "closed"
        try:
            while True:
                msg = await self._ws.receive()
                if msg.type != aiohttp.WSMsgType.TEXT:
                    break
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    reason = "bad_frame"
                    break
                for item in data if isinstance(data, list) else [data]:
                    if isinstance(item, dict):
                        self._dispatch(item)
        finally:
            await self._teardown(reason)

    def _dispatch(self, message: dict[str, Any]) -> None:
        msg_id = message.get("id")
        if not isinstance(msg_id, int):
            return
        kind = message.get("type")
        if kind == "pong":
            pong = self._pongs.pop(msg_id, None)
            if pong is not None and not pong.done():
                pong.set_result(None)
        elif kind == "result":
            future = self._results.pop(msg_id, None)
            if msg_id in self._abandoned:
                self._abandoned.discard(msg_id)
                if message.get("success"):
                    self._drop_late(msg_id)
                return
            if message.get("success"):
                if future is not None and not future.done():
                    future.set_result(message.get("result"))
                return
            self._subs.pop(msg_id, None)
            error = message.get("error")
            error = error if isinstance(error, dict) else {}
            if future is not None and not future.done():
                future.set_exception(
                    CommandError(str(error.get("code", "unknown")), str(error.get("message", "")))
                )
        elif kind == "event":
            callback = self._subs.get(msg_id)
            if callback is not None:
                try:
                    callback(message.get("event"))
                except Exception as exc:
                    log.error("event callback for id %d raised %s", msg_id, type(exc).__name__)

    async def _ping_loop(self) -> None:
        while True:
            await self._sleep(self._ping_interval)
            try:
                answered = await self._ping_within_timeout()
            except ConnectionClosed:
                return
            except Exception as exc:
                log.error("ping failed: %s; closing", type(exc).__name__)
                await self._teardown("ping_failed")
                return
            if not answered:
                log.warning("no pong within %s s; closing", self._ping_timeout)
                await self._teardown("ping_timeout")
                return

    async def _ping_within_timeout(self) -> bool:
        """Ping once; False if the timeout sleep finished before the pong."""
        pinger = asyncio.ensure_future(self.ping())
        timer = asyncio.ensure_future(self._sleep(self._ping_timeout))
        try:
            await asyncio.wait({pinger, timer}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in (pinger, timer):
                if not task.done():
                    task.cancel()
            await asyncio.gather(pinger, timer, return_exceptions=True)
        if pinger.done() and not pinger.cancelled():
            pinger.result()  # re-raise a ping failure
            return True
        return False

    async def _teardown(self, reason: str) -> None:
        if self._torn_down:
            return
        self._torn_down = True
        self._reason = reason
        current = asyncio.current_task()
        tasks = [
            t for t in (self._reader, self._pinger, *self._drops)
            if t is not None and t is not current
        ]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        error = ConnectionClosed(reason)
        for future in self._results.values():
            if not future.done():
                future.set_exception(error)
        for pong in self._pongs.values():
            if not pong.done():
                pong.set_exception(error)
        self._results.clear()
        self._pongs.clear()
        self._subs.clear()
        self._abandoned.clear()
        try:
            if self._ws is not None:
                await self._ws.close()
        except Exception as exc:
            log.warning("socket close failed: %s", type(exc).__name__)
        finally:
            try:
                if self._session is not None:
                    await self._session.close()
            finally:
                self._closed.set()
