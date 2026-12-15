"""`hapanel shadow`: follow Home Assistant read-only and log counts (PLAN.md 4.10, 5.5, M1).

The command loads config.toml, refuses to start unless every isolation switch is safe (unset
counts as safe, D30), resolves the address (D32) and reads the token from
$CREDENTIALS_DIRECTORY. It runs the reconnect supervisor with the startup sequence, which
fetches, imports and subscribes, and logs only counts: connection states, entity and registry
counts, the model hash, the coverage totals and the U23 rule counts. It never logs the token, the
user name, an address, an attribute or a template result. It sends nothing that changes Home
Assistant: the switches are checked here and the engine has no caller for a service call.

Under systemd it is a `Type=notify` service (PLAN.md 12.6). READY=1 goes out once the config,
switches, address and token are valid, the latch does not hold the token and the supervisor task
is running; it does not wait for Home Assistant, so an outage cannot trip TimeoutStartSec.
STATUS= carries the connection state name, WATCHDOG=1 goes out at half the WATCHDOG_USEC interval
only while the engine loop tick is fresh (a banned panel keeps pinging through the 300 s retry),
and STOPPING=1 goes out on any exit after READY. The latched and admin-refused states end the
process here (exit 5 and 7); the rule that a latched panel is healthy and keeps pinging starts at
M3, when a screen exists.

`--once` waits for `startup_complete` and stops. SIGINT and SIGTERM stop the supervisor cleanly.
Exit codes: 0 clean stop, 1 refused or failed to start (named, never a value), 5 the auth latch
holds this token, 6 banned (HTTP 403, `--once` only), 7 the token's user is an admin.

Health (PLAN.md 12.7): `HealthCounters` is fed by the supervisor's state and `on_closed`
callbacks, and `HealthReporter` logs one counts-only `health` line after READY, every 1800 s and
at exit. The state directory is `--state-dir`, then $STATE_DIRECTORY, then /var/lib/hapanel.
"""

import asyncio
import logging
import os
import signal
import threading
import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

import aiohttp

from hapanel.engine.config import ConfigError, TokenError, load_config, read_token, resolve_ha_url
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.digest import check_digest_ids, digest_of_state
from hapanel.engine.ha.session import EntitySession
from hapanel.engine.ha.startup import StartupSequence
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.ha.supervisor import ConnectionSupervisor, ConnState
from hapanel.engine.ha.templates import TemplateSession
from hapanel.engine.health import (
    HealthCounters,
    HealthReporter,
    LoopTick,
    SdNotifier,
    run_ticker,
    run_watchdog,
    watchdog_interval,
)
from hapanel.engine.importer.coverage import build_report
from hapanel.engine.importer.model import Dashboard
from hapanel.engine.switches import Switches

log = logging.getLogger(__name__)

EXIT_OK = 0
EXIT_REFUSED = 1
EXIT_LATCHED = 5
EXIT_BANNED = 6
EXIT_ADMIN_REFUSED = 7

DEFAULT_STATE_DIR = Path("/var/lib/hapanel")
STATE_DIRECTORY_VAR = "STATE_DIRECTORY"
LATCH_FILE = "auth-latch.json"
MODEL_FILE = "model.json"


class Notifier(Protocol):
    """What the shadow needs from `SdNotifier`; tests inject a recording fake."""

    def ready(self) -> bool: ...
    def status(self, text: str) -> bool: ...
    def watchdog(self) -> bool: ...
    def stopping(self) -> bool: ...


class ShadowError(Exception):
    """The command cannot start. The text names a variable, key or code, never a value."""


def resolve_state_dir(arg: Path | None, env: Mapping[str, str]) -> Path:
    """`--state-dir`, then $STATE_DIRECTORY, then the default. The refusal names the variable only.

    systemd sets $STATE_DIRECTORY to a colon-separated list when the unit has several
    directories; a list or a relative value is refused rather than guessed at.
    """
    if arg is not None:
        return arg
    value = env.get(STATE_DIRECTORY_VAR)
    if value is None:
        return DEFAULT_STATE_DIR
    if ":" in value or not value.startswith("/"):
        raise ShadowError(f"{STATE_DIRECTORY_VAR} must be one absolute path")
    return Path(value)


def _fmt(counts: Mapping[str, Any]) -> str:
    return " ".join(f"{k}={v}" for k, v in counts.items() if isinstance(v, int))


class _Sink:
    """Model sink and change sink: logs numbers only."""

    def __init__(self, store: EntityStore, digest_ids: Sequence[str] = ()) -> None:
        self._store = store
        self._digest_ids = frozenset(digest_ids)
        self._digests: dict[str, str] = {}

    def on_model(self, model: Dashboard, model_hash: str) -> None:
        report = build_report(model)
        totals = report["totals"]
        log.info("model hash %s", model_hash)
        log.info(
            "coverage rows=%d live=%d not_live=%d placeholders=%d unsupported_types=%d",
            totals["rows"], totals["live"], totals["not_live"], totals["placeholders"],
            len(totals["unsupported_types"]),
        )
        log.info("coverage by class %s", _fmt(totals["by_class"]))
        rules = report["rules"]
        for name in ("card_node_rule", "typed_node_rule"):
            log.info("for_each rule %s %s", name, _fmt(rules[name]))
        entity = rules["entity_rule"]
        log.info("for_each rule entity_rule ids %s", _fmt(entity["ids"]))
        log.info("for_each rule entity_rule key_occurrences %s", _fmt(entity["key_occurrences"]))

    def on_changes(self, changes: list[Change]) -> None:
        log.info("entities %d (changed %d)", len(self._store), len(changes))
        self.log_digests(c.entity_id for c in changes)

    def log_digests(self, entity_ids: Iterable[str]) -> None:
        """Log `digest <id> <prefix>` for listed entities whose prefix changed (--digest)."""
        for entity_id in entity_ids:
            if entity_id not in self._digest_ids:
                continue
            entity = self._store.get(entity_id)
            if entity is None:
                self._digests.pop(entity_id, None)
                continue
            try:
                prefix = digest_of_state(entity)
            except (OverflowError, ValueError, OSError):
                log.warning("digest %s unavailable", entity_id)
                self._digests.pop(entity_id, None)
                continue
            if self._digests.get(entity_id) != prefix:
                self._digests[entity_id] = prefix
                log.info("digest %s %s", entity_id, prefix)


def _check_switches(switches: Switches) -> None:
    wrong = [
        name
        for name, safe in (
            ("HAPANEL_READONLY must be 1 or unset", switches.readonly),
            ("HAPANEL_ACTIONS must be off or unset", switches.actions_off),
            ("HAPANEL_BRIDGE must be off or unset", switches.bridge_off),
            ("HAPANEL_MEDIA must be off or unset", switches.media_off),
        )
        if not safe
    ]
    if switches.fake is not None:
        wrong.append("HAPANEL_FAKE must be unset")
    if wrong:
        raise ShadowError("refusing to start: " + "; ".join(wrong))


def _install_signals(loop: asyncio.AbstractEventLoop, stop: asyncio.Event) -> Callable[[], None]:
    """Make SIGINT and SIGTERM set `stop`; returns the undo. A no-op off the main thread."""
    if threading.current_thread() is not threading.main_thread():
        return lambda: None
    names = (signal.SIGINT, signal.SIGTERM)
    try:
        for sig in names:
            loop.add_signal_handler(sig, stop.set)
    except NotImplementedError:  # the Windows loop has no add_signal_handler
        previous = {
            sig: signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))
            for sig in names
        }

        def restore_handlers() -> None:
            for sig, old in previous.items():
                signal.signal(sig, old)

        return restore_handlers

    def remove_handlers() -> None:
        for sig in names:
            loop.remove_signal_handler(sig)

    return remove_handlers


def _exit_code(state: ConnState | None, once: bool) -> int:
    if state is ConnState.LATCHED:
        return EXIT_LATCHED
    if state is ConnState.ADMIN_REFUSED:
        return EXIT_ADMIN_REFUSED
    if state is ConnState.BANNED and once:
        return EXIT_BANNED
    return EXIT_OK


async def run_shadow(
    config_path: Path,
    state_dir: Path,
    once: bool,
    env: Mapping[str, str],
    stop: asyncio.Event | None = None,
    notifier: Notifier | None = None,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    tick_sleep: Callable[[float], Awaitable[None]] | None = None,
    report_sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
    digest_ids: Sequence[str] = (),
) -> int:
    """Run the shadow and return the exit code. `stop` is set by a signal when not injected.

    `notifier` defaults to `SdNotifier.from_env(env)`. `clock` and `sleep` drive the watchdog
    task; `tick_sleep` (default `sleep`) drives the loop ticker, so a test can stall it alone.
    `report_sleep` paces the health report. `digest_ids` (--digest, bench only) lists entities
    whose SHA-256 prefix is logged after startup and on each change.
    """
    try:
        digests = check_digest_ids(digest_ids)
    except ValueError as error:
        raise ShadowError(f"--digest: {error}") from None
    try:
        config = load_config(config_path)
        switches = Switches.from_env(env)
        _check_switches(switches)
        resolved = resolve_ha_url(config, switches)
        if resolved is None:
            raise ShadowError("no HA address: set HAPANEL_HA_URL or [ha] url in config.toml")
        token = read_token(env)
    except (ConfigError, TokenError, ValueError) as error:
        raise ShadowError(str(error)) from None
    url = resolved[0]
    latch = AuthLatch(state_dir / LATCH_FILE)
    if latch.is_latched_for(token):
        log.error("the auth latch holds this token; not connecting")
        return EXIT_LATCHED

    loop = asyncio.get_running_loop()
    own_stop = stop is None
    stop_event = asyncio.Event() if stop is None else stop
    restore = _install_signals(loop, stop_event) if own_stop else (lambda: None)
    store = EntityStore()
    sink = _Sink(store, digests)
    entities = EntitySession(store, sink)
    templates = TemplateSession()
    banned = asyncio.Event()
    counters = HealthCounters()

    notify: Notifier = SdNotifier.from_env(env) if notifier is None else notifier

    def on_conn_state(state: ConnState) -> None:
        log.info("connection %s", state.value)
        counters.on_state(state)
        notify.status(state.value)
        if state is ConnState.BANNED:
            banned.set()

    sequence = StartupSequence(
        config, entities, templates, sink,
        model_path=state_dir / MODEL_FILE, state_logger=on_conn_state,
    )
    supervisor = ConnectionSupervisor(
        url, token, latch, aiohttp.ClientSession, lambda: datetime.now(UTC),
        sequence.on_state, on_connected=sequence.on_connected,
        on_closed=counters.on_closed,
    )
    runner = asyncio.ensure_future(supervisor.run())
    started = asyncio.ensure_future(sequence.startup_complete.wait())
    stopper = asyncio.ensure_future(stop_event.wait())
    ban_wait = asyncio.ensure_future(banned.wait())
    tick = LoopTick()
    tick.beat(clock())
    helpers: list[asyncio.Future[None]] = [
        asyncio.ensure_future(run_ticker(tick, clock, sleep if tick_sleep is None else tick_sleep))
    ]
    period = watchdog_interval(env, os.getpid())
    if period is not None:
        helpers.append(asyncio.ensure_future(run_watchdog(notify, tick, period, clock, sleep)))
    notify.ready()
    reporter = HealthReporter(counters, sleep=report_sleep, monotonic=clock)
    helpers.append(asyncio.ensure_future(reporter.run()))
    for helper in helpers:
        helper.add_done_callback(_log_helper_failure)
    try:
        await asyncio.sleep(0)  # let them start; inside the try so a cancel here still stops
        first = {runner, started, stopper} | ({ban_wait} if once else set())
        await asyncio.wait(first, return_when=asyncio.FIRST_COMPLETED)
        if started.done() and not runner.done():
            _log_started(store, sequence, sink)
            if not once:
                await asyncio.wait({runner, stopper}, return_when=asyncio.FIRST_COMPLETED)
        await supervisor.stop()
        await runner
    finally:
        notify.stopping()
        restore()
        tasks: list[asyncio.Future[Any]] = [runner, started, stopper, ban_wait, *helpers]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await entities.close()
        log.info("entities %d at exit", len(store))
    return _exit_code(supervisor.state, once)


def _log_helper_failure(task: asyncio.Future[None]) -> None:
    """Log a helper task that died on its own; the class name only, never the message."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log.error("helper task failed: %s", type(exc).__name__)


def _log_started(store: EntityStore, sequence: StartupSequence, sink: _Sink) -> None:
    registries = sequence.registries
    if registries is not None:
        log.info(
            "registries entities=%d devices=%d areas=%d floors=%d labels=%d",
            len(registries.entities), len(registries.devices), len(registries.areas),
            len(registries.floors), len(registries.labels),
        )
    log.info("startup complete; entities %d", len(store))
    sink.log_digests(store)


def cmd_shadow(
    config_path: Path, state_dir: Path, once: bool, digest_ids: Sequence[str] = ()
) -> int:
    """Run the shadow to its exit code. Raises ShadowError when it cannot start."""
    return asyncio.run(
        run_shadow(config_path, state_dir, once, os.environ, digest_ids=digest_ids)
    )
