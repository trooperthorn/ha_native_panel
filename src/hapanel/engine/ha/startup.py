"""Startup steps 5 to 8: wait for RUNNING, fetch, import and hand off to the sessions (PLAN.md 4.2).

`StartupSequence.on_connected` is the supervisor's `on_connected` coroutine and `on_state` its
state callback. After the handshake (`supported_features` is id 1, `auth/current_user` id 2) it:

1. subscribes to `core_config_updated`, then sends `get_config` and logs `time_zone`,
   `unit_system` and `version` only, never a url or the location (core_config.py:684-720);
2. if `state` is not "RUNNING" (core.py:431-439, 589-627), imports, saves and publishes nothing and
   waits for a `core_config_updated` event (events.py:34, core.py:626), then reads `get_config`
   again, until it reads RUNNING;
3. only then sends the five `config/*_registry/list` commands and `get_states`, builds
   `Registries`, and sends `lovelace/config` with no `url_path` and `force` false
   (lovelace/websocket.py:47-53, 130-146), then runs `import_dashboard`;
4. on success saves `model.json` and publishes the model to the injected `ModelSink`, each only
   when the model hash changed. A CommandError from `lovelace/config` is an import failure: the
   last good model stays, only the error code is logged (never `str(exc)` or `.message`, which can
   carry YAML text), and the session stays up. The retry timer is not here;
5. hands off: `subscription_ids` to `EntitySession.set_entity_ids`, `collect_templates` to
   `TemplateSession.set_specs`, then both sessions' `on_connected` run together until the socket
   closes. With no model (first boot, no `model.json`, a failed `lovelace/config`) the hand-off
   uses `subscription_ids(None, config)` and an empty template set.

6. change events (step 9): `lovelace_updated` and the five `*_registry_updated` events are
   subscribed, one subscription per type because a non-admin user cannot use MATCH_ALL
   (commands.py:194-212), before `get_config`. Events that arrive before the first import finishes
   wait in a coalescer. A watcher task, started with the hand-off, waits `debounce` seconds on the
   injected sleep, then runs at most one re-import per burst: it waits for RUNNING, re-fetches only
   the registries named by the events, re-fetches `lovelace/config` with force false when
   `lovelace_updated` carried `url_path` None or "lovelace" (other dashboards are ignored), then
   imports, saves, publishes when the hash changed, and calls `EntitySession.set_entity_ids` and
   `TemplateSession.set_specs` when their sets changed. While `lovelace/config` fails, the watcher
   also re-fetches it every `retry_interval` (60 s) on the injected sleep, because a first good
   load after HA started with broken YAML fires no `lovelace_updated` (dashboard.py:252); while
   the dashboard is failing every re-import also re-fetches `lovelace/config`, so registry events
   cannot starve that retry. A re-import sends `get_states` again before importing, so `for_each`
   and auto-entities see new entities.

The home view: with a `plan` source, the hand-off and every re-import enable it only while the
model links to the home view or to a room (`plan.needs_home`). `set_home` names the
areas the plan's rooms open and the entities its devices show; while the model has that link
the entities and those of the areas' room pop-ups are in the subscription set, and a change of
these alone builds only that set again, without an import.

A CommandError from `get_config`, a registry list or `get_states`, or a `get_states` result that
is not a list, ends the session and the supervisor reconnects. Home Assistant text that is logged
(`time_zone`, `unit_system`, `version`, `state`) is escaped by `logtext.escape_log_text`.
7. themes (M3.2): after `lovelace/config` it sends `frontend/get_themes` once and builds
   `ThemeTokens` from the dark default theme; `themes_updated` is subscribed with the other
   change events and the watcher re-fetches the themes once per burst. The tokens go to the
   injected `theme_sink` only when they differ from the last published ones. A CommandError
   from `frontend/get_themes` is logged by code and keeps the last tokens (themes are cosmetic,
   so the session stays up). Unknown theme variables are logged as key paths, never values.
   Without a `theme_sink` (the M2 shadow) none of this happens: no `themes_updated`
   subscription and no `frontend/get_themes` command, so the shadow's wire traffic is unchanged.

8. translations (M3.4, E9): after the themes, a `translation_sink` makes it send
   `frontend/get_translations` twice, language "en", category `entity_component` then `entity`
   (translations.ts), on every connection, and build `Translations` from the two `resources`
   maps. The table goes to the sink only when it differs from the last one published. A
   CommandError, a result that is not a map or one whose `resources` is not a map keeps the whole
   last table: only the error code is logged and the session stays up (translations are cosmetic).
   Without a `translation_sink` (the M2 shadow) nothing is sent.

9. calendars (M3.9, E19): only when `calendars` is given, the hand-off calls its `set_calendars`
   with `collect_calendars(model)` (empty without a model) and adds its `on_connected` as a
   hand-off task; a re-import calls `set_calendars` again, which touches only the difference.
   Without `calendars` (the M2 shadow) nothing calendar-related is sent.

10. history (M3.10): only when `history` is given, the hand-off calls its `set_requests` with
   `collect_history(model)` (empty without a model) and adds its `on_connected` as a hand-off
   task; a re-import calls `set_requests` again. Without `history` (the M2 shadow) no
   `history/` command is sent.

11. forecasts (M3.11, E19): only when `forecasts` is given, the hand-off calls its `set_entities`
   with `collect_forecasts(model, config.forecast_entity)` (empty without a model) and adds
   its `on_connected` as a hand-off task; a re-import calls `set_entities` again, so a radar
   card that appears or goes away changes the set. Without `forecasts` (the M2 shadow) no
   `weather/` command is sent.

`on_state` fans out to `EntitySession.on_state` and an injected state logger; without it
`EntitySession.is_stale` never turns false. `startup_complete` is set once the first import has
run and both sessions have been handed their sets and started; it stays set across reconnects.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from hapanel.engine.config import Config
from hapanel.engine.ha.calendar import collect_calendars
from hapanel.engine.ha.conn import CommandError, ConnectionClosed, HAConnection
from hapanel.engine.ha.forecast import collect_forecasts
from hapanel.engine.ha.history import (
    HistoryRequest,
    StatRequest,
    card_entities,
    collect_history,
    collect_statistics,
    needs_energy,
    rose_entities,
    rose_speeds,
)
from hapanel.engine.ha.logtext import escape_log_text
from hapanel.engine.ha.plan import needs_home
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.session import EntitySession
from hapanel.engine.ha.store import states_from_get_states
from hapanel.engine.ha.subscriptions import subscription_ids
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.ha.templates import (
    TemplateResult,
    TemplateSession,
    collect_templates,
    markdown_spec,
)
from hapanel.engine.importer.model import CardNode, Dashboard, PolicyInputs
from hapanel.engine.importer.pipeline import (
    DEFAULT_MODEL_PATH,
    LoadStatus,
    import_dashboard,
    load_model,
    save_model,
)
from hapanel.engine.theme import ThemeTokens, select_theme
from hapanel.engine.translations import Translations

log = logging.getLogger(__name__)

RUNNING = "RUNNING"
TRANSLATION_LANGUAGE = "en"
TRANSLATION_CATEGORIES = ("entity_component", "entity")
_CODE = re.compile(r"[a-z_]{1,32}")
_REGISTRY_COMMANDS = (
    ("entities", "config/entity_registry/list"),
    ("devices", "config/device_registry/list"),
    ("areas", "config/area_registry/list"),
    ("floors", "config/floor_registry/list"),
    ("labels", "config/label_registry/list"),
)

_REGISTRY_EVENTS = (
    ("entities", "entity_registry_updated"),
    ("devices", "device_registry_updated"),
    ("areas", "area_registry_updated"),
    ("floors", "floor_registry_updated"),
    ("labels", "label_registry_updated"),
)
_COMMAND_FOR = dict(_REGISTRY_COMMANDS)
_LOVELACE = "lovelace"
_THEMES = "themes"
_HOME = "home"  # the areas of the home view changed: only the subscription set is built again
HOME_MAX_AREAS = 48  # areas of the plan whose entities are subscribed (default, open to change)
HOME_MAX_ENTITIES = 512  # entities of the plan's devices that are subscribed (likewise)
DEBOUNCE_SECONDS = 1.0
RETRY_SECONDS = 60.0


class StartupError(Exception):
    """Home Assistant answered a startup command with something that is not the documented shape."""


class ThemeSink(Protocol):
    """Receives the tokens whenever they differ from the last ones published."""

    def on_theme(self, tokens: ThemeTokens) -> None: ...


class TranslationSink(Protocol):
    """Receives the translation table whenever it differs from the last one published."""

    def on_translations(self, translations: Translations) -> None: ...


class StatisticsSource(Protocol):
    """The statistics fetcher as the sequence sees it (M3.8; the M2 shadow passes none)."""

    def set_requests(self, requests: tuple[StatRequest, ...]) -> None: ...

    def data_age(self, statistic_ids: Collection[str]) -> float | None: ...

    async def on_connected(self, conn: HAConnection) -> None: ...


class EnergySource(Protocol):
    """The energy fetcher as the sequence sees it (M3.9; the M2 shadow passes none)."""

    def data_age(self) -> float | None: ...

    def set_enabled(self, enabled: bool) -> None: ...

    async def on_connected(self, conn: HAConnection) -> None: ...


class HistorySource(Protocol):
    """The history fetcher as the sequence sees it (M3.10; the M2 shadow passes none)."""

    def set_requests(self, requests: tuple[HistoryRequest, ...]) -> None: ...

    def data_age(self, entity_ids: Collection[str]) -> float | None: ...

    async def on_connected(self, conn: HAConnection) -> None: ...


class CalendarSource(Protocol):
    """The calendar session as the sequence sees it (M3.9; the M2 shadow passes none)."""

    def set_calendars(self, ids: tuple[str, ...]) -> None: ...

    async def on_connected(self, conn: HAConnection) -> None: ...


class ForecastSource(Protocol):
    """The forecast session as the sequence sees it (M3.11; the M2 shadow passes none)."""

    def set_entities(self, ids: tuple[str, ...]) -> None: ...

    async def on_connected(self, conn: HAConnection) -> None: ...


class PlanSource(Protocol):
    """The Homescape plan fetcher as the sequence sees it (the M2 shadow passes none)."""

    def set_enabled(self, enabled: bool) -> None: ...

    async def on_connected(self, conn: HAConnection) -> None: ...


class ModelSink(Protocol):
    """Receives each model whose hash differs from the last one published."""

    def on_model(self, model: Dashboard, model_hash: str) -> None: ...


def _safe_text(value: Any) -> str:
    return escape_log_text(str(value), 64) if isinstance(value, str | int | float) else "?"


def _unit_system(value: Any) -> str:
    if not isinstance(value, Mapping):
        return "?"
    return ",".join(f"{_safe_text(k)}={_safe_text(v)}" for k, v in sorted(value.items())[:16])


def _error_code(exc: CommandError) -> str:
    return exc.code if _CODE.fullmatch(exc.code) else "unknown"


@dataclass(frozen=True)
class LastGood:
    """What `load_last_good` found: the status of `model.json`, and the model and hash when OK."""

    status: LoadStatus
    model: Dashboard | None = None
    model_hash: str | None = None

    @property
    def unreadable(self) -> bool:
        return self.status is LoadStatus.UNREADABLE


class StartupSequence:
    """Runs steps 5 to 8 on every connection and then holds the two sessions on the socket."""

    def __init__(
        self,
        config: Config,
        entities: EntitySession,
        templates: TemplateSession,
        sink: ModelSink,
        *,
        model_path: Path = DEFAULT_MODEL_PATH,
        state_logger: Callable[[ConnState], None] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        debounce: float = DEBOUNCE_SECONDS,
        retry_interval: float = RETRY_SECONDS,
        theme_sink: ThemeSink | None = None,
        translation_sink: TranslationSink | None = None,
        registry_sink: ModelSink | None = None,
        section_visibility: bool = False,
        implicit_entities: bool = False,
        statistics: StatisticsSource | None = None,
        energy: EnergySource | None = None,
        calendars: CalendarSource | None = None,
        history: HistorySource | None = None,
        forecasts: ForecastSource | None = None,
        plan: PlanSource | None = None,
    ) -> None:
        self._plan = plan
        self._home_areas: tuple[str, ...] = ()
        self._home_entities: tuple[str, ...] = ()
        self._forecasts = forecasts
        self._calendars = calendars
        self._history = history
        self._statistics = statistics
        self._energy = energy
        self._config = config
        self._entities = entities
        self._templates = templates
        self._sink = sink
        self._model_path = model_path
        self._state_logger = state_logger
        self._policy = PolicyInputs(config)
        self._last_good: Dashboard | None = None
        self._last_hash: str | None = None
        self._saved_hash: str | None = None
        self._model_unreadable = False
        self._published_hash: str | None = None
        self._loaded: LastGood | None = None
        self._sleep = sleep
        self._debounce = debounce
        self._retry_interval = retry_interval
        self._theme_sink = theme_sink
        self._translation_sink = translation_sink
        self._registry_sink = registry_sink
        self._published_registries: Registries | None = None
        self._translations: Translations | None = None
        self._section_visibility = section_visibility
        self._implicit_entities = implicit_entities
        self._user_id: str | None = None
        self._user_name: str | None = None  # never logged, not in repr
        self._time_zone: str | None = None
        self._location: tuple[object, object, object] = (None, None, None)
        self._miles = False
        self._theme: ThemeTokens | None = None
        self._pending: set[str] = set()
        self._wake = asyncio.Event()
        self._payloads: dict[str, Any] = {}
        self._registries: Registries | None = None
        self._states: Mapping[str, Any] = {}
        self._raw: Any = None
        self._dashboard_failed = False
        self._import_failed = False
        self._ids: frozenset[str] = frozenset()
        self._spec_keys: frozenset[str] = frozenset()
        self.startup_complete = asyncio.Event()

    @property
    def registries(self) -> Registries | None:
        """The registries of the latest fetch; None before the first one."""
        return self._registries

    @property
    def theme(self) -> ThemeTokens | None:
        """The tokens of the latest `frontend/get_themes`; None before the first one."""
        return self._theme

    @property
    def user_id(self) -> str | None:
        """The token user's id from the latest connection; None before the first one.

        Never logged. Visibility conditions compare it with a `user` condition.
        """
        return self._user_id

    def data_age(self, node: CardNode) -> float | None:
        """Seconds since the statistics, energy or history behind a card last had a good answer;
        None for any other card and before the first answer."""
        if node.type == "statistics-graph" and self._statistics is not None:
            return self._statistics.data_age([sid for sid, _name in card_entities(node.fields)])
        if node.type == "energy-usage-graph" and self._energy is not None:
            return self._energy.data_age()
        if node.type == "custom:windrose-card" and self._history is not None:
            wanted = {*rose_entities(node.fields), *(eid for eid, _ in rose_speeds(node.fields))}
            return self._history.data_age({eid for eid in wanted if eid is not None})
        return None

    def template_result(self, node: CardNode) -> TemplateResult | None:
        """The session's result for a markdown card's template; None for any other node.

        Built from the connection's user name, so the key equals the subscribed one.
        """
        spec = markdown_spec(node, self._user_name)
        if spec is None:
            return None
        return self._templates.result(spec)

    @property
    def time_zone(self) -> str | None:
        """Home Assistant's `time_zone` from the latest `get_config`; None before the first.

        Kept as the string HA sent (at most 64 characters); the clock card validates it (D43).
        """
        return self._time_zone

    @property
    def location(self) -> tuple[object, object, object]:
        """Latitude, longitude and elevation from the latest `get_config`, unchecked and never
        logged; None each before the first."""
        return self._location

    @property
    def miles(self) -> bool:
        """True when the latest `get_config` gave a unit system that measures length in miles."""
        return self._miles

    @property
    def model_unreadable(self) -> bool:
        """True while `model.json` was unreadable at load and no save has replaced it.

        The layer resolver takes it as `persisted_unreadable` (D33).
        """
        return self._model_unreadable

    def on_state(self, state: ConnState) -> None:
        """Supervisor state callback: feed the entity session, then the injected logger."""
        self._entities.on_state(state)
        if self._state_logger is not None:
            self._state_logger(state)

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor on_connected: fetch, import, hand off, then hold until the socket closes."""
        self._user_id = conn.user_id
        self._user_name = conn.user_name
        self.load_last_good()
        self._pending = set()
        self._wake = asyncio.Event()
        self._raw = None
        changed = asyncio.Event()

        def on_config_updated(_event: Any) -> None:
            changed.set()

        await conn.subscribe(
            "subscribe_events", on_config_updated, event_type="core_config_updated"
        )
        await conn.subscribe(
            "subscribe_events", self._on_lovelace_event, event_type="lovelace_updated"
        )
        for name, event_type in _REGISTRY_EVENTS:
            await conn.subscribe(
                "subscribe_events", self._registry_handler(name), event_type=event_type
            )
        if self._theme_sink is not None:
            await conn.subscribe(
                "subscribe_events", self._registry_handler(_THEMES), event_type="themes_updated"
            )
        if not await self._wait_running(conn, changed):
            return
        self._registries, self._states = await self._fetch(conn)
        self._raw = await self._fetch_dashboard(conn)
        self._dashboard_failed = self._raw is None
        if self._theme_sink is not None:
            await self._fetch_themes(conn)
        if self._translation_sink is not None:
            await self._fetch_translations(conn)
        if self._raw is not None:
            self._import(self._raw, self._registries, self._states)
        model = self._last_good
        if model is not None:
            self._publish_changed(model)
        await self._hand_off(conn, model, changed)

    def _note(self, key: str) -> None:
        self._pending.add(key)
        self._wake.set()

    def set_home(self, areas: tuple[str, ...], entities: tuple[str, ...] = ()) -> None:
        """The areas the rooms of the home view open, whose room pop-ups' entities join the
        subscription set while the dashboard links to the home view, and the `entities` that
        the plan's devices show, which join it too."""
        self._home_areas = areas[:HOME_MAX_AREAS]
        self._home_entities = entities[:HOME_MAX_ENTITIES]
        if len(entities) > HOME_MAX_ENTITIES:
            log.warning("home: device entities cut to the bound; %d not subscribed",
                        len(entities) - HOME_MAX_ENTITIES)
        self._note(_HOME)

    def _ids_for(self, model: Dashboard | None) -> tuple[str, ...]:
        home = model is not None and needs_home(model)
        return subscription_ids(
            model, self._config, section_visibility=self._section_visibility,
            implicit_entities=self._implicit_entities, registries=self._registries,
            home_areas=self._home_areas if home else (),
            home_entities=self._home_entities if home else (),
        ).ids

    async def _resubscribe(self, model: Dashboard) -> None:
        ids = self._ids_for(model)
        if frozenset(ids) != self._ids:
            self._ids = frozenset(ids)
            await self._entities.set_entity_ids(ids)

    def _registry_handler(self, name: str) -> Callable[[Any], None]:
        return lambda _event: self._note(name)

    def _on_lovelace_event(self, event: Any) -> None:
        data = event.get("data") if isinstance(event, Mapping) else None
        if not isinstance(data, Mapping):
            return
        if data.get("url_path") in (None, _LOVELACE):
            self._note(_LOVELACE)

    def load_last_good(self) -> LastGood:
        """Read `model.json` once, with no network I/O; later calls return the first result.

        `on_connected` calls it too, so a runtime that called it before connecting does not load
        twice (E8, PLAN.md 4.2 step 1).
        """
        if self._loaded is not None:
            return self._loaded
        loaded = load_model(self._model_path)
        self._model_unreadable = loaded.status is LoadStatus.UNREADABLE
        if loaded.status is LoadStatus.OK and loaded.model is not None:
            self._last_good = loaded.model
            self._last_hash = loaded.model_hash
            self._saved_hash = loaded.model_hash
        self._loaded = LastGood(loaded.status, loaded.model, loaded.model_hash)
        return self._loaded

    async def _wait_running(self, conn: HAConnection, changed: asyncio.Event) -> bool:
        """Read get_config until it says RUNNING; False if the socket closed first."""
        while True:
            changed.clear()
            result = await conn.send_command("get_config")
            if not isinstance(result, Mapping):
                raise StartupError("get_config result is not a map")
            zone = result.get("time_zone")
            self._time_zone = zone if isinstance(zone, str) and 0 < len(zone) <= 64 else None
            self._location = (
                result.get("latitude"), result.get("longitude"), result.get("elevation")
            )
            units = result.get("unit_system")
            self._miles = isinstance(units, Mapping) and units.get("length") == "mi"
            log.info(
                "get_config: time_zone=%s unit_system=%s version=%s",
                _safe_text(result.get("time_zone")),
                _unit_system(result.get("unit_system")),
                _safe_text(result.get("version")),
            )
            if result.get("state") == RUNNING:
                return True
            log.info("home assistant is not running (%s); waiting", _safe_text(result.get("state")))
            closed = asyncio.ensure_future(conn.wait_closed())
            event = asyncio.ensure_future(changed.wait())
            try:
                await asyncio.wait({closed, event}, return_when=asyncio.FIRST_COMPLETED)
                if closed.done():
                    return False
            finally:
                for task in (closed, event):
                    task.cancel()
                await asyncio.gather(closed, event, return_exceptions=True)

    async def _fetch(self, conn: HAConnection) -> tuple[Registries, Mapping[str, Any]]:
        for name, command in _REGISTRY_COMMANDS:
            self._payloads[name] = await conn.send_command(command)
        states = await self._fetch_states(conn)
        return Registries.from_payloads(**self._payloads), states

    @staticmethod
    async def _fetch_states(conn: HAConnection) -> Mapping[str, Any]:
        raw_states = await conn.send_command("get_states")
        if not isinstance(raw_states, list):
            raise StartupError("get_states result is not a list")
        return states_from_get_states(raw_states)

    @staticmethod
    async def _fetch_dashboard(conn: HAConnection) -> Any:
        """The raw dashboard config, or None when lovelace/config answered an error."""
        try:
            return await conn.send_command("lovelace/config", force=False)
        except CommandError as exc:
            log.warning("lovelace/config failed (%s); keeping last good model", _error_code(exc))
            return None

    async def _fetch_themes(self, conn: HAConnection) -> None:
        """Fetch the themes and publish the tokens when they changed; an error keeps the last."""
        try:
            payload = await conn.send_command("frontend/get_themes")
        except CommandError as exc:
            log.warning("frontend/get_themes failed (%s); keeping the last theme", _error_code(exc))
            return
        tokens = ThemeTokens.from_theme(select_theme(payload))
        if tokens.unknown_count:
            log.info(
                "theme: %d unknown variables: %s",
                tokens.unknown_count,
                ",".join(escape_log_text(k, 64) for k in tokens.unknown_keys[:16]),
            )
        if tokens == self._theme:
            return
        self._theme = tokens
        if self._theme_sink is None:
            return
        try:
            self._theme_sink.on_theme(tokens)
        except Exception as exc:
            log.error("theme sink raised %s", type(exc).__name__)

    async def _fetch_translations(self, conn: HAConnection) -> None:
        """Fetch both categories and publish the table when it changed; a failure keeps the last."""
        resources: list[Any] = []
        for category in TRANSLATION_CATEGORIES:
            try:
                result = await conn.send_command(
                    "frontend/get_translations", language=TRANSLATION_LANGUAGE, category=category
                )
            except CommandError as exc:
                log.warning(
                    "frontend/get_translations failed (%s); keeping the last translations",
                    _error_code(exc),
                )
                return
            found = result.get("resources") if isinstance(result, Mapping) else None
            if not isinstance(found, Mapping):
                log.warning("frontend/get_translations result is malformed; keeping the last ones")
                return
            resources.append(found)
        table = Translations.from_resources(entity_component=resources[0], entity=resources[1])
        if table.ignored:
            log.info("translations: %d entries ignored", table.ignored)
        if table == self._translations:
            return
        self._translations = table
        if self._translation_sink is None:
            return
        try:
            self._translation_sink.on_translations(table)
        except Exception as exc:
            log.error("translation sink raised %s", type(exc).__name__)

    def _import(self, raw: Any, registries: Registries, states: Mapping[str, Any]) -> None:
        result = import_dashboard(raw, registries, states, self._policy)
        for issue in result.errors:
            log.warning("import issue: %s %s", issue.code, issue.path)
        model = result.model
        self._import_failed = model is None
        if model is None:
            log.warning("import failed; keeping the last good model")
            return
        self._last_hash = result.model_hash
        self._last_good = model
        if result.model_hash != self._saved_hash:
            self._save(model, result.model_hash)

    def _save(self, model: Dashboard, model_hash: str) -> None:
        """Write model.json; only a successful write moves the saved hash and clears the flag."""
        if self._model_unreadable:
            log.warning("replacing the unreadable model.json with the imported model")
        try:
            save_model(model, self._model_path)
        except OSError as exc:
            log.error("model.json not saved: %s", type(exc).__name__)
        else:
            self._saved_hash = model_hash
            self._model_unreadable = False

    @property
    def import_failed(self) -> bool:
        """True while the newest dashboard could not be read or imported, so an older one shows."""
        return self._dashboard_failed or self._import_failed

    def _save_pending(self) -> bool:
        return self._last_good is not None and self._last_hash != self._saved_hash

    def _publish_changed(self, model: Dashboard) -> None:
        """A new model goes to the sink. The same model with other registries goes to the registry
        sink: a name, an icon or a display precision is not part of the hash."""
        registries_changed = self._registries != self._published_registries
        self._published_registries = self._registries
        if self._published_hash != self._last_hash:
            self._publish(model, self._sink)
        elif registries_changed and self._registry_sink is not None:
            self._publish(model, self._registry_sink)

    def _publish(self, model: Dashboard, sink: ModelSink) -> None:
        self._published_hash = self._last_hash
        try:
            sink.on_model(model, self._last_hash or "")
        except Exception as exc:
            log.error("model sink raised %s", type(exc).__name__)

    async def _hand_off(
        self, conn: HAConnection, model: Dashboard | None, changed: asyncio.Event
    ) -> None:
        ids = self._ids_for(model)
        specs = collect_templates(model, conn.user_name)
        self._ids = frozenset(ids)
        self._spec_keys = frozenset(spec.key for spec in specs)
        await self._entities.set_entity_ids(ids)
        await self._templates.set_specs(specs)
        tasks = [
            asyncio.ensure_future(self._entities.on_connected(conn)),
            asyncio.ensure_future(self._templates.on_connected(conn)),
            asyncio.ensure_future(self._watch(conn, changed)),
        ]
        if self._statistics is not None:
            self._statistics.set_requests(
                collect_statistics(model) if model is not None else ()
            )
            tasks.append(asyncio.ensure_future(self._statistics.on_connected(conn)))
        if self._energy is not None:
            self._energy.set_enabled(model is not None and needs_energy(model))
            tasks.append(asyncio.ensure_future(self._energy.on_connected(conn)))
        if self._calendars is not None:
            self._calendars.set_calendars(
                collect_calendars(model) if model is not None else ()
            )
            tasks.append(asyncio.ensure_future(self._calendars.on_connected(conn)))
        if self._history is not None:
            self._history.set_requests(collect_history(model) if model is not None else ())
            tasks.append(asyncio.ensure_future(self._history.on_connected(conn)))
        if self._forecasts is not None:
            self._forecasts.set_entities(
                collect_forecasts(model, self._config.forecast_entity)
                if model is not None else ()
            )
            tasks.append(asyncio.ensure_future(self._forecasts.on_connected(conn)))
        if self._plan is not None:
            self._plan.set_enabled(model is not None and needs_home(model))
            tasks.append(asyncio.ensure_future(self._plan.on_connected(conn)))
        self.startup_complete.set()
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
            for task in tasks:
                if task.done():
                    task.result()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _watch(self, conn: HAConnection, changed: asyncio.Event) -> None:
        """Run the change loop until the socket closes; its other errors propagate."""
        work = asyncio.ensure_future(self._watch_loop(conn, changed))
        closed = asyncio.ensure_future(conn.wait_closed())
        try:
            await asyncio.wait({work, closed}, return_when=asyncio.FIRST_COMPLETED)
            if work.done():
                work.result()
        finally:
            for task in (work, closed):
                task.cancel()
            await asyncio.gather(work, closed, return_exceptions=True)

    async def _watch_loop(self, conn: HAConnection, changed: asyncio.Event) -> None:
        """Coalesce change events into one re-import per burst; retry a failed dashboard."""
        try:
            while True:
                if self._pending or await self._idle():
                    await self._sleep(self._debounce)
                taken, self._pending = self._pending, set()
                if self._dashboard_failed:
                    taken.add(_LOVELACE)
                await self._reimport(conn, changed, taken)
        except ConnectionClosed:
            return

    async def _idle(self) -> bool:
        """Wait for an event (True) or the dashboard retry timer (False).

        The timer runs while the dashboard is failing or a model.json save is pending. A timer
        tick retries a pending save in place (D36: a stuck unreadable flag keeps the panel
        LOCKED), and returns only if the dashboard is failing.
        """
        while True:
            self._wake.clear()
            if self._pending:
                return True
            dashboard_failed = self._dashboard_failed
            if not dashboard_failed and not self._save_pending():
                await self._wake.wait()
                return True
            timer = asyncio.ensure_future(self._sleep(self._retry_interval))
            event = asyncio.ensure_future(self._wake.wait())
            try:
                await asyncio.wait({timer, event}, return_when=asyncio.FIRST_COMPLETED)
                if event.done():
                    return True
                if self._last_good is not None and self._save_pending():
                    self._save(self._last_good, self._last_hash or "")
                if dashboard_failed:
                    self._pending.add(_LOVELACE)
                    return False
            finally:
                for task in (timer, event):
                    task.cancel()
                await asyncio.gather(timer, event, return_exceptions=True)

    async def _reimport(
        self, conn: HAConnection, changed: asyncio.Event, taken: set[str]
    ) -> None:
        if not await self._wait_running(conn, changed):
            return
        dirty = False
        if _THEMES in taken:
            await self._fetch_themes(conn)
        for name, _event_type in _REGISTRY_EVENTS:
            if name in taken:
                self._payloads[name] = await conn.send_command(_COMMAND_FOR[name])
                dirty = True
        if dirty:
            self._registries = Registries.from_payloads(**self._payloads)
        if _LOVELACE in taken:
            raw = await self._fetch_dashboard(conn)
            self._dashboard_failed = raw is None
            if raw is not None:
                self._raw = raw
                dirty = True
        if not dirty and _HOME in taken and self._last_good is not None:
            await self._resubscribe(self._last_good)
        if not dirty or self._raw is None or self._registries is None:
            return
        self._states = await self._fetch_states(conn)
        self._import(self._raw, self._registries, self._states)
        model = self._last_good
        if model is None:
            return
        self._publish_changed(model)
        await self._resubscribe(model)
        specs = collect_templates(model, conn.user_name)
        keys = frozenset(spec.key for spec in specs)
        if keys != self._spec_keys:
            self._spec_keys = keys
            await self._templates.set_specs(specs)
        if self._statistics is not None:
            self._statistics.set_requests(collect_statistics(model))
        if self._energy is not None:
            self._energy.set_enabled(needs_energy(model))
        if self._calendars is not None:
            self._calendars.set_calendars(collect_calendars(model))
        if self._history is not None:
            self._history.set_requests(collect_history(model))
        if self._forecasts is not None:
            self._forecasts.set_entities(
                collect_forecasts(model, self._config.forecast_entity)
            )
        if self._plan is not None:
            self._plan.set_enabled(needs_home(model))
