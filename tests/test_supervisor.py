"""ConnectionSupervisor against a fake Home Assistant on 127.0.0.1 with a recorded fake sleep."""

import asyncio
import json
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.supervisor import ConnectionSupervisor, ConnState

TOKEN = "made-up-token-SSSS"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


class FakeHA:
    def __init__(self) -> None:
        self.accept_token = TOKEN
        self.is_admin = False
        self.upgrade_status: int | None = None  # answer the upgrade with this HTTP status
        self.fail_upgrades = 0  # answer this many upgrades with 500 first
        self.drop_first_after_auth = False
        self.drop_every_session = False
        self.fail_commands = False
        self.connections = 0
        self.sessions = 0
        self.first_ids: list[int] = []
        self.url = ""

    async def handler(self, request: web.Request) -> web.StreamResponse:
        self.connections += 1
        if self.fail_upgrades > 0:
            self.fail_upgrades -= 1
            return web.Response(status=500)
        if self.upgrade_status is not None:
            return web.Response(status=self.upgrade_status)
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self.sessions += 1
        session = self.sessions
        await ws.send_json({"type": "auth_required", "ha_version": "2026.12.0"})
        auth = await ws.receive_json()
        if auth.get("access_token") != self.accept_token:
            await ws.send_json({"type": "auth_invalid", "message": "Invalid password"})
            await ws.close()
            return ws
        await ws.send_json({"type": "auth_ok", "ha_version": "2026.12.0"})
        first = True
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            data = json.loads(msg.data)
            if first:
                self.first_ids.append(data["id"])
                first = False
            if self.fail_commands and data["type"] == "never/answered_ok":
                await ws.send_json(
                    {
                        "id": data["id"],
                        "type": "result",
                        "success": False,
                        "error": {"code": "unauthorized", "message": "no"},
                    }
                )
                continue
            user = {"is_admin": self.is_admin, "is_owner": False}
            result = user if data["type"] == "auth/current_user" else None
            await ws.send_json(
                {"id": data["id"], "type": "result", "success": True, "result": result}
            )
            if data["type"] == "auth/current_user" and (
                self.drop_every_session or (self.drop_first_after_auth and session == 1)
            ):
                await ws.close()
        return ws


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA()
    app = web.Application()
    app.router.add_get("/api/websocket", ha.handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    ha.url = f"ws://127.0.0.1:{runner.addresses[0][1]}/api/websocket"
    yield ha
    await runner.cleanup()


class Harness:
    """Builds a supervisor whose sleep is recorded and may stop it after N sleeps."""

    def __init__(self, url: str, tmp_path: Path) -> None:
        self.url = url
        self.latch = AuthLatch(tmp_path / "latch.json")
        self.sleeps: list[float] = []
        self.states: list[ConnState] = []
        self.stop_after_sleeps: int | None = None
        self.now = 0.0
        self.supervisor: ConnectionSupervisor | None = None

    async def fake_sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        assert self.supervisor is not None
        if self.stop_after_sleeps is not None and len(self.sleeps) >= self.stop_after_sleeps:
            await self.supervisor.stop()

    def monotonic(self) -> float:
        return self.now

    def build(
        self,
        token: str = TOKEN,
        on_connected: Callable[[HAConnection], Awaitable[None]] | None = None,
    ) -> ConnectionSupervisor:
        self.supervisor = ConnectionSupervisor(
            self.url,
            token,
            self.latch,
            aiohttp.ClientSession,
            lambda: NOW,
            self.states.append,
            on_connected=on_connected,
            sleep=self.fake_sleep,
            monotonic=self.monotonic,
        )
        return self.supervisor

    async def run(self, supervisor: ConnectionSupervisor) -> None:
        async with asyncio.timeout(10):
            await supervisor.run()


@pytest.fixture
def harness(fake: FakeHA, tmp_path: Path) -> Harness:
    return Harness(fake.url, tmp_path)


def _closed_port_url() -> str:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return f"ws://127.0.0.1:{port}/api/websocket"


async def test_failed_connections_back_off_then_hold_at_five(
    fake: FakeHA, harness: Harness
) -> None:
    fake.fail_upgrades = 100
    harness.stop_after_sleeps = 7
    await harness.run(harness.build())
    assert harness.sleeps == [0, 1, 2, 3, 4, 5, 5]
    assert harness.states == [ConnState.CONNECTING, ConnState.RECONNECTING]


async def test_refused_tcp_connection_retries(tmp_path: Path) -> None:
    h = Harness(_closed_port_url(), tmp_path)
    h.stop_after_sleeps = 2
    async with asyncio.timeout(30):
        await h.build().run()
    assert h.sleeps == [0, 1]
    assert h.states == [ConnState.CONNECTING, ConnState.RECONNECTING]


async def test_backoff_resets_after_auth_ok(fake: FakeHA, harness: Harness) -> None:
    fake.fail_upgrades = 2
    fake.drop_first_after_auth = True
    seen = 0

    async def on_connected(conn: HAConnection) -> None:
        nonlocal seen
        seen += 1
        harness.now += 60
        if seen == 2:
            assert harness.supervisor is not None
            await harness.supervisor.stop()

    await harness.run(harness.build(on_connected=on_connected))
    # two failed upgrades (sleeps 0, 1), success after sleep 2, server drop, reset to 0
    assert harness.sleeps == [0, 1, 2, 0]


async def test_preset_latch_makes_no_connection(fake: FakeHA, harness: Harness) -> None:
    harness.latch.latch(TOKEN, NOW)
    await harness.run(harness.build())
    assert fake.connections == 0
    assert harness.states == [ConnState.LATCHED]


async def test_latch_for_another_token_does_not_block(fake: FakeHA, harness: Harness) -> None:
    harness.latch.latch("made-up-token-OLD", NOW)

    async def on_connected(conn: HAConnection) -> None:
        assert harness.supervisor is not None
        await harness.supervisor.stop()

    await harness.run(harness.build(on_connected=on_connected))
    assert fake.connections == 1
    assert harness.states == [ConnState.CONNECTING, ConnState.CONNECTED]


async def test_auth_invalid_latches_and_stops(fake: FakeHA, harness: Harness) -> None:
    await harness.run(harness.build(token="made-up-token-WRONG"))
    assert fake.connections == 1
    assert harness.states == [ConnState.CONNECTING, ConnState.LATCHED]
    assert harness.latch.is_latched_for("made-up-token-WRONG")
    assert harness.sleeps == [0]


async def test_admin_token_stops_with_one_connection(fake: FakeHA, harness: Harness) -> None:
    fake.is_admin = True
    await harness.run(harness.build())
    assert fake.connections == 1
    assert harness.states == [ConnState.CONNECTING, ConnState.ADMIN_REFUSED]
    assert harness.sleeps == [0]


async def test_forbidden_upgrade_is_banned_with_300_second_retry(
    fake: FakeHA, harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    fake.upgrade_status = 403
    harness.stop_after_sleeps = 3
    await harness.run(harness.build())
    assert harness.sleeps == [0, 300, 300]
    assert harness.states == [ConnState.CONNECTING, ConnState.BANNED]
    assert "banned" in caplog.text
    assert TOKEN not in caplog.text


async def test_server_close_reconnects_and_ids_restart_at_one(
    fake: FakeHA, harness: Harness
) -> None:
    fake.drop_first_after_auth = True
    seen: list[HAConnection] = []

    async def on_connected(conn: HAConnection) -> None:
        seen.append(conn)
        harness.now += 60
        if len(seen) == 2:
            assert harness.supervisor is not None
            await harness.supervisor.stop()

    await harness.run(harness.build(on_connected=on_connected))
    assert fake.connections == 2
    assert fake.first_ids == [1, 1]
    assert harness.sleeps == [0, 0]
    assert harness.states == [
        ConnState.CONNECTING,
        ConnState.CONNECTED,
        ConnState.RECONNECTING,
        ConnState.CONNECTED,
    ]


async def test_on_connected_failure_keeps_backing_off(fake: FakeHA, harness: Harness) -> None:
    async def on_connected(conn: HAConnection) -> None:
        await conn.send_command("never/answered_ok")  # the fake answers with an error

    fake.fail_commands = True
    harness.stop_after_sleeps = 5
    await harness.run(harness.build(on_connected=on_connected))
    assert harness.sleeps == [0, 1, 2, 3, 4]


async def test_early_drop_after_auth_backs_off(fake: FakeHA, harness: Harness) -> None:
    fake.drop_every_session = True
    harness.stop_after_sleeps = 4
    await harness.run(harness.build())
    assert harness.sleeps == [0, 1, 2, 3]


async def test_ban_resets_failure_count(fake: FakeHA, harness: Harness) -> None:
    fake.fail_upgrades = 2
    sup = harness.build()

    async def fake_sleep(seconds: float) -> None:
        harness.sleeps.append(seconds)
        count = len(harness.sleeps)
        if count == 3:  # after failures at sleeps 0 and 1, the next attempt is banned
            fake.upgrade_status = 403
        if count == 4:  # the ban lifts, then one ordinary failure
            fake.upgrade_status = None
            fake.fail_upgrades = 1
        if count == 5:
            await sup.stop()

    sup._sleep = fake_sleep
    await harness.run(sup)
    assert harness.sleeps == [0, 1, 2, 300, 1]


async def test_banned_state_is_steady_across_retries(fake: FakeHA, harness: Harness) -> None:
    fake.upgrade_status = 403
    harness.stop_after_sleeps = 4
    await harness.run(harness.build())
    assert harness.states == [ConnState.CONNECTING, ConnState.BANNED]


async def test_upgrade_401_latches_and_stops(fake: FakeHA, harness: Harness) -> None:
    fake.upgrade_status = 401
    await harness.run(harness.build())
    assert fake.connections == 1
    assert harness.states == [ConnState.CONNECTING, ConnState.LATCHED]
    assert harness.latch.is_latched_for(TOKEN)


async def test_stop_interrupts_a_sleep_in_progress(fake: FakeHA, tmp_path: Path) -> None:
    h = Harness(fake.url, tmp_path)
    fake.upgrade_status = 403
    sleeping = asyncio.Event()

    async def blocking_sleep(seconds: float) -> None:
        h.sleeps.append(seconds)
        if seconds == 300:
            sleeping.set()
            await asyncio.Event().wait()

    sup = h.build()
    sup._sleep = blocking_sleep
    task = asyncio.create_task(sup.run())
    async with asyncio.timeout(10):
        await sleeping.wait()
        await sup.stop()
        await task
    assert h.sleeps == [0, 300]


async def test_latch_write_failure_ends_in_latched(
    fake: FakeHA, harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(token: str, when: datetime) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(harness.latch, "latch", broken)
    await harness.run(harness.build(token="made-up-token-WRONG"))
    assert fake.connections == 1
    assert harness.states == [ConnState.CONNECTING, ConnState.LATCHED]
