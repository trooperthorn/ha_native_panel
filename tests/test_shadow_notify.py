"""`hapanel shadow` as a Type=notify service: READY, STATUS, WATCHDOG and STOPPING (PLAN.md 12.6).

A recording notifier replaces the sd_notify socket, and an injected clock and sleep drive the
watchdog, so nothing waits on the wall clock. The server is `tests/fakeha.py` on 127.0.0.1 and
the token is made up. One Linux-only test drives the real `SdNotifier` over a datagram socket.
"""

import asyncio
import shutil
import socket
import sys
import tempfile
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.engine.ha.auth import AuthLatch
from hapanel.shadow import (
    EXIT_ADMIN_REFUSED,
    EXIT_LATCHED,
    EXIT_OK,
    run_shadow,
)

DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "tile", "entity": "light.kitchen"}]}],
    }]
}
CONFIG_RESULT = {"state": "RUNNING", "time_zone": "America/Chicago", "version": "2026.12.0"}
SWITCH_VARS = ("HAPANEL_READONLY", "HAPANEL_ACTIONS", "HAPANEL_BRIDGE", "HAPANEL_MEDIA")
# WATCHDOG_USEC of 8 s: the watchdog pings every 4 s, and a tick is fresh for 10 s.
WATCHDOG_USEC = "8000000"
PERIOD = 4.0

unix_only = pytest.mark.skipif(
    not hasattr(socket, "AF_UNIX") or sys.platform == "win32",
    reason="needs AF_UNIX datagram sockets",
)


class Recorder:
    """A notifier that records every field it is asked to send."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def ready(self) -> bool:
        self.events.append("READY=1")
        return True

    def status(self, text: str) -> bool:
        self.events.append(f"STATUS={text}")
        return True

    def watchdog(self) -> bool:
        self.events.append("WATCHDOG=1")
        return True

    def stopping(self) -> bool:
        self.events.append("STOPPING=1")
        return True

    def count(self, event: str) -> int:
        return self.events.count(event)


class FakeTime:
    """A monotonic clock and a sleep that only returns when `advance` reaches its wake time.

    `tick_sleep` is the loop ticker's sleep; while `tick_stalled` it never wakes, which models an
    engine loop that stopped ticking while the watchdog task still runs.
    """

    def __init__(self) -> None:
        self.now = 1000.0
        self.tick_stalled = False
        self._sleepers: list[tuple[float, bool, asyncio.Future[None]]] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        await self._wait(seconds, False)

    async def tick_sleep(self, seconds: float) -> None:
        await self._wait(seconds, True)

    async def _wait(self, seconds: float, tick: bool) -> None:
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.now + seconds, tick, future))
        await future

    async def advance(self, seconds: float) -> None:
        target = self.now + seconds
        while True:
            due = [
                s for s in self._sleepers
                if s[0] <= target and not (s[1] and self.tick_stalled)
            ]
            if not due:
                break
            chosen = min(due, key=lambda s: s[0])
            self._sleepers.remove(chosen)
            self.now = max(self.now, chosen[0])
            chosen[2].set_result(None)
            for _ in range(5):
                await asyncio.sleep(0)
        self.now = target


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA()
    await ha.start()
    ha.results["get_config"] = lambda _d: dict(CONFIG_RESULT)
    ha.results["lovelace/config"] = lambda _d: DASHBOARD
    ha.results["get_states"] = lambda _d: []
    yield ha
    await ha.stop()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    creds = tmp_path / "creds"
    creds.mkdir()
    (creds / "hapanel-ha-token").write_text(TOKEN + "\n", encoding="ascii")
    other = ("HAPANEL_HA_URL", "HAPANEL_FAKE", "NOTIFY_SOCKET", "WATCHDOG_USEC", "WATCHDOG_PID")
    for name in (*SWITCH_VARS, *other):
        monkeypatch.delenv(name, raising=False)
    return {"CREDENTIALS_DIRECTORY": str(creds), "WATCHDOG_USEC": WATCHDOG_USEC}


def start(
    tmp_path: Path, env: dict[str, str], url: str, rec: Recorder, stop: asyncio.Event,
    time_: FakeTime | None = None,
) -> asyncio.Future[int]:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    kwargs: dict[str, object] = {}
    if time_ is not None:
        kwargs = {"clock": time_.clock, "sleep": time_.sleep, "tick_sleep": time_.tick_sleep}
    return asyncio.ensure_future(
        run_shadow(
            config, tmp_path / "state", False, {**env, "HAPANEL_HA_URL": url}, stop,
            notifier=rec, **kwargs,  # type: ignore[arg-type]
        )
    )


async def until(predicate: Callable[[], bool]) -> None:
    async with asyncio.timeout(TIMEOUT):
        while not predicate():
            await asyncio.sleep(0)


async def finish(task: asyncio.Future[int]) -> int:
    async with asyncio.timeout(TIMEOUT):
        return await task


async def test_ready_is_sent_even_when_ha_refuses_connections(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    fake.upgrade_status = 500  # every attempt fails; HA is "down"
    rec, stop = Recorder(), asyncio.Event()
    task = start(tmp_path, env, fake.url, rec, stop)
    await until(lambda: "READY=1" in rec.events)
    assert rec.events[0] == "READY=1"
    assert "STATUS=connected" not in rec.events
    stop.set()
    assert await finish(task) == EXIT_OK
    assert rec.events[-1] == "STOPPING=1"


async def test_no_ready_when_the_latch_holds_the_token(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    AuthLatch(tmp_path / "state" / "auth-latch.json").latch(TOKEN, datetime.now(UTC))
    rec = Recorder()
    task = start(tmp_path, env, fake.url, rec, asyncio.Event())
    assert await finish(task) == EXIT_LATCHED
    assert rec.events == []
    assert fake.connections == 0


async def test_status_follows_states_and_stopping_follows_stop(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    rec, stop = Recorder(), asyncio.Event()
    task = start(tmp_path, env, fake.url, rec, stop)
    await until(lambda: "STATUS=connected" in rec.events)
    assert rec.events[:3] == ["READY=1", "STATUS=connecting", "STATUS=connected"]
    stop.set()
    assert await finish(task) == EXIT_OK
    assert rec.events[-1] == "STOPPING=1"
    assert rec.count("STOPPING=1") == 1


async def test_watchdog_pings_only_while_the_loop_tick_is_fresh(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    time_, rec, stop = FakeTime(), Recorder(), asyncio.Event()
    task = start(tmp_path, env, fake.url, rec, stop, time_)
    await until(lambda: "STATUS=connected" in rec.events)
    await time_.advance(PERIOD)
    assert rec.count("WATCHDOG=1") == 1
    await time_.advance(PERIOD)
    assert rec.count("WATCHDOG=1") == 2
    # The loop stops ticking after its last tick: pings continue while that tick is at most
    # 10 s old (4 s and 8 s), then stop (12 s and 16 s).
    time_.tick_stalled = True
    await time_.advance(PERIOD * 2)
    assert rec.count("WATCHDOG=1") == 4
    await time_.advance(PERIOD * 2)
    assert rec.count("WATCHDOG=1") == 4
    # The loop ticks again: pings resume.
    time_.tick_stalled = False
    await time_.advance(PERIOD)
    assert rec.count("WATCHDOG=1") == 5
    await time_.advance(PERIOD)
    assert rec.count("WATCHDOG=1") == 6
    stop.set()
    assert await finish(task) == EXIT_OK
    after = rec.events.index("STOPPING=1")
    assert "WATCHDOG=1" not in rec.events[after:]


async def test_no_watchdog_pings_without_watchdog_usec(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    del env["WATCHDOG_USEC"]
    time_, rec, stop = FakeTime(), Recorder(), asyncio.Event()
    task = start(tmp_path, env, fake.url, rec, stop, time_)
    await until(lambda: "STATUS=connected" in rec.events)
    await time_.advance(100.0)
    assert rec.count("WATCHDOG=1") == 0
    stop.set()
    assert await finish(task) == EXIT_OK


async def test_banned_keeps_running_and_keeps_pinging(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    fake.upgrade_status = 403
    time_, rec, stop = FakeTime(), Recorder(), asyncio.Event()
    task = start(tmp_path, env, fake.url, rec, stop, time_)
    await until(lambda: "STATUS=banned" in rec.events)
    await time_.advance(PERIOD * 5)
    assert rec.count("WATCHDOG=1") == 5
    assert not task.done()
    assert "STOPPING=1" not in rec.events
    stop.set()
    assert await finish(task) == EXIT_OK
    assert rec.events[-1] == "STOPPING=1"


async def test_latched_by_http_401_exits_5_with_stopping(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    fake.upgrade_status = 401
    rec = Recorder()
    task = start(tmp_path, env, fake.url, rec, asyncio.Event())
    assert await finish(task) == EXIT_LATCHED
    assert rec.events[0] == "READY=1"
    assert rec.events[-2:] == ["STATUS=latched", "STOPPING=1"]


async def test_admin_refused_exits_7_with_stopping(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    fake.is_admin = True
    rec = Recorder()
    task = start(tmp_path, env, fake.url, rec, asyncio.Event())
    assert await finish(task) == EXIT_ADMIN_REFUSED
    assert rec.events[0] == "READY=1"
    assert rec.events[-2:] == ["STATUS=admin_refused", "STOPPING=1"]
    assert not (tmp_path / "state" / "auth-latch.json").exists()


@unix_only
async def test_real_notifier_sends_datagrams_to_the_socket(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    directory = Path(tempfile.mkdtemp(prefix="hp", dir="/tmp"))
    try:
        path = directory / "n"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)  # type: ignore[attr-defined,unused-ignore]
        try:
            server.bind(str(path))
            server.setblocking(False)
            config = tmp_path / "config.toml"
            config.write_text("", encoding="ascii")
            stop = asyncio.Event()
            full = {**env, "HAPANEL_HA_URL": fake.url, "NOTIFY_SOCKET": str(path)}
            task = asyncio.ensure_future(
                run_shadow(config, tmp_path / "state", False, full, stop)
            )
            await until(lambda: fake.connections == 1)
            await until(lambda: bool(fake.of_type("get_states")))
            stop.set()
            assert await finish(task) == EXIT_OK
            received: list[str] = []
            while True:
                try:
                    received.append(server.recv(4096).decode("utf-8"))
                except BlockingIOError:
                    break
        finally:
            server.close()
    finally:
        shutil.rmtree(directory, ignore_errors=True)
    assert received[0] == "READY=1"
    assert "STATUS=connected" in received
    assert received[-1] == "STOPPING=1"


