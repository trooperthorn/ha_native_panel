"""HAConnection against a fake Home Assistant WebSocket server on 127.0.0.1."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiohttp
import pytest
from aiohttp import web

import hapanel.engine.ha.conn as conn_module
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import (
    AdminTokenRefused,
    AuthInvalid,
    CommandError,
    ConnectionClosed,
    HAConnection,
    HandshakeError,
)

TOKEN = "made-up-token-CCCC"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
UNKNOWN_SUB = 9999


class FakeHA:
    """Scriptable fake. Records every client message in `received`."""

    def __init__(self) -> None:
        self.accept_token = TOKEN
        self.is_admin = False
        self.is_owner = False
        self.user_extra: dict[str, Any] = {}  # extra auth/current_user fields, such as `id`
        self.answer_ping = True
        self.received: list[dict[str, Any]] = []
        self.held: list[int] = []
        self.ws: web.WebSocketResponse | None = None
        self.url = ""
        self.close_seen = asyncio.Event()

    async def handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.ws = ws
        await ws.send_json({"type": "auth_required", "ha_version": "2026.12.0"})
        auth = await ws.receive_json()
        if auth.get("access_token") != self.accept_token:
            await ws.send_json({"type": "auth_invalid", "message": "Invalid password"})
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok", "ha_version": "2026.12.0"})
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            data = json.loads(msg.data)
            self.received.append(data)
            await self.respond(ws, data)
        self.close_seen.set()
        return ws

    async def respond(self, ws: web.WebSocketResponse, data: dict[str, Any]) -> None:
        msg_id, kind = data["id"], data["type"]
        if kind == "ping":
            if self.answer_ping:
                await ws.send_json({"id": msg_id, "type": "pong"})
        elif kind == "auth/current_user":
            user = {"is_admin": self.is_admin, "is_owner": self.is_owner, **self.user_extra}
            await ws.send_json({"id": msg_id, "type": "result", "success": True, "result": user})
        elif kind == "unsubscribe_events" and data["subscription"] == UNKNOWN_SUB:
            error = {"code": "not_found", "message": "Subscription not found."}
            await ws.send_json({"id": msg_id, "type": "result", "success": False, "error": error})
        elif kind == "fail":
            error = {"code": "not_found", "message": "nope"}
            await ws.send_json({"id": msg_id, "type": "result", "success": False, "error": error})
        elif kind == "hold":
            self.held.append(msg_id)
        elif kind == "coalesced_sub":
            frame = [
                {"id": msg_id, "type": "result", "success": True, "result": None},
                {"id": msg_id, "type": "event", "event": {"first": True}},
            ]
            await ws.send_json(frame)
        else:
            await ws.send_json({"id": msg_id, "type": "result", "success": True, "result": None})

    async def release_held(self) -> None:
        assert self.ws is not None
        for msg_id in self.held:
            await self.ws.send_json(
                {"id": msg_id, "type": "result", "success": True, "result": msg_id}
            )
        self.held.clear()


class ManualSleep:
    """Injected sleep: each call records its delay and waits until the test releases it."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, asyncio.Event]] = []
        self.cancelled: list[float] = []
        self.called = asyncio.Event()

    async def __call__(self, seconds: float) -> None:
        gate = asyncio.Event()
        self.calls.append((seconds, gate))
        self.called.set()
        try:
            await gate.wait()
        except asyncio.CancelledError:
            self.cancelled.append(seconds)
            raise

    async def next_call(self, seconds: float) -> asyncio.Event:
        """Wait for the next unreleased call with this delay and return its gate."""
        while True:
            for delay, gate in self.calls:
                if delay == seconds and not gate.is_set():
                    return gate
            self.called.clear()
            await self.called.wait()

    async def release(self, seconds: float) -> None:
        (await self.next_call(seconds)).set()


async def wait_for(predicate: Callable[[], bool]) -> None:
    """Yield to the loop until predicate() holds; the caller bounds it with asyncio.timeout."""
    while not predicate():
        await asyncio.sleep(0)


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA()
    app = web.Application()
    app.router.add_get("/api/websocket", ha.handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    ha.url = f"ws://127.0.0.1:{port}/api/websocket"
    yield ha
    await runner.cleanup()


@pytest.fixture
def make_conn(fake: FakeHA, tmp_path: Path) -> Callable[..., HAConnection]:
    def make(token: str = TOKEN, **kwargs: Any) -> HAConnection:
        return HAConnection(
            fake.url,
            token,
            AuthLatch(tmp_path / "latch.json"),
            aiohttp.ClientSession,
            lambda: NOW,
            **kwargs,
        )

    return make


async def test_happy_path_ids_and_supported_features(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    try:
        assert await conn.send_command("get_config") is None
        assert await conn.send_command("get_states") is None
    finally:
        await conn.close()
    assert [m["id"] for m in fake.received] == [1, 2, 3, 4]
    assert fake.received[0] == {
        "id": 1,
        "type": "supported_features",
        "features": {"coalesce_messages": 1},
    }
    assert fake.received[1]["type"] == "auth/current_user"
    assert conn.close_reason == "closed"


async def test_auth_invalid_latches_with_injected_time(
    fake: FakeHA, make_conn: Callable[..., HAConnection], tmp_path: Path
) -> None:
    conn = make_conn(token="made-up-token-WRONG")
    with pytest.raises(AuthInvalid) as info:
        await conn.connect()
    assert "WRONG" not in str(info.value)
    latch = AuthLatch(tmp_path / "latch.json")
    assert latch.is_latched_for("made-up-token-WRONG")
    assert json.loads((tmp_path / "latch.json").read_text())["latched_at"] == NOW.isoformat()
    assert fake.received == []


USER_ID = "0123456789abcdef0123456789abcdef"


async def test_user_id_comes_from_current_user_and_is_never_logged(
    fake: FakeHA, make_conn: Callable[..., HAConnection], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake.user_extra = {"id": USER_ID}
    conn = make_conn()
    assert conn.user_id is None  # before connect
    await conn.connect()
    try:
        assert conn.user_id == USER_ID
        assert USER_ID not in repr(conn)
        assert await conn.send_command("get_config") is None
    finally:
        await conn.close()
    assert USER_ID not in caplog.text
    # The id came from the one auth/current_user reply: no extra command was sent.
    assert [m["type"] for m in fake.received].count("auth/current_user") == 1


@pytest.mark.parametrize("extra", [{}, {"id": 7}, {"id": None}, {"id": ["x"]}])
async def test_user_id_is_none_when_missing_or_not_a_string(
    fake: FakeHA, make_conn: Callable[..., HAConnection], extra: dict[str, Any]
) -> None:
    fake.user_extra = extra
    conn = make_conn()
    await conn.connect()
    try:
        assert conn.user_id is None
    finally:
        await conn.close()


@pytest.mark.parametrize("flag", ["is_admin", "is_owner"])
async def test_admin_token_refused(
    fake: FakeHA, make_conn: Callable[..., HAConnection], flag: str
) -> None:
    setattr(fake, flag, True)
    conn = make_conn()
    with pytest.raises(AdminTokenRefused):
        await conn.connect()
    assert conn.close_reason == "connect_failed"


async def test_coalesced_frame_dispatches_each_message_in_order(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    events: list[Any] = []
    try:
        sub_id = await conn.subscribe("coalesced_sub", events.append)
        assert sub_id == 3
        assert events == [{"first": True}]
    finally:
        await conn.close()


async def test_result_error_raises_with_code(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    try:
        with pytest.raises(CommandError) as info:
            await conn.send_command("fail")
        assert info.value.code == "not_found"
        assert await conn.send_command("get_config") is None
    finally:
        await conn.close()


async def test_failed_subscribe_removes_registration(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    try:
        with pytest.raises(CommandError):
            await conn.subscribe("fail", lambda event: None)
        assert conn._subs == {}
    finally:
        await conn.close()


async def test_ninth_command_waits_while_ping_goes_out(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    try:
        holds = [asyncio.create_task(conn.send_command("hold")) for _ in range(8)]
        ninth = asyncio.create_task(conn.send_command("hold"))
        # The pong proves the server read everything sent before the ping.
        await conn.ping()
        held_types = [m["type"] for m in fake.received if m["type"] == "hold"]
        assert len(held_types) == 8
        assert not ninth.done()
        await fake.release_held()
        await asyncio.gather(*holds)
        while not fake.held:  # each ping is a round trip; the ninth arrives once a slot frees
            await conn.ping()
        assert len([m for m in fake.received if m["type"] == "hold"]) == 9
        await fake.release_held()
        assert await ninth > 2
    finally:
        await conn.close()
    ids = [m["id"] for m in fake.received]
    assert ids == sorted(ids) and len(set(ids)) == len(ids)


INTERVAL = 30.0
PONG_WAIT = 10.0


def _pings(fake: FakeHA) -> int:
    return sum(m["type"] == "ping" for m in fake.received)


async def test_unanswered_ping_closes_with_ping_timeout(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    fake.answer_ping = False
    sleep = ManualSleep()
    conn = make_conn(ping_interval=INTERVAL, ping_timeout=PONG_WAIT, sleep=sleep)
    await conn.connect()
    async with asyncio.timeout(5):
        await sleep.release(INTERVAL)
        await wait_for(lambda: _pings(fake) == 1)
        await sleep.release(PONG_WAIT)
        reason = await conn.wait_closed()
        await fake.close_seen.wait()
    assert reason == "ping_timeout"
    with pytest.raises(ConnectionClosed):
        await conn.send_command("get_config")


async def test_answered_ping_keeps_connection_open(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    sleep = ManualSleep()
    conn = make_conn(ping_interval=INTERVAL, ping_timeout=PONG_WAIT, sleep=sleep)
    await conn.connect()
    try:
        async with asyncio.timeout(5):
            for count in (1, 2, 3):
                await sleep.release(INTERVAL)
                await wait_for(lambda: sleep.cancelled.count(PONG_WAIT) == count)  # noqa: B023
        assert _pings(fake) == 3
        assert conn.close_reason is None
        assert [delay for delay, gate in sleep.calls if gate.is_set()] == [INTERVAL] * 3
    finally:
        await conn.close()


async def test_unexpected_ping_error_closes_connection(
    fake: FakeHA, make_conn: Callable[..., HAConnection], monkeypatch: pytest.MonkeyPatch
) -> None:
    sleep = ManualSleep()
    conn = make_conn(ping_interval=INTERVAL, ping_timeout=PONG_WAIT, sleep=sleep)
    await conn.connect()

    async def broken_ping() -> None:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(conn, "ping", broken_ping)
    async with asyncio.timeout(5):
        await sleep.release(INTERVAL)
        assert await conn.wait_closed() == "ping_failed"


async def test_latch_write_failure_still_raises_auth_invalid(
    fake: FakeHA,
    make_conn: Callable[..., HAConnection],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    conn = make_conn(token="made-up-token-WRONG")

    def broken(token: str, when: datetime) -> None:
        raise OSError("read-only /var/lib/hapanel")

    monkeypatch.setattr(conn._latch, "latch", broken)
    with pytest.raises(AuthInvalid) as info:
        await conn.connect()
    assert info.value.__cause__ is None
    assert "could not persist" in caplog.text
    assert "/var/lib/hapanel" not in caplog.text
    assert conn.close_reason == "connect_failed"


async def test_event_callback_error_logs_type_only(
    fake: FakeHA, make_conn: Callable[..., HAConnection], caplog: pytest.LogCaptureFixture
) -> None:
    conn = make_conn()
    await conn.connect()

    def callback(event: Any) -> None:
        raise ValueError("attr-secret-XYZ")

    try:
        with caplog.at_level(logging.DEBUG):
            await conn.subscribe("coalesced_sub", callback)  # the event shares the result frame
    finally:
        await conn.close()
    assert "ValueError" in caplog.text
    assert "attr-secret-XYZ" not in caplog.text


async def test_socket_close_failure_still_closes(
    fake: FakeHA, make_conn: Callable[..., HAConnection], monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = make_conn()
    await conn.connect()
    assert conn._ws is not None and conn._session is not None
    session = conn._session

    async def broken_close(*args: Any, **kwargs: Any) -> bool:
        raise RuntimeError("close failed")

    monkeypatch.setattr(conn._ws, "close", broken_close)
    await conn.close()
    async with asyncio.timeout(1):
        assert await conn.wait_closed() == "closed"
    assert session.closed


async def test_token_never_logged(
    fake: FakeHA,
    make_conn: Callable[..., HAConnection],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    conn = make_conn()
    await conn.connect()
    assert TOKEN not in repr(conn)
    await conn.send_command("get_config")
    await conn.close()
    bad = make_conn(token="made-up-token-BAD")
    with pytest.raises(AuthInvalid) as info:
        await bad.connect()
    assert "made-up-token-BAD" not in repr(info.value) + str(info.value) + repr(bad)
    assert TOKEN not in caplog.text
    assert "made-up-token-BAD" not in caplog.text


async def test_unsubscribe_sends_the_command_and_removes_the_callback(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    events: list[Any] = []
    try:
        sub_id = await conn.subscribe("subscribe_entities", events.append)
        assert sub_id in conn._subs
        await conn.unsubscribe(sub_id)
        assert sub_id not in conn._subs
    finally:
        await conn.close()
    sent = [m for m in fake.received if m["type"] == "unsubscribe_events"]
    assert [m["subscription"] for m in sent] == [sub_id]


async def _give_up(conn: HAConnection, fake: FakeHA, events: list[Any]) -> int:
    """Subscribe, let the request reach the fake, then cancel the caller as a timeout does."""
    task = asyncio.ensure_future(conn.subscribe("hold", events.append))
    async with asyncio.timeout(5):
        await wait_for(lambda: bool(fake.held))
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    return fake.held[-1]


async def test_a_subscribe_accepted_after_the_caller_gave_up_is_unsubscribed(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    events: list[Any] = []
    try:
        sub_id = await _give_up(conn, fake, events)
        assert sub_id not in conn._subs and sub_id not in conn._results
        assert not [m for m in fake.received if m["type"] == "unsubscribe_events"]
        await fake.release_held()  # the late answer: accepted
        async with asyncio.timeout(5):
            await wait_for(lambda: fake.received[-1]["type"] == "unsubscribe_events")
        assert fake.received[-1]["subscription"] == sub_id
        assert fake.ws is not None
        await fake.ws.send_json({"id": sub_id, "type": "event", "event": {"late": True}})
        await conn.send_command("probe")  # answered after the event, so the event was read
        assert events == []
        assert not conn._abandoned and not conn._drops and not conn._results
        sent = [m for m in fake.received if m["type"] == "unsubscribe_events"]
        assert len(sent) == 1
    finally:
        await conn.close()


async def test_a_subscribe_refused_after_the_caller_gave_up_sends_nothing(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    try:
        sub_id = await _give_up(conn, fake, [])
        assert fake.ws is not None
        error = {"code": "unknown_error", "message": "x"}
        await fake.ws.send_json({"id": sub_id, "type": "result", "success": False, "error": error})
        await conn.send_command("probe")
        assert not conn._abandoned
        assert not [m for m in fake.received if m["type"] == "unsubscribe_events"]
    finally:
        await conn.close()


async def test_a_command_the_caller_gave_up_on_leaves_nothing_behind(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    try:
        task = asyncio.ensure_future(conn.send_command("hold"))
        async with asyncio.timeout(5):
            await wait_for(lambda: bool(fake.held))
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not conn._results
        await fake.release_held()
        assert await conn.send_command("probe") is None
    finally:
        await conn.close()


async def test_closing_with_an_abandoned_subscribe_is_clean(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    await _give_up(conn, fake, [])
    await conn.close()
    assert not conn._abandoned and not conn._drops


async def test_unsubscribe_tolerates_not_found_and_raises_other_errors(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    try:
        await conn.unsubscribe(UNKNOWN_SUB)  # not_found counts as done
        last = fake.received[-1]
        assert (last["type"], last["subscription"]) == ("unsubscribe_events", UNKNOWN_SUB)
        with pytest.raises(CommandError) as info:
            await conn.send_command("fail")
        assert info.value.code == "not_found"  # the same code is only tolerated by unsubscribe
    finally:
        await conn.close()


async def test_unsubscribe_on_a_closed_connection_raises_connection_closed(
    fake: FakeHA, make_conn: Callable[..., HAConnection]
) -> None:
    conn = make_conn()
    await conn.connect()
    await conn.close()
    with pytest.raises(ConnectionClosed):
        await conn.unsubscribe(1)


async def test_a_host_that_falls_silent_after_auth_is_given_up(
    fake: FakeHA, make_conn: Callable[..., HAConnection], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def silent(_ws: web.WebSocketResponse, _data: dict[str, Any]) -> None:
        return

    monkeypatch.setattr(fake, "respond", silent)
    monkeypatch.setattr(conn_module, "SETUP_TIMEOUT", 0.05)
    async with asyncio.timeout(5):
        with pytest.raises(HandshakeError):
            await make_conn().connect()
