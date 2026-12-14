"""Supervisor close reasons and HealthCounters against the shared fake HA on 127.0.0.1."""

import asyncio
import re
import socket
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from fakeha import FakeHA
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import ConnectionClosed, HAConnection
from hapanel.engine.ha.supervisor import ConnectionSupervisor, ConnState
from hapanel.engine.health import HealthCounters

TOKEN = "made-up-token-HHHH"
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
TIMEOUT = 10
SECRET = "secret-message-text"
FIXED_REASON = re.compile(r"^[A-Za-z0-9_]+(:[A-Za-z0-9_]{0,64})?$")


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA()
    await ha.start()
    yield ha
    await ha.stop()


class Rig:
    """A supervisor with recorded reasons, a HealthCounters and a sleep that stops it."""

    def __init__(self, url: str, tmp_path: Path) -> None:
        self.url = url
        self.latch = AuthLatch(tmp_path / "latch.json")
        self.reasons: list[str] = []
        self.counters = HealthCounters()
        self.sleeps: list[float] = []
        self.stop_after = 2
        self.supervisor: ConnectionSupervisor | None = None
        self.ping_gate = asyncio.Event()

    def _on_closed(self, reason: str) -> None:
        self.reasons.append(reason)
        self.counters.on_closed(reason)

    async def _sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if len(self.sleeps) >= self.stop_after:
            assert self.supervisor is not None
            await self.supervisor.stop()

    async def _ping_sleep(self, seconds: float) -> None:
        await self.ping_gate.wait()

    async def run(self, on_connected: Any = None) -> None:
        self.supervisor = ConnectionSupervisor(
            self.url,
            TOKEN,
            self.latch,
            aiohttp.ClientSession,
            lambda: NOW,
            self.counters.on_state,
            on_connected=on_connected,
            on_closed=self._on_closed,
            sleep=self._sleep,
            ping_sleep=self._ping_sleep,
        )
        async with asyncio.timeout(TIMEOUT):
            await self.supervisor.run()


@pytest.fixture
def rig(fake: FakeHA, tmp_path: Path) -> Rig:
    return Rig(fake.url, tmp_path)


async def test_clean_close(fake: FakeHA, rig: Rig) -> None:
    async def on_connected(conn: HAConnection) -> None:
        await fake.drop()

    await rig.run(on_connected)
    assert rig.reasons == ["closed"]
    assert rig.counters.connects == 1
    assert rig.counters.disconnects == {"closed": 1}


async def test_bad_frame(fake: FakeHA, rig: Rig) -> None:
    async def on_connected(conn: HAConnection) -> None:
        assert fake.ws is not None
        await fake.ws.send_str("not json")

    await rig.run(on_connected)
    assert rig.reasons == ["bad_frame"]


async def test_send_failed(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    async def on_connected(conn: HAConnection) -> None:
        async def broken(*args: Any, **kwargs: Any) -> None:
            raise OSError(SECRET)

        assert conn._ws is not None
        monkeypatch.setattr(conn._ws, "send_json", broken)
        with pytest.raises(ConnectionClosed):
            await conn.send_command("get_config")
        await conn.send_command("get_config")

    await rig.run(on_connected)
    assert rig.reasons == ["send_failed"]


async def test_ping_failed(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    async def on_connected(conn: HAConnection) -> None:
        async def broken() -> None:
            raise RuntimeError(SECRET)

        monkeypatch.setattr(conn, "ping", broken)
        rig.ping_gate.set()

    await rig.run(on_connected)
    assert rig.reasons == ["ping_failed"]


async def test_ping_timeout(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    async def on_connected(conn: HAConnection) -> None:
        async def unanswered() -> None:
            await asyncio.Event().wait()

        monkeypatch.setattr(conn, "ping", unanswered)
        rig.ping_gate.set()

    await rig.run(on_connected)
    assert rig.reasons == ["ping_timeout"]


async def test_connect_failed(tmp_path: Path) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    rig = Rig(f"ws://127.0.0.1:{port}/api/websocket", tmp_path)
    await rig.run()
    assert rig.reasons == ["connect_failed"]
    assert rig.counters.reconnects == 1
    assert rig.counters.connects == 0


async def test_auth_invalid_counts_once(fake: FakeHA, rig: Rig) -> None:
    fake.reject_auth = True
    await rig.run()
    assert rig.reasons == ["AuthInvalid"]
    assert rig.counters.auth_failures == 1
    assert rig.counters.latched_events == 1
    assert rig.counters.bans == 0


async def test_admin_token_refused(fake: FakeHA, rig: Rig) -> None:
    fake.is_admin = True
    await rig.run()
    assert rig.reasons == ["AdminTokenRefused"]
    assert rig.counters.admin_refused == 1
    assert rig.counters.auth_failures == 0
    assert rig.counters.latched_events == 0


@pytest.mark.parametrize("during", ["connect", "on_connected"])
async def test_command_error_code_truncated(fake: FakeHA, rig: Rig, during: str) -> None:
    command = "auth/current_user" if during == "connect" else "get_config"
    fake.reject = lambda data: ("c" * 100, SECRET) if data["type"] == command else None

    async def on_connected(conn: HAConnection) -> None:
        await conn.send_command("get_config")

    await rig.run(on_connected)
    assert rig.reasons == ["CommandError:" + "c" * 64]
    assert all(SECRET not in reason for reason in rig.reasons)


async def test_http_403_counts_every_ban(fake: FakeHA, rig: Rig) -> None:
    fake.upgrade_status = 403
    rig.stop_after = 3
    await rig.run()
    assert rig.reasons == ["http_403", "http_403"]
    assert rig.counters.bans == 2
    assert rig.counters.auth_failures == 0
    assert rig.sleeps == [0.0, 300.0, 300.0]


async def test_http_401_is_one_auth_failure_and_one_latched_event(fake: FakeHA, rig: Rig) -> None:
    fake.upgrade_status = 401
    await rig.run()
    assert rig.reasons == ["http_401"]
    assert rig.counters.auth_failures == 1
    assert rig.counters.latched_events == 1


async def test_http_other_status(fake: FakeHA, rig: Rig) -> None:
    fake.upgrade_status = 502
    await rig.run()
    assert rig.reasons == ["http_502"]
    assert rig.counters.bans == 0


async def test_prelatched_token_is_not_a_failure(rig: Rig) -> None:
    rig.latch.latch(TOKEN, NOW)
    await rig.run()
    assert rig.reasons == []
    assert rig.counters.latched_events == 1
    assert rig.counters.auth_failures == 0
    assert rig.counters.disconnects == {}


async def test_reasons_never_carry_message_text(fake: FakeHA, rig: Rig) -> None:
    fake.reject = lambda data: ("not_allowed", SECRET) if data["type"] == "get_config" else None

    async def on_connected(conn: HAConnection) -> None:
        await conn.send_command("get_config")

    await rig.run(on_connected)
    assert rig.reasons == ["CommandError:not_allowed"]
    assert all(FIXED_REASON.match(reason) for reason in rig.reasons)


async def test_failing_on_closed_does_not_stop_the_supervisor(fake: FakeHA, tmp_path: Path) -> None:
    calls: list[str] = []

    def broken(reason: str) -> None:
        calls.append(reason)
        raise RuntimeError(SECRET)

    sleeps: list[float] = []
    holder: list[ConnectionSupervisor] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) >= 3:
            await holder[0].stop()

    fake.upgrade_status = 403
    supervisor = ConnectionSupervisor(
        fake.url,
        TOKEN,
        AuthLatch(tmp_path / "latch.json"),
        aiohttp.ClientSession,
        lambda: NOW,
        lambda state: None,
        on_closed=broken,
        sleep=sleep,
    )
    holder.append(supervisor)
    async with asyncio.timeout(TIMEOUT):
        await supervisor.run()
    assert calls == ["http_403", "http_403"]


def test_counter_arithmetic() -> None:
    counters = HealthCounters()
    for reason in (
        "AuthInvalid",
        "http_401",
        "http_403",
        "http_403",
        "AdminTokenRefused",
        "closed",
    ):
        counters.on_closed(reason)
    for state in (
        ConnState.CONNECTING,
        ConnState.CONNECTED,
        ConnState.RECONNECTING,
        ConnState.CONNECTED,
        ConnState.BANNED,
        ConnState.ADMIN_REFUSED,
        ConnState.LATCHED,
    ):
        counters.on_state(state)
    assert counters.snapshot() == {
        "connects": 2,
        "reconnects": 1,
        "latched_events": 1,
        "auth_failures": 2,
        "bans": 2,
        "admin_refused": 1,
        "disconnects": {
            "AuthInvalid": 1,
            "http_401": 1,
            "http_403": 2,
            "AdminTokenRefused": 1,
            "closed": 1,
        },
    }


def test_disconnect_reasons_are_bounded() -> None:
    counters = HealthCounters()
    for index in range(100):
        counters.on_closed(f"CommandError:{index}")
    counters.on_closed("CommandError:0")
    assert len(counters.disconnects) == 65
    assert counters.disconnects["CommandError:0"] == 2
    assert counters.disconnects["other"] == 36


def test_snapshot_is_a_copy() -> None:
    counters = HealthCounters()
    counters.on_closed("closed")
    shot = counters.snapshot()
    shot["disconnects"]["closed"] = 99
    assert counters.disconnects == {"closed": 1}


async def test_command_error_code_with_bad_characters_folds_to_invalid(
    fake: FakeHA, rig: Rig
) -> None:
    fake.reject = lambda data: (
        ("bad code\nx=1,y:z", SECRET) if data["type"] == "get_config" else None
    )

    async def on_connected(conn: HAConnection) -> None:
        await conn.send_command("get_config")

    await rig.run(on_connected)
    assert rig.reasons == ["CommandError:invalid"]


async def test_on_connected_raising_reports_on_connected_failed(
    fake: FakeHA, rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    async def on_connected(conn: HAConnection) -> None:
        raise RuntimeError("msg")

    await rig.run(on_connected)
    assert rig.reasons == ["on_connected_failed"]
    assert rig.sleeps == [0.0, 1.0]
    assert "msg" not in caplog.text


async def test_connection_closed_during_connect_reports_one_fixed_reason(
    fake: FakeHA, rig: Rig
) -> None:
    async def bad_frame(data: dict[str, Any]) -> None:
        assert fake.ws is not None
        if data["type"] == "supported_features":
            await fake.ws.send_str("not json")

    fake.on_command = bad_frame
    await rig.run()
    assert len(rig.reasons) == 1
    assert rig.reasons[0] in {"closed", "bad_frame"}
    assert rig.supervisor is not None
    assert rig.supervisor.state is ConnState.RECONNECTING
