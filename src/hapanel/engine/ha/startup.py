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

A CommandError from `get_config`, a registry list or `get_states` ends the session and the
supervisor reconnects. `frontend/get_translations`, `frontend/get_themes` and `themes_updated` are
deferred to M3: nothing in M1 consumes them.

`on_state` fans out to `EntitySession.on_state` and an injected state logger; without it
`EntitySession.is_stale` never turns false. `startup_complete` is set once the first import has
run and both sessions have been handed their sets and started; it stays set across reconnects.
"""

import asyncio
import logging
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from hapanel.engine.config import Config
from hapanel.engine.ha.conn import CommandError, HAConnection
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.session import EntitySession
from hapanel.engine.ha.store import states_from_get_states
from hapanel.engine.ha.subscriptions import subscription_ids
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.ha.templates import TemplateSession, collect_templates
from hapanel.engine.importer.model import Dashboard, PolicyInputs
from hapanel.engine.importer.pipeline import (
    DEFAULT_MODEL_PATH,
    LoadStatus,
    import_dashboard,
    load_model,
    model_hash,
    save_model,
)

log = logging.getLogger(__name__)

RUNNING = "RUNNING"
_CODE = re.compile(r"[a-z_]{1,32}")
_REGISTRY_COMMANDS = (
    ("entities", "config/entity_registry/list"),
    ("devices", "config/device_registry/list"),
    ("areas", "config/area_registry/list"),
    ("floors", "config/floor_registry/list"),
    ("labels", "config/label_registry/list"),
)


class StartupError(Exception):
    """Home Assistant answered a startup command with something that is not the documented shape."""


class ModelSink(Protocol):
    """Receives each model whose hash differs from the last one published."""

    def on_model(self, model: Dashboard, model_hash: str) -> None: ...


def _safe_text(value: Any) -> str:
    return str(value)[:64] if isinstance(value, str | int | float) else "?"


def _unit_system(value: Any) -> str:
    if not isinstance(value, Mapping):
        return "?"
    return ",".join(f"{_safe_text(k)}={_safe_text(v)}" for k, v in sorted(value.items())[:16])


def _error_code(exc: CommandError) -> str:
    return exc.code if _CODE.fullmatch(exc.code) else "unknown"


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
    ) -> None:
        self._config = config
        self._entities = entities
        self._templates = templates
        self._sink = sink
        self._model_path = model_path
        self._state_logger = state_logger
        self._policy = PolicyInputs(config)
        self._last_good: Dashboard | None = None
        self._last_hash: str | None = None
        self._published_hash: str | None = None
        self._loaded = False
        self.startup_complete = asyncio.Event()

    def on_state(self, state: ConnState) -> None:
        """Supervisor state callback: feed the entity session, then the injected logger."""
        self._entities.on_state(state)
        if self._state_logger is not None:
            self._state_logger(state)

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor on_connected: fetch, import, hand off, then hold until the socket closes."""
        self._load_last_good()
        changed = asyncio.Event()

        def on_config_updated(_event: Any) -> None:
            changed.set()

        await conn.subscribe(
            "subscribe_events", on_config_updated, event_type="core_config_updated"
        )
        if not await self._wait_running(conn, changed):
            return
        registries, states = await self._fetch(conn)
        raw = await self._fetch_dashboard(conn)
        if raw is not None:
            self._import(raw, registries, states)
        model = self._last_good
        if model is not None and self._published_hash != self._last_hash:
            self._publish(model)
        await self._hand_off(conn, model)

    def _load_last_good(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        loaded = load_model(self._model_path)
        if loaded.status is LoadStatus.OK and loaded.model is not None:
            self._last_good = loaded.model
            self._last_hash = model_hash(loaded.model)

    async def _wait_running(self, conn: HAConnection, changed: asyncio.Event) -> bool:
        """Read get_config until it says RUNNING; False if the socket closed first."""
        while True:
            changed.clear()
            result = await conn.send_command("get_config")
            if not isinstance(result, Mapping):
                raise StartupError("get_config result is not a map")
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
        payloads = {}
        for name, command in _REGISTRY_COMMANDS:
            payloads[name] = await conn.send_command(command)
        raw_states = await conn.send_command("get_states")
        return Registries.from_payloads(**payloads), states_from_get_states(raw_states)

    @staticmethod
    async def _fetch_dashboard(conn: HAConnection) -> Any:
        """The raw dashboard config, or None when lovelace/config answered an error."""
        try:
            return await conn.send_command("lovelace/config", force=False)
        except CommandError as exc:
            log.warning("lovelace/config failed (%s); keeping last good model", _error_code(exc))
            return None

    def _import(self, raw: Any, registries: Registries, states: Mapping[str, Any]) -> None:
        result = import_dashboard(raw, registries, states, self._policy)
        for issue in result.errors:
            log.warning("import issue: %s %s", issue.code, issue.path)
        model = result.model
        if model is None:
            log.warning("import failed; keeping the last good model")
            return
        if result.model_hash != self._last_hash:
            try:
                save_model(model, self._model_path)
            except OSError as exc:
                log.error("model.json not saved: %s", type(exc).__name__)
            self._last_hash = result.model_hash
        self._last_good = model

    def _publish(self, model: Dashboard) -> None:
        self._published_hash = self._last_hash
        try:
            self._sink.on_model(model, self._last_hash or "")
        except Exception:
            log.exception("model sink raised")

    async def _hand_off(self, conn: HAConnection, model: Dashboard | None) -> None:
        ids = subscription_ids(model, self._config)
        await self._entities.set_entity_ids(ids.ids)
        await self._templates.set_specs(collect_templates(model, conn.user_name))
        tasks = [
            asyncio.ensure_future(self._entities.on_connected(conn)),
            asyncio.ensure_future(self._templates.on_connected(conn)),
        ]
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
