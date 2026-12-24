"""E19 CalendarSession over the live WebSocket against tests/fakeha.py (M3.9).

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

import hapanel.engine.ha.calendar as cal
from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.engine import clocktext
from hapanel.engine.config import Config
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.calendar import (
    CALENDAR_TIMEOUT_SECONDS,
    MAX_CALENDAR_EVENTS,
    CalendarEvent,
    CalendarSession,
    CalendarSnapshot,
)
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.session import EntitySession
from hapanel.engine.ha.startup import StartupSequence
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.ha.templates import TemplateSession
from hapanel.engine.importer.model import Dashboard
from tzfile import chicago

SUBSCRIBE = "calendar/event/subscribe"
UNSUBSCRIBE = "unsubscribe_events"
START = datetime(2026, 12, 20, 12, 5, 0, tzinfo=UTC)  # a Sunday
WEEK = (datetime(2026, 12, 20, tzinfo=UTC), datetime(2026, 12, 27, tzinfo=UTC))
NEXT_DAY = (datetime(2026, 12, 21, tzinfo=UTC), datetime(2026, 12, 28, tzinfo=UTC))
CONFIG_RESULT = {"state": "RUNNING", "time_zone": "UTC", "version": "2026.12.0",
                 "unit_system": {"length": "km", "temperature": "degC"}}


def dashboard(*cards: dict[str, Any]) -> dict[str, Any]:
    return {"views": [{"path": "home", "type": "sections", "sections": [{"cards": list(cards)}]}]}


def event(summary: str, start: str = "2026-12-21T09:00:00+00:00") -> dict[str, Any]:
    return {"start": start, "end": "2026-12-21T10:00:00+00:00", "summary": summary}


class Sink:
    def __init__(self) -> None:
        self.snapshots: list[CalendarSnapshot] = []

    def on_calendar(self, snapshot: CalendarSnapshot) -> None:
        self.snapshots.append(snapshot)

    def on_model(self, _model: Dashboard, _hash: str) -> None:
        pass


class Changes:
    def on_changes(self, changes: list[Change]) -> None:
        pass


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
    sessions: list[aiohttp.ClientSession] = field(default_factory=list)
    conns: list[HAConnection] = field(default_factory=list)
    tasks: list[asyncio.Task[None]] = field(default_factory=list)
    session: CalendarSession = field(init=False)
    entities: EntitySession = field(init=False)

    def __post_init__(self) -> None:
        async def sleep(delay: float) -> None:
            self.delays.append(delay)
            gate = asyncio.Event()
            self.gates.append(gate)
            await gate.wait()

        self.session = CalendarSession(
            self.sink, lambda: self.clock[0], sleep, self.timeouts
        )
        self.entities = EntitySession(EntityStore(), Changes())

    def _client(self) -> aiohttp.ClientSession:
        client = aiohttp.ClientSession()
        self.sessions.append(client)
        return client

    async def connect(self) -> HAConnection:
        self.fake.connected.clear()
        conn = HAConnection(
            self.fake.url, TOKEN, AuthLatch(self.tmp_path / "latch.json"),
            self._client, lambda: START,
        )
        await conn.connect()
        self.conns.append(conn)
        return conn

    async def start(self) -> HAConnection:
        """The session alone on a live connection."""
        conn = await self.connect()
        self.tasks.append(asyncio.create_task(self.session.on_connected(conn)))
        return conn

    async def start_sequence(self) -> HAConnection:
        seq = StartupSequence(
            Config(), self.entities, TemplateSession(), self.sink,
            model_path=self.tmp_path / "model.json", calendars=self.session, debounce=0,
        )
        conn = await self.connect()
        self.tasks.append(asyncio.create_task(seq.on_connected(conn)))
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

    async def push(self, index: int, payload: dict[str, Any]) -> None:
        await self.fake.push(self.subscribes()[index]["id"], payload)

    async def close(self) -> None:
        for conn in self.conns:
            await conn.close()
        async with asyncio.timeout(TIMEOUT):
            await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.entities.close()
        assert all(task.done() for task in self.tasks)
        assert all(client.closed for client in self.sessions)


@pytest.fixture(autouse=True)
def fresh(caplog: pytest.LogCaptureFixture) -> None:
    cal._LOGGED.clear()
    caplog.set_level(logging.DEBUG)


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    fake = FakeHA()
    await fake.start()
    fake.results["get_config"] = lambda _d: dict(CONFIG_RESULT)
    fake.results["get_states"] = lambda _d: []
    r = Rig(fake, tmp_path)
    yield r
    await r.close()
    await fake.stop()


async def test_one_subscribe_per_calendar_with_exact_fields(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.home", "calendar.work", "calendar.home"))
    await rig.start()
    await rig.settled(1)
    first, second = rig.subscribes()
    assert set(first) == {"id", "type", "entity_id", "start", "end"}
    assert [first["entity_id"], second["entity_id"]] == ["calendar.home", "calendar.work"]
    assert first["start"] == "2026-12-20T00:00:00+00:00"
    assert first["end"] == "2026-12-27T00:00:00+00:00"
    assert (second["start"], second["end"]) == (first["start"], first["end"])
    assert first["id"] < second["id"]
    assert rig.timeouts.seconds == [CALENDAR_TIMEOUT_SECONDS] * 2
    assert CALENDAR_TIMEOUT_SECONDS == 60.0
    assert rig.delays == [cal.MAX_WAKE_SECONDS]  # the 11h 55m to midnight, capped at an hour


async def test_the_wake_delay_ends_at_local_midnight(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(clocktext, "_open_zone", lambda _key: chicago())
    clocktext._zone.cache_clear()
    rig.session._time_zone = lambda: "America/Chicago"  # noqa: SLF001
    rig.clock[0] = datetime(2026, 12, 21, 5, 40, tzinfo=UTC)  # 11:40 PM in Chicago
    rig.session.set_calendars(("calendar.home",))
    await rig.start()
    await rig.settled(1)
    clocktext._zone.cache_clear()
    assert rig.delays == [1200.0]


async def test_nothing_is_subscribed_without_calendars(rig: Rig) -> None:
    await rig.start()
    await rig.settled(1)
    assert rig.subscribes() == []
    assert rig.sink.snapshots == []  # nothing to show and nothing shown before


async def test_only_the_models_calendars_are_subscribed(rig: Rig) -> None:
    rig.fake.results["lovelace/config"] = lambda _d: dashboard(
        {"type": "tile", "entity": "light.kitchen"},
        {"type": "calendar", "entities": ["calendar.home"]},
    )
    await rig.start_sequence()
    await rig.subscribed(1)
    await rig.settled(1)
    assert [c["entity_id"] for c in rig.subscribes()] == ["calendar.home"]


async def test_a_model_without_a_calendar_card_subscribes_nothing(rig: Rig) -> None:
    rig.fake.results["lovelace/config"] = lambda _d: dashboard(
        {"type": "tile", "entity": "light.kitchen"}
    )
    await rig.start_sequence()
    await rig.fake.wait_command(
        lambda: "subscribe_entities" in [c["type"] for c in rig.fake.commands]
    )
    await rig.settled(1)
    assert rig.subscribes() == []
    assert not [c for c in rig.fake.commands if c["type"].startswith("calendar/")]


async def test_pushed_events_reach_the_sink_and_null_events_set_the_error(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.home", "calendar.work"))
    await rig.start()
    await rig.settled(1)
    assert rig.sink.snapshots == [CalendarSnapshot(WEEK, (), ())]
    await rig.push(0, {"events": [event("Dentist")]})
    await rig.heard(2)
    expected = CalendarEvent(
        "calendar.home", "2026-12-21T09:00:00+00:00", "2026-12-21T10:00:00+00:00",
        False, "Dentist", "",
    )
    assert rig.sink.snapshots[-1] == CalendarSnapshot(
        WEEK, (("calendar.home", (expected,)),), ())
    await rig.push(1, {"events": None})
    await rig.heard(3)
    assert rig.sink.snapshots[-1] == CalendarSnapshot(
        WEEK, (("calendar.home", (expected,)),), ("calendar.work",))
    await rig.push(1, {"events": []})  # a later good push clears the error
    await rig.heard(4)
    assert rig.sink.snapshots[-1].errors == ()
    assert rig.sink.snapshots[-1].events[1] == ("calendar.work", ())


async def test_text_stays_plain_text(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.home",))
    await rig.start()
    await rig.settled(1)
    await rig.push(0, {"events": [event("<b>bold</b> [x](http://e/p.png)")]})
    await rig.heard(2)
    (_, (only,)), = rig.sink.snapshots[-1].events
    assert only.summary == "<b>bold</b> [x](http://e/p.png)"


async def test_a_repeated_identical_push_sends_nothing(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.home",))
    await rig.start()
    await rig.settled(1)
    await rig.push(0, {"events": [event("A")]})
    await rig.heard(2)
    await rig.push(0, {"events": [event("A")]})
    await rig.push(0, {"events": [event("A")]})
    await rig.push(0, {"events": [event("B")]})  # the marker: the reader handles frames in order
    await rig.heard(3)
    assert len(rig.sink.snapshots) == 3
    assert rig.sink.snapshots[-1].events[0][1][0].summary == "B"


async def test_an_unanswered_subscribe_times_out_and_the_next_calendar_still_goes(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fake.silent = lambda d: d["type"] == SUBSCRIBE and d["entity_id"] == "calendar.home"
    rig.session.set_calendars(("calendar.home", "calendar.work"))
    await rig.start()
    await rig.subscribed(1)
    assert len(rig.timeouts.cms) == 1
    rig.timeouts.fire(0)
    await rig.subscribed(2)
    await rig.settled(1)
    assert [c["entity_id"] for c in rig.subscribes()] == ["calendar.home", "calendar.work"]
    assert rig.sink.snapshots[-1].errors == ("calendar.home",)
    assert [r.getMessage() for r in caplog.records].count("calendar: subscribe timed out") == 1
    assert not rig.tasks[0].done()
    await rig.push(1, {"events": [event("Still works")]})
    await rig.heard(2)
    assert rig.sink.snapshots[-1].events[0][0] == "calendar.work"


async def test_a_command_error_marks_the_calendar_and_logs_each_code_once(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.fake.reject = lambda d: (
        ("not_found", "SECRET-MESSAGE") if d["type"] == SUBSCRIBE
        and d["entity_id"] != "calendar.c" else None
    )
    rig.session.set_calendars(("calendar.a", "calendar.b", "calendar.c"))
    await rig.start()
    await rig.settled(1)
    assert rig.sink.snapshots[-1].errors == ("calendar.a", "calendar.b")
    assert [r.getMessage() for r in caplog.records
            if "calendar: request refused" in r.getMessage()] == [
        "calendar: request refused: not_found"]
    assert "SECRET-MESSAGE" not in caplog.text
    assert not rig.tasks[0].done()


async def test_the_snapshot_is_bounded_over_all_calendars(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    ids = tuple(f"calendar.c{i}" for i in range(5))
    rig.session.set_calendars(ids)
    await rig.start()
    await rig.settled(1)
    many = [event(f"e{i}", f"2026-12-21T{i % 24:02d}:00:00+00:00") for i in range(100)]
    for index in range(5):
        await rig.push(index, {"events": many})
    await rig.heard(6)
    last = rig.sink.snapshots[-1]
    assert [len(found) for _c, found in last.events] == [100, 100, 100, 100, 0]
    assert last.truncated
    assert sum(len(found) for _c, found in last.events) == MAX_CALENDAR_EVENTS
    assert "calendar: snapshot limit reached" in caplog.text


async def test_the_day_rollover_unsubscribes_and_resubscribes(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.home", "calendar.work"))
    await rig.start()
    await rig.settled(1)
    old_ids = [c["id"] for c in rig.subscribes()]
    await rig.push(0, {"events": [event("Old day")]})
    await rig.heard(2)
    rig.clock[0] = datetime(2026, 12, 21, 0, 0, tzinfo=UTC)
    rig.gates[-1].set()
    await rig.settled(2)
    assert [c["subscription"] for c in rig.fake.of_type(UNSUBSCRIBE)] == old_ids
    new = rig.subscribes()[2:]
    assert [c["entity_id"] for c in new] == ["calendar.home", "calendar.work"]
    assert new[0]["start"] == "2026-12-21T00:00:00+00:00"
    assert new[0]["end"] == "2026-12-28T00:00:00+00:00"
    assert rig.sink.snapshots[-1] == CalendarSnapshot(NEXT_DAY, (), ())
    assert rig.delays[1] == cal.MAX_WAKE_SECONDS
    await rig.fake.push(old_ids[0], {"events": [event("Late")]})  # a dropped subscription
    await rig.push(2, {"events": [event("New day", "2026-12-22T09:00:00+00:00")]})
    await rig.heard(len(rig.sink.snapshots) + 1)
    assert rig.sink.snapshots[-1].events[0][1][0].summary == "New day"


async def test_a_set_change_only_touches_the_difference(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.a", "calendar.b"))
    await rig.start()
    await rig.settled(1)
    first_ids = {c["entity_id"]: c["id"] for c in rig.subscribes()}
    await rig.push(0, {"events": [event("A")]})
    await rig.push(1, {"events": [event("B")]})
    await rig.heard(3)
    rig.session.set_calendars(("calendar.b", "calendar.c"))
    await rig.fake.wait_command(lambda: len(rig.subscribes()) == 3)
    await rig.settled(2)  # the wake ran one more pass and went back to sleep
    assert [c["subscription"] for c in rig.fake.of_type(UNSUBSCRIBE)] == [first_ids["calendar.a"]]
    assert [c["entity_id"] for c in rig.subscribes()] == [
        "calendar.a", "calendar.b", "calendar.c"]
    last = rig.sink.snapshots[-1]
    assert [c for c, _e in last.events] == ["calendar.b"]  # a is gone, c has not answered
    rig.session.set_calendars(("calendar.b", "calendar.c"))  # no change, nothing sent
    for _ in range(20):
        await asyncio.sleep(0)
    assert len(rig.subscribes()) == 3
    assert len(rig.fake.of_type(UNSUBSCRIBE)) == 1


async def test_a_set_change_through_the_sequence_follows_the_model(rig: Rig) -> None:
    config = {"value": dashboard({"type": "calendar", "entities": ["calendar.home"]})}
    rig.fake.results["lovelace/config"] = lambda _d: config["value"]
    await rig.start_sequence()
    await rig.subscribed(1)
    await rig.settled(1)
    config["value"] = dashboard({"type": "calendar", "entities": ["calendar.other"]})
    await rig.fake.push(
        rig.fake.of_type("subscribe_events")[1]["id"],
        {"event_type": "lovelace_updated", "data": {"url_path": None}},
    )
    await rig.subscribed(2)
    assert [c["entity_id"] for c in rig.subscribes()] == ["calendar.home", "calendar.other"]
    home_id = rig.subscribes()[0]["id"]
    await rig.fake.wait_command(
        lambda: home_id in [c["subscription"] for c in rig.fake.of_type(UNSUBSCRIBE)]
    )


async def test_the_socket_closing_ends_the_task_and_ids_restart_per_connection(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.home",))
    await rig.start()
    await rig.settled(1)
    first_id = rig.subscribes()[0]["id"]
    await rig.fake.drop()
    async with asyncio.timeout(TIMEOUT):
        await rig.tasks[0]
    assert rig.tasks[0].done()
    await rig.start()  # a new connection: new ids, a fresh subscribe
    await rig.subscribed(2)
    assert rig.subscribes()[1]["id"] == first_id
    await rig.settled(2)
    assert not rig.tasks[1].done()


async def test_a_sink_error_is_logged_without_text(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    def boom(_snapshot: CalendarSnapshot) -> None:
        raise ValueError("SECRET-TEXT")

    rig.sink.on_calendar = boom  # type: ignore[method-assign]
    rig.session.set_calendars(("calendar.home",))
    await rig.start()
    await rig.settled(1)
    assert "calendar sink raised ValueError" in caplog.text
    assert "SECRET-TEXT" not in caplog.text
    assert not rig.tasks[0].done()


def test_set_calendars_is_bounded_and_deduplicated() -> None:
    session = CalendarSession(Sink())
    session.set_calendars(tuple(f"calendar.c{i % 20}" for i in range(40)))
    assert len(session._ids) == cal.MAX_CALENDARS  # noqa: SLF001


async def test_a_reconnect_on_the_same_day_keeps_the_last_events(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.home",))
    await rig.start()
    await rig.settled(1)
    await rig.push(0, {"events": [event("Kept")]})
    await rig.heard(2)
    await rig.fake.drop()
    async with asyncio.timeout(TIMEOUT):
        await rig.tasks[0]
    count = len(rig.sink.snapshots)
    await rig.start()
    await rig.subscribed(2)
    await rig.settled(2)
    assert all(
        snap.events and snap.events[0][1][0].summary == "Kept"
        for snap in rig.sink.snapshots[count - 1:]
    )


async def test_a_late_event_for_an_old_window_or_a_removed_calendar_is_ignored(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.a", "calendar.b"))
    await rig.start()
    await rig.settled(1)
    window = rig.sink.snapshots[-1].window
    rig.session.set_calendars(("calendar.b",))
    await rig.settled(2)
    count = len(rig.sink.snapshots)
    rig.session._receive("calendar.a", window, {"events": [event("Removed")]})  # noqa: SLF001
    old = (window[0] - timedelta(days=7), window[0])
    rig.session._receive("calendar.b", old, {"events": [event("Old")]})  # noqa: SLF001
    assert len(rig.sink.snapshots) == count


async def test_a_refused_calendar_is_tried_again_after_the_retry_delay(rig: Rig) -> None:
    refuse = [True]
    rig.fake.reject = lambda d: (
        ("not_found", "") if refuse[0] and d["type"] == SUBSCRIBE
        and d["entity_id"] == "calendar.home" else None
    )
    rig.session.set_calendars(("calendar.home", "calendar.work"))
    await rig.start()
    await rig.settled(1)
    assert rig.sink.snapshots[-1].errors == ("calendar.home",)
    assert rig.delays == [cal.RETRY_SECONDS]
    refuse[0] = False
    rig.gates[-1].set()
    await rig.settled(2)
    assert [c["entity_id"] for c in rig.subscribes()] == [
        "calendar.home", "calendar.work", "calendar.home"]
    assert rig.delays[1] == cal.MAX_WAKE_SECONDS  # nothing is left to try again
    await rig.push(2, {"events": [event("Back")]})
    await rig.heard(2)
    assert rig.sink.snapshots[-1].errors == ()
    assert rig.sink.snapshots[-1].events[0][1][0].summary == "Back"


async def test_a_calendar_removed_while_disconnected_loses_its_events(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.home", "calendar.work"))
    await rig.start()
    await rig.settled(1)
    await rig.push(0, {"events": [event("Old")]})
    await rig.heard(2)
    await rig.fake.drop()
    async with asyncio.timeout(TIMEOUT):
        await rig.tasks[0]
    rig.session.set_calendars(("calendar.work",))
    await rig.start()
    await rig.settled(2)
    rig.session.set_calendars(("calendar.home", "calendar.work"))
    await rig.settled(3)
    assert all(name != "calendar.home" for name, _events in rig.sink.snapshots[-1].events)


async def test_a_silent_subscription_is_renewed_and_keeps_its_events_meanwhile(rig: Rig) -> None:
    rig.session.set_calendars(("calendar.home", "calendar.work"))
    await rig.start()
    await rig.settled(1)
    await rig.push(0, {"events": [event("Before")]})
    await rig.heard(2)
    rig.clock[0] += timedelta(seconds=cal.RENEW_SECONDS - 60)
    await rig.push(1, {"events": [event("Work")]})  # this one still speaks
    await rig.heard(3)
    rig.gates[-1].set()
    await rig.settled(2)
    assert len(rig.subscribes()) == 2
    rig.clock[0] += timedelta(seconds=61)
    rig.gates[-1].set()
    await rig.settled(3)
    assert [c["entity_id"] for c in rig.subscribes()[2:]] == ["calendar.home"]
    assert len(rig.fake.of_type("unsubscribe_events")) == 1
    assert rig.sink.snapshots[-1].events[0][1][0].summary == "Before"
    assert rig.sink.snapshots[-1].errors == ()
    await rig.push(2, {"events": [event("After")]})
    await rig.heard(4)
    assert rig.sink.snapshots[-1].events[0][1][0].summary == "After"
