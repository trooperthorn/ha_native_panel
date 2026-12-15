"""PanelRuntime: the engine loop in its own thread, fake source path only (GUI-DESIGN.md 5, E4).

`PanelRuntime(config, switches, state_dir, sink, clock)` composes the EntityStore, the
ChangeBatcher, a FakeSource over the HAPANEL_FAKE scenario, `import_dashboard`, `resolve_layer`
and a FrameThrottle that feeds the UiSink. It is built only when `switches.fake` is set; the live
path raises NotImplementedError until M3.3.

Every fake-mode switch rule is enforced in the constructor, before the scenario is read or
anything runs: `HAPANEL_FAKE` with `HAPANEL_HA_URL`, a switch that is not read-only with actions
and bridge off. A `[ha] url` in config.toml is ignored in fake mode and the start line says so.

`start()` runs an asyncio loop in a plain thread and returns once the loop is up; `stop()` stops
it, joins the thread with a timeout and removes the state directory only if this runtime made it.
The state directory is `state_dir` when given (never removed), else a new
`tempfile.mkdtemp(prefix="hapanel-fake-")`. The runtime reads no environment variable, so
$STATE_DIRECTORY and /var/lib/hapanel are never used. `ui_input` and `gui_heartbeat` may be called
from any thread; they enter the loop through `call_soon_threadsafe`. The sink's `on_frame` is
called on the loop thread.

The presenter (`present.presenter.Presenter`, ARCHITECTURE.md 5) is built from the scenario's
model, registries and theme tokens (`themes/optimized.yaml` of the scenario, else the defaults).
Its viewport is `FAKE_VIEWPORT_WIDTH` physical pixels divided by `[display] scale`; the GUI's own
size arrives with `Viewport(width, height)` (physical pixels) and a card's measured height with
`MeasuredHeight(path, width, height)`; the presenter places once per batch of those messages and
the moved cards' rectangles ride the next frame. Each CONNECTED report presents the model
against the store: the first gives the frame that carries the tree and every CardView, a
reconnect gives only what differs. Each change batch goes to `Presenter.on_changes`, and the
deltas ride the next frame the throttle emits (deltas held by the throttle merge by path).
Cards only ride FULL frames: while the layer is not FULL the runtime offers none, and the first
FULL frame after that (or after a UI sink error or a presenter error, which may leave the GUI
out of step) carries a fresh snapshot of the tree and every view.

The layer inputs follow layer.py: the first frame is LIMITED (boot, no data, no layer.json) or
LOCKED from the persisted state; the scenario snapshot is the first fresh data. The offline
limit timer and the layer.json writes belong to the live path (M3.3).
"""

import asyncio
import atexit
import collections
import functools
import logging
import shutil
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

from hapanel.engine.config import Config, logical_width
from hapanel.engine.fake import FakeSource, Scenario, read_scenario
from hapanel.engine.ha.session import ChangeBatcher
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.health import GuiHeartbeat
from hapanel.engine.importer.model import PolicyInputs
from hapanel.engine.importer.pipeline import import_dashboard
from hapanel.engine.layer import Content, LayerInputs, LayerLoad, LayerStore, resolve_layer
from hapanel.engine.present.frame import (
    CONSOLE_STATE_ENTITY,
    FRAME_INTERVAL,
    FrameThrottle,
    UiSink,
    conn_view,
    layer_view,
)
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import merge_deltas
from hapanel.engine.switches import HA_URL_VAR, Switches, check_fake_switches
from hapanel.engine.theme import load_fake_tokens

log = logging.getLogger(__name__)

LAYER_FILE = "layer.json"
FAKE_DIR_PREFIX = "hapanel-fake-"
START_TIMEOUT = 10.0
STOP_TIMEOUT = 5.0
INPUT_HISTORY = 256
THREAD_NAME = "hapanel-runtime"
FAKE_VIEWPORT_WIDTH = 1920.0  # physical pixels; the panel size is not known yet (Q2)

Sleep = Callable[[float], Awaitable[None]]


def _remove_dir(path: Path) -> None:
    """The atexit handler: remove exactly this directory, never raising."""
    shutil.rmtree(path, ignore_errors=True)


class PanelRuntimeError(Exception):
    """The runtime cannot start or stop. The text names a key or a code, never a value."""


@dataclass(frozen=True, slots=True)
class UiInput:
    """A message from the GUI to the engine. M3.1 only records them; kinds arrive with M3.5."""

    kind: str


@dataclass(frozen=True, slots=True)
class Viewport:
    """The GUI's size in physical pixels; the geometry uses width / [display] scale."""

    width: float
    height: float


@dataclass(frozen=True, slots=True)
class MeasuredHeight:
    """The `implicitHeight` of the card at `path`, measured for `width` logical pixels."""

    path: str
    width: float
    height: float


UiMessage = UiInput | Viewport | MeasuredHeight


@dataclass(frozen=True, slots=True)
class InputRecord:
    """One handled UI message and the ident of the thread that handled it."""

    message: UiMessage
    thread_id: int


class PanelRuntime:
    def __init__(
        self,
        config: Config,
        switches: Switches,
        state_dir: Path | None,
        sink: UiSink,
        clock: Callable[[], float] = time.monotonic,
        *,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        if switches.fake is None:
            raise NotImplementedError("the live source arrives in M3.3; set HAPANEL_FAKE")
        if switches.ha_url is not None:
            raise ValueError(f"HAPANEL_FAKE and {HA_URL_VAR} must not be set together")
        check_fake_switches(switches)
        self._config = config
        self._sink = sink
        self._clock = clock
        self._sleep = sleep
        self._given_dir = state_dir
        self._state_dir: Path | None = state_dir
        self._made_dir = False
        self._atexit: Callable[[], None] | None = None
        self._scenario: Scenario = read_scenario(switches.fake)
        result = import_dashboard(
            self._scenario.dashboard,
            self._scenario.registries,
            self._scenario.states,
            PolicyInputs(config, pin_enabled=bool(config.pin_entities)),
        )
        if result.model is None:
            raise PanelRuntimeError("the scenario dashboard failed to import")
        self._model = result.model
        self._model_hash = result.model_hash
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None
        self._stop_event: asyncio.Event | None = None
        self._inputs: collections.deque[InputRecord] = collections.deque(maxlen=INPUT_HISTORY)
        self._heartbeat: float | None = None
        self._gui_beat = GuiHeartbeat(clock())
        self._thread_id: int | None = None
        # Loop-thread state.
        self._store = EntityStore()
        self._throttle = FrameThrottle(sink, clock)
        self._presenter = Presenter(
            self._store,
            self._scenario.registries,
            load_fake_tokens(self._scenario.root),
            logical_width(FAKE_VIEWPORT_WIDTH, config.display_scale),
            self._on_present,
        )
        self._outbox: PresenterUpdate | None = None
        self._relayout_queued = False
        self._gui_has_tree = False
        self._layer_store: LayerStore | None = None
        self._last_known = LayerLoad.MISSING
        self._conn = ConnState.CONNECTING
        self._snapshot_applied = False
        self._boot = True
        self._last_fresh: float | None = None
        self._pump: asyncio.Future[None] | None = None

    # -- the caller's thread --------------------------------------------------------------

    @property
    def state_dir(self) -> Path | None:
        """The state directory in use; None before `start` when none was given."""
        return self._state_dir

    @property
    def thread_id(self) -> int | None:
        """The ident of the loop thread, or None when not started."""
        return self._thread_id

    @property
    def inputs(self) -> tuple[InputRecord, ...]:
        return tuple(self._inputs)

    @property
    def last_heartbeat(self) -> float | None:
        """The injected clock's value when the loop last handled `gui_heartbeat`."""
        return self._heartbeat

    @property
    def gui_freshness(self) -> GuiHeartbeat:
        """The GUI heartbeat record; `run_watchdog` takes its `fresh` as the extra gate (E22)."""
        return self._gui_beat

    def start(self) -> None:
        """Start the loop thread; return once the loop runs. Raises PanelRuntimeError."""
        if self._thread is not None:
            raise PanelRuntimeError("the runtime was already started")
        if self._given_dir is None:
            self._state_dir = Path(tempfile.mkdtemp(prefix=FAKE_DIR_PREFIX))
            self._made_dir = True
            self._atexit = functools.partial(_remove_dir, self._state_dir)
            atexit.register(self._atexit)
        if self._config.ha_url is not None:
            log.info("fake mode: the [ha] url in config.toml is ignored; no connection is made")
        else:
            log.info("fake mode: no connection is made")
        thread = threading.Thread(target=self._thread_main, name=THREAD_NAME, daemon=True)
        self._thread = thread
        thread.start()
        if not self._ready.wait(START_TIMEOUT) or self._error is not None:
            self._abort()
            raise PanelRuntimeError("the runtime did not start") from None
        self._thread_id = thread.ident

    def stop(self, timeout: float = STOP_TIMEOUT) -> None:
        """Stop the loop, join the thread, remove a directory this runtime made. Idempotent."""
        thread, self._thread = self._thread, None
        if thread is not None:
            loop, event = self._loop, self._stop_event
            if loop is not None and event is not None:
                try:
                    loop.call_soon_threadsafe(event.set)
                except RuntimeError:  # the loop already closed
                    pass
            thread.join(timeout)
            if thread.is_alive():
                self._thread = thread
                raise PanelRuntimeError("the runtime thread did not stop in time")
        self._remove_made_dir()

    def ui_input(self, message: UiMessage) -> bool:
        """Hand a GUI message to the loop; False when the loop is not running."""
        return self._call(lambda: self._on_input(message))

    def gui_heartbeat(self) -> bool:
        """Tell the loop the GUI is alive; False when the loop is not running."""
        return self._call(self._on_heartbeat)

    def _call(self, callback: Callable[[], None]) -> bool:
        loop, thread = self._loop, self._thread
        if loop is None or thread is None or not thread.is_alive():
            return False
        try:
            loop.call_soon_threadsafe(callback)
        except RuntimeError:  # closed between the check and the call
            return False
        return True

    def _abort(self) -> None:
        thread, self._thread = self._thread, None
        loop, event = self._loop, self._stop_event
        if thread is not None and loop is not None and event is not None:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                pass
        if thread is not None and thread.is_alive():
            thread.join(STOP_TIMEOUT)
            if thread.is_alive():
                # A hung loop may still hold the layer store: keep the directory, as stop()
                # does; the atexit handler removes it at process exit.
                return
        self._remove_made_dir()

    def _remove_made_dir(self) -> None:
        # Only a directory this runtime created is ever removed; a given one never is.
        if not self._made_dir or self._state_dir is None:
            return
        try:
            shutil.rmtree(self._state_dir)
        except FileNotFoundError:
            pass
        except OSError as error:
            log.warning("cannot remove the fake state directory (%s)", type(error).__name__)
            return
        self._made_dir = False
        if self._atexit is not None:
            atexit.unregister(self._atexit)
            self._atexit = None

    # -- the loop thread ------------------------------------------------------------------

    def _thread_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        try:
            loop.run_until_complete(self._main())
        except BaseException as error:
            self._error = error
            log.error("the runtime loop failed: %s", type(error).__name__)
        finally:
            self._ready.set()
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()

    async def _main(self) -> None:
        self._stop_event = asyncio.Event()
        batcher = ChangeBatcher(_Changes(self), self._clock, self._sleep)
        state_dir = self._state_dir
        if state_dir is None:
            raise PanelRuntimeError("no state directory")
        self._layer_store = LayerStore(state_dir / LAYER_FILE)
        self._last_known = self._layer_store.load()
        self._evaluate()
        source = FakeSource(self._scenario)
        runner = asyncio.ensure_future(
            source.run(
                self._store, self._on_conn_state, batcher.add, self._sleep, self._clock
            )
        )
        runner.add_done_callback(_log_source_end)
        self._ready.set()
        try:
            await self._stop_event.wait()
        finally:
            runner.cancel()
            await asyncio.gather(runner, return_exceptions=True)
            await batcher.aclose()
            pump, self._pump = self._pump, None
            if pump is not None:
                pump.cancel()
                await asyncio.gather(pump, return_exceptions=True)

    def _on_input(self, message: UiMessage) -> None:
        self._inputs.append(InputRecord(message, threading.get_ident()))
        if isinstance(message, Viewport):
            try:
                width = logical_width(message.width, self._config.display_scale)
            except (ValueError, TypeError):
                log.warning("ignored a viewport message with an unusable width")
                return
            self._presenter.set_viewport(width)
        elif isinstance(message, MeasuredHeight):
            self._presenter.report_height(message.path, message.width, message.height)
        else:
            return
        if not self._relayout_queued and self._loop is not None:
            self._relayout_queued = True
            self._loop.call_soon(self._relayout)

    def _relayout(self) -> None:
        """Place once for every geometry input handled since the last time (one per batch)."""
        self._relayout_queued = False
        try:
            moved = self._presenter.relayout()
        except Exception as error:
            self._gui_has_tree = False
            log.error("the presenter raised %s; the next full frame resyncs", type(error).__name__)
            moved = True
        if moved:
            self._evaluate()

    def _on_heartbeat(self) -> None:
        self._heartbeat = self._clock()
        self._gui_beat.beat(self._heartbeat)

    def _on_conn_state(self, state: ConnState) -> None:
        self._conn = state
        if state is ConnState.CONNECTED:
            # FakeSource applies the snapshot before it reports CONNECTED.
            self._snapshot_applied = True
            self._last_fresh = self._clock()
            self._present_model()
        self._evaluate()

    def _on_changes(self, changes: list[Change]) -> None:
        if not self._stale():
            self._last_fresh = self._clock()
        try:
            self._presenter.on_changes(changes)
        except Exception as error:
            self._gui_has_tree = False  # resync with a snapshot on the next FULL frame
            log.error("the presenter raised %s; the next full frame resyncs", type(error).__name__)
        self._evaluate()

    def _present_model(self) -> None:
        try:
            self._presenter.on_model(self._model, self._model_hash)
        except Exception as error:
            self._gui_has_tree = False
            log.error("the presenter raised %s; the next full frame resyncs", type(error).__name__)

    def _on_present(self, update: PresenterUpdate) -> None:
        """Collect what the presenter emitted until the next `_evaluate` offers it."""
        held = self._outbox
        if update.tree is not None or held is None:
            self._outbox = update
        else:
            self._outbox = PresenterUpdate(
                update.model_hash, held.tree, held.views, merge_deltas(held.deltas, update.deltas)
            )

    def _stale(self) -> bool:
        return not (self._conn is ConnState.CONNECTED and self._snapshot_applied)

    def _evaluate(self) -> None:
        """Resolve the layer from the current inputs and offer one frame to the throttle."""
        stale = self._stale()
        entity = self._store.get(CONSOLE_STATE_ENTITY)
        if self._boot and not stale and entity is not None:
            self._boot = False
        offline = 0.0
        if stale and self._last_fresh is not None:
            offline = max(0.0, self._clock() - self._last_fresh)
        layer_store = self._layer_store
        result = resolve_layer(
            LayerInputs(
                console_state=entity.state if entity is not None else None,
                stale=stale,
                conn=self._conn,
                offline_seconds=offline,
                boot=self._boot,
                last_known=self._last_known,
                persisted_unreadable=layer_store is not None and layer_store.unreadable,
                limited_after_seconds=self._config.limited_after_seconds,
            )
        )
        if result.journal is not None:
            log.warning("journal %s", result.journal)
        update, self._outbox = self._outbox, None
        if result.content is not Content.FULL:
            update = None
            self._gui_has_tree = False
        elif not self._gui_has_tree:
            try:
                update = self._presenter.snapshot()
            except Exception as error:
                update = None
                log.error("the presenter raised %s; the next full frame resyncs",
                          type(error).__name__)
            self._gui_has_tree = update is not None
        try:
            self._throttle.offer(
                layer_view(result, self._conn, self._store, self._last_fresh),
                conn_view(self._conn, stale, self._last_fresh),
                self._model_hash,
                update.tree if update is not None else None,
                update.views if update is not None else (),
                update.deltas if update is not None else (),
                self._presenter.tokens if update is not None and update.tree is not None else None,
            )
        except Exception as error:
            self._gui_has_tree = False
            log.error("the UI sink raised %s", type(error).__name__)
        self._ensure_pump()

    def _ensure_pump(self) -> None:
        if self._throttle.has_pending and self._pump is None:
            self._pump = asyncio.ensure_future(self._run_pump())

    async def _run_pump(self) -> None:
        """Emit a held frame once the throttle interval has passed."""
        try:
            while self._throttle.has_pending:
                await self._sleep(FRAME_INTERVAL)
                try:
                    self._throttle.poll()
                except Exception as error:
                    self._gui_has_tree = False
                    log.error("the UI sink raised %s", type(error).__name__)
        finally:
            self._pump = None


class _Changes:
    """The ChangeBatcher's sink: forwards to the runtime on the loop thread."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_changes(self, changes: list[Change]) -> None:
        self._runtime._on_changes(changes)  # noqa: SLF001  (same module, one owner)


def _log_source_end(task: asyncio.Future[None]) -> None:
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        log.error("the fake source failed: %s", type(error).__name__)
