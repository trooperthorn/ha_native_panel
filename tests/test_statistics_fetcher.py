"""E18 part 2: StatisticsFetcher over the live WebSocket against tests/fakeha.py (M3.8).

No test waits on the wall clock: the wall clock is a list the test moves, the sleep is a fake
that records the delay and waits for the test to release it, and waits yield to the loop.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import pytest

import hapanel.engine.ha.history as history
from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.engine.config import Config
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.history import (
    FAST_SECONDS,
    STATISTICS_COMMAND,
    FakeStatistics,
    StatisticsFetcher,
    StatRequest,
    next_fetch_delay,
)
from hapanel.engine.ha.session import EntitySession
from hapanel.engine.ha.startup import StartupSequence
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.ha.templates import TemplateSession
from hapanel.engine.importer.model import Dashboard
from hapanel.engine.present.charts import StatPoint

START = datetime(2026, 12, 20, 12, 5, 0, tzinfo=UTC)
SENTINEL = "sensor.not_in_the_model"
CONFIG_RESULT = {"state": "RUNNING", "time_zone": "UTC", "version": "2026.12.0",
                 "unit_system": {"length": "km", "temperature": "degC"}}


def dashboard(*cards: dict[str, Any]) -> dict[str, Any]:
    return {"views": [{"path": "home", "type": "sections", "sections": [{"cards": list(cards)}]}]}


HOURLY = dashboard(
    {"type": "statistics-graph", "entities": ["sensor.power"], "days_to_show": 2},
    {"type": "tile", "entity": SENTINEL},
)
FAST = dashboard(
    {"type": "statistics-graph", "entities": ["sensor.power"], "period": "5minute",
     "days_to_show": 1},
)


def rows(*values: float) -> list[dict[str, Any]]:
    return [{"start": 1_000_000 + i * 3_600_000, "mean": v, "min": v, "max": v}
            for i, v in enumerate(values)]


class Sink:
    def __init__(self) -> None:
        self.snapshots: list[Mapping[tuple[str, str], tuple[StatPoint, ...]]] = []

    def on_statistics(self, snapshot: Mapping[tuple[str, str], tuple[StatPoint, ...]]) -> None:
        self.snapshots.append(snapshot)

    def on_model(self, _model: Dashboard, _hash: str) -> None:
        pass


class Changes:
    def on_changes(self, changes: list[Change]) -> None:
        pass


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
    fetcher: StatisticsFetcher = field(init=False)
    entities: EntitySession = field(init=False)

    def __post_init__(self) -> None:
        async def sleep(delay: float) -> None:
            self.delays.append(delay)
            gate = asyncio.Event()
            self.gates.append(gate)
            await gate.wait()

        self.fetcher = StatisticsFetcher(
            self.sink, lambda: self.clock[0], sleep, monotonic=lambda: self.mono[0]
        )
        self.entities = EntitySession(EntityStore(), Changes())

    def sequence(self) -> StartupSequence:
        return StartupSequence(
            Config(), self.entities, TemplateSession(), self.sink,
            model_path=self.tmp_path / "model.json", statistics=self.fetcher,
        )

    async def start(self, seq: StartupSequence | None = None) -> HAConnection:
        seq = seq or self.sequence()
        self.fake.connected.clear()
        conn = HAConnection(
            self.fake.url, TOKEN, AuthLatch(self.tmp_path / "latch.json"),
            aiohttp.ClientSession, lambda: START,
        )
        await conn.connect()
        self.conns.append(conn)
        self.tasks.append(asyncio.create_task(seq.on_connected(conn)))
        return conn

    def stat_commands(self) -> list[dict[str, Any]]:
        return self.fake.of_type(STATISTICS_COMMAND)

    async def settled(self, sleeps: int) -> None:
        async with asyncio.timeout(TIMEOUT):
            while len(self.delays) < sleeps:
                await asyncio.sleep(0)

    async def close(self) -> None:
        for conn in self.conns:
            await conn.close()
        async with asyncio.timeout(TIMEOUT):
            await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.entities.close()


@pytest.fixture(autouse=True)
def fresh(caplog: pytest.LogCaptureFixture) -> None:
    history._LOGGED.clear()
    caplog.set_level(logging.DEBUG)


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    fake = FakeHA()
    await fake.start()
    fake.results["get_config"] = lambda _d: dict(CONFIG_RESULT)
    fake.results["lovelace/config"] = lambda _d: HOURLY
    fake.results["get_states"] = lambda _d: []
    fake.results[STATISTICS_COMMAND] = lambda d: {
        sid: rows(1.0, 2.0) for sid in d["statistic_ids"]
    }
    r = Rig(fake, tmp_path)
    yield r
    await r.close()
    await fake.stop()


def test_next_fetch_delay_is_the_next_twenty_past() -> None:
    assert next_fetch_delay(datetime(2026, 12, 20, 12, 5, tzinfo=UTC)) == 15 * 60
    assert next_fetch_delay(datetime(2026, 12, 20, 12, 20, tzinfo=UTC)) == 3600
    assert next_fetch_delay(datetime(2026, 12, 20, 12, 59, 30, tzinfo=UTC)) == 20 * 60 + 30
    with pytest.raises(ValueError):
        next_fetch_delay(datetime(2026, 12, 20, 12, 5))


async def test_command_shape_and_only_model_ids(rig: Rig) -> None:
    await rig.start()
    await rig.settled(1)
    (cmd,) = rig.stat_commands()
    assert set(cmd) == {"id", "type", "start_time", "statistic_ids", "period", "types"}
    assert cmd["statistic_ids"] == ["sensor.power"]
    assert cmd["period"] == "hour"
    assert cmd["types"] == list(history.STAT_TYPES)
    assert cmd["start_time"] == (START - timedelta(hours=49)).isoformat()
    assert SENTINEL not in str(cmd)


async def test_first_fetch_comes_after_the_hand_off_and_publishes(rig: Rig) -> None:
    await rig.start()
    await rig.settled(1)
    types = [c["type"] for c in rig.fake.commands]
    assert types.index(STATISTICS_COMMAND) > types.index("lovelace/config")
    (snapshot,) = rig.sink.snapshots
    assert snapshot[("sensor.power", "mean")] == (StatPoint(1000.0, 1.0), StatPoint(4600.0, 2.0))


async def test_next_fetch_at_twenty_past_and_unchanged_result_is_not_published(rig: Rig) -> None:
    await rig.start()
    await rig.settled(1)
    assert rig.delays == [15 * 60]
    rig.clock[0] = START + timedelta(seconds=15 * 60)
    rig.gates[-1].set()
    await rig.settled(2)
    assert len(rig.stat_commands()) == 2
    assert rig.delays == [15 * 60, 3600]
    assert len(rig.sink.snapshots) == 1  # same data, nothing new for the sink
    rig.fake.results[STATISTICS_COMMAND] = lambda d: {
        sid: rows(5.0) for sid in d["statistic_ids"]
    }
    rig.clock[0] += timedelta(hours=1)
    rig.gates[-1].set()
    await rig.settled(3)
    assert len(rig.sink.snapshots) == 2


async def test_five_minute_period_fetches_every_300_seconds(rig: Rig) -> None:
    rig.fake.results["lovelace/config"] = lambda _d: FAST
    await rig.start()
    await rig.settled(1)
    assert rig.stat_commands()[0]["period"] == "5minute"
    for n in (2, 3):
        rig.gates[-1].set()
        await rig.settled(n)
    assert rig.delays == [FAST_SECONDS] * 3
    assert len(rig.stat_commands()) == 3


async def test_a_changed_request_set_fetches_again(rig: Rig) -> None:
    await rig.start()
    await rig.settled(1)
    rig.fetcher.set_requests(rig.fetcher._requests)  # same set: no new fetch
    await asyncio.sleep(0)
    assert len(rig.stat_commands()) == 1
    rig.fetcher.set_requests((StatRequest(("sensor.other",), "day", ("mean",), 3),))
    await rig.settled(2)
    assert rig.stat_commands()[1]["statistic_ids"] == ["sensor.other"]
    assert rig.stat_commands()[1]["period"] == "day"


async def test_a_refused_command_keeps_the_series_and_logs_the_code_once(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.start()
    await rig.settled(1)
    rig.fake.reject = lambda d: (
        ("unknown_error", "SECRET-MESSAGE") if d["type"] == STATISTICS_COMMAND else None
    )
    for n in (2, 3):
        rig.gates[-1].set()
        await rig.settled(n)
    assert len(rig.stat_commands()) == 3
    assert len(rig.sink.snapshots) == 1  # the last series stays, nothing published
    lines = [
        r.getMessage() for r in caplog.records if "statistics request refused" in r.getMessage()
    ]
    assert lines == ["history: statistics request refused: unknown_error"]
    assert "SECRET-MESSAGE" not in caplog.text
    rig.fake.reject = None
    rig.gates[-1].set()
    await rig.settled(4)
    assert len(rig.stat_commands()) == 4


async def test_a_malformed_result_is_logged_once_and_keeps_the_series(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.start()
    await rig.settled(1)
    rig.fake.results[STATISTICS_COMMAND] = lambda _d: ["not", "a", "map"]
    for n in (2, 3):
        rig.gates[-1].set()
        await rig.settled(n)
    assert len(rig.sink.snapshots) == 1
    messages = [r.getMessage() for r in caplog.records]
    assert messages.count("history: statistics result malformed") == 1
    assert not rig.tasks[0].done()  # the session goes on


async def test_a_reconnect_fetches_again(rig: Rig) -> None:
    seq = rig.sequence()
    conn = await rig.start(seq)
    await rig.settled(1)
    await conn.close()
    async with asyncio.timeout(TIMEOUT):
        await asyncio.gather(rig.tasks[0], return_exceptions=True)
    await rig.start(seq)
    await rig.fake.wait_command(lambda: len(rig.stat_commands()) >= 2)
    await rig.settled(2)
    assert len(rig.stat_commands()) == 2


async def test_one_command_at_a_time(rig: Rig) -> None:
    rig.fake.results["lovelace/config"] = lambda _d: dashboard(
        {"type": "statistics-graph", "entities": ["sensor.a"], "period": "day"},
        {"type": "statistics-graph", "entities": ["sensor.b"], "period": "hour"},
    )
    await rig.start()
    await rig.settled(1)
    assert sorted(c["statistic_ids"][0] for c in rig.stat_commands()) == ["sensor.a", "sensor.b"]
    assert len({c["id"] for c in rig.stat_commands()}) == 2


async def test_the_sequence_without_a_fetcher_sends_no_recorder_command(rig: Rig) -> None:
    seq = StartupSequence(
        Config(), rig.entities, TemplateSession(), rig.sink,
        model_path=rig.tmp_path / "model.json",
    )
    await rig.start(seq)
    def seen() -> list[str]:
        return [c["type"] for c in rig.fake.commands]

    await rig.fake.wait_command(lambda: "lovelace/config" in seen())
    await rig.fake.wait_command(lambda: "subscribe_entities" in seen())
    assert rig.stat_commands() == []
    assert not [c for c in rig.fake.commands if c["type"].startswith("recorder/")]



async def test_a_request_ha_never_answers_times_out_and_the_rest_still_go(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Silent:
        def __init__(self) -> None:
            self.sent: list[list[str]] = []

        async def send_command(self, _kind: str, **fields: Any) -> Any:
            self.sent.append(list(fields["statistic_ids"]))
            await asyncio.Event().wait()  # never answered

    sink = Sink()
    fetcher = StatisticsFetcher(sink, lambda: START, timeout_factory=lambda _s: asyncio.timeout(0))
    fetcher.set_requests((
        StatRequest(("sensor.a",), "hour", ("mean",), 1),
        StatRequest(("sensor.b",), "day", ("mean",), 1),
    ))
    conn = Silent()
    async with asyncio.timeout(TIMEOUT):
        await fetcher._fetch_all(conn)  # type: ignore[arg-type]  # noqa: SLF001
    assert conn.sent == [["sensor.a"], ["sensor.b"]]
    assert caplog.text.count("statistics request timed out") == 1


def test_fake_statistics_move_their_newest_entry_to_the_current_hour() -> None:
    sink = Sink()
    old = datetime(2020, 1, 1, 5, tzinfo=UTC).timestamp() * 1000.0
    data = {"sensor.a": [
        {"start": old - 3_600_000.0, "mean": 1.0}, {"start": old, "mean": 2.0}, "junk",
    ]}
    now = datetime(2031, 6, 1, 14, 37, 12, tzinfo=UTC)
    fake = FakeStatistics(data, sink, lambda: now)
    fake.set_requests((StatRequest(("sensor.a",), "hour", ("mean",), 1),))
    fake.fetch()
    points = sink.snapshots[-1][("sensor.a", "mean")]
    hour = datetime(2031, 6, 1, 14, tzinfo=UTC).timestamp()
    assert [(p.t, p.value) for p in points] == [(hour - 3600.0, 1.0), (hour, 2.0)]
    assert data["sensor.a"][1] == {"start": old, "mean": 2.0}  # the fixture is not changed


async def test_the_age_of_the_data_is_known_per_card_and_grows_while_refused(rig: Rig) -> None:
    seq = rig.sequence()
    await rig.start(seq)
    await rig.settled(1)
    assert rig.fetcher.data_age(["sensor.power"]) == 0
    assert rig.fetcher.data_age([SENTINEL]) is None
    rig.fake.reject = lambda d: ("unknown_error", "x") if d["type"] == STATISTICS_COMMAND else None
    for n in (2, 3):
        rig.mono[0] += 3600
        rig.gates[-1].set()
        await rig.settled(n)
    assert rig.fetcher.data_age(["sensor.power"]) == 7200
    rig.clock[0] += timedelta(hours=5)  # the wall clock steps (no real-time clock on the Pi)
    assert rig.fetcher.data_age(["sensor.power"]) == 7200
    rig.fake.reject = None
    rig.gates[-1].set()
    await rig.settled(4)  # the same series again: nothing published, but confirmed
    assert len(rig.sink.snapshots) == 1
    assert rig.fetcher.data_age(["sensor.power"]) == 0
