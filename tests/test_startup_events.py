"""Startup step 9: change events subscribed before fetching, coalesced into one re-import.

The sleep is injected: the debounce and the 60 s retry wait on futures the test releases, so no
test waits on the wall clock. The timeout in `until` only guards against a hang.
"""
# ruff: noqa: F811  (the fixtures are imported from test_startup and used by argument name)

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from fakeha import FakeHA
from hapanel.engine.config import Config
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.startup import DEBOUNCE_SECONDS, RETRY_SECONDS, StartupSequence
from test_startup import (  # noqa: F401
    CAMERA,
    DASHBOARD,
    Rig,
    fake,
    make_rig,
    types,
    until,
)

REGISTRIES = {
    "entity_registry_updated": "config/entity_registry/list",
    "device_registry_updated": "config/device_registry/list",
    "area_registry_updated": "config/area_registry/list",
    "floor_registry_updated": "config/floor_registry/list",
    "label_registry_updated": "config/label_registry/list",
}
LIST_COMMANDS = [*REGISTRIES.values(), "get_states"]


class Sleeper:
    """An injected sleep that returns only when the test releases it."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, asyncio.Future[None]]] = []

    async def __call__(self, delay: float) -> None:
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.calls.append((delay, future))
        await future

    def waiting(self, delay: float) -> list[asyncio.Future[None]]:
        return [f for d, f in self.calls if d == delay and not f.done()]

    def count(self, delay: float) -> int:
        return sum(1 for d, _f in self.calls if d == delay)

    async def release(self, delay: float) -> None:
        await until(lambda: bool(self.waiting(delay)))
        self.waiting(delay)[0].set_result(None)


def sub_id(fake: FakeHA, event_type: str) -> int:
    (command,) = [c for c in fake.of_type("subscribe_events") if c["event_type"] == event_type]
    return int(command["id"])


async def event(fake: FakeHA, conn: HAConnection, event_type: str, data: Any = None) -> None:
    """Push an event and wait until the client has dispatched it (the pong follows it)."""
    await fake.push(sub_id(fake, event_type), {"event_type": event_type, "data": data or {}})
    await conn.ping()


async def started(
    fake: FakeHA, make_rig: Callable[..., Rig], sleeper: Sleeper, settled: str = "render_template"
) -> tuple[Rig, HAConnection]:
    rig = make_rig()
    rig.seq = StartupSequence(
        Config(camera_allowlist=(CAMERA,)), rig.entities, rig.templates, rig.sink,
        model_path=rig.model_path, state_logger=rig.states.append, sleep=sleeper,
    )
    conn, _task = await rig.start()
    await fake.wait_command(lambda: settled in types(fake))
    return rig, conn


async def test_every_event_subscription_is_sent_before_get_config(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    await started(fake, make_rig, Sleeper())
    order = types(fake)
    first_config = order.index("get_config")
    subscribed = [c["event_type"] for c in fake.commands[:first_config]
                  if c["type"] == "subscribe_events"]
    assert sorted(subscribed) == sorted(
        ["core_config_updated", "lovelace_updated", "themes_updated", *REGISTRIES]
    )
    assert order.index("lovelace/config") > first_config


async def test_an_event_during_the_initial_fetch_gives_one_re_import_after_it(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    async def on_command(data: dict[str, Any]) -> None:
        if data["type"] == "get_states":
            await fake.push(sub_id(fake, "lovelace_updated"),
                            {"event_type": "lovelace_updated", "data": {"url_path": None}})

    fake.on_command = on_command
    sleeper = Sleeper()
    rig, conn = await started(fake, make_rig, sleeper)
    assert len(fake.of_type("lovelace/config")) == 1
    await sleeper.release(DEBOUNCE_SECONDS)
    await fake.wait_command(lambda: len(fake.of_type("lovelace/config")) == 2)
    await conn.ping()
    assert len(fake.of_type("lovelace/config")) == 2
    assert len(fake.of_type("get_states")) == 2  # a re-import refreshes the states
    assert sleeper.count(DEBOUNCE_SECONDS) == 1
    assert len(rig.sink.models) == 1  # the hash did not change, so nothing is published again


@pytest.mark.parametrize("event_type", list(REGISTRIES))
async def test_a_registry_event_re_fetches_only_its_own_list(
    fake: FakeHA, make_rig: Callable[..., Rig], event_type: str
) -> None:
    sleeper = Sleeper()
    _rig, conn = await started(fake, make_rig, sleeper)
    await event(fake, conn, event_type)
    await sleeper.release(DEBOUNCE_SECONDS)
    command = REGISTRIES[event_type]
    await fake.wait_command(lambda: len(fake.of_type(command)) == 2)
    await conn.ping()
    for other in LIST_COMMANDS:
        assert len(fake.of_type(other)) == (2 if other in (command, "get_states") else 1)
    assert len(fake.of_type("lovelace/config")) == 1


@pytest.mark.parametrize("data", [{"url_path": None}, {"url_path": "lovelace"}])
async def test_lovelace_updated_for_the_default_dashboard_re_fetches_without_force(
    fake: FakeHA, make_rig: Callable[..., Rig], data: dict[str, Any]
) -> None:
    sleeper = Sleeper()
    _rig, conn = await started(fake, make_rig, sleeper)
    await event(fake, conn, "lovelace_updated", data)
    await sleeper.release(DEBOUNCE_SECONDS)
    await fake.wait_command(lambda: len(fake.of_type("lovelace/config")) == 2)
    assert [c["force"] for c in fake.of_type("lovelace/config")] == [False, False]
    assert all("url_path" not in c for c in fake.of_type("lovelace/config"))


async def test_lovelace_updated_for_another_dashboard_is_ignored(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    sleeper = Sleeper()
    _rig, conn = await started(fake, make_rig, sleeper)
    await event(fake, conn, "lovelace_updated", {"url_path": "kitchen-wall"})
    await event(fake, conn, "lovelace_updated", {"url_path": "kitchen-wall"})
    assert sleeper.count(DEBOUNCE_SECONDS) == 0
    assert len(fake.of_type("lovelace/config")) == 1


async def test_three_events_in_one_window_cause_one_import(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    sleeper = Sleeper()
    _rig, conn = await started(fake, make_rig, sleeper)
    await event(fake, conn, "lovelace_updated", {"url_path": None})
    await event(fake, conn, "lovelace_updated", {"url_path": "lovelace"})
    await event(fake, conn, "area_registry_updated")
    await sleeper.release(DEBOUNCE_SECONDS)
    await fake.wait_command(lambda: len(fake.of_type("lovelace/config")) == 2)
    await conn.ping()
    assert len(fake.of_type("lovelace/config")) == 2
    assert len(fake.of_type("config/area_registry/list")) == 2
    assert sleeper.count(DEBOUNCE_SECONDS) == 1


async def test_a_lovelace_error_is_retried_on_the_timer_until_it_succeeds(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    failing = True
    fake.reject = lambda d: (
        ("unknown_error", "broken") if d["type"] == "lovelace/config" and failing else None
    )
    sleeper = Sleeper()
    rig, conn = await started(fake, make_rig, sleeper, "subscribe_entities")
    assert rig.sink.models == []
    await sleeper.release(RETRY_SECONDS)  # first retry, still failing
    await fake.wait_command(lambda: len(fake.of_type("lovelace/config")) == 2)
    await until(lambda: len(sleeper.waiting(RETRY_SECONDS)) == 1)
    assert rig.sink.models == []
    failing = False
    await sleeper.release(RETRY_SECONDS)
    await fake.wait_command(lambda: len(fake.of_type("lovelace/config")) == 3)
    await until(lambda: len(rig.sink.models) == 1)
    await conn.ping()
    assert [c["force"] for c in fake.of_type("lovelace/config")] == [False] * 3
    assert sleeper.count(RETRY_SECONDS) == 2  # the timer stopped on success
    assert sleeper.count(DEBOUNCE_SECONDS) == 0


async def test_changed_references_resubscribe_and_unsubscribe_the_old_id(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    sleeper = Sleeper()
    rig, conn = await started(fake, make_rig, sleeper)
    old_entities = fake.of_type("subscribe_entities")[0]["id"]
    old_template = fake.of_type("render_template")[0]["id"]
    changed = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [
        {"type": "tile", "entity": "light.kitchen"},
        {"type": "tile", "entity": "light.hall"},
        {"type": "markdown", "content": "{{ 'changed' }}"},
    ]}]}]}
    fake.results["lovelace/config"] = lambda _d: changed
    await event(fake, conn, "lovelace_updated")
    await sleeper.release(DEBOUNCE_SECONDS)
    await fake.wait_command(lambda: len(fake.of_type("subscribe_entities")) == 2)
    await fake.wait_command(lambda: len(fake.of_type("render_template")) == 2)
    await fake.wait_command(lambda: len(fake.of_type("unsubscribe_events")) == 2)
    assert "light.hall" in fake.of_type("subscribe_entities")[1]["entity_ids"]
    assert fake.of_type("render_template")[1]["template"] == "{{ 'changed' }}"
    assert sorted(c["subscription"] for c in fake.of_type("unsubscribe_events")) == sorted(
        [old_entities, old_template]
    )
    assert len(rig.sink.models) == 2
    assert DASHBOARD != changed


AUTO_DASHBOARD = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [
    {"type": "custom:auto-entities", "card": {"type": "entities"},
     "filter": {"include": [{"domain": "sensor"}]}},
]}]}]}


def state_of(entity_id: str) -> dict[str, Any]:
    return {"entity_id": entity_id, "state": "1", "attributes": {},
            "last_changed": "2026-12-14T12:00:00+00:00",
            "last_updated": "2026-12-14T12:00:00+00:00", "context": {"id": "c"}}


async def test_reimport_refetches_states(fake: FakeHA, make_rig: Callable[..., Rig]) -> None:
    current = [state_of("sensor.old")]
    fake.results["lovelace/config"] = lambda _d: AUTO_DASHBOARD
    fake.results["get_states"] = lambda _d: list(current)
    sleeper = Sleeper()
    rig, conn = await started(fake, make_rig, sleeper, "subscribe_entities")
    assert "sensor.new" not in fake.of_type("subscribe_entities")[0]["entity_ids"]
    first_save = rig.model_path.read_bytes()
    current.append(state_of("sensor.new"))
    await event(fake, conn, "entity_registry_updated")
    await sleeper.release(DEBOUNCE_SECONDS)
    await fake.wait_command(lambda: len(fake.of_type("subscribe_entities")) == 2)
    assert len(fake.of_type("get_states")) == 2
    assert "sensor.new" in fake.of_type("subscribe_entities")[1]["entity_ids"]
    assert rig.model_path.read_bytes() != first_save
    assert len(rig.sink.models) == 2


async def test_registry_events_do_not_starve_dashboard_retry(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    failing = True
    fake.reject = lambda d: (
        ("unknown_error", "broken") if d["type"] == "lovelace/config" and failing else None
    )
    sleeper = Sleeper()
    rig, conn = await started(fake, make_rig, sleeper, "subscribe_entities")
    assert rig.sink.models == []
    for cycle in range(3):  # a registry event every 30 s, inside the 60 s retry window
        await event(fake, conn, "entity_registry_updated")
        await sleeper.release(DEBOUNCE_SECONDS)
        wanted = cycle + 2
        await fake.wait_command(lambda n=wanted: len(fake.of_type("lovelace/config")) == n)
        await until(lambda: len(sleeper.waiting(RETRY_SECONDS)) == 1)
        assert rig.sink.models == []
    failing = False
    await event(fake, conn, "entity_registry_updated")
    await sleeper.release(DEBOUNCE_SECONDS)
    await until(lambda: len(rig.sink.models) == 1)
    assert len(fake.of_type("lovelace/config")) == 5
