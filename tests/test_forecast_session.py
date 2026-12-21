"""E19 ForecastSession over the live WebSocket against tests/fakeha.py (M3.11).

No test waits on the wall clock: the clock is a list the test moves, the sleep is a fake that
records the delay and waits for the test to release it, the subscribe timeout is a factory the
test fires itself, and waits yield to the loop. The timeout only guards against a hang.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import pytest

import hapanel.engine.ha.forecast as fc
from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.forecast import (
    FORECAST_RENEW_SECONDS,
    FORECAST_TIMEOUT_SECONDS,
    RETRY_SECONDS,
    EntityForecast,
    ForecastEntry,
    ForecastSession,
    ForecastSnapshot,
)

SUBSCRIBE = "weather/subscribe_forecast"
UNSUBSCRIBE = "unsubscribe_events"
START = datetime(2026, 12, 20, 12, 5, 0, tzinfo=UTC)
HOME = "weather.home"
WORK = "weather.work"


def payload(kind: str = "hourly", temperature: float = 5.0) -> dict[str, Any]:
    return {"type": kind, "forecast": [
        {"datetime": "2026-12-20T13:00:00+00:00", "condition": "sunny",
         "temperature": temperature}]}


def entries(temperature: float = 5.0) -> tuple[ForecastEntry, ...]:
    return (ForecastEntry("2026-12-20T13:00:00+00:00", "sunny", temperature),)


class Sink:
    def __init__(self) -> None:
        self.snapshots: list[ForecastSnapshot] = []

    def on_forecast(self, snapshot: ForecastSnapshot) -> None:
        self.snapshots.append(snapshot)


class Timeouts:
    """A timeout factory that never fires by itself; the test fires one with `fire`."""

    def __init__(self) -> None:
        self.seconds: list[float] = []
        self.cms: list[Any] = []

    def __call__(self, seconds: float) -> Any:
        self.seconds.append(seconds)
        cm = asyncio.timeout(None)
        self.cms.append(cm)
        return cm

    def fire(self, index: int) -> None:
        self.cms[index].reschedule(asyncio.get_running_loop().time())


@dataclass
class Rig:
    fake: FakeHA
    tmp_path: Path
    sink: Sink = field(default_factory=Sink)
    clock: list[datetime] = field(default_factory=lambda: [START])
    delays: list[float] = field(default_factory=list)
    gates: list[asyncio.Event] = field(default_factory=list)
    timeouts: Timeouts = field(default_factory=Timeouts)
    features: dict[str, int | None] = field(default_factory=dict)
    sessions: list[aiohttp.ClientSession] = field(default_factory=list)
    conns: list[HAConnection] = field(default_factory=list)
    tasks: list[asyncio.Task[None]] = field(default_factory=list)
    session: ForecastSession = field(init=False)

    def __post_init__(self) -> None:
        async def sleep(delay: float) -> None:
            self.delays.append(delay)
            gate = asyncio.Event()
            self.gates.append(gate)
            await gate.wait()

        self.session = ForecastSession(
            self.sink, lambda: self.clock[0], sleep, self.timeouts,
            lambda entity: self.features.get(entity),
        )

    def _client(self) -> aiohttp.ClientSession:
        client = aiohttp.ClientSession()
        self.sessions.append(client)
        return client

    async def start(self) -> HAConnection:
        self.fake.connected.clear()
        conn = HAConnection(
            self.fake.url, TOKEN, AuthLatch(self.tmp_path / "latch.json"),
            self._client, lambda: START,
        )
        await conn.connect()
        self.conns.append(conn)
        self.tasks.append(asyncio.create_task(self.session.on_connected(conn)))
        return conn

    def subscribes(self) -> list[dict[str, Any]]:
        return self.fake.of_type(SUBSCRIBE)

    async def subscribed(self, count: int) -> None:
        await self.fake.wait_command(lambda: len(self.subscribes()) >= count)

    async def settled(self, sleeps: int) -> None:
        async with asyncio.timeout(TIMEOUT):
            while len(self.delays) < sleeps:
                await asyncio.sleep(0)

    async def heard(self, count: int) -> None:
        async with asyncio.timeout(TIMEOUT):
            while len(self.sink.snapshots) < count:
                await asyncio.sleep(0)

    async def push(self, index: int, event: dict[str, Any]) -> None:
        await self.fake.push(self.subscribes()[index]["id"], event)

    async def wake(self, sleeps: int) -> None:
        """Release the pending sleep and wait for the pass after it to finish."""
        self.gates[-1].set()
        await self.settled(sleeps)

    async def close(self) -> None:
        for conn in self.conns:
            await conn.close()
        async with asyncio.timeout(TIMEOUT):
            await asyncio.gather(*self.tasks, return_exceptions=True)
        assert all(task.done() for task in self.tasks)
        assert all(client.closed for client in self.sessions)


@pytest.fixture(autouse=True)
def fresh(caplog: pytest.LogCaptureFixture) -> None:
    fc._LOGGED.clear()
    caplog.set_level(logging.DEBUG)


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    fake = FakeHA()
    await fake.start()
    r = Rig(fake, tmp_path)
    yield r
    await r.close()
    await fake.stop()


async def test_exact_fields_and_nothing_sent_while_features_are_unknown(rig: Rig) -> None:
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    assert rig.subscribes() == []  # unknown: wait
    assert rig.sink.snapshots == []
    rig.features[HOME] = 2
    rig.session.refresh()
    await rig.settled(2)
    (only,) = rig.subscribes()
    assert set(only) == {"id", "type", "entity_id", "forecast_type"}
    assert (only["entity_id"], only["forecast_type"]) == (HOME, "hourly")
    assert rig.timeouts.seconds == [FORECAST_TIMEOUT_SECONDS]
    assert FORECAST_TIMEOUT_SECONDS == 60.0
    assert rig.delays[1] == FORECAST_RENEW_SECONDS == 10800.0


@pytest.mark.parametrize(
    ("features", "kind"),
    [(2, "hourly"), (7, "hourly"), (4, "twice_daily"), (5, "twice_daily"), (1, "daily")],
)
async def test_each_type_is_chosen(rig: Rig, features: int, kind: str) -> None:
    rig.features[HOME] = features
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    assert [c["forecast_type"] for c in rig.subscribes()] == [kind]
    await rig.push(0, payload(kind))
    await rig.heard(1)
    assert rig.sink.snapshots[-1] == ForecastSnapshot(
        (EntityForecast(HOME, kind, entries()),))


async def test_unsupported_sends_nothing_and_is_in_the_snapshot(rig: Rig) -> None:
    rig.features[HOME] = 0
    rig.features[WORK] = 1
    rig.session.set_entities((HOME, WORK))
    await rig.start()
    await rig.settled(1)
    assert [c["entity_id"] for c in rig.subscribes()] == [WORK]
    assert rig.sink.snapshots[-1] == ForecastSnapshot((), (), (HOME,))


async def test_an_unanswered_subscribe_times_out_and_the_next_entity_still_goes(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fake.silent = lambda d: d["type"] == SUBSCRIBE and d["entity_id"] == HOME
    rig.features[HOME] = rig.features[WORK] = 2
    rig.session.set_entities((HOME, WORK))
    await rig.start()
    await rig.subscribed(1)
    assert len(rig.timeouts.cms) == 1
    rig.timeouts.fire(0)
    await rig.subscribed(2)
    await rig.settled(1)
    assert [c["entity_id"] for c in rig.subscribes()] == [HOME, WORK]
    assert rig.sink.snapshots[-1].errors == (HOME,)
    assert [r.getMessage() for r in caplog.records].count("forecast: subscribe timed out") == 1
    assert rig.delays[0] == RETRY_SECONDS
    assert not rig.tasks[0].done()
    await rig.push(1, payload())
    await rig.heard(2)
    assert rig.sink.snapshots[-1].forecasts[0].entity_id == WORK


async def test_a_refused_subscribe_is_retried_after_300_s_and_not_before(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    refuse = [True]
    rig.fake.reject = lambda d: (
        ("invalid_entity_id", "SECRET-MESSAGE") if refuse[0] and d["type"] == SUBSCRIBE else None
    )
    rig.features[HOME] = 2
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    assert RETRY_SECONDS == 300.0
    assert rig.delays == [RETRY_SECONDS]
    assert rig.sink.snapshots[-1].errors == (HOME,)
    refuse[0] = False
    rig.clock[0] = START + timedelta(seconds=299)
    rig.session.refresh()  # an early wake does not retry
    await rig.settled(2)
    assert len(rig.subscribes()) == 1
    assert rig.delays[1] == pytest.approx(1.0)
    rig.clock[0] = START + timedelta(seconds=300)
    await rig.wake(3)
    assert len(rig.subscribes()) == 2
    await rig.push(1, payload())
    await rig.heard(2)
    assert rig.sink.snapshots[-1].errors == ()
    text = caplog.text
    assert text.count("forecast: request refused: invalid_entity_id") == 1
    assert "SECRET-MESSAGE" not in text
    assert HOME not in text


async def test_a_reconnect_subscribes_again_and_keeps_the_last_entries(rig: Rig) -> None:
    rig.features[HOME] = 2
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    first_id = rig.subscribes()[0]["id"]
    await rig.push(0, payload())
    await rig.heard(1)
    await rig.fake.drop()
    async with asyncio.timeout(TIMEOUT):
        await rig.tasks[0]
    await rig.start()
    await rig.subscribed(2)
    await rig.settled(2)
    assert rig.subscribes()[1]["id"] == first_id  # ids restart per connection
    assert all(s.forecasts for s in rig.sink.snapshots)
    assert not rig.tasks[1].done()


async def test_a_type_change_unsubscribes_first_and_drops_the_old_entries(rig: Rig) -> None:
    rig.features[HOME] = 4
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    old = rig.subscribes()[0]["id"]
    await rig.push(0, payload("twice_daily"))
    await rig.heard(1)
    rig.features[HOME] = 6  # hourly now supported
    rig.session.refresh()
    await rig.settled(2)
    assert [c["subscription"] for c in rig.fake.of_type(UNSUBSCRIBE)] == [old]
    assert [c["forecast_type"] for c in rig.subscribes()] == ["twice_daily", "hourly"]
    order = [c["type"] for c in rig.fake.commands if c["type"] in (SUBSCRIBE, UNSUBSCRIBE)]
    assert order == [SUBSCRIBE, UNSUBSCRIBE, SUBSCRIBE]
    assert rig.sink.snapshots[-1].forecasts == ()
    await rig.fake.push(old, payload("twice_daily"))  # late, dropped
    await rig.push(1, payload("hourly", 9.0))
    await rig.heard(len(rig.sink.snapshots) + 1)
    assert rig.sink.snapshots[-1].forecasts == (EntityForecast(HOME, "hourly", entries(9.0)),)


async def test_an_unavailable_entity_keeps_its_last_known_type(rig: Rig) -> None:
    rig.features[HOME] = 2
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    await rig.push(0, payload())
    await rig.heard(1)
    rig.features[HOME] = None  # unavailable: attributes gone
    rig.session.refresh()
    await rig.settled(2)
    assert len(rig.subscribes()) == 1
    assert rig.fake.of_type(UNSUBSCRIBE) == []
    assert rig.sink.snapshots[-1].forecasts[0].forecast_type == "hourly"


async def test_null_and_malformed_payloads_keep_the_last_good_entries(rig: Rig) -> None:
    rig.features[HOME] = 2
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    await rig.push(0, payload())
    await rig.heard(1)
    good = rig.sink.snapshots[-1].forecasts
    for bad in (
        {"type": "hourly", "forecast": None},
        {"type": "hourly", "forecast": [{"datetime": "nope"}]},
        {"type": "daily", "forecast": []},
        "text",
    ):
        count = len(rig.sink.snapshots)
        await rig.push(0, bad)  # type: ignore[arg-type]
        await rig.heard(count + 1)
        assert rig.sink.snapshots[-1].forecasts == good
        assert rig.sink.snapshots[-1].errors == (HOME,)
        await rig.push(0, payload())  # a good one clears the error
        await rig.heard(len(rig.sink.snapshots) + 1)
        assert rig.sink.snapshots[-1].errors == ()


async def test_a_silent_subscription_is_renewed_after_three_hours(rig: Rig) -> None:
    rig.features[HOME] = 2
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    first = rig.subscribes()[0]["id"]
    await rig.push(0, payload())
    await rig.heard(1)
    rig.clock[0] = START + timedelta(seconds=FORECAST_RENEW_SECONDS - 1)
    await rig.wake(2)
    assert len(rig.subscribes()) == 1
    rig.clock[0] = START + timedelta(seconds=FORECAST_RENEW_SECONDS)
    await rig.wake(3)
    assert [c["subscription"] for c in rig.fake.of_type(UNSUBSCRIBE)] == [first]
    assert len(rig.subscribes()) == 2
    await rig.fake.push(first, payload("hourly", 1.0))  # the old one is ignored
    await rig.push(1, payload("hourly", 2.0))
    await rig.heard(2)
    assert rig.sink.snapshots[-1].forecasts[0].entries == entries(2.0)


async def test_a_payload_postpones_the_renewal(rig: Rig) -> None:
    rig.features[HOME] = 2
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    rig.clock[0] = START + timedelta(seconds=FORECAST_RENEW_SECONDS - 10)
    await rig.push(0, payload())
    await rig.heard(1)
    rig.clock[0] = START + timedelta(seconds=FORECAST_RENEW_SECONDS)
    await rig.wake(2)
    assert len(rig.subscribes()) == 1


async def test_a_late_payload_of_a_dropped_subscription_is_ignored(rig: Rig) -> None:
    rig.features[HOME] = rig.features[WORK] = 2
    rig.session.set_entities((HOME, WORK))
    await rig.start()
    await rig.settled(1)
    home_id = rig.subscribes()[0]["id"]
    rig.session.set_entities((WORK,))
    await rig.settled(2)
    count = len(rig.sink.snapshots)
    await rig.fake.push(home_id, payload())
    await rig.push(1, payload())  # the marker: frames are handled in order
    await rig.heard(count + 1)
    assert [f.entity_id for f in rig.sink.snapshots[-1].forecasts] == [WORK]


async def test_a_raising_sink_is_logged_by_type_only_and_does_not_end_the_task(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    def boom(_snapshot: ForecastSnapshot) -> None:
        raise ValueError("SECRET-TEXT")

    rig.sink.on_forecast = boom  # type: ignore[method-assign]
    rig.features[HOME] = 2
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    await rig.push(0, payload())
    await rig.push(0, payload("hourly", 7.0))
    for _ in range(50):
        await asyncio.sleep(0)
    assert "forecast sink raised ValueError" in caplog.text
    assert "SECRET-TEXT" not in caplog.text
    assert not rig.tasks[0].done()


async def test_the_log_holds_no_id_token_or_value(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fake.reject = lambda d: ("Bad Code!", "MSG") if d["type"] == SUBSCRIBE else None
    rig.features[HOME] = 2
    rig.session.set_entities((HOME,))
    await rig.start()
    await rig.settled(1)
    assert "forecast: request refused: unknown" in caplog.text
    assert TOKEN not in caplog.text
    assert HOME not in caplog.text


def test_set_entities_is_bounded_and_deduplicated() -> None:
    session = ForecastSession(Sink())
    session.set_entities(tuple(f"weather.w{i % 20}" for i in range(40)))
    assert len(session._ids) == fc.MAX_FORECAST_ENTITIES  # noqa: SLF001
    assert len(set(session._ids)) == len(session._ids)  # noqa: SLF001


async def test_nothing_is_sent_without_entities(rig: Rig) -> None:
    await rig.start()
    for _ in range(30):
        await asyncio.sleep(0)
    assert rig.subscribes() == []
    assert rig.sink.snapshots == []
