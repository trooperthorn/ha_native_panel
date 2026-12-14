"""EntitySession end to end against a fake Home Assistant on 127.0.0.1, plus the batcher alone.

No test waits on the wall clock. The supervisor and batcher sleeps are fakes that yield to the loop
or block on a gate the test opens; the batcher clock is a number the test moves.
"""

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

from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.session import (
    ChangeBatcher,
    EntitySession,
    SubscriptionError,
    validate_entity_ids,
)
from hapanel.engine.ha.store import Change, ChangeKind, EntityStore
from hapanel.engine.ha.supervisor import ConnectionSupervisor

TOKEN = "made-up-token-SESS"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
TIMEOUT = 10


def rec(state: str, **attrs: Any) -> dict[str, Any]:
    return {"s": state, "a": attrs, "c": "ctx", "lc": 1.0}


class Sink:
    def __init__(self) -> None:
        self.batches: asyncio.Queue[list[Change]] = asyncio.Queue()

    def on_changes(self, changes: list[Change]) -> None:
        self.batches.put_nowait(changes)

    async def next(self) -> list[Change]:
        async with asyncio.timeout(TIMEOUT):
            return await self.batches.get()


class FakeHA:
    def __init__(self) -> None:
        self.snapshot: dict[str, Any] = {}
        self.hold_snapshot: asyncio.Event | None = None
        self.subscribes: list[dict[str, Any]] = []
        self.subscribed = asyncio.Event()
        self.commands: list[tuple[str, int]] = []  # (type, sub id or message id), in order
        self.unsubscribes: list[int] = []
        self.ws: web.WebSocketResponse | None = None
        self.sub_id = 0
        self.url = ""

    async def handler(self, request: web.Request) -> web.StreamResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.send_json({"type": "auth_required", "ha_version": "2026.12.0"})
        await ws.receive_json()
        await ws.send_json({"type": "auth_ok", "ha_version": "2026.12.0"})
        async for msg in ws:
            if msg.type != aiohttp.WSMsgType.TEXT:
                break
            data = json.loads(msg.data)
            if data["type"] == "unsubscribe_events":
                self.unsubscribes.append(data["subscription"])
            if data["type"] in ("subscribe_entities", "unsubscribe_events"):
                self.commands.append((data["type"], data.get("subscription", data["id"])))
            result = {"is_admin": False, "is_owner": False}
            if data["type"] != "auth/current_user":
                result = None  # type: ignore[assignment]
            await ws.send_json(
                {"id": data["id"], "type": "result", "success": True, "result": result}
            )
            if data["type"] == "subscribe_entities":
                self.ws, self.sub_id = ws, data["id"]
                self.subscribes.append(data)
                self.subscribed.set()
                if self.hold_snapshot is not None:
                    await self.hold_snapshot.wait()
                await self.push({"a": self.snapshot})
        return ws

    async def push(self, event: dict[str, Any], sub_id: int | None = None) -> None:
        assert self.ws is not None
        msg_id = self.sub_id if sub_id is None else sub_id
        await self.ws.send_json({"id": msg_id, "type": "event", "event": event})

    async def drop(self) -> None:
        assert self.ws is not None
        self.subscribed.clear()
        await self.ws.close()


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA()
    app = web.Application()
    app.router.add_get("/api/websocket", ha.handler)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    ha.url = f"ws://127.0.0.1:{runner.addresses[0][1]}/api/websocket"
    yield ha
    await runner.cleanup()


class Rig:
    """A session wired to a supervisor against the fake. Reconnect sleeps wait on `gate`.

    The batcher clock stands still and its sleep yields once, or waits on `batch_gate` when the
    test sets one, which holds a batch window open for as long as the test needs.
    """

    def __init__(self, fake: FakeHA, tmp_path: Path, entity_ids: list[str] | None) -> None:
        self.fake = fake
        self.sink = Sink()
        self.store = EntityStore()
        self.batch_gate: asyncio.Event | None = None
        self.session = EntitySession(
            self.store, self.sink, entity_ids, clock=lambda: 0.0, sleep=self.batch_sleep
        )
        self.gate = asyncio.Event()
        self.hold_reconnect = False
        self.waiting = asyncio.Event()
        self.supervisor = ConnectionSupervisor(
            fake.url,
            TOKEN,
            AuthLatch(tmp_path / "latch.json"),
            aiohttp.ClientSession,
            lambda: NOW,
            self.session.on_state,
            on_connected=self.session.on_connected,
            sleep=self.supervisor_sleep,
            monotonic=lambda: 0.0,
        )
        self.task: asyncio.Task[None] | None = None

    async def batch_sleep(self, _seconds: float) -> None:
        if self.batch_gate is not None:
            await self.batch_gate.wait()
        await asyncio.sleep(0)

    async def supervisor_sleep(self, _seconds: float) -> None:
        if self.hold_reconnect:
            self.waiting.set()
            await self.gate.wait()
        await asyncio.sleep(0)

    def start(self) -> None:
        self.task = asyncio.create_task(self.supervisor.run())

    async def stop(self) -> None:
        await self.supervisor.stop()
        if self.task is not None:
            async with asyncio.timeout(TIMEOUT):
                await self.task
        await self.session.close()


@pytest.fixture
async def make_rig(fake: FakeHA, tmp_path: Path) -> AsyncIterator[Any]:
    rigs: list[Rig] = []

    def make(entity_ids: list[str] | None = None) -> Rig:
        rig = Rig(fake, tmp_path, entity_ids)
        rigs.append(rig)
        return rig

    yield make
    for rig in rigs:
        await rig.stop()


def by_id(changes: list[Change]) -> dict[str, Change]:
    return {c.entity_id: c for c in changes}


async def until(condition: Callable[[], bool]) -> None:
    """Yield to the loop until the condition holds; the timeout only guards against a hang."""
    async with asyncio.timeout(TIMEOUT):
        while not condition():
            await asyncio.sleep(0)


async def test_snapshot_fills_the_store_and_reaches_the_sink(fake: FakeHA, make_rig: Any) -> None:
    fake.snapshot = {"light.a": rec("on", brightness=5), "sensor.b": rec("1")}
    rig: Rig = make_rig()
    assert rig.session.is_stale
    rig.start()
    batch = await rig.sink.next()
    assert [(c.entity_id, c.kind) for c in batch] == [
        ("light.a", ChangeKind.ADDED),
        ("sensor.b", ChangeKind.ADDED),
    ]
    assert rig.store.get("light.a") is not None
    assert rig.store.get("sensor.b") is not None
    assert not rig.session.is_stale


async def test_a_c_and_r_events_reach_the_sink(fake: FakeHA, make_rig: Any) -> None:
    fake.snapshot = {"light.a": rec("on", brightness=5)}
    rig: Rig = make_rig()
    rig.start()
    await rig.sink.next()

    await fake.push({"a": {"switch.new": rec("off")}})
    assert [(c.entity_id, c.kind) for c in await rig.sink.next()] == [
        ("switch.new", ChangeKind.ADDED)
    ]
    await fake.push({"c": {"light.a": {"+": {"s": "off", "a": {"brightness": 9}}}}})
    changed = await rig.sink.next()
    assert changed == [Change("light.a", ChangeKind.CHANGED, frozenset({"brightness"}))]
    await fake.push({"r": ["switch.new"]})
    assert await rig.sink.next() == [Change("switch.new", ChangeKind.REMOVED)]
    assert "switch.new" not in rig.store
    state = rig.store.get("light.a")
    assert state is not None
    assert state.state == "off"


async def test_reconnect_removes_a_vanished_entity_and_emits_only_the_diff(
    fake: FakeHA, make_rig: Any
) -> None:
    fake.snapshot = {"light.a": rec("on"), "light.b": rec("on"), "light.c": rec("off")}
    rig: Rig = make_rig()
    rig.start()
    assert len(await rig.sink.next()) == 3
    rig.hold_reconnect = True
    assert not rig.session.is_stale

    fake.snapshot = {"light.a": rec("on"), "light.c": rec("off")}
    fake.hold_snapshot = asyncio.Event()
    await fake.drop()
    async with asyncio.timeout(TIMEOUT):
        await rig.waiting.wait()  # the supervisor is in its backoff sleep
    assert rig.session.is_stale  # dropped, not yet reconnected
    assert "light.b" in rig.store  # values stay on screen while stale

    rig.gate.set()
    async with asyncio.timeout(TIMEOUT):
        await fake.subscribed.wait()
    assert rig.session.is_stale  # reconnected, snapshot not yet applied
    assert len(fake.subscribes) == 2

    fake.hold_snapshot.set()
    assert await rig.sink.next() == [Change("light.b", ChangeKind.REMOVED)]
    assert "light.b" not in rig.store
    assert list(rig.store) == ["light.a", "light.c"]
    assert not rig.session.is_stale


async def test_filter_is_sent_lowercased_when_configured(fake: FakeHA, make_rig: Any) -> None:
    fake.snapshot = {"light.a": rec("on")}
    rig: Rig = make_rig(["Light.A", "light.a", "sensor.b"])
    rig.start()
    await rig.sink.next()
    assert fake.subscribes[0]["entity_ids"] == ["light.a", "sensor.b"]


@pytest.mark.parametrize("ids", [None, []])
async def test_filter_is_absent_for_an_empty_set_and_says_so(
    fake: FakeHA, make_rig: Any, ids: list[str] | None, caplog: pytest.LogCaptureFixture
) -> None:
    fake.snapshot = {"light.a": rec("on")}
    rig: Rig = make_rig(ids)
    with caplog.at_level(logging.INFO, logger="hapanel.engine.ha.session"):
        rig.start()
        await rig.sink.next()
    assert "entity_ids" not in fake.subscribes[0]
    assert "no entity_ids filter" in caplog.text


@pytest.mark.parametrize(
    "bad",
    ["light", "Light kitchen", "light.", ".a", "light._a", "light.a_", "li__ght.a", "a.b.c", ""],
)
def test_malformed_id_is_refused_at_construction(bad: str) -> None:
    with pytest.raises(ValueError, match="invalid entity id"):
        EntitySession(EntityStore(), Sink(), ["light.ok", bad])


async def test_events_without_a_snapshot_warn_once_then_the_snapshot_applies(
    fake: FakeHA, make_rig: Any, caplog: pytest.LogCaptureFixture
) -> None:
    fake.snapshot = {"light.a": rec("on")}
    fake.hold_snapshot = asyncio.Event()
    rig: Rig = make_rig()
    with caplog.at_level(logging.DEBUG, logger="hapanel.engine.ha.session"):
        rig.start()
        async with asyncio.timeout(TIMEOUT):
            await fake.subscribed.wait()
        for event in ({"c": {}}, {"r": ["light.a"]}, {"x": 1}):
            await fake.push(event)

        def ignored() -> list[logging.LogRecord]:
            return [r for r in caplog.records if "has no snapshot" in r.getMessage()]

        await until(lambda: len(ignored()) == 3)
        assert rig.session.is_stale
        assert [r.levelno for r in ignored()] == [logging.WARNING, logging.DEBUG, logging.DEBUG]
        fake.hold_snapshot.set()
        assert await rig.sink.next() == [Change("light.a", ChangeKind.ADDED)]
    assert not rig.session.is_stale
    assert "light.a" in rig.store
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1


async def test_two_attribute_deltas_in_one_window_reach_the_sink_as_one_change(
    fake: FakeHA, make_rig: Any
) -> None:
    fake.snapshot = {"light.a": rec("on", brightness=5)}
    rig: Rig = make_rig()
    rig.start()
    await rig.sink.next()

    rig.batch_gate = asyncio.Event()
    await fake.push({"c": {"light.a": {"+": {"a": {"brightness": 9}}}}})
    await fake.push({"c": {"light.a": {"+": {"a": {"color": "red"}}}}})
    await until(lambda: "color" in rig.store.get("light.a").attributes)  # type: ignore[union-attr]
    rig.batch_gate.set()
    assert await rig.sink.next() == [
        Change("light.a", ChangeKind.CHANGED, frozenset({"brightness", "color"}))
    ]
    assert rig.sink.batches.empty()


async def test_add_then_remove_in_one_window_is_one_remove_and_the_reverse_one_add(
    fake: FakeHA, make_rig: Any
) -> None:
    fake.snapshot = {"light.a": rec("on")}
    rig: Rig = make_rig()
    rig.start()
    await rig.sink.next()

    rig.batch_gate = asyncio.Event()
    await fake.push({"a": {"switch.new": rec("off")}})
    await fake.push({"r": ["switch.new"]})
    await fake.push({"r": ["light.a"]})
    await fake.push({"a": {"light.a": rec("off", x=1)}})
    await until(lambda: "light.a" in rig.store and rig.store.get("light.a").state == "off")  # type: ignore[union-attr]
    rig.batch_gate.set()
    assert by_id(await rig.sink.next()) == {
        "switch.new": Change("switch.new", ChangeKind.REMOVED),
        "light.a": Change("light.a", ChangeKind.ADDED, frozenset({"x"})),
    }
    assert rig.sink.batches.empty()
    assert "switch.new" not in rig.store


def test_validate_entity_ids_rejects_non_strings_and_long_ids() -> None:
    with pytest.raises(ValueError, match="not a string"):
        validate_entity_ids([5])  # type: ignore[list-item]
    with pytest.raises(ValueError, match="invalid entity id"):
        validate_entity_ids(["light." + "a" * 300])
    assert validate_entity_ids(None) == []


class Clocked:
    """A batcher with a moveable clock and a sleep that records its delay and waits for a gate."""

    def __init__(self) -> None:
        self.now = 100.0
        self.delays: list[float] = []
        self.release = asyncio.Event()
        self.sink = Sink()
        self.batcher = ChangeBatcher(self.sink, lambda: self.now, self.sleep)

    async def sleep(self, seconds: float) -> None:
        self.delays.append(seconds)
        await self.release.wait()

    async def fire(self) -> list[Change]:
        self.release.set()
        batch = await self.sink.next()
        self.release.clear()
        return batch


async def test_two_attribute_changes_in_one_window_give_one_change() -> None:
    c = Clocked()
    c.batcher.add([Change("light.a", ChangeKind.CHANGED, frozenset({"brightness"}))])
    c.batcher.add([Change("light.a", ChangeKind.CHANGED, frozenset({"color"}))])
    c.batcher.add([Change("light.b", ChangeKind.CHANGED, frozenset({"x"}))])
    batch = await c.fire()
    assert batch == [
        Change("light.a", ChangeKind.CHANGED, frozenset({"brightness", "color"})),
        Change("light.b", ChangeKind.CHANGED, frozenset({"x"})),
    ]
    assert c.sink.batches.empty()


async def test_add_then_remove_is_a_remove_and_remove_then_add_is_an_add() -> None:
    c = Clocked()
    c.batcher.add([Change("light.a", ChangeKind.ADDED, frozenset({"x"}))])
    c.batcher.add([Change("light.a", ChangeKind.CHANGED, frozenset({"y"}))])
    c.batcher.add([Change("light.a", ChangeKind.REMOVED)])
    c.batcher.add([Change("light.b", ChangeKind.REMOVED)])
    c.batcher.add([Change("light.b", ChangeKind.ADDED, frozenset({"z"}))])
    batch = await c.fire()
    assert batch == [
        Change("light.a", ChangeKind.REMOVED),
        Change("light.b", ChangeKind.ADDED, frozenset({"z"})),
    ]


async def test_changed_then_added_and_added_then_changed_stay_added() -> None:
    c = Clocked()
    c.batcher.add([Change("light.a", ChangeKind.ADDED, frozenset({"x"}))])
    c.batcher.add([Change("light.a", ChangeKind.CHANGED, frozenset({"y"}))])
    c.batcher.add([Change("light.b", ChangeKind.CHANGED, frozenset({"y"}))])
    c.batcher.add([Change("light.b", ChangeKind.REMOVED)])
    batch = await c.fire()
    assert batch == [
        Change("light.a", ChangeKind.ADDED, frozenset({"x", "y"})),
        Change("light.b", ChangeKind.REMOVED),
    ]


async def test_delivery_is_at_most_once_per_16_ms() -> None:
    c = Clocked()
    c.batcher.add([Change("light.a", ChangeKind.ADDED)])
    await c.fire()
    assert c.delays == [0.0]  # idle: no wait
    c.now += 0.005
    c.batcher.add([Change("light.a", ChangeKind.CHANGED, frozenset({"x"}))])
    await c.fire()
    assert c.delays[1] == pytest.approx(0.011)
    c.now += 1.0
    c.batcher.add([Change("light.a", ChangeKind.CHANGED, frozenset({"x"}))])
    await c.fire()
    assert c.delays[2] == 0.0


async def test_a_sink_that_raises_does_not_stop_later_batches(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class Bad:
        calls = 0

        def on_changes(self, changes: list[Change]) -> None:
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("boom")

    sink = Bad()
    loop_sleep = asyncio.sleep
    batcher = ChangeBatcher(sink, lambda: 0.0, lambda _s: loop_sleep(0))
    batcher.add([Change("light.a", ChangeKind.ADDED)])
    await asyncio.sleep(0.0)
    await asyncio.sleep(0.0)
    assert sink.calls == 1
    batcher.add([Change("light.a", ChangeKind.CHANGED)])
    await batcher.aclose()
    assert sink.calls == 2
    assert "change sink raised" in caplog.text


async def test_close_delivers_pending_changes() -> None:
    c = Clocked()
    c.batcher.add([Change("light.a", ChangeKind.ADDED)])
    await c.batcher.aclose()
    assert await c.sink.next() == [Change("light.a", ChangeKind.ADDED)]


async def test_set_entity_ids_while_connected_subscribes_then_unsubscribes_the_old_id(
    fake: FakeHA, make_rig: Any
) -> None:
    fake.snapshot = {"light.a": rec("on"), "light.b": rec("on")}
    rig: Rig = make_rig(["light.a", "light.b"])
    rig.start()
    await rig.sink.next()
    old_id = fake.sub_id

    fake.snapshot = {"light.a": rec("on"), "light.c": rec("off")}
    await rig.session.set_entity_ids(["Light.A", "light.c"])
    async with asyncio.timeout(TIMEOUT):
        await until(lambda: len(fake.commands) == 3)
    assert [m["entity_ids"] for m in fake.subscribes] == [
        ["light.a", "light.b"], ["light.a", "light.c"]
    ]
    new_id = fake.sub_id
    assert new_id != old_id
    assert fake.commands == [
        ("subscribe_entities", old_id),
        ("subscribe_entities", new_id),
        ("unsubscribe_events", old_id),
    ]

    # The new first event is a snapshot, so the store gets only the diff.
    batch = by_id(await rig.sink.next())
    assert batch["light.b"].kind is ChangeKind.REMOVED
    assert batch["light.c"].kind is ChangeKind.ADDED
    assert "light.b" not in rig.store and "light.c" in rig.store

    # Events of the old stream are ignored; the new stream still applies.
    await fake.push({"c": {"light.a": {"+": {"s": "stale"}}}}, sub_id=old_id)
    await fake.push({"c": {"light.a": {"+": {"s": "fresh"}}}}, sub_id=new_id)
    await rig.sink.next()
    state = rig.store.get("light.a")
    assert state is not None and state.state == "fresh"
    assert not rig.session.is_stale


async def test_set_entity_ids_while_disconnected_only_stores_the_ids(
    fake: FakeHA, make_rig: Any
) -> None:
    fake.snapshot = {"light.a": rec("on")}
    rig: Rig = make_rig(["light.a"])
    await rig.session.set_entity_ids(["light.z"])
    assert fake.commands == []
    rig.start()
    await rig.sink.next()
    assert [m["entity_ids"] for m in fake.subscribes] == [["light.z"]]


async def test_set_entity_ids_with_a_bad_id_raises_and_changes_nothing(
    fake: FakeHA, make_rig: Any
) -> None:
    fake.snapshot = {"light.a": rec("on")}
    rig: Rig = make_rig(["light.a"])
    rig.start()
    await rig.sink.next()
    with pytest.raises(ValueError):
        await rig.session.set_entity_ids(["light.a", "Not An Id"])
    assert len(fake.subscribes) == 1 and fake.unsubscribes == []
    await rig.session.set_entity_ids(["light.a", "light.d"])
    await until(lambda: fake.unsubscribes != [])
    assert fake.subscribes[1]["entity_ids"] == ["light.a", "light.d"]


@pytest.mark.parametrize("ids", [None, []])
async def test_set_entity_ids_empty_raises(
    fake: FakeHA, make_rig: Any, ids: list[str] | None
) -> None:
    fake.snapshot = {"light.a": rec("on")}
    rig: Rig = make_rig(["light.a"])
    rig.start()
    await rig.sink.next()
    with pytest.raises(SubscriptionError):
        await rig.session.set_entity_ids(ids)
    assert rig.session._entity_ids == ["light.a"]
    # A valid swap afterwards proves, by wire order, that the refused call sent nothing.
    await rig.session.set_entity_ids(["light.a", "light.d"])
    await until(lambda: fake.unsubscribes != [])
    assert len(fake.subscribes) == 2
    assert fake.subscribes[1]["entity_ids"] == ["light.a", "light.d"]
