"""The startup sequence against the shared fake Home Assistant on 127.0.0.1.

No test waits on the wall clock: waits yield to the loop until a condition holds, and the timeout
only guards against a hang.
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

from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.engine.config import Config
from hapanel.engine.ha import startup
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import CommandError, HAConnection
from hapanel.engine.ha.history import HistoryRequest
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.session import EntitySession
from hapanel.engine.ha.startup import StartupSequence, TranslationSink
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.ha.subscriptions import CONTROL_IDS
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.ha.templates import TemplateSession
from hapanel.engine.importer import pipeline
from hapanel.engine.importer.model import Dashboard, PolicyInputs
from hapanel.engine.importer.pipeline import (
    LoadStatus,
    import_dashboard,
    load_model,
    model_hash,
    save_model,
)
from hapanel.engine.translations import Translations

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
CAMERA = "camera.foyer_overhead_sd"
URL_SENTINEL = "http://internal-sentinel.example/ha"
YAML_SENTINEL = "YAML-TEXT-must-not-be-logged"
TEMPLATE = "{{ 'hello' }}"
DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [
            {"type": "tile", "entity": "light.kitchen"},
            {"type": "markdown", "content": TEMPLATE},
        ]}],
    }]
}
CONFIG_RESULT = {
    "state": "RUNNING", "time_zone": "America/Chicago", "version": "2026.12.0",
    "elevation": 7,
    "unit_system": {"length": "mi", "temperature": "degF"},
    "internal_url": URL_SENTINEL, "external_url": URL_SENTINEL,
    "latitude": 12.3456, "longitude": 65.4321,
}


class Sink:
    def __init__(self) -> None:
        self.models: list[tuple[Dashboard, str]] = []

    def on_model(self, model: Dashboard, model_hash: str) -> None:
        self.models.append((model, model_hash))


class Changes:
    def on_changes(self, changes: list[Change]) -> None:
        pass


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA()
    await ha.start()
    ha.results["get_config"] = lambda _d: dict(CONFIG_RESULT)
    ha.results["lovelace/config"] = lambda _d: DASHBOARD
    ha.results["get_states"] = lambda _d: [
        {"entity_id": "light.kitchen", "state": "on", "attributes": {},
         "last_changed": "2026-12-14T12:00:00+00:00",
         "last_updated": "2026-12-14T12:00:00+00:00", "context": {"id": "c"}},
    ]
    yield ha
    await ha.stop()


class Rig:
    def __init__(
        self,
        fake: FakeHA,
        tmp_path: Path,
        config: Config,
        section_visibility: bool = False,
        translation_sink: TranslationSink | None = None,
        implicit_entities: bool = False,
    ) -> None:
        self.fake = fake
        self.tmp_path = tmp_path
        self.model_path = tmp_path / "model.json"
        self.sink = Sink()
        self.states: list[ConnState] = []
        self.store = EntityStore()
        self.entities = EntitySession(self.store, Changes())
        self.templates = TemplateSession()
        self.seq = StartupSequence(
            config, self.entities, self.templates, self.sink,
            model_path=self.model_path, state_logger=self.states.append,
            section_visibility=section_visibility, translation_sink=translation_sink,
            implicit_entities=implicit_entities,
        )
        self.conns: list[HAConnection] = []
        self.tasks: list[asyncio.Task[None]] = []

    async def start(self) -> tuple[HAConnection, asyncio.Task[None]]:
        self.fake.connected.clear()
        conn = HAConnection(
            self.fake.url, TOKEN, AuthLatch(self.tmp_path / "latch.json"),
            aiohttp.ClientSession, lambda: NOW,
        )
        await conn.connect()
        self.conns.append(conn)
        self.seq.on_state(ConnState.CONNECTED)
        task = asyncio.create_task(self.seq.on_connected(conn))
        self.tasks.append(task)
        return conn, task

    async def close(self) -> None:
        for conn in self.conns:
            await conn.close()
        for task in self.tasks:
            await asyncio.gather(task, return_exceptions=True)
        await self.entities.close()


@pytest.fixture
async def make_rig(fake: FakeHA, tmp_path: Path) -> AsyncIterator[Callable[..., Rig]]:
    rigs: list[Rig] = []

    def make(
        config: Config | None = None,
        section_visibility: bool = False,
        translation_sink: TranslationSink | None = None,
        implicit_entities: bool = False,
    ) -> Rig:
        rig = Rig(
            fake, tmp_path, config or Config(camera_allowlist=(CAMERA,)), section_visibility,
            translation_sink, implicit_entities,
        )
        rigs.append(rig)
        return rig

    yield make
    for rig in rigs:
        await rig.close()


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(TIMEOUT):
        while not condition():
            await asyncio.sleep(0)


def types(fake: FakeHA) -> list[str]:
    return [c["type"] for c in fake.commands]


FETCH_TYPES = [
    "supported_features", "auth/current_user", *["subscribe_events"] * 7, "get_config",
    "config/entity_registry/list", "config/device_registry/list",
    "config/area_registry/list", "config/floor_registry/list", "config/label_registry/list",
    "get_states", "lovelace/config", "subscribe_entities", "render_template",
]


SECTION_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{
            "visibility": [{"condition": "state", "entity": "input_boolean.guest", "state": "on"}],
            "cards": [{"type": "tile", "entity": "light.kitchen"}],
        }],
    }]
}


@pytest.mark.parametrize("opt_in", [False, True])
async def test_section_visibility_ids_are_subscribed_only_when_asked(
    fake: FakeHA, make_rig: Callable[..., Rig], opt_in: bool
) -> None:
    fake.results["lovelace/config"] = lambda _d: SECTION_DASHBOARD
    rig = make_rig(section_visibility=opt_in)
    assert rig.seq.user_id is None
    await rig.start()
    await fake.wait_command(lambda: "subscribe_entities" in types(fake))
    ids = fake.of_type("subscribe_entities")[0]["entity_ids"]
    assert ("input_boolean.guest" in ids) is opt_in
    assert "light.kitchen" in ids
    assert rig.seq.user_id is None  # the fake sends no id


async def test_user_id_is_taken_from_the_connection(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    fake.user_id = "abc123"
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "subscribe_entities" in types(fake))
    assert rig.seq.user_id == "abc123"


async def test_the_sequence_keeps_the_get_config_time_zone(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    rig = make_rig()
    assert rig.seq.time_zone is None
    assert rig.seq.location == (None, None, None)
    assert rig.seq.miles is False
    await rig.start()
    await fake.wait_command(lambda: "subscribe_entities" in types(fake))
    assert rig.seq.time_zone == "America/Chicago"
    assert rig.seq.location == (12.3456, 65.4321, 7)
    assert rig.seq.miles is True  # the unit system's length is "mi"


async def test_message_order_ids_and_handoff_payloads(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert types(fake) == FETCH_TYPES
    assert [c["id"] for c in fake.commands] == list(range(1, len(FETCH_TYPES) + 1))
    by_type = {c["type"]: c for c in fake.commands}
    assert [c["event_type"] for c in fake.of_type("subscribe_events")] == [
        "core_config_updated", "lovelace_updated", "entity_registry_updated",
        "device_registry_updated", "area_registry_updated", "floor_registry_updated",
        "label_registry_updated",
    ]
    assert by_type["lovelace/config"]["force"] is False
    assert "url_path" not in by_type["lovelace/config"]
    ids = by_type["subscribe_entities"]["entity_ids"]
    assert set(ids) == {*CONTROL_IDS, CAMERA, "light.kitchen"}
    assert by_type["render_template"]["template"] == TEMPLATE
    assert by_type["render_template"]["variables"]["user"] == "Panel User"
    assert rig.seq.startup_complete.is_set()
    assert rig.states == [ConnState.CONNECTED]


async def test_the_sequence_without_energy_sends_exactly_the_same_commands(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    fake.results["lovelace/config"] = lambda _d: {"views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "tile", "entity": "light.kitchen"},
                                {"type": "markdown", "content": TEMPLATE},
                                {"type": "energy-usage-graph"}]}],
    }]}
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert types(fake) == FETCH_TYPES
    assert not [c for c in fake.commands if c["type"].startswith(("energy/", "recorder/"))]


async def test_the_sequence_without_calendars_sends_exactly_the_same_commands(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    fake.results["lovelace/config"] = lambda _d: {"views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "tile", "entity": "light.kitchen"},
                                {"type": "markdown", "content": TEMPLATE},
                                {"type": "calendar", "entities": ["calendar.home"]}]}],
    }]}
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert types(fake) == FETCH_TYPES
    assert not [c for c in fake.commands if c["type"].startswith("calendar/")]


def _windrose_dashboard(direction: str, speed: str) -> dict[str, Any]:
    return {"views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [
            {"type": "tile", "entity": "light.kitchen"},
            {"type": "markdown", "content": TEMPLATE},
            {"type": "custom:windrose-card",
             "wind_direction_entity": {"entity": direction},
             "windspeed_entities": [{"entity": speed}]},
        ]}],
    }]}


class RecordingHistory:
    def __init__(self) -> None:
        self.requests: list[tuple[HistoryRequest, ...]] = []
        self.connected = 0

    def set_requests(self, requests: tuple[HistoryRequest, ...]) -> None:
        self.requests.append(tuple(requests))

    async def on_connected(self, conn: HAConnection) -> None:
        self.connected += 1
        await conn.wait_closed()


async def test_the_sequence_without_history_sends_exactly_the_same_commands(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    fake.results["lovelace/config"] = lambda _d: _windrose_dashboard("sensor.d", "sensor.s")
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert types(fake) == FETCH_TYPES
    assert not [c for c in fake.commands if c["type"].startswith("history/")]


async def test_the_sequence_hands_history_only_the_named_ids_and_follows_a_reimport(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    dashboard = {"value": _windrose_dashboard("sensor.d", "sensor.s")}
    fake.results["lovelace/config"] = lambda _d: dashboard["value"]
    rig = make_rig()
    history = RecordingHistory()

    async def no_wait(delay: float) -> None:
        if delay == startup.RETRY_SECONDS:
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    rig.seq = StartupSequence(
        Config(camera_allowlist=(CAMERA,)), rig.entities, rig.templates, rig.sink,
        model_path=rig.model_path, state_logger=rig.states.append, sleep=no_wait,
        history=history,
    )
    conn, _task = await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert types(fake) == FETCH_TYPES  # the stub sends nothing itself
    assert history.connected == 1
    assert history.requests == [
        (HistoryRequest("sensor.d", 24), HistoryRequest("sensor.s", 24))]
    dashboard["value"] = _windrose_dashboard("sensor.d2", "sensor.s")
    (sub,) = [c for c in fake.of_type("subscribe_events") if c["event_type"] == "lovelace_updated"]
    await fake.push(sub["id"], {"event_type": "lovelace_updated", "data": {"url_path": None}})
    await conn.ping()
    await until(lambda: len(history.requests) == 2)
    assert history.requests[1] == (
        HistoryRequest("sensor.d2", 24), HistoryRequest("sensor.s", 24))
    assert history.connected == 1


def _forecast_dashboard(with_radar: bool) -> dict[str, Any]:
    cards: list[dict[str, Any]] = [
        {"type": "tile", "entity": "light.kitchen"}, {"type": "markdown", "content": TEMPLATE},
        {"type": "weather-forecast", "entity": "weather.home"},
    ]
    if with_radar:
        cards.append({"type": "custom:weatherwise-card"})
    return {"views": [{"path": "home", "type": "sections", "sections": [{"cards": cards}]}]}


class RecordingForecasts:
    def __init__(self) -> None:
        self.sets: list[tuple[str, ...]] = []
        self.connected = 0

    def set_entities(self, ids: tuple[str, ...]) -> None:
        self.sets.append(tuple(ids))

    async def on_connected(self, conn: HAConnection) -> None:
        self.connected += 1
        await conn.wait_closed()


async def test_the_sequence_without_forecasts_sends_exactly_the_same_commands(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    fake.results["lovelace/config"] = lambda _d: _forecast_dashboard(True)
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert types(fake) == FETCH_TYPES
    assert not [c for c in fake.commands if c["type"].startswith("weather/")]


async def test_a_reimport_that_adds_or_removes_the_radar_card_changes_the_forecast_set(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    dashboard = {"value": _forecast_dashboard(False)}
    fake.results["lovelace/config"] = lambda _d: dashboard["value"]
    rig = make_rig()
    forecasts = RecordingForecasts()

    async def no_wait(delay: float) -> None:
        if delay == startup.RETRY_SECONDS:
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    rig.seq = StartupSequence(
        Config(camera_allowlist=(CAMERA,)), rig.entities, rig.templates, rig.sink,
        model_path=rig.model_path, state_logger=rig.states.append, sleep=no_wait,
        forecasts=forecasts,
    )
    conn, _task = await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert types(fake) == FETCH_TYPES  # the stub sends nothing itself
    assert forecasts.connected == 1
    assert forecasts.sets == [()]  # a weather card alone asks for no forecast
    (sub,) = [c for c in fake.of_type("subscribe_events") if c["event_type"] == "lovelace_updated"]
    for count, with_radar, expected in ((2, True, ("weather.home",)), (3, False, ())):
        dashboard["value"] = _forecast_dashboard(with_radar)
        await fake.push(sub["id"], {"event_type": "lovelace_updated", "data": {"url_path": None}})
        await conn.ping()
        await until(lambda count=count: len(forecasts.sets) == count)
        assert forecasts.sets[-1] == expected
    assert forecasts.connected == 1


async def test_the_configured_forecast_entity_is_handed_off_and_kept_on_a_reimport(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    dashboard = {"value": _forecast_dashboard(True)}
    fake.results["lovelace/config"] = lambda _d: dashboard["value"]
    rig = make_rig()
    forecasts = RecordingForecasts()

    async def no_wait(delay: float) -> None:
        if delay == startup.RETRY_SECONDS:
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    rig.seq = StartupSequence(
        Config(camera_allowlist=(CAMERA,), forecast_entity="weather.hourly"), rig.entities,
        rig.templates, rig.sink, model_path=rig.model_path, state_logger=rig.states.append,
        sleep=no_wait, forecasts=forecasts,
    )
    conn, _task = await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    strip = ("weather.hourly",)  # the strip's alone: the weather card asks for no forecast
    assert forecasts.sets == [strip]
    (sub,) = [c for c in fake.of_type("subscribe_events") if c["event_type"] == "lovelace_updated"]
    for count, with_radar, expected in ((2, False, ()), (3, True, strip)):
        dashboard["value"] = _forecast_dashboard(with_radar)
        await fake.push(sub["id"], {"event_type": "lovelace_updated", "data": {"url_path": None}})
        await conn.ping()
        await until(lambda count=count: len(forecasts.sets) == count)
        assert forecasts.sets[-1] == expected


def _horizon_dashboard(with_card: bool) -> dict[str, Any]:
    cards: list[dict[str, Any]] = [
        {"type": "tile", "entity": "light.kitchen"}, {"type": "markdown", "content": TEMPLATE},
    ]
    if with_card:
        cards.append({"type": "custom:horizon-card"})
    return {"views": [{"path": "home", "type": "sections", "sections": [{"cards": cards}]}]}


@pytest.mark.parametrize("opt_in", [False, True])
async def test_sun_is_subscribed_for_a_horizon_card_only_when_asked(
    fake: FakeHA, make_rig: Callable[..., Rig], opt_in: bool
) -> None:
    fake.results["lovelace/config"] = lambda _d: _horizon_dashboard(True)
    rig = make_rig(implicit_entities=opt_in)
    await rig.start()
    await fake.wait_command(lambda: "subscribe_entities" in types(fake))
    ids = fake.of_type("subscribe_entities")[0]["entity_ids"]
    assert ("sun.sun" in ids) is opt_in
    assert "light.kitchen" in ids


async def test_a_reimport_that_adds_or_removes_the_horizon_card_changes_the_set(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    dashboard = {"value": _horizon_dashboard(False)}
    fake.results["lovelace/config"] = lambda _d: dashboard["value"]
    rig = make_rig()

    async def no_wait(delay: float) -> None:
        if delay == startup.RETRY_SECONDS:
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    rig.seq = StartupSequence(
        Config(camera_allowlist=(CAMERA,)), rig.entities, rig.templates, rig.sink,
        model_path=rig.model_path, state_logger=rig.states.append, sleep=no_wait,
        implicit_entities=True,
    )
    conn, _task = await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert "sun.sun" not in fake.of_type("subscribe_entities")[0]["entity_ids"]
    (sub,) = [c for c in fake.of_type("subscribe_events") if c["event_type"] == "lovelace_updated"]
    for count, with_card in ((2, True), (3, False)):
        dashboard["value"] = _horizon_dashboard(with_card)
        await fake.push(sub["id"], {"event_type": "lovelace_updated", "data": {"url_path": None}})
        await conn.ping()
        await until(lambda count=count: len(fake.of_type("subscribe_entities")) == count)
        latest = fake.of_type("subscribe_entities")[-1]["entity_ids"]
        assert ("sun.sun" in latest) is with_card


async def test_config_is_logged_without_any_url_or_location(
    fake: FakeHA, make_rig: Callable[..., Rig], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    text = "\n".join(r.getMessage() for r in caplog.records)
    for wanted in ("America/Chicago", "2026.12.0", "length=mi", "temperature=degF"):
        assert wanted in text
    for secret in (URL_SENTINEL, "internal-sentinel", "12.3456", "65.4321"):
        assert secret not in text


async def test_starting_then_event_then_running_imports_exactly_once(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    states = ["STARTING", "RUNNING"]
    fake.results["get_config"] = lambda _d: {**CONFIG_RESULT, "state": states.pop(0)}
    rig = make_rig()
    conn, _ = await rig.start()
    await fake.wait_command(lambda: len(fake.of_type("get_config")) == 1)
    await conn.ping()  # the server has handled everything sent before the ping
    registry = [t for t in types(fake) if t.startswith("config/") or t == "get_states"]
    assert registry == []
    assert fake.of_type("lovelace/config") == []
    assert rig.sink.models == []
    assert not rig.model_path.exists()
    assert not rig.seq.startup_complete.is_set()
    (sub,) = [c for c in fake.of_type("subscribe_events")
              if c["event_type"] == "core_config_updated"]
    await fake.push(sub["id"], {"event_type": "core_config_updated", "data": {}})
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert len(fake.of_type("get_config")) == 2
    assert len(fake.of_type("lovelace/config")) == 1
    assert len(fake.of_type("get_states")) == 1
    assert len(rig.sink.models) == 1
    assert rig.model_path.exists()


async def test_model_is_published_once_and_not_again_on_an_identical_connection(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert len(rig.sink.models) == 1
    saved = rig.model_path.read_bytes()
    await fake.drop()
    await rig.tasks[0]
    fake.commands.clear()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert len(fake.of_type("lovelace/config")) == 1
    assert len(rig.sink.models) == 1
    assert rig.model_path.read_bytes() == saved
    assert rig.seq.startup_complete.is_set()


async def test_a_changed_dashboard_is_published_again(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    await fake.drop()
    await rig.tasks[0]
    fake.commands.clear()
    changed = json.loads(json.dumps(DASHBOARD))
    changed["views"][0]["sections"][0]["cards"].append({"type": "tile", "entity": "light.new"})
    fake.results["lovelace/config"] = lambda _d: changed
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert len(rig.sink.models) == 2
    assert rig.sink.models[0][1] != rig.sink.models[1][1]


async def test_lovelace_error_keeps_the_last_good_model_logs_only_the_code_and_stays_up(
    fake: FakeHA, make_rig: Callable[..., Rig], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    saved = rig.model_path.read_bytes()
    await fake.drop()
    await rig.tasks[0]
    fake.commands.clear()

    def reject(data: dict[str, Any]) -> tuple[str, str] | None:
        return ("error", YAML_SENTINEL) if data["type"] == "lovelace/config" else None

    fake.reject = reject
    conn, task = await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert not task.done()
    assert rig.model_path.read_bytes() == saved
    assert len(rig.sink.models) == 1
    ids = next(c for c in fake.commands if c["type"] == "subscribe_entities")["entity_ids"]
    assert "light.kitchen" in ids
    assert len(fake.of_type("render_template")) == 1
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "lovelace/config failed (error)" in text
    assert YAML_SENTINEL not in text
    assert not conn.close_reason


async def test_a_registry_list_error_ends_the_session(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    def reject(data: dict[str, Any]) -> tuple[str, str] | None:
        return ("unknown_error", "x") if data["type"] == "config/area_registry/list" else None

    fake.reject = reject
    rig = make_rig()
    _, task = await rig.start()
    async with asyncio.timeout(TIMEOUT):
        with pytest.raises(CommandError):
            await task
    sent = types(fake)
    assert sent[-1] == "config/area_registry/list"
    assert "get_states" not in sent
    assert "lovelace/config" not in sent
    assert rig.sink.models == []
    assert not rig.seq.startup_complete.is_set()


async def test_first_boot_with_a_lovelace_error_hands_off_the_control_set_and_cameras(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    def reject(data: dict[str, Any]) -> tuple[str, str] | None:
        return ("config_not_found", "none") if data["type"] == "lovelace/config" else None

    fake.reject = reject
    rig = make_rig()
    _, task = await rig.start()
    await fake.wait_command(lambda: "subscribe_entities" in types(fake))
    (sub,) = fake.of_type("subscribe_entities")
    assert sorted(sub["entity_ids"]) == sorted([*CONTROL_IDS, CAMERA])
    await until(lambda: rig.seq.startup_complete.is_set())
    assert fake.of_type("render_template") == []
    assert rig.sink.models == []
    assert load_model(rig.model_path).status is LoadStatus.MISSING
    assert not task.done()


async def test_is_stale_turns_false_after_the_snapshot_through_the_fan_out(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "subscribe_entities" in types(fake))
    (sub,) = fake.of_type("subscribe_entities")
    assert rig.entities.is_stale
    snapshot = {"a": {"light.kitchen": {"s": "on", "a": {}, "c": "ctx", "lc": 1.0}}}
    await fake.push(sub["id"], snapshot)
    await until(lambda: not rig.entities.is_stale)
    assert "light.kitchen" in rig.store
    rig.seq.on_state(ConnState.RECONNECTING)
    assert rig.entities.is_stale
    assert rig.states[-1] is ConnState.RECONNECTING


async def test_save_failure_retried_on_reimport(
    fake: FakeHA, make_rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    real_save = startup.save_model
    calls: list[int] = []

    def flaky(model: Dashboard, path: Path) -> str:
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk full")
        return real_save(model, path)

    async def no_wait(delay: float) -> None:
        if delay == startup.RETRY_SECONDS:
            await asyncio.Event().wait()  # the timer retry is covered by its own test
        await asyncio.sleep(0)

    monkeypatch.setattr(startup, "save_model", flaky)
    rig = make_rig()
    rig.seq = StartupSequence(
        Config(camera_allowlist=(CAMERA,)), rig.entities, rig.templates, rig.sink,
        model_path=rig.model_path, state_logger=rig.states.append, sleep=no_wait,
    )
    conn, _task = await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert len(calls) == 1
    assert not rig.model_path.exists()
    assert len(rig.sink.models) == 1
    (sub,) = [c for c in fake.of_type("subscribe_events") if c["event_type"] == "lovelace_updated"]
    await fake.push(sub["id"], {"event_type": "lovelace_updated", "data": {"url_path": None}})
    await conn.ping()
    await until(lambda: len(calls) == 2)
    loaded = load_model(rig.model_path)
    assert loaded.status is LoadStatus.OK
    assert loaded.model is not None
    assert model_hash(loaded.model) == rig.sink.models[0][1]
    assert len(rig.sink.models) == 1  # the hash did not change, so nothing is published again


async def test_failed_save_is_retried_by_the_60s_timer_and_clears_unreadable(
    fake: FakeHA, make_rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    real_save = startup.save_model
    calls: list[int] = []
    gates: list[asyncio.Future[None]] = []
    delays: list[float] = []

    def flaky(model: Dashboard, path: Path) -> str:
        calls.append(1)
        if len(calls) == 1:
            raise OSError("disk full")
        return real_save(model, path)

    async def sleep(delay: float) -> None:
        delays.append(delay)
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        gates.append(future)
        await future  # released by the test: the clock only moves when it says so

    monkeypatch.setattr(startup, "save_model", flaky)
    rig = make_rig()
    rig.model_path.write_bytes(b"{not json")
    rig.seq = StartupSequence(
        Config(camera_allowlist=(CAMERA,)), rig.entities, rig.templates, rig.sink,
        model_path=rig.model_path, state_logger=rig.states.append, sleep=sleep,
    )
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert len(calls) == 1
    assert rig.seq.model_unreadable is True  # the failed save leaves the flag set
    await until(lambda: delays == [startup.RETRY_SECONDS])
    gates[0].set_result(None)  # 60 s pass
    await until(lambda: len(calls) == 2)
    await until(lambda: not rig.seq.model_unreadable)
    assert load_model(rig.model_path).status is LoadStatus.OK
    assert len(calls) == 2  # the saved hash caught up, so no further tick is armed
    assert delays == [startup.RETRY_SECONDS]


async def test_sink_error_logged_without_text(
    fake: FakeHA, make_rig: Callable[..., Rig], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rig = make_rig()

    def boom(_model: Dashboard, _hash: str) -> None:
        raise ValueError("SECRET-MODEL-TEXT")

    rig.sink.on_model = boom  # type: ignore[method-assign]
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert "ValueError" in caplog.text
    assert "SECRET-MODEL-TEXT" not in caplog.text
    assert "Traceback" not in caplog.text
    assert all(r.exc_info is None for r in caplog.records)


async def test_model_unreadable_exposed(fake: FakeHA, make_rig: Callable[..., Rig]) -> None:
    rig = make_rig()
    rig.model_path.write_bytes(b"{not json")
    assert rig.seq.model_unreadable is False  # nothing is loaded before the first connection

    def reject(data: dict[str, Any]) -> tuple[str, str] | None:
        return ("error", "x") if data["type"] == "lovelace/config" else None

    fake.reject = reject
    await rig.start()
    await fake.wait_command(lambda: "subscribe_entities" in types(fake))
    assert rig.seq.model_unreadable is True
    await fake.drop()
    await rig.tasks[0]
    fake.reject = None
    await rig.start()
    await until(lambda: bool(rig.sink.models))
    assert rig.seq.model_unreadable is False
    assert load_model(rig.model_path).status is LoadStatus.OK


def _bare_seq(tmp_path: Path) -> StartupSequence:
    return StartupSequence(
        Config(camera_allowlist=(CAMERA,)), EntitySession(EntityStore(), Changes()),
        TemplateSession(), Sink(), model_path=tmp_path / "model.json",
    )


def _good_model(tmp_path: Path) -> tuple[Dashboard, str]:
    result = import_dashboard(DASHBOARD, Registries.from_payloads(), {}, PolicyInputs(Config()))
    assert result.model is not None
    save_model(result.model, tmp_path / "model.json")
    return result.model, result.model_hash


def test_load_last_good_reads_a_good_model_without_network(tmp_path: Path) -> None:
    model, digest = _good_model(tmp_path)
    seq = _bare_seq(tmp_path)
    got = seq.load_last_good()
    assert got.status is LoadStatus.OK
    assert got.model == model
    assert got.model_hash == digest
    assert got.unreadable is False
    assert seq.model_unreadable is False


def test_load_last_good_hashes_the_model_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _model, digest = _good_model(tmp_path)
    calls: list[Dashboard] = []
    real = pipeline.model_hash

    def counting(model: Dashboard) -> str:
        calls.append(model)
        return real(model)

    monkeypatch.setattr(pipeline, "model_hash", counting)
    monkeypatch.setattr(startup, "model_hash", counting, raising=False)
    got = _bare_seq(tmp_path).load_last_good()
    assert got.model_hash == digest
    assert len(calls) == 1  # load_model's own check, and no second pass here


def test_load_last_good_missing_model(tmp_path: Path) -> None:
    seq = _bare_seq(tmp_path)
    got = seq.load_last_good()
    assert got == startup.LastGood(LoadStatus.MISSING)
    assert seq.model_unreadable is False


def test_load_last_good_unreadable_model(tmp_path: Path) -> None:
    (tmp_path / "model.json").write_bytes(b"{not json")
    seq = _bare_seq(tmp_path)
    got = seq.load_last_good()
    assert got.status is LoadStatus.UNREADABLE
    assert got.unreadable is True
    assert got.model is None
    assert seq.model_unreadable is True


def test_load_last_good_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _good_model(tmp_path)
    calls: list[Path] = []
    real = startup.load_model

    def counting(path: Path) -> Any:
        calls.append(path)
        return real(path)

    monkeypatch.setattr(startup, "load_model", counting)
    seq = _bare_seq(tmp_path)
    first = seq.load_last_good()
    (tmp_path / "model.json").unlink()
    assert seq.load_last_good() is first
    assert len(calls) == 1


async def test_on_connected_does_not_reload_after_load_last_good(
    fake: FakeHA, make_rig: Callable[..., Rig], monkeypatch: pytest.MonkeyPatch
) -> None:
    rig = make_rig()
    model, _digest = _good_model(rig.tmp_path)
    calls: list[Path] = []
    real = startup.load_model

    def counting(path: Path) -> Any:
        calls.append(path)
        return real(path)

    monkeypatch.setattr(startup, "load_model", counting)
    assert rig.seq.load_last_good().model == model
    await rig.start()
    await fake.wait_command(lambda: "subscribe_entities" in types(fake))
    assert len(calls) == 1


async def test_get_states_not_list_aborts(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    fake.results["get_states"] = lambda _d: {}
    rig = make_rig()
    _, task = await rig.start()
    async with asyncio.timeout(TIMEOUT):
        with pytest.raises(startup.StartupError, match="get_states result is not a list"):
            await task
    assert not rig.model_path.exists()
    assert rig.sink.models == []
    assert "lovelace/config" not in types(fake)


async def test_logged_config_text_escaped(
    fake: FakeHA, make_rig: Callable[..., Rig], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    states = ["NOT_RUNNING\r\x1b[2J", "RUNNING"]
    fake.results["get_config"] = lambda _d: {
        **CONFIG_RESULT, "time_zone": "UTC\nERROR forged", "state": states.pop(0)
    }
    rig = make_rig()
    conn, _ = await rig.start()
    await fake.wait_command(lambda: len(fake.of_type("get_config")) == 1)
    await conn.ping()
    messages = [r.getMessage() for r in caplog.records if "get_config" in r.getMessage()
                or "not running" in r.getMessage()]
    assert messages
    for message in messages:
        for bad in ("\n", "\r", "\x1b"):
            assert bad not in message
    assert any("UTC\\nERROR forged" in m for m in messages)


# --- translations (M3.4, E9) ----------------------------------------------------------------

DOOR_KEY = "component.binary_sensor.entity_component.door.state.on"
LOCK_KEY = "component.demo.entity.lock.front.state.locked"


class TranslationRecorder:
    def __init__(self) -> None:
        self.tables: list[Translations] = []

    def on_translations(self, translations: Translations) -> None:
        self.tables.append(translations)


def _translation_results(fake: FakeHA, door: str = "Open") -> None:
    def answer(data: dict[str, Any]) -> dict[str, Any]:
        if data["category"] == "entity_component":
            return {"resources": {DOOR_KEY: door}}
        return {"resources": {LOCK_KEY: "Locked up"}}

    fake.results["frontend/get_translations"] = answer


async def _started_with_translations(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> tuple[Rig, HAConnection, TranslationRecorder]:
    recorder = TranslationRecorder()
    rig = make_rig(translation_sink=recorder)
    conn, _task = await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    return rig, conn, recorder


async def test_without_a_translation_sink_nothing_is_sent(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert types(fake) == FETCH_TYPES
    assert fake.of_type("frontend/get_translations") == []


async def test_with_a_sink_both_categories_follow_lovelace_config(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    _translation_results(fake)
    _rig, conn, recorder = await _started_with_translations(fake, make_rig)
    await conn.ping()
    sent = fake.of_type("frontend/get_translations")
    assert [(c["language"], c["category"]) for c in sent] == [
        ("en", "entity_component"), ("en", "entity"),
    ]
    order = types(fake)
    assert order.index("frontend/get_translations") > order.index("lovelace/config")
    assert len(recorder.tables) == 1
    assert recorder.tables[0].table == {DOOR_KEY: "Open", LOCK_KEY: "Locked up"}


async def test_a_command_error_keeps_the_session_and_logs_only_the_code(
    fake: FakeHA, make_rig: Callable[..., Rig], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake.reject = lambda d: (
        ("unknown_error", "translation text must not be read")
        if d["type"] == "frontend/get_translations" else None
    )
    rig, _conn, recorder = await _started_with_translations(fake, make_rig)
    assert recorder.tables == []
    assert rig.seq.startup_complete.is_set()
    assert "frontend/get_translations failed (unknown_error)" in caplog.text
    assert "translation text must not be read" not in caplog.text


@pytest.mark.parametrize("result", [None, [], "text", {"resources": []}, {"other": {}}])
async def test_a_malformed_result_publishes_nothing_and_keeps_the_session(
    fake: FakeHA, make_rig: Callable[..., Rig], result: Any
) -> None:
    fake.results["frontend/get_translations"] = lambda _d: result
    rig, _conn, recorder = await _started_with_translations(fake, make_rig)
    assert recorder.tables == []
    assert rig.seq.startup_complete.is_set()


async def test_a_reconnect_fetches_again_and_publishes_only_a_changed_table(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    _translation_results(fake)
    rig, _conn, recorder = await _started_with_translations(fake, make_rig)

    async def reconnect(door: str) -> None:
        await fake.drop()
        await rig.tasks[-1]
        _translation_results(fake, door)
        done = len(fake.of_type("render_template")) + 1
        conn, _task = await rig.start()
        await fake.wait_command(lambda: len(fake.of_type("render_template")) >= done)
        await conn.ping()

    await reconnect("Open")
    await reconnect("Ajar")
    assert len(fake.of_type("frontend/get_translations")) == 6
    assert [t.table[DOOR_KEY] for t in recorder.tables] == ["Open", "Ajar"]


async def test_a_failed_refetch_keeps_the_last_table(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    _translation_results(fake)
    rig, _conn, recorder = await _started_with_translations(fake, make_rig)
    await fake.drop()
    await rig.tasks[-1]
    fake.reject = (
        lambda d: ("unknown_error", "x") if d["type"] == "frontend/get_translations" else None
    )
    conn, task = await rig.start()
    await fake.wait_command(lambda: len(fake.of_type("render_template")) >= 2)
    await conn.ping()
    assert not task.done()
    assert len(recorder.tables) == 1


async def test_template_result_follows_the_session_and_hides_the_user_name(
    fake: FakeHA, make_rig: Callable[..., Rig], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    model = rig.sink.models[-1][0]
    nodes = {n.type: n for n in model.live_nodes()}
    assert rig.seq.template_result(nodes["tile"]) is None
    pending = rig.seq.template_result(nodes["markdown"])
    assert pending is not None
    assert pending.stale and pending.text is None
    await until(lambda: rig.templates.subscription_count == 1)
    await fake.push(fake.of_type("render_template")[0]["id"], {"result": "hello"})
    await until(lambda: (rig.seq.template_result(nodes["markdown"]) or pending).text == "hello")
    done = rig.seq.template_result(nodes["markdown"])
    assert done is not None and not done.stale
    assert "Panel User" not in repr(rig.seq)
    assert "Panel User" not in caplog.text


async def test_a_dashboard_that_cannot_be_read_or_imported_is_reported_until_the_next_good_one(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    rig = make_rig()
    await rig.start()
    await until(lambda: rig.seq.startup_complete.is_set())
    assert not rig.seq.import_failed
    good = fake.results["lovelace/config"]
    fake.results["lovelace/config"] = lambda _d: {"views": "nonsense"}
    event = next(d for d in fake.of_type("subscribe_events")
                 if d["event_type"] == "lovelace_updated")
    await fake.push(event["id"], {"event_type": "lovelace_updated", "data": {"url_path": None}})
    await until(lambda: rig.seq.import_failed)
    fake.results["lovelace/config"] = good
    await fake.push(event["id"], {"event_type": "lovelace_updated", "data": {"url_path": None}})
    await until(lambda: not rig.seq.import_failed)


async def test_an_old_dashboard_stays_reported_while_home_assistant_starts(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    rig = make_rig()
    await rig.start()
    await until(lambda: rig.seq.startup_complete.is_set())
    fake.reject = lambda data: ("error", "x") if data["type"] == "lovelace/config" else None
    await fake.drop()
    await rig.start()
    await until(lambda: rig.seq.import_failed)
    fake.results["get_config"] = lambda _d: {**CONFIG_RESULT, "state": "STARTING"}
    asked = len(fake.of_type("get_config"))
    await fake.drop()
    await rig.start()
    await fake.wait_command(lambda: len(fake.of_type("get_config")) > asked)
    assert rig.seq.import_failed
