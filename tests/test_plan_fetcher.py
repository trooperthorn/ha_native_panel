"""PlanFetcher over the live WebSocket against tests/fakeha.py.

No test waits on the wall clock: the sleep is a fake that records the delay and waits for the
test to release it, and waits yield to the loop.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiohttp
import pytest

import hapanel.engine.ha.plan as plan_module
from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.plan import (
    PLAN_COMMAND,
    PLAN_KEY,
    PLAN_RETRY_SECONDS,
    PLAN_SECONDS,
    SHARED_COMMAND,
    SHARED_KEY,
    Plan,
    PlanFetcher,
    parse_plan,
)
from test_home_plan import EXAMPLE, changed

START = datetime(2026, 12, 20, 12, 5, 0, tzinfo=UTC)
SRC = Path(__file__).resolve().parents[1] / "src" / "hapanel"


class Sink:
    def __init__(self) -> None:
        self.plans: list[Plan | None] = []

    def on_plan(self, plan: Plan | None) -> None:
        self.plans.append(plan)


@dataclass
class Rig:
    fake: FakeHA
    tmp_path: Path
    sink: Sink = field(default_factory=Sink)
    mono: list[float] = field(default_factory=lambda: [100.0])
    delays: list[float] = field(default_factory=list)
    gates: list[asyncio.Event] = field(default_factory=list)
    conns: list[HAConnection] = field(default_factory=list)
    tasks: list[asyncio.Task[None]] = field(default_factory=list)
    fetcher: PlanFetcher = field(init=False)

    def __post_init__(self) -> None:
        async def sleep(delay: float) -> None:
            self.delays.append(delay)
            gate = asyncio.Event()
            self.gates.append(gate)
            await gate.wait()

        self.fetcher = PlanFetcher(self.sink, sleep, monotonic=lambda: self.mono[0])

    async def start(self) -> HAConnection:
        self.fake.connected.clear()
        conn = HAConnection(
            self.fake.url, TOKEN, AuthLatch(self.tmp_path / "latch.json"),
            aiohttp.ClientSession, lambda: START,
        )
        await conn.connect()
        self.conns.append(conn)
        self.tasks.append(asyncio.create_task(self.fetcher.on_connected(conn)))
        return conn

    def shared_commands(self) -> list[dict[str, Any]]:
        return [c for c in self.fake.commands if c["type"] == SHARED_COMMAND]

    def plan_commands(self) -> list[dict[str, Any]]:
        return [c for c in self.fake.commands if c["type"] == PLAN_COMMAND]

    async def settled(self, sleeps: int) -> None:
        async with asyncio.timeout(TIMEOUT):
            while len(self.delays) < sleeps:
                await asyncio.sleep(0)

    async def again(self) -> None:
        """Let the wait of the last fetch pass and wait for the next fetch to end."""
        self.gates[-1].set()
        await self.settled(len(self.delays) + 1)

    async def close(self) -> None:
        for conn in self.conns:
            await conn.close()
        async with asyncio.timeout(TIMEOUT):
            await asyncio.gather(*self.tasks, return_exceptions=True)
        assert all(task.done() for task in self.tasks)


@pytest.fixture(autouse=True)
def fresh(caplog: pytest.LogCaptureFixture) -> None:
    plan_module._LOGGED.clear()
    caplog.set_level(logging.DEBUG)


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    fake = FakeHA()
    await fake.start()
    fake.results[PLAN_COMMAND] = lambda _d: {"value": EXAMPLE}
    fake.results[SHARED_COMMAND] = lambda _d: {"value": None}
    r = Rig(fake, tmp_path)
    yield r
    await r.close()
    await fake.stop()


async def test_sends_get_with_the_key(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    (command,) = rig.plan_commands()
    assert command == {"id": command["id"], "type": "frontend/get_user_data",
                       "key": "homescape-plan"}
    assert (PLAN_COMMAND, PLAN_KEY) == ("frontend/get_user_data", "homescape-plan")
    assert rig.delays == [PLAN_SECONDS]
    assert rig.sink.plans == [parse_plan(EXAMPLE)]
    assert rig.sink.plans[0] is not None
    assert rig.shared_commands() == []  # the user's own plan wins: the shared one is not asked for


async def test_a_plan_shared_after_a_read_without_one_is_read_within_a_minute(rig: Rig) -> None:
    rig.fake.results[PLAN_COMMAND] = lambda _d: {"value": None}
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    await rig.again()
    rig.fake.results[SHARED_COMMAND] = lambda _d: {"value": EXAMPLE}
    await rig.again()
    assert rig.sink.plans == [None, parse_plan(EXAMPLE)]
    assert rig.delays == [PLAN_RETRY_SECONDS, PLAN_RETRY_SECONDS, PLAN_SECONDS]


async def test_null_value_is_no_plan(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    rig.fake.results[PLAN_COMMAND] = lambda _d: {"value": None}
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    await rig.again()
    assert len(rig.plan_commands()) == len(rig.shared_commands()) == 2
    assert rig.sink.plans == [None]
    assert [r.getMessage() for r in caplog.records] == [
        "plan: none saved for this user and none shared",
    ]


async def test_without_an_own_plan_the_shared_one_is_read(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fake.results[PLAN_COMMAND] = lambda _d: {"value": None}
    rig.fake.results[SHARED_COMMAND] = lambda _d: {"value": {**EXAMPLE, "owner": "abc"}}
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    (command,) = rig.shared_commands()
    assert command == {"id": command["id"], "type": "frontend/get_system_data",
                       "key": "homescape-shared-plan"}
    assert (SHARED_COMMAND, SHARED_KEY) == ("frontend/get_system_data", "homescape-shared-plan")
    assert rig.sink.plans == [parse_plan(EXAMPLE)] and rig.sink.plans[0] is not None
    assert caplog.records == [] and rig.delays == [PLAN_SECONDS]
    rig.fake.results[SHARED_COMMAND] = lambda _d: {"value": None}
    await rig.again()  # sharing was turned off
    assert rig.sink.plans == [parse_plan(EXAMPLE), None]
    assert rig.delays == [PLAN_SECONDS, PLAN_RETRY_SECONDS]


async def test_a_refused_own_plan_is_not_replaced_by_the_shared_one(rig: Rig) -> None:
    rig.fake.results[PLAN_COMMAND] = lambda _d: {"value": changed(v=2)}
    rig.fake.results[SHARED_COMMAND] = lambda _d: {"value": EXAMPLE}
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    assert rig.sink.plans == [None] and rig.shared_commands() == []
    assert rig.delays == [PLAN_RETRY_SECONDS]  # no plan the panel can read, as with none at all


@pytest.mark.parametrize(
    ("code", "plans", "line"),
    [
        ("unknown_command", [None], "none saved for this user and none shared"),
        ("unknown_error", [], "request refused: unknown_error"),
    ],
)
async def test_a_refused_shared_read(
    rig: Rig, caplog: pytest.LogCaptureFixture,
    code: str, plans: list[None], line: str,
) -> None:
    """A Home Assistant without the shared storage has nothing shared; another refusal is a
    read that failed, not "no plan"."""
    rig.fake.results[PLAN_COMMAND] = lambda _d: {"value": None}
    rig.fake.reject = lambda d: (code, "Kitchen") if d["type"] == SHARED_COMMAND else None
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    assert (rig.sink.plans, rig.delays) == (plans, [PLAN_RETRY_SECONDS])
    assert [r.getMessage() for r in caplog.records] == [f"plan: {line}"]


async def test_command_error_keeps_the_plan(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    rig.fake.reject = lambda d: ("not_found", "No such key Kitchen") if (
        d["type"] == PLAN_COMMAND
    ) else None
    await rig.again()
    await rig.again()
    assert len(rig.plan_commands()) == 3
    assert rig.sink.plans == [parse_plan(EXAMPLE)]
    assert [r.getMessage() for r in caplog.records] == ["plan: request refused: not_found"]
    assert rig.delays == [PLAN_SECONDS, PLAN_RETRY_SECONDS, PLAN_RETRY_SECONDS]
    assert "Kitchen" not in caplog.text


async def test_a_first_read_that_fails_is_tried_again_soon(rig: Rig) -> None:
    rig.fake.reject = lambda d: ("unknown_error", "busy") if d["type"] == PLAN_COMMAND else None
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    assert (rig.delays, rig.sink.plans) == ([PLAN_RETRY_SECONDS], [])
    assert rig.fetcher.data_age() is None and PLAN_RETRY_SECONDS < PLAN_SECONDS
    rig.fake.reject = None
    await rig.again()
    assert rig.delays == [PLAN_RETRY_SECONDS, PLAN_SECONDS]
    assert rig.sink.plans == [parse_plan(EXAMPLE)]


async def test_a_malformed_result_keeps_the_plan(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    for result in (None, {"data": EXAMPLE}, [EXAMPLE]):
        rig.fake.results[PLAN_COMMAND] = lambda _d, result=result: result
        await rig.again()
    assert rig.sink.plans == [parse_plan(EXAMPLE)]
    assert [r.getMessage() for r in caplog.records] == ["plan: result malformed"]
    assert rig.delays == [PLAN_SECONDS, *[PLAN_RETRY_SECONDS] * 3]


async def test_a_timeout_keeps_the_plan_and_the_session(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    rig.fake.silent = lambda d: d["type"] == PLAN_COMMAND
    rig.fetcher._timeout_factory = lambda _seconds: asyncio.timeout(0.01)
    await rig.again()
    rig.fake.silent = None
    rig.fake.results[PLAN_COMMAND] = lambda _d: {"value": None}
    await rig.again()
    assert rig.sink.plans == [parse_plan(EXAMPLE), None]
    assert [r.getMessage() for r in caplog.records] == [
        "plan: request timed out", "plan: none saved for this user and none shared",
    ]
    assert rig.delays == [PLAN_SECONDS, PLAN_RETRY_SECONDS, PLAN_RETRY_SECONDS]


async def test_disabled_sends_nothing(rig: Rig) -> None:
    await rig.start()
    for _ in range(20):
        await asyncio.sleep(0)
    assert rig.fake.commands[2:] == []  # after the two commands of the connection itself
    assert rig.plan_commands() == []
    rig.fetcher.set_enabled(True)
    await rig.settled(1)
    assert len(rig.plan_commands()) == 1
    rig.fetcher.set_enabled(True)  # no change, no fetch
    rig.fetcher.set_enabled(False)
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(rig.plan_commands()) == 1
    assert rig.delays == [PLAN_SECONDS]


async def test_never_writes(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    rig.fake.results[PLAN_COMMAND] = lambda _d: {"value": None}
    await rig.again()
    await rig.conns[0].close()
    conn = await rig.start()
    await rig.settled(3)
    assert conn is rig.conns[1]
    assert {c["type"] for c in rig.fake.commands} == {
        "supported_features", "auth/current_user", PLAN_COMMAND, SHARED_COMMAND,
    }
    for path in SRC.rglob("*"):
        if path.is_file() and path.suffix in (".py", ".qml"):
            text = path.read_text(encoding="utf8")
            assert "set_user_data" not in text and "set_system_data" not in text, path.name


async def test_sink_only_on_change(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    await rig.again()
    assert len(rig.plan_commands()) == 2
    assert rig.sink.plans == [parse_plan(EXAMPLE)]
    rig.fake.results[PLAN_COMMAND] = lambda _d: {"value": changed(updatedAt="later")}
    await rig.again()  # another time of writing, the same plan
    assert rig.sink.plans == [parse_plan(EXAMPLE)]
    rig.fake.results[PLAN_COMMAND] = lambda _d: {"value": changed(v=2)}
    await rig.again()
    assert rig.sink.plans == [parse_plan(EXAMPLE), None]


async def test_a_raising_sink_is_logged_by_type_and_does_not_end_the_session(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    def on_plan(_plan: Plan | None) -> None:
        raise ValueError("Kitchen")

    rig.sink.on_plan = on_plan  # type: ignore[method-assign]
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    await rig.again()
    assert len(rig.plan_commands()) == 2
    assert [r.getMessage() for r in caplog.records] == ["plan sink raised ValueError"]


async def test_the_age_counts_from_the_last_good_answer(rig: Rig) -> None:
    assert rig.fetcher.data_age() is None
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    rig.mono[0] = 130.0
    assert rig.fetcher.data_age() == 30.0
    rig.fake.reject = lambda d: ("unknown_error", "x") if d["type"] == PLAN_COMMAND else None
    await rig.again()
    assert rig.fetcher.data_age() == 30.0
