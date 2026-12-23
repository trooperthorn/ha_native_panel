"""E18 EnergyPrefs part 2: EnergyFetcher over the live WebSocket against tests/fakeha.py (M3.9).

No test waits on the wall clock: the wall clock is a list the test moves, the sleep is a fake
that records the delay and waits for the test to release it, and waits yield to the loop.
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
from hapanel.engine.config import Config
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.history import (
    ENERGY_PREFS_COMMAND,
    ENERGY_TIMEOUT_SECONDS,
    STATISTICS_COMMAND,
    EnergyFetcher,
    EnergySnapshot,
)
from hapanel.engine.ha.session import EntitySession
from hapanel.engine.ha.startup import StartupSequence
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.ha.templates import TemplateSession
from hapanel.engine.importer.model import Dashboard
from hapanel.engine.present.charts import StatPoint

START = datetime(2026, 12, 20, 12, 5, 0, tzinfo=UTC)
CONFIG_RESULT = {"state": "RUNNING", "time_zone": "UTC", "version": "2026.12.0",
                 "unit_system": {"length": "km", "temperature": "degC"}}
PREFS = {"energy_sources": [
    {"type": "grid", "flow_from": [{"stat_energy_from": "sensor.grid_in"}],
     "flow_to": [{"stat_energy_to": "sensor.grid_out"}]},
    {"type": "solar", "stat_energy_from": "sensor.solar"},
    {"type": "gas", "stat_energy_from": "sensor.gas"},
]}
IDS = ["sensor.grid_in", "sensor.grid_out", "sensor.solar"]
DAY_START = datetime(2026, 12, 20, tzinfo=UTC)
WITH_CARD = {"views": [{"path": "home", "type": "sections", "sections": [
    {"cards": [{"type": "energy-usage-graph"}]}]}]}
NO_CARD = {"views": [{"path": "home", "type": "sections", "sections": [
    {"cards": [{"type": "tile", "entity": "light.kitchen"}]}]}]}


def stats(value: float) -> Any:
    return lambda d: {
        sid: [{"start": 1_000_000.0 + i * 3_600_000.0, "change": value + i}
              for i in range(2)]
        for sid in d["statistic_ids"]
    }


class Sink:
    def __init__(self) -> None:
        self.snapshots: list[EnergySnapshot] = []

    def on_energy(self, snapshot: EnergySnapshot) -> None:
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
    fetcher: EnergyFetcher = field(init=False)
    entities: EntitySession = field(init=False)

    def __post_init__(self) -> None:
        async def sleep(delay: float) -> None:
            self.delays.append(delay)
            gate = asyncio.Event()
            self.gates.append(gate)
            await gate.wait()

        self.fetcher = EnergyFetcher(
            self.sink, lambda: self.clock[0], sleep, monotonic=lambda: self.mono[0]
        )
        self.entities = EntitySession(EntityStore(), Changes())

    async def connect(self) -> HAConnection:
        self.fake.connected.clear()
        conn = HAConnection(
            self.fake.url, TOKEN, AuthLatch(self.tmp_path / "latch.json"),
            aiohttp.ClientSession, lambda: START,
        )
        await conn.connect()
        self.conns.append(conn)
        return conn

    async def start(self) -> HAConnection:
        """The fetcher alone on a live connection."""
        conn = await self.connect()
        self.tasks.append(asyncio.create_task(self.fetcher.on_connected(conn)))
        return conn

    async def start_sequence(self) -> HAConnection:
        seq = StartupSequence(
            Config(), self.entities, TemplateSession(), self.sink,
            model_path=self.tmp_path / "model.json", energy=self.fetcher,
        )
        conn = await self.connect()
        self.tasks.append(asyncio.create_task(seq.on_connected(conn)))
        return conn

    def energy_commands(self) -> list[dict[str, Any]]:
        return [c for c in self.fake.commands
                if c["type"] == ENERGY_PREFS_COMMAND or c["type"] == STATISTICS_COMMAND]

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
        assert all(task.done() for task in self.tasks)


@pytest.fixture(autouse=True)
def fresh(caplog: pytest.LogCaptureFixture) -> None:
    history._LOGGED.clear()
    caplog.set_level(logging.DEBUG)


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    fake = FakeHA()
    await fake.start()
    fake.results["get_config"] = lambda _d: dict(CONFIG_RESULT)
    fake.results["lovelace/config"] = lambda _d: WITH_CARD
    fake.results["get_states"] = lambda _d: []
    fake.results[ENERGY_PREFS_COMMAND] = lambda _d: PREFS
    fake.results[STATISTICS_COMMAND] = stats(1.0)
    r = Rig(fake, tmp_path)
    yield r
    await r.close()
    await fake.stop()


async def test_prefs_then_statistics_with_exact_fields(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    prefs_cmd, stat_cmd = rig.energy_commands()
    assert set(prefs_cmd) == {"id", "type"}
    assert set(stat_cmd) == {
        "id", "type", "start_time", "end_time", "statistic_ids", "period", "types", "units",
    }
    assert stat_cmd["start_time"] == DAY_START.isoformat()
    assert stat_cmd["end_time"] == (DAY_START + timedelta(days=1)).isoformat()
    assert stat_cmd["statistic_ids"] == IDS
    assert stat_cmd["period"] == "hour"
    assert stat_cmd["types"] == ["change"]
    assert stat_cmd["units"] == {"energy": "kWh"}
    assert prefs_cmd["id"] < stat_cmd["id"]
    (snapshot,) = rig.sink.snapshots
    assert snapshot.prefs.solar == ("sensor.solar",)
    assert snapshot.day_start == DAY_START
    assert snapshot.day_end == DAY_START + timedelta(days=1)
    assert snapshot.series[("sensor.solar", "change")] == (
        StatPoint(1000.0, 1.0), StatPoint(4600.0, 2.0))
    assert "sensor.gas" not in str(stat_cmd)


async def test_nothing_is_sent_until_enabled_and_enabling_fetches(rig: Rig) -> None:
    await rig.start()
    await rig.settled(0)
    for _ in range(20):
        await asyncio.sleep(0)
    assert rig.energy_commands() == []
    rig.fetcher.set_enabled(True)
    await rig.settled(1)
    assert len(rig.energy_commands()) == 2
    rig.fetcher.set_enabled(True)  # no change, no fetch
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(rig.energy_commands()) == 2
    rig.fetcher.set_enabled(False)
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(rig.energy_commands()) == 2
    rig.fetcher.set_enabled(True)
    async with asyncio.timeout(TIMEOUT):
        while len(rig.energy_commands()) < 4:
            await asyncio.sleep(0)


async def test_refetch_at_twenty_past_and_at_local_midnight(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    assert rig.delays == [15 * 60]  # 12:20
    rig.clock[0] = datetime(2026, 12, 20, 23, 50, tzinfo=UTC)
    rig.gates[-1].set()
    await rig.settled(2)
    assert len(rig.energy_commands()) == 4
    assert rig.delays[1] == 10 * 60  # midnight is before 00:20
    rig.clock[0] = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)
    rig.gates[-1].set()
    await rig.settled(3)
    last = rig.fake.of_type(STATISTICS_COMMAND)[-1]
    assert last["start_time"] == (DAY_START + timedelta(days=1)).isoformat()
    assert rig.delays[2] == 20 * 60  # 00:20
    assert len(rig.sink.snapshots) == 2  # the new day is a change even with equal values


async def test_the_sink_hears_only_changes(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    rig.clock[0] += timedelta(minutes=15)
    rig.gates[-1].set()
    await rig.settled(2)
    assert len(rig.energy_commands()) == 4
    assert len(rig.sink.snapshots) == 1
    rig.fake.results[STATISTICS_COMMAND] = stats(7.0)
    rig.gates[-1].set()
    await rig.settled(3)
    assert len(rig.sink.snapshots) == 2


async def test_not_found_and_other_codes_keep_the_session_and_log_once(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    code = {"value": "not_found"}
    rig.fake.reject = lambda d: (
        (code["value"], "SECRET-MESSAGE") if d["type"] == ENERGY_PREFS_COMMAND else None
    )
    for n in (2, 3):
        rig.gates[-1].set()
        await rig.settled(n)
    code["value"] = "unknown_error"
    rig.gates[-1].set()
    await rig.settled(4)
    rig.gates[-1].set()
    await rig.settled(5)
    assert len(rig.sink.snapshots) == 1  # the last snapshot stays
    lines = [r.getMessage() for r in caplog.records if "energy request refused" in r.getMessage()]
    assert lines == [
        "history: energy request refused: not_found",
        "history: energy request refused: unknown_error",
    ]
    assert "SECRET-MESSAGE" not in caplog.text
    assert not rig.tasks[0].done()
    rig.fake.reject = None
    rig.gates[-1].set()
    await rig.settled(6)
    assert len(rig.fake.of_type(STATISTICS_COMMAND)) == 2  # the first fetch and this one


async def test_a_refused_statistics_command_keeps_the_snapshot(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    rig.fake.reject = lambda d: ("not_found", "x") if d["type"] == STATISTICS_COMMAND else None
    rig.gates[-1].set()
    await rig.settled(2)
    assert len(rig.sink.snapshots) == 1
    assert not rig.tasks[0].done()


async def test_a_malformed_result_logs_one_word_once_and_keeps_the_snapshot(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    rig.fake.results[ENERGY_PREFS_COMMAND] = lambda _d: ["not", "a", "map"]
    for n in (2, 3):
        rig.gates[-1].set()
        await rig.settled(n)
    assert len(rig.sink.snapshots) == 1
    assert [r.getMessage() for r in caplog.records].count("history: energy result malformed") == 1
    assert not rig.tasks[0].done()


async def test_no_energy_in_the_prefs_sends_no_statistics_command(rig: Rig) -> None:
    rig.fake.results[ENERGY_PREFS_COMMAND] = lambda _d: {"energy_sources": []}
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    assert [c["type"] for c in rig.energy_commands()] == [ENERGY_PREFS_COMMAND]
    assert len(rig.sink.snapshots) == 1
    assert rig.sink.snapshots[0].series == {}


async def test_the_model_decides_whether_anything_is_sent(rig: Rig) -> None:
    rig.fake.results["lovelace/config"] = lambda _d: NO_CARD
    await rig.start_sequence()
    await rig.fake.wait_command(
        lambda: "subscribe_entities" in [c["type"] for c in rig.fake.commands]
    )
    for _ in range(50):
        await asyncio.sleep(0)
    assert rig.energy_commands() == []
    assert rig.sink.snapshots == []


async def test_the_sequence_hands_the_fetcher_the_model_card(rig: Rig) -> None:
    await rig.start_sequence()
    await rig.settled(1)
    types = [c["type"] for c in rig.fake.commands]
    assert types.index(ENERGY_PREFS_COMMAND) > types.index("lovelace/config")
    assert len(rig.fake.of_type(STATISTICS_COMMAND)) == 1
    assert len(rig.sink.snapshots) == 1


class Hanging:
    """A connection whose first command is never answered."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_command(self, kind: str, **_fields: Any) -> Any:
        self.sent.append(kind)
        if len(self.sent) == 1:
            await asyncio.Event().wait()
        return PREFS if kind == ENERGY_PREFS_COMMAND else {}


async def test_an_unanswered_request_times_out_and_the_next_refresh_still_goes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    seconds: list[float] = []

    def factory(delay: float) -> AbstractAsyncContextManager[object]:
        seconds.append(delay)
        return asyncio.timeout(0 if len(seconds) == 1 else None)

    sink = Sink()
    fetcher = EnergyFetcher(sink, lambda: START, timeout_factory=factory)
    conn = Hanging()
    async with asyncio.timeout(TIMEOUT):
        await fetcher._fetch(conn)  # type: ignore[arg-type]  # noqa: SLF001
        assert sink.snapshots == []
        await fetcher._fetch(conn)  # type: ignore[arg-type]  # noqa: SLF001
    assert conn.sent == [ENERGY_PREFS_COMMAND, ENERGY_PREFS_COMMAND, STATISTICS_COMMAND]
    assert seconds == [ENERGY_TIMEOUT_SECONDS] * 3
    assert caplog.text.count("energy request timed out") == 1
    assert len(sink.snapshots) == 1


async def test_a_closed_connection_ends_the_task(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    conn = await rig.start()
    await rig.settled(1)
    await conn.close()
    async with asyncio.timeout(TIMEOUT):
        await asyncio.gather(rig.tasks[0], return_exceptions=True)
    assert rig.tasks[0].done()
    assert rig.tasks[0].exception() is None


async def test_malformed_energy_sources_keep_the_snapshot(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    rig.fake.results[ENERGY_PREFS_COMMAND] = lambda _d: {"energy_sources": "text"}
    rig.gates[-1].set()
    await rig.settled(2)
    assert len(rig.sink.snapshots) == 1
    assert not rig.tasks[0].done()


async def test_a_sink_error_does_not_end_the_task(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    def boom(_snapshot: EnergySnapshot) -> None:
        raise ValueError("SECRET-TEXT")

    rig.sink.on_energy = boom  # type: ignore[method-assign]
    rig.fetcher.set_enabled(True)
    await rig.start()
    await rig.settled(1)
    assert "energy sink raised ValueError" in caplog.text
    assert "SECRET-TEXT" not in caplog.text
    assert not rig.tasks[0].done()


async def test_the_age_of_the_data_grows_while_requests_are_refused(rig: Rig) -> None:
    rig.fetcher.set_enabled(True)
    assert rig.fetcher.data_age() is None
    await rig.start()
    await rig.settled(1)
    assert rig.fetcher.data_age() == 0
    rig.fake.reject = lambda d: ("not_found", "x") if d["type"] == STATISTICS_COMMAND else None
    rig.mono[0] += 3600
    rig.clock[0] += timedelta(hours=9)  # a step of the wall clock does not count
    rig.gates[-1].set()
    await rig.settled(2)
    assert rig.fetcher.data_age() == 3600
