"""render_template subscriptions against the shared fake Home Assistant on 127.0.0.1.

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
from hapanel.engine.fake import read_scenario
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.conn import ConnectionClosed, HAConnection
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.ha.templates import (
    ERR_COMMAND_PREFIX,
    ERR_RENDER,
    ERR_RESULT_TYPE,
    TemplateResult,
    TemplateSession,
    TemplateSpec,
    _templated_fields,
    collect_templates,
    js_text,
    make_spec,
    markdown_spec,
    skipped_templates,
)
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import Dashboard, PolicyInputs, build_model
from hapanel.engine.importer.pipeline import import_dashboard

NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)
SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
SENTINEL = "SENTINEL-unknown-key-value"
RESULT_TEXT = "RESULT-TEXT-must-not-be-logged"


class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def build(cards: list[Any]) -> Dashboard:
    config = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": cards}]}]}
    registries = Registries.from_payloads(entities=[], areas=[])
    states = {"light.a": EntityState("light.a", "on", {})}
    return build_model(config, registries, states, PolicyInputs(_Actions()))


def md(content: str, **extra: Any) -> dict[str, Any]:
    return {"type": "markdown", "content": content, **extra}


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA()
    await ha.start()
    yield ha
    await ha.stop()


@pytest.fixture
async def connect(fake: FakeHA, tmp_path: Path) -> AsyncIterator[Callable[[], Any]]:
    conns: list[HAConnection] = []

    async def make() -> HAConnection:
        fake.connected.clear()
        conn = HAConnection(
            fake.url, TOKEN, AuthLatch(tmp_path / "latch.json"), aiohttp.ClientSession, lambda: NOW
        )
        await conn.connect()
        conns.append(conn)
        return conn

    yield make
    for conn in conns:
        await conn.close()


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(TIMEOUT):
        while not condition():
            await asyncio.sleep(0)


class Running:
    """A session held on one connection by a task, so the test can drive events."""

    def __init__(self, session: TemplateSession, conn: HAConnection) -> None:
        self.session = session
        self.conn = conn
        self.task = asyncio.create_task(session.on_connected(conn))

    async def stop(self) -> None:
        await self.conn.close()
        async with asyncio.timeout(TIMEOUT):
            await self.task


async def start(session: TemplateSession, connect: Callable[[], Any]) -> Running:
    return Running(session, await connect())


def renders(fake: FakeHA) -> list[dict[str, Any]]:
    return fake.of_type("render_template")


async def wait_subscribed(
    fake: FakeHA, session: TemplateSession, sent: int, live: int | None = None
) -> None:
    """Wait until `sent` render_template commands arrived and `live` of them are answered."""
    await fake.wait_command(lambda: len(renders(fake)) >= sent)
    await until(lambda: session.subscription_count >= (sent if live is None else live))


def sub_id(fake: FakeHA, text: str) -> int:
    (cmd,) = [c for c in renders(fake) if c["template"] == text]
    return int(cmd["id"])


# --- collection -------------------------------------------------------------------------------


def test_duplicate_specs_share_one_key_and_distinct_variables_give_two() -> None:
    model = build([md("{{ 1 }}"), md("{{ 1 }}"), md("{{ 1 }}", title="other"), md("plain text")])
    specs = collect_templates(model, "Panel User")
    assert len(specs) == 2
    assert len({s.key for s in specs}) == 2
    assert {s.template for s in specs} == {"{{ 1 }}"}


def test_variables_hold_type_and_validated_fields_only() -> None:
    model = build([md("{{ config.title }}", title="T", secret_unknown=SENTINEL)])
    (spec,) = collect_templates(model, "Panel User")
    assert spec.variables["user"] == "Panel User"
    config = spec.variables["config"]
    assert config["type"] == "markdown"
    assert config["title"] == "T"
    assert "secret_unknown" not in config
    assert SENTINEL not in json.dumps(spec.variables) + spec.key


def test_a_none_user_name_is_part_of_the_key() -> None:
    model = build([md("{{ user }}")])
    (named,) = collect_templates(model, "Panel User")
    (anonymous,) = collect_templates(model, None)
    assert named.key != anonymous.key


def test_dropped_html_template_card_and_dropped_popup_subscribe_nothing() -> None:
    popup = {
        "type": "custom:bubble-card", "card_type": "pop-up", "hash": "#unreached",
        "cards": [md("{{ 'in popup' }}")],
    }
    model = build([
        {"type": "custom:html-template-card", "content": "{{ 'html' }}"},
        popup,
    ])
    assert [p.card_class.value for p in model.popups] == ["dropped"]
    assert collect_templates(model, "Panel User") == []
    assert skipped_templates(model) == []


def test_a_live_popup_markdown_card_is_subscribed() -> None:
    popup = {
        "type": "custom:bubble-card", "card_type": "pop-up", "hash": "#room",
        "cards": [md("{{ 'in popup' }}")],
    }
    link = {
        "type": "tile", "entity": "light.a",
        "tap_action": {"action": "navigate", "navigation_path": "#room"},
    }
    specs = collect_templates(build([link, popup]), "u")
    assert [s.template for s in specs] == ["{{ 'in popup' }}"]


@pytest.mark.parametrize(
    ("value", "text"),
    [("abc", "abc"), (5, "5"), (1.0, "1"), (2.5, "2.5"), (1e21, "1e+21"), (True, "true"),
     (False, "false"), (None, None), ([1], None), ({"a": 1}, None)],
)
def test_js_text(value: Any, text: str | None) -> None:
    assert js_text(value) == text


def test_js_text_huge_int() -> None:
    assert js_text(10**400) == "Infinity"
    assert js_text(-(10**400)) == "-Infinity"


# --- subscriptions ----------------------------------------------------------------------------


async def test_the_subscribe_message_is_strict_and_reports_errors(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    model = build([md("hello {{ user }}", title="T", secret_unknown=SENTINEL)])
    session = TemplateSession()
    await session.set_specs(collect_templates(model, "Panel User"))
    running = await start(session, connect)
    await wait_subscribed(fake, session, 1)
    (msg,) = renders(fake)
    assert msg["strict"] is True
    assert msg["report_errors"] is True
    assert msg["variables"]["user"] == "Panel User"
    assert msg["variables"]["config"]["type"] == "markdown"
    assert msg["variables"]["config"]["title"] == "T"
    assert SENTINEL not in json.dumps(msg)
    await running.stop()


async def test_duplicate_cards_make_one_subscription(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    model = build([md("{{ 1 }}"), md("{{ 1 }}"), md("{{ 1 }}", title="x")])
    session = TemplateSession()
    await session.set_specs(collect_templates(model, "u"))
    running = await start(session, connect)
    await wait_subscribed(fake, session, 2)
    assert len(renders(fake)) == 2
    assert len({c["id"] for c in renders(fake)}) == 2
    await running.stop()


@pytest.mark.parametrize(
    ("result", "text", "error"),
    [
        ("hello", "hello", None),
        (7, "7", None),
        (1.0, "1", None),
        (0.5, "0.5", None),
        (True, "true", None),
        (False, "false", None),
        (None, None, ERR_RESULT_TYPE),
        ([1, 2], None, ERR_RESULT_TYPE),
        ({"a": 1}, None, ERR_RESULT_TYPE),
    ],
)
async def test_result_values(
    fake: FakeHA, connect: Callable[[], Any], result: Any, text: str | None, error: str | None
) -> None:
    spec = make_spec("{{ x }}", {})
    session = TemplateSession()
    await session.set_specs([spec])
    running = await start(session, connect)
    await wait_subscribed(fake, session, 1)
    assert session.result(spec) is not None
    assert session.result(spec).stale  # type: ignore[union-attr]
    await fake.push(sub_id(fake, "{{ x }}"), {"result": result, "listeners": {"all": True}})
    await until(lambda: not session.result(spec).stale)  # type: ignore[union-attr]
    got = session.result(spec)
    assert got is not None
    assert (got.text, got.error) == (text, error)
    await running.stop()


async def test_session_huge_int_result(fake: FakeHA, connect: Callable[[], Any]) -> None:
    spec = make_spec("{{ x }}", {})
    session = TemplateSession()
    await session.set_specs([spec])
    running = await start(session, connect)
    await wait_subscribed(fake, session, 1)
    await fake.push(sub_id(fake, "{{ x }}"), {"result": 10**400})
    await until(lambda: not session.result(spec).stale)  # type: ignore[union-attr]
    got = session.result(spec)
    assert got is not None
    assert (got.text, got.stale, got.error) == ("Infinity", False, None)
    await running.stop()


async def test_error_and_warning_events(fake: FakeHA, connect: Callable[[], Any]) -> None:
    spec = make_spec("{{ x }}", {})
    session = TemplateSession()
    await session.set_specs([spec])
    running = await start(session, connect)
    await wait_subscribed(fake, session, 1)
    sid = sub_id(fake, "{{ x }}")
    await fake.push(sid, {"result": "good"})
    await until(lambda: session.result(spec).text == "good")  # type: ignore[union-attr]
    await fake.push(sid, {"error": "careful", "level": "WARNING"})
    await until(lambda: session.result(spec).warnings == 1)  # type: ignore[union-attr]
    got = session.result(spec)
    assert got is not None
    assert (got.text, got.error) == ("good", None)
    await fake.push(sid, {"error": "UndefinedError: 'x' is undefined", "level": "ERROR"})
    await until(lambda: session.result(spec).error is not None)  # type: ignore[union-attr]
    got = session.result(spec)
    assert got is not None
    assert (got.text, got.error, got.warnings) == (None, ERR_RENDER, 1)
    await fake.push(sid, {"result": "again"})
    await until(lambda: session.result(spec).error is None)  # type: ignore[union-attr]
    assert session.result(spec).text == "again"  # type: ignore[union-attr]
    await running.stop()


async def test_a_command_error_marks_one_template_only(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    fake.reject = lambda d: (
        ("template_error", "bad") if d["type"] == "render_template" and "bad" in d["template"]
        else None
    )
    bad, good = make_spec("{{ bad }}", {}), make_spec("{{ good }}", {})
    session = TemplateSession()
    await session.set_specs([bad, good])
    running = await start(session, connect)
    await wait_subscribed(fake, session, 2, live=1)
    await until(lambda: session.result(bad).error is not None)  # type: ignore[union-attr]
    assert session.result(bad).error == ERR_COMMAND_PREFIX + "template_error"  # type: ignore[union-attr]
    await fake.push(sub_id(fake, "{{ good }}"), {"result": "fine"})
    await until(lambda: session.result(good).text == "fine")  # type: ignore[union-attr]
    assert not running.task.done()
    assert running.conn.close_reason is None
    await running.stop()


async def test_reconnect_resubscribes_with_new_ids_and_stays_stale(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    spec = make_spec("{{ x }}", {})
    session = TemplateSession()
    await session.set_specs([spec])
    first = await start(session, connect)
    await wait_subscribed(fake, session, 1)
    await fake.push(sub_id(fake, "{{ x }}"), {"result": "old"})
    await until(lambda: session.result(spec).text == "old")  # type: ignore[union-attr]
    await first.stop()
    assert session.result(spec).stale  # type: ignore[union-attr]
    assert session.result(spec).text == "old"  # type: ignore[union-attr]
    second = await start(session, connect)
    await wait_subscribed(fake, session, 2, live=1)
    ids = [c["id"] for c in renders(fake)]
    assert len(ids) == 2
    assert fake.connections == 2  # HA numbers ids per connection, so the new one is its own
    assert session.result(spec).stale  # type: ignore[union-attr]
    await fake.push(ids[1], {"result": "new"})
    await until(lambda: not session.result(spec).stale)  # type: ignore[union-attr]
    assert session.result(spec).text == "new"  # type: ignore[union-attr]
    await second.stop()


async def test_nested_card_fields_are_sent_as_plain_json(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    model = build(
        [
            md(
                "{{ config.title }}",
                title="T",
                grid_options={"columns": 6, "rows": "auto"},
                visibility=[{"condition": "state", "entity": "light.a", "state": "on"}],
                tap_action={"action": "none"},
            )
        ]
    )
    (spec,) = collect_templates(model, "Panel User")
    json.dumps(spec.variables)  # plain dicts and lists, no frozen maps or tuples
    assert "mappingproxy" not in spec.key
    session = TemplateSession()
    await session.set_specs([spec])
    running = await start(session, connect)
    await wait_subscribed(fake, session, 1)
    (msg,) = renders(fake)
    assert msg["variables"]["config"]["grid_options"] == {"columns": 6, "rows": "auto"}
    assert isinstance(msg["variables"]["config"]["visibility"], list)
    await running.stop()


class _DyingConn:
    """A connection whose subscribe fails the way a closing socket does."""

    async def subscribe(self, *args: Any, **kwargs: Any) -> int:
        raise ConnectionClosed("test")

    async def wait_closed(self) -> None:
        return None

    async def unsubscribe(self, sub_id: int) -> None:
        raise AssertionError("nothing was subscribed")


async def test_a_connection_lost_while_subscribing_clears_the_session() -> None:
    a, b = make_spec("{{ a }}", {}), make_spec("{{ b }}", {})
    session = TemplateSession()
    await session.set_specs([a])
    await session.on_connected(_DyingConn())  # type: ignore[arg-type]
    assert session.subscription_count == 0
    await session.set_specs([a, b])  # no dead connection is kept, so this cannot raise
    assert session.result(b) is not None
    assert session.result(a).stale  # type: ignore[union-attr]


async def test_a_hostile_command_error_code_is_not_logged_or_stored_raw(
    fake: FakeHA, connect: Callable[[], Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    fake.reject = lambda d: (
        ("bad\nFORGED log line", "m") if d["type"] == "render_template" else None
    )
    spec = make_spec("{{ x }}", {})
    session = TemplateSession()
    await session.set_specs([spec])
    running = await start(session, connect)
    await wait_subscribed(fake, session, 1, live=0)
    await until(lambda: session.result(spec).error is not None)  # type: ignore[union-attr]
    assert session.result(spec).error == ERR_COMMAND_PREFIX + "unknown"  # type: ignore[union-attr]
    assert "\nFORGED" not in caplog.text
    await running.stop()


async def test_set_specs_adds_and_removes_subscriptions(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    a, b, c = make_spec("{{ a }}", {}), make_spec("{{ b }}", {}), make_spec("{{ c }}", {})
    session = TemplateSession()
    await session.set_specs([a, b])
    running = await start(session, connect)
    await wait_subscribed(fake, session, 2)
    id_a, id_b = sub_id(fake, "{{ a }}"), sub_id(fake, "{{ b }}")
    await session.set_specs([b, c])
    assert len(renders(fake)) == 3
    assert [x["subscription"] for x in fake.of_type("unsubscribe_events")] == [id_a]
    assert session.result(a) is None
    assert session.result(b) is not None
    assert session.result(c) is not None
    # b kept its subscription: its events still arrive.
    await fake.push(id_b, {"result": "bee"})
    await until(lambda: session.result(b).text == "bee")  # type: ignore[union-attr]
    await running.stop()


# --- privacy ----------------------------------------------------------------------------------


async def test_user_name_comes_from_current_user_and_is_never_logged(
    fake: FakeHA, connect: Callable[[], Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    conn = await connect()
    assert conn.user_name == "Panel User"
    assert "Panel User" not in repr(conn)
    assert "Panel User" not in caplog.text


async def test_user_name_is_none_when_the_user_has_no_name(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    fake.user_name = None
    conn = await connect()
    assert conn.user_name is None


async def test_result_text_is_never_logged(
    fake: FakeHA, connect: Callable[[], Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    spec = make_spec("{{ x }}", {})
    session = TemplateSession()
    await session.set_specs([spec])
    running = await start(session, connect)
    await wait_subscribed(fake, session, 1)
    sid = sub_id(fake, "{{ x }}")
    await fake.push(sid, {"result": RESULT_TEXT})
    await until(lambda: session.result(spec).text == RESULT_TEXT)  # type: ignore[union-attr]
    await fake.push(sid, {"error": RESULT_TEXT, "level": "ERROR"})
    await until(lambda: session.result(spec).error is not None)  # type: ignore[union-attr]
    await running.stop()
    assert RESULT_TEXT not in caplog.text
    assert "{{ x }}" not in caplog.text


def test_spec_repr_does_not_show_the_template() -> None:
    spec: TemplateSpec = make_spec("{{ secret }}", {"user": "Panel User"})
    assert "secret" not in repr(spec)
    assert "Panel User" not in repr(spec)


def test_template_result_repr_hides_text() -> None:
    assert "SECRET" not in repr(TemplateResult("SECRET", None, 0, False))


# --- per-card spec and the update notice ------------------------------------------------------


def _legacy_collect(model: Dashboard | None, user_name: str | None) -> list[TemplateSpec]:
    """collect_templates as it was before markdown_spec existed."""
    specs: dict[str, TemplateSpec] = {}
    if model is None:
        return []
    for node in model.live_nodes():
        if node.card_class is CardClass.DROPPED or node.type != "markdown":
            continue
        for name, text in _templated_fields(node):
            if name != "content":
                continue
            config = {**node.fields, "type": node.type}
            spec = make_spec(text, {"config": config, "user": user_name})
            specs.setdefault(spec.key, spec)
    return list(specs.values())


def test_collect_templates_is_unchanged_by_the_markdown_spec_refactor() -> None:
    scenario = read_scenario(SCENARIO)
    imported = import_dashboard(
        scenario.dashboard, scenario.registries, scenario.states, PolicyInputs(_Actions())
    ).model
    models = [
        None,
        imported,
        build([md("{{ 1 }}"), md("{{ 1 }}", title="b"), md("plain"), md("{% if x %}")]),
        build([{"type": "tile", "entity": "light.a", "name": "{{ x }}"}, md("{{ b }}")]),
    ]
    for model in models:
        for user in ("Panel User", None):
            got = collect_templates(model, user)
            want = _legacy_collect(model, user)
            assert [s.key for s in got] == [s.key for s in want]
            assert [(s.template, s.variables) for s in got] == [
                (s.template, s.variables) for s in want
            ]


def test_markdown_spec_is_none_for_other_cards_and_plain_text() -> None:
    model = build([md("{{ 1 }}"), md("plain"), {"type": "tile", "entity": "light.a"}])
    nodes = list(model.live_nodes())
    specs = [markdown_spec(n, "u") for n in nodes]
    assert sum(s is not None for s in specs) == 1
    one = next(s for s in specs if s is not None)
    assert one.key == collect_templates(model, "u")[0].key


class _Count:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> None:
        self.calls += 1


async def test_on_update_fires_once_per_result_error_warning_and_stale(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    spec = make_spec("{{ x }}", {})
    count = _Count()
    session = TemplateSession(count)
    await session.set_specs([spec])
    assert count.calls == 0
    running = await start(session, connect)
    await wait_subscribed(fake, session, 1)
    assert count.calls == 1  # stale at connect
    sid = sub_id(fake, "{{ x }}")
    await fake.push(sid, {"result": "good"})
    await until(lambda: count.calls == 2)
    await fake.push(sid, {"error": "careful", "level": "WARNING"})
    await until(lambda: count.calls == 3)
    await fake.push(sid, {"error": "boom", "level": "ERROR"})
    await until(lambda: count.calls == 4)
    await fake.push(sid, {"listeners": {}})  # no result, no error: no notice
    await fake.push(sid, {"result": "again"})
    await until(lambda: count.calls == 5)
    await running.stop()
    assert count.calls == 6  # stale at close


async def test_on_update_fires_for_a_command_error(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    fake.reject = lambda d: (
        ("template_error", "bad") if d["type"] == "render_template" else None
    )
    spec = make_spec("{{ bad }}", {})
    count = _Count()
    session = TemplateSession(count)
    await session.set_specs([spec])
    running = await start(session, connect)
    await until(lambda: session.result(spec).error is not None)  # type: ignore[union-attr]
    assert count.calls == 2  # stale at connect, then the marker
    await running.stop()


async def test_a_raising_callback_is_logged_by_class_only(
    fake: FakeHA, connect: Callable[[], Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    calls: list[int] = []

    def boom() -> None:
        calls.append(1)
        raise ValueError(RESULT_TEXT)

    spec = make_spec("{{ x }}", {})
    session = TemplateSession(boom)
    await session.set_specs([spec])
    running = await start(session, connect)
    await wait_subscribed(fake, session, 1)
    await fake.push(sub_id(fake, "{{ x }}"), {"result": "ok"})
    await until(lambda: session.result(spec).text == "ok")  # type: ignore[union-attr]
    await running.stop()
    assert len(calls) >= 3
    assert "ValueError" in caplog.text
    assert RESULT_TEXT not in caplog.text


async def test_without_a_callback_the_messages_are_the_same(
    fake: FakeHA, connect: Callable[[], Any]
) -> None:
    spec = make_spec("{{ x }}", {"user": "u"})
    plain, noticed = TemplateSession(), TemplateSession(_Count())
    sent = []
    for session in (plain, noticed):
        fake.commands.clear()
        await session.set_specs([spec])
        running = await start(session, connect)
        await wait_subscribed(fake, session, 1)
        sent.append([{k: v for k, v in c.items() if k != "id"} for c in renders(fake)])
        await running.stop()
    assert sent[0] == sent[1]


def test_a_raising_update_callback_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    def boom() -> None:
        raise RuntimeError("secret text")

    session = TemplateSession(on_update=boom)
    with caplog.at_level(logging.ERROR):
        for _ in range(5):
            session._notify()
    lines = [r.getMessage() for r in caplog.records if "callback raised" in r.getMessage()]
    assert lines == ["template update callback raised RuntimeError"]
