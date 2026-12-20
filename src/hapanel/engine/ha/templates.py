"""render_template subscriptions for the dashboard's Jinja templates (PLAN.md 4.7, T1 to T4).

`collect_templates(model, user_name)` walks `Dashboard.live_nodes()`, so a DROPPED pop-up adds
nothing, and finds Jinja (`{{` or `{%`, as the frontend's has_template does) in every field the
card registry marks `templated`. A DROPPED card (html-template-card, T5) is not live in the sense
of rendering and adds nothing; the card-mod rule (T6) is not subscribed. Only a markdown card is
subscribed (UNVERIFIED that every one of T1 to T4 is a markdown card); a templated field of any
other card type is listed by `skipped_templates`.

The variables are `{"config": {"type": ..., <schema-validated fields>}, "user": user_name}`
(frontend cards/hui-markdown-card.ts:287-297). The model holds no raw config, so a template that
reads a key outside the card schema finds it undefined; under strict that is a render error and
the template's error marker records it. Only the first render is strict (helpers/event.py:1030,
UNVERIFIED). A TemplateSpec is keyed by the canonical JSON of the template and its variables, so
equal specs share one subscription.

`TemplateSession` subscribes each key with `render_template`, strict true and report_errors true,
so render errors arrive as events and HA does not log the template text (helpers/event.py:910-916;
commands.py:916-918). Event handling (commands.py:864-889, 939; helpers/template/__init__.py:
505-509, 640):

- `result` is any JSON value. A str is kept as it is; an int, float or bool becomes the text
  JavaScript's String() makes; null, a list and a dict set the error marker.
- `{error, level: "ERROR"}` sets the error marker; level "WARNING" is counted and keeps the last
  result; `listeners` is ignored.
- A CommandError (template_error, invalid_format) sets that template's error marker only.

Results are untrusted text and are never logged (a length at most). They are replaced on
reconnect and are stale until the first result of the new connection.
"""

import asyncio
import json
import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from hapanel.engine.ha.conn import CommandError, HAConnection, HAConnectionError
from hapanel.engine.importer.cards import CardClass, schema_for
from hapanel.engine.importer.decluttering import number_text
from hapanel.engine.importer.model import CardNode, Dashboard

log = logging.getLogger(__name__)

ERR_RENDER = "render_error"
ERR_RESULT_TYPE = "unsupported_result_type"
ERR_COMMAND_PREFIX = "command_error:"
_CODE = re.compile(r"[a-z_]{1,32}")


@dataclass(frozen=True)
class TemplateSpec:
    """One template and its variables. Equal keys are one subscription."""

    key: str = field(repr=False)
    template: str = field(compare=False, repr=False)
    variables: Mapping[str, Any] = field(compare=False, repr=False)


@dataclass(frozen=True)
class TemplateResult:
    """What the panel shows for one template."""

    # the last good result; None before one arrived or after an error; kept out of repr
    text: str | None = field(repr=False)
    error: str | None  # a fixed marker, never the server's text
    warnings: int
    stale: bool


def _plain(value: Any) -> Any:
    """A JSON-ready copy: frozen maps become dicts and tuples become lists, at every depth."""
    if isinstance(value, Mapping):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    return value


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def make_spec(template: str, variables: Mapping[str, Any]) -> TemplateSpec:
    plain = _plain(variables)
    key = _canonical({"template": template, "variables": plain})
    return TemplateSpec(key, template, plain)


def has_template(text: str) -> bool:
    return "{{" in text or "{%" in text


def _templated_fields(node: CardNode) -> list[tuple[str, str]]:
    config = {**node.fields, "type": node.type}
    schema = schema_for(config)
    if schema is None:
        return []
    out: list[tuple[str, str]] = []
    for name, spec in schema.items():
        value = node.fields.get(name)
        if spec.templated and isinstance(value, str) and has_template(value):
            out.append((name, value))
    return out


def markdown_spec(node: CardNode, user_name: str | None) -> TemplateSpec | None:
    """The spec of one markdown card's templated `content`; None for any other card or text."""
    if node.card_class is CardClass.DROPPED or node.type != "markdown":
        return None
    for name, text in _templated_fields(node):
        if name == "content":
            config = {**node.fields, "type": node.type}
            return make_spec(text, {"config": config, "user": user_name})
    return None


def collect_templates(model: Dashboard | None, user_name: str | None) -> list[TemplateSpec]:
    """The distinct specs of every live markdown card, in walk order."""
    specs: dict[str, TemplateSpec] = {}
    if model is None:
        return []
    for node in model.live_nodes():
        spec = markdown_spec(node, user_name)
        if spec is not None:
            specs.setdefault(spec.key, spec)
    return list(specs.values())


def skipped_templates(model: Dashboard | None) -> list[str]:
    """Paths of live, not dropped, non-markdown cards that hold a template; never subscribed."""
    if model is None:
        return []
    return [
        node.path
        for node in model.live_nodes()
        if node.card_class is not CardClass.DROPPED
        and node.type != "markdown"
        and _templated_fields(node)
    ]


def js_text(value: Any) -> str | None:
    """A render_template result as the text the panel shows; None when it has no text form."""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return number_text(value)
    return None


class _State:
    def __init__(self) -> None:
        self.text: str | None = None
        self.error: str | None = None
        self.warnings = 0
        self.stale = True


class TemplateSession:
    """Keeps one render_template subscription per spec for as long as the supervisor reconnects."""

    def __init__(self, on_update: Callable[[], None] | None = None) -> None:
        self._on_update = on_update
        self._callback_logged = False
        self._specs: dict[str, TemplateSpec] = {}
        self._states: dict[str, _State] = {}
        self._subs: dict[str, int] = {}
        self._conn: HAConnection | None = None
        self._lock = asyncio.Lock()

    def result(self, spec: TemplateSpec | str) -> TemplateResult | None:
        """The current result of a spec (or key); None for a key that is not in the set."""
        state = self._states.get(spec if isinstance(spec, str) else spec.key)
        if state is None:
            return None
        return TemplateResult(state.text, state.error, state.warnings, state.stale)

    @property
    def subscription_count(self) -> int:
        """Live subscriptions on the current connection."""
        return len(self._subs)

    @property
    def is_stale(self) -> bool:
        return any(state.stale for state in self._states.values())

    def _notify(self) -> None:
        """Tell the owner that a result changed; runs on the loop thread, never raises."""
        if self._on_update is None:
            return
        try:
            self._on_update()
        except Exception as exc:
            if not self._callback_logged:
                self._callback_logged = True
                log.error("template update callback raised %s", type(exc).__name__)

    def _mark_stale(self) -> None:
        for state in self._states.values():
            state.stale = True
        if self._states:
            self._notify()

    async def set_specs(self, specs: Iterable[TemplateSpec]) -> None:
        """Replace the set: subscribe new keys, unsubscribe removed ones (when connected)."""
        wanted = {spec.key: spec for spec in specs}
        async with self._lock:
            removed = [key for key in self._specs if key not in wanted]
            added = [key for key in wanted if key not in self._specs]
            self._specs = wanted
            for key in removed:
                self._states.pop(key, None)
                sub_id = self._subs.pop(key, None)
                if sub_id is not None and self._conn is not None:
                    try:
                        await self._conn.unsubscribe(sub_id)
                    except HAConnectionError as exc:
                        log.warning("template unsubscribe failed: %s", type(exc).__name__)
            for key in added:
                self._states[key] = _State()
            if self._conn is not None:
                for key in added:
                    await self._subscribe(self._conn, wanted[key])

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor on_connected: subscribe every spec, then hold until the connection closes."""
        try:
            async with self._lock:
                self._conn = conn
                self._subs.clear()
                self._mark_stale()
                for spec in list(self._specs.values()):
                    await self._subscribe(conn, spec)
            await conn.wait_closed()
        finally:
            self._conn = None
            self._subs.clear()
            self._mark_stale()

    async def _subscribe(self, conn: HAConnection, spec: TemplateSpec) -> None:
        key = spec.key
        state = self._states[key]

        def on_event(event: Any) -> None:
            if self._conn is conn and self._states.get(key) is state:
                if self._handle(state, event):
                    self._notify()

        try:
            self._subs[key] = await conn.subscribe(
                "render_template",
                on_event,
                template=spec.template,
                variables=dict(spec.variables),
                strict=True,
                report_errors=True,
            )
        except CommandError as exc:
            code = exc.code if _CODE.fullmatch(exc.code) else "unknown"
            state.text = None
            state.error = ERR_COMMAND_PREFIX + code
            state.stale = False
            log.warning("render_template refused: %r", exc.code[:64])
            self._notify()
        except HAConnectionError as exc:
            # The connection went away mid-subscribe; the next on_connected resubscribes.
            log.info("render_template subscribe interrupted: %s", type(exc).__name__)

    @staticmethod
    def _handle(state: _State, event: Any) -> bool:
        """Apply one event; True when the state changed (a result, an error or a warning)."""
        if not isinstance(event, Mapping):
            return False
        if "error" in event:
            if event.get("level") == "WARNING":
                state.warnings += 1
                return True
            state.text, state.error, state.stale = None, ERR_RENDER, False
            return True
        if "result" not in event:
            return False
        text = js_text(event["result"])
        state.stale = False
        if text is None:
            state.text, state.error = None, ERR_RESULT_TYPE
        else:
            state.text, state.error = text, None
        return True
