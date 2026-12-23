"""M3.10 HistoryFetcher and FakeHistory against tests/fakeha.py on 127.0.0.1.

No test waits on the wall clock: the clock is a list the test moves, the sleep is a fake that
records the delay and waits for the test to release it, and waits yield to the loop.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import pytest

import hapanel.engine.ha.history as history
from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.history import (
    HISTORY_COMMAND,
    HISTORY_SECONDS,
    HISTORY_TIMEOUT_SECONDS,
    FakeHistory,
    HistoryFetcher,
    HistoryPoint,
    HistoryRequest,
    HistorySeries,
    HistorySnapshot,
)

START = datetime(2026, 12, 20, 12, 5, 0, tzinfo=UTC)
DIR = HistoryRequest("sensor.dir", 24)
SPD = HistoryRequest("sensor.spd", 24)


def rows(value: str) -> Any:
    return lambda d: {
        eid: [{"s": value, "lu": 1000.0}, {"s": "unknown", "lu": 2000.0}]
        for eid in d["entity_ids"]
    }


class Sink:
    def __init__(self) -> None:
        self.snapshots: list[HistorySnapshot] = []

    def on_history(self, snapshot: HistorySnapshot) -> None:
        self.snapshots.append(snapshot)


@dataclass
class Rig:
    fake: FakeHA
    tmp_path: Path
    sink: Sink = field(default_factory=Sink)
    clock: list[datetime] = field(default_factory=lambda: [START])
    mono: list[float] = field(default_factory=lambda: [100.0])
    delays: list[float] = field(default_factory=list)
    gates: list[asyncio.Event] = field(default_factory=list)
    conns: list[HAConnection] = field(default_factory=list)
    tasks: list[asyncio.Task[None]] = field(default_factory=list)
    fetcher: HistoryFetcher = field(init=False)

    def __post_init__(self) -> None:
        async def sleep(delay: float) -> None:
            self.delays.append(delay)
            gate = asyncio.Event()
            self.gates.append(gate)
            await gate.wait()

        self.fetcher = HistoryFetcher(
            self.sink, lambda: self.clock[0], sleep, monotonic=lambda: self.mono[0]
        )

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

    def commands(self) -> list[dict[str, Any]]:
        return self.fake.of_type(HISTORY_COMMAND)

    async def until(self, count: int) -> None:
        async with asyncio.timeout(TIMEOUT):
            while len(self.commands()) < count:
                await asyncio.sleep(0)

    async def settled(self, sleeps: int) -> None:
        async with asyncio.timeout(TIMEOUT):
            while len(self.delays) < sleeps:
                await asyncio.sleep(0)

    async def idle(self) -> None:
        for _ in range(30):
            await asyncio.sleep(0)

    async def close(self) -> None:
        for conn in self.conns:
            await conn.close()
        async with asyncio.timeout(TIMEOUT):
            await asyncio.gather(*self.tasks, return_exceptions=True)
        assert all(task.done() for task in self.tasks)


@pytest.fixture(autouse=True)
def fresh(caplog: pytest.LogCaptureFixture) -> None:
    history._LOGGED.clear()
    caplog.set_level(logging.DEBUG)


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    fake = FakeHA()
    await fake.start()
    fake.results[HISTORY_COMMAND] = rows("180")
    r = Rig(fake, tmp_path)
    yield r
    await r.close()
    await fake.stop()


async def test_fetch_at_hand_off_with_exact_fields(rig: Rig) -> None:
    rig.fetcher.set_requests((DIR, SPD))
    await rig.start()
    await rig.settled(1)
    first, second = rig.commands()
    assert set(first) == {"id", "type", "start_time", "entity_ids", "minimal_response",
                          "no_attributes"}
    assert first["entity_ids"] == ["sensor.dir"]
    assert second["entity_ids"] == ["sensor.spd"]
    assert first["start_time"] == (START - timedelta(hours=24)).isoformat()
    assert first["minimal_response"] is True
    assert first["no_attributes"] is True
    (snapshot,) = rig.sink.snapshots
    expected = HistorySeries((HistoryPoint(1000.0, "180"), HistoryPoint(2000.0, None)), False)
    assert snapshot.get("sensor.dir", 24) == expected
    assert snapshot.get("sensor.spd", 24) == expected
    assert snapshot.get("sensor.other", 24) is None


async def test_refetch_every_900_seconds(rig: Rig) -> None:
    rig.fetcher.set_requests((DIR,))
    await rig.start()
    await rig.settled(1)
    assert rig.delays == [HISTORY_SECONDS] == [900.0]
    rig.clock[0] += timedelta(seconds=900)
    rig.gates[-1].set()
    await rig.settled(2)
    assert len(rig.commands()) == 2
    assert rig.commands()[1]["start_time"] == (
        START + timedelta(seconds=900) - timedelta(hours=24)).isoformat()
    assert rig.delays == [900.0, 900.0]


async def test_a_changed_set_fetches_again_and_drops_removed_series(rig: Rig) -> None:
    rig.fetcher.set_requests((DIR,))
    await rig.start()
    await rig.settled(1)
    rig.fetcher.set_requests((DIR,))  # equal: nothing happens
    await rig.idle()
    assert len(rig.commands()) == 1
    rig.fetcher.set_requests((SPD, HistoryRequest("sensor.dir", 48)))
    await rig.settled(2)
    assert [c["entity_ids"] for c in rig.commands()] == [
        ["sensor.dir"], ["sensor.spd"], ["sensor.dir"]]
    last = rig.sink.snapshots[-1]
    assert set(last.series) == {("sensor.spd", 24), ("sensor.dir", 48)}


async def test_nothing_is_sent_with_an_empty_set(rig: Rig) -> None:
    await rig.start()
    await rig.idle()
    assert rig.commands() == []
    assert rig.sink.snapshots == []
    rig.fetcher.set_requests((DIR,))
    await rig.until(1)
    rig.fetcher.set_requests(())
    await rig.idle()
    assert len(rig.commands()) == 1


class Counting:
    """A connection that records how many commands are in flight at once."""

    def __init__(self) -> None:
        self.active = 0
        self.peak = 0
        self.sent = 0

    async def send_command(self, _kind: str, **_fields: Any) -> Any:
        self.sent += 1
        self.active += 1
        self.peak = max(self.peak, self.active)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        self.active -= 1
        return {}


async def test_one_command_is_outstanding_at_a_time() -> None:
    fetcher = HistoryFetcher(Sink(), lambda: START)
    fetcher.set_requests((DIR, SPD, HistoryRequest("sensor.other", 24)))
    conn = Counting()
    async with asyncio.timeout(TIMEOUT):
        await fetcher._fetch_all(conn)  # type: ignore[arg-type]  # noqa: SLF001
    assert conn.sent == 3
    assert conn.peak == 1


async def test_a_refused_command_keeps_the_last_series_and_logs_the_code_once(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fetcher.set_requests((DIR,))
    await rig.start()
    await rig.settled(1)
    rig.fake.reject = lambda _d: ("not_found", "SECRET-MESSAGE")
    for n in (2, 3):
        rig.gates[-1].set()
        await rig.settled(n)
    assert len(rig.sink.snapshots) == 1
    assert rig.sink.snapshots[0].get("sensor.dir", 24) is not None
    lines = [r.getMessage() for r in caplog.records if "history request refused" in r.getMessage()]
    assert lines == ["history: history request refused: not_found"]
    assert "SECRET-MESSAGE" not in caplog.text
    rig.fake.reject = None
    rig.fake.results[HISTORY_COMMAND] = rows("90")
    rig.gates[-1].set()
    await rig.settled(4)  # retried on the schedule
    assert len(rig.sink.snapshots) == 2


async def test_a_malformed_result_keeps_the_series_and_is_not_unknown(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fetcher.set_requests((DIR,))
    await rig.start()
    await rig.settled(1)
    rig.fake.results[HISTORY_COMMAND] = lambda _d: ["not", "a", "map"]
    for n in (2, 3):
        rig.gates[-1].set()
        await rig.settled(n)
    assert len(rig.sink.snapshots) == 1
    assert caplog.text.count("history result is not a map") == 1
    assert not rig.tasks[0].done()


async def test_a_request_that_never_answered_is_absent_not_empty(rig: Rig) -> None:
    rig.fake.reject = lambda d: (
        ("not_found", "x") if d.get("entity_ids") == ["sensor.spd"] else None
    )
    rig.fetcher.set_requests((DIR, SPD))
    await rig.start()
    await rig.settled(1)
    (snapshot,) = rig.sink.snapshots
    assert snapshot.get("sensor.spd", 24) is None
    assert snapshot.get("sensor.dir", 24) is not None
    rig.fake.reject = None
    rig.fake.results[HISTORY_COMMAND] = lambda _d: {}  # a map without the id: known empty
    rig.gates[-1].set()
    await rig.settled(2)
    assert rig.sink.snapshots[-1].get("sensor.spd", 24) == HistorySeries((), False)


async def test_the_same_result_publishes_nothing(rig: Rig) -> None:
    rig.fetcher.set_requests((DIR,))
    await rig.start()
    await rig.settled(1)
    rig.clock[0] += timedelta(seconds=900)
    rig.gates[-1].set()
    await rig.settled(2)
    assert len(rig.commands()) == 2
    assert len(rig.sink.snapshots) == 1


class Hanging:
    """A connection whose first command is never answered."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_command(self, kind: str, **_fields: Any) -> Any:
        self.sent.append(kind)
        if len(self.sent) == 1:
            await asyncio.Event().wait()
        return {}


async def test_an_unanswered_request_times_out_and_the_next_refresh_still_goes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    seconds: list[float] = []

    def factory(delay: float) -> AbstractAsyncContextManager[object]:
        seconds.append(delay)
        return asyncio.timeout(0 if len(seconds) == 1 else None)

    sink = Sink()
    fetcher = HistoryFetcher(sink, lambda: START, timeout_factory=factory)
    fetcher.set_requests((DIR,))
    conn = Hanging()
    async with asyncio.timeout(TIMEOUT):
        await fetcher._fetch_all(conn)  # type: ignore[arg-type]  # noqa: SLF001
        fetcher._publish()  # noqa: SLF001
        assert sink.snapshots == []
        await fetcher._fetch_all(conn)  # type: ignore[arg-type]  # noqa: SLF001
        fetcher._publish()  # noqa: SLF001
    assert conn.sent == [HISTORY_COMMAND, HISTORY_COMMAND]
    assert seconds == [HISTORY_TIMEOUT_SECONDS] * 2
    assert caplog.text.count("history request timed out") == 1
    assert len(sink.snapshots) == 1


async def test_a_sink_error_does_not_end_the_task(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    def boom(_snapshot: HistorySnapshot) -> None:
        raise ValueError("SECRET-TEXT")

    rig.sink.on_history = boom  # type: ignore[method-assign]
    rig.fetcher.set_requests((DIR,))
    await rig.start()
    await rig.settled(1)
    assert "history sink raised ValueError" in caplog.text
    assert "SECRET-TEXT" not in caplog.text
    assert not rig.tasks[0].done()


async def test_a_closed_connection_ends_the_task(rig: Rig) -> None:
    rig.fetcher.set_requests((DIR,))
    conn = await rig.start()
    await rig.settled(1)
    await conn.close()
    async with asyncio.timeout(TIMEOUT):
        await asyncio.gather(rig.tasks[0], return_exceptions=True)
    assert rig.tasks[0].done()
    assert rig.tasks[0].exception() is None


FIXTURE = {
    "sensor.dir": [{"s": "90", "lu": 5000.0}, {"s": "100", "lu": 6000.0}],
    "sensor.spd": [{"s": "3", "lu": 5500.0}, {"s": "unavailable", "lu": 6000.0}],
    "sensor.unused": [{"s": "x", "lu": 1.0}],
}


def _fake_series(now: datetime) -> HistorySnapshot:
    sink = Sink()
    fake = FakeHistory(FIXTURE, sink, lambda: now)
    fake.set_requests((DIR, SPD))
    fake.fetch()
    fake.fetch()  # the same fixture: nothing new is published
    (snapshot,) = sink.snapshots
    return snapshot


def test_fake_history_gives_the_same_series_for_two_dates() -> None:
    a = _fake_series(datetime(2026, 1, 3, 4, 5, tzinfo=UTC))
    b = _fake_series(datetime(2030, 7, 9, 23, 59, tzinfo=UTC))
    for snap, now in ((a, datetime(2026, 1, 3, 4, 5, tzinfo=UTC)),
                      (b, datetime(2030, 7, 9, 23, 59, tzinfo=UTC))):
        direction = snap.get("sensor.dir", 24)
        assert direction is not None
        assert direction.points[-1].t == now.timestamp()  # the newest entry falls at now
        assert direction.points[0].t == now.timestamp() - 1000.0
        assert {k[0] for k in snap.series} == {"sensor.dir", "sensor.spd"}
    shape = [[(p.t - max(q.t for q in s.points), p.state) for p in s.points]
             for s in (a.series[("sensor.dir", 24)], a.series[("sensor.spd", 24)])]
    other = [[(p.t - max(q.t for q in s.points), p.state) for p in s.points]
             for s in (b.series[("sensor.dir", 24)], b.series[("sensor.spd", 24)])]
    assert shape == other


async def test_fake_history_run_uses_the_900_second_schedule() -> None:
    delays: list[float] = []

    async def sleep(delay: float) -> None:
        delays.append(delay)
        if len(delays) == 2:
            raise asyncio.CancelledError

    sink = Sink()
    fake = FakeHistory(FIXTURE, sink, lambda: START, sleep)
    fake.set_requests((DIR,))
    with pytest.raises(asyncio.CancelledError):
        await fake.run()
    assert delays == [HISTORY_SECONDS, HISTORY_SECONDS]
    assert fake.fetches == 2
    assert len(sink.snapshots) == 1


async def test_the_age_of_the_data_grows_while_requests_are_refused(rig: Rig) -> None:
    rig.fetcher.set_requests((DIR, SPD))
    assert rig.fetcher.data_age([DIR.entity_id]) is None
    await rig.start()
    await rig.settled(1)
    assert rig.fetcher.data_age([DIR.entity_id]) == 0
    rig.fake.reject = lambda d: ("not_found", "x") if d["type"] == HISTORY_COMMAND else None
    rig.mono[0] += 3600
    rig.clock[0] += timedelta(hours=9)  # a step of the wall clock does not count
    rig.gates[-1].set()
    await rig.settled(2)
    assert rig.fetcher.data_age([DIR.entity_id]) == 3600


async def test_one_failing_request_does_not_age_the_others(rig: Rig) -> None:
    rig.fetcher.set_requests((DIR, SPD))
    await rig.start()
    await rig.settled(1)
    rig.fake.reject = lambda d: (
        ("not_found", "x")
        if d["type"] == HISTORY_COMMAND and DIR.entity_id in d["entity_ids"] else None
    )
    rig.mono[0] += 3600
    rig.gates[-1].set()
    await rig.settled(2)
    assert rig.fetcher.data_age([SPD.entity_id]) == 0
    assert rig.fetcher.data_age([DIR.entity_id, SPD.entity_id]) == 3600
