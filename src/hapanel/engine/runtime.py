"""PanelRuntime: the engine loop in its own thread, fake or live source (GUI-DESIGN.md 5, E4).

`PanelRuntime(config, switches, state_dir, sink, clock)` composes the EntityStore, the
ChangeBatcher, a FakeSource over the HAPANEL_FAKE scenario, `import_dashboard`, `resolve_layer`
and a FrameThrottle that feeds the UiSink. With `switches.fake` unset it is the live runtime
(M3.3, below).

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
model, registries, theme tokens (`themes/optimized.yaml` of the scenario, else the defaults) and
translations (`translations.json`, else none).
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

Clock (M3.5 part 4). The runtime takes `now: Callable[[], datetime]` (default
`datetime.now(UTC)`, the only place a default wall clock exists). One helper task, in the fake and
the live path, sleeps (through the injected `sleep`) until the next wall minute boundary of `now`
(each second while a clock card shows seconds, `Presenter.clock_period`) and calls
`Presenter.tick_clock`; the deltas of the clock and radar cards whose content changed go through
the same throttle as any change, so an idle panel draws at most one frame a minute.
The time zone is the
card's own, else the sequence's `time_zone` (Home Assistant's `get_config`, read at each tick),
else the host's (D43).

The layer inputs follow layer.py: the first frame is LIMITED (boot, no data, no layer.json) or
LOCKED from the persisted state; the scenario snapshot is the first fresh data. The fake path
never writes layer.json and has no offline timer.

Live path (M3.3). The constructor checks the switches (`check_live_switches`: bridge
off, media off or stills, HAPANEL_FAKE unset; calls also need read-only off,
actions on), resolves the address (D32), reads the token
through `read_token(env)` (the `env` argument is the only environment the runtime sees; the token
and the address are never logged) and needs a state directory (the `panel` command resolves it as
the shadow does). The loop builds `EntitySession`, `TemplateSession`, `StartupSequence` and
`ConnectionSupervisor` as `hapanel shadow` does, with the injected clock and sleep. Before any
network I/O it reads layer.json (`LayerStore.load`) and model.json (`load_last_good`) and offers
the first frame: LIMITED, or LOCKED when the persisted state or either file says so. FULL is never
drawn from the last good model alone: it needs a fresh `console_state` from the current
connection's snapshot (`EntitySession.is_stale`). Each fresh `console_state` is written with
`LayerStore.save` before the layer is resolved. The presenter is built when the first model and
the registries arrive (and rebuilt when the registries or the theme change); the first FULL frame
then carries the tree. A 1 s timer re-resolves the layer, because the offline limit and a snapshot
equal to the stored values raise no event; the marker "reconnecting" and LIMITED after
`[offline] limited_after_seconds` come from that. A latched, banned or admin-refused panel stays
up and shows its screen; nothing here exits. Helper tasks: a loop ticker and a watchdog that sends
WATCHDOG=1 only while the loop tick and the GUI heartbeat (`gui_freshness.fresh`) are fresh. The
notifier (default `SdNotifier.from_env(env)`) gets READY=1 once the tasks run, STATUS= on each
connection state and STOPPING=1 on stop. `stop()` stops the supervisor (each connection closes its
aiohttp session), cancels the tasks and joins the thread with a timeout.

Statistics (M3.8). Live, `StatisticsFetcher` (ha/history.py) is built with the runtime's `now` and
`sleep` and handed to the `StartupSequence`; it runs only on a live connection, so nothing is
fetched while the token is latched. In fake mode a scenario with `statistics.json` gets a
`FakeStatistics` helper that answers the same requests once and then on the same schedule. Either
way the merged series arrive on the loop thread (`_on_statistics`), the fetch time is `now()`, they
go to `Presenter.set_statistics` and the graph deltas ride the next frame through the same
throttle. The latest series are kept and given to a rebuilt presenter.

Energy (M3.9). Live, `EnergyFetcher` (ha/history.py) is built with the runtime's `now`, `sleep` and
the sequence's time zone and handed to the `StartupSequence`; like the statistics it runs only on a
live connection. In fake mode a scenario with `energy.json` and an energy-usage card gets a
`FakeEnergy` helper (dates shifted to the injected clock). The snapshot arrives on the loop thread
(`_on_energy`), goes to `Presenter.set_energy`, and a frame is offered only when it changed a card.
The latest snapshot is kept and given to a rebuilt presenter.

The home view. A navigate to `/homescape` (`model.home_path`) opens the house as a full-screen
surface (`_show_home`), only while the dashboard links to it: one `custom:hapanel-home` card
whose config carries the scene, or the words that there is no plan or none read yet. Live,
`PlanFetcher` (ha/plan.py) is handed to the `StartupSequence` and reads the Homescape plan only
while the dashboard links to the home view; in fake mode a scenario with `plan.json` and such a
link is read once through `FakePlan`; without the file there is no plan. The plan arrives on
the loop thread (`_on_plan`): the scene is built once (`home.build_scene`), the areas of its
rooms go to the sequence so their room pop-ups' entities are subscribed, and an open home
surface is opened again. A tap on a room there opens its room pop-up, and leaving that returns
to the home view. A room link opens the same surface focused on the room (key `HOME_FOCUS` and
the area id, titled with the area's name): the camera is centred on the room and its floor is
tinted. That needs a scene with a room of that area; without one the link opens the room
pop-up. A new plan keeps the focus while it still has the room. The plan is only read.

Calendar (M3.9). Live, `CalendarSession` (ha/calendar.py) is built with the runtime's `now`, `sleep`
and the sequence's time zone and handed to the `StartupSequence`; it subscribes
`calendar/event/subscribe` for the model's calendars only and, like the statistics, runs only on a
live connection, so nothing is subscribed while the token is latched. In fake mode a model that
names calendars gets a `FakeCalendar` helper that answers from `calendar.json` (dates shifted to the
injected clock; a scenario without the file answers every calendar as known empty). The snapshot
arrives on the loop thread (`_on_calendar`), goes to `Presenter.set_calendar`, and a frame is
offered only when it changed a card. The latest snapshot is kept and given to a rebuilt presenter.

History (M3.10). Live, `HistoryFetcher` (ha/history.py) is built with the runtime's `now` and
`sleep` and handed to the `StartupSequence`; it asks `history/history_during_period` every 900 s
for the entities of the live windrose cards only, and runs only on a live connection, so nothing
is fetched while the token is latched. In fake mode a scenario with `history.json` and a windrose
card gets a `FakeHistory` helper (times shifted so the newest row falls at the injected now);
without the file the card's data stays unknown. The snapshot arrives on the loop thread
(`_on_history`), goes to `Presenter.set_history`, and a frame is offered only when it changed a
card. The latest snapshot is kept and given to a rebuilt presenter.

Forecast (M3.11). Live, `ForecastSession` (ha/forecast.py) is built with the runtime's `now` and
`sleep` and a features lookup into the entity store, and handed to the `StartupSequence`; it
subscribes `weather/subscribe_forecast` for one entity, `[weather] forecast_entity` when set,
else that of the first live weather-forecast card, only when a live radar card with a strip
exists, and only once the store knows that entity's `supported_features`. `_on_changes` calls
its `refresh()` when a change touches the collected entity, so the first snapshot after
connecting starts the subscribe. Nothing is sent while the token is latched (no connection). The
snapshot arrives on the loop thread (`_on_forecast`), goes to `Presenter.set_forecast`, and a
frame is offered only when it changed a card; a presenter that raises is logged by type name
once and resynced. The latest snapshot is kept and given to a rebuilt presenter. Fake mode
starts no forecast session; a scenario with `forecast.json` and a live radar card with a strip
runs `FakeForecast` (ha/forecast.py) instead, which takes the type from the scenario state's
`supported_features` and shifts the entries to the injected now, so nothing depends on the date;
without the file the forecast stays unknown (the fixed note).

Stills (M3.7). With `HAPANEL_MEDIA=stills` (or `on` in fake mode) the loop runs one more helper,
`StillsPoller` (ha/stills.py), one tick per second on the injected sleep. The GUI reports the
visible part of the scroll area with `ScrollWindow(top, height)` (physical pixels, divided by
`[display] scale` on the loop thread; a non-finite or negative value is dropped); until it does,
no card is wanted. The poller's gate is open only while the layer is FULL, the connection is
CONNECTED with a fresh snapshot and (live) the fetcher is active, so a 401 on
a camera still or album art (never one on an uploaded image, requested without the token), which the
fetcher reports through `ConnectionSupervisor.latch_and_stop`, ends all polling and shows the
TOKEN_REJECTED screen. A fetched still goes to `Presenter.set_still` and into the next frame as a
`StillDelta`; a tree frame (first FULL, resync, new model) first resends the latest good still of
each wanted slot. Live stills come from `StillsFetcher`; fake stills from `stills/<entity>.jpg`
(allowlisted cameras only) and `images/<id>.jpg` under the scenario root (`FakeStills`), only when
stills are allowed. The fetcher is told about each connection (`authenticated` on CONNECTED,
`disconnected` on any other state) and its session is closed on stop.

Location pop-up. A more-info tap on a `person`, `device_tracker` or `zone` entity with usable
coordinates opens a surface with one map card (`_show_map`) in place of the information dialog; it
closes itself after `MAP_SECONDS`. With `[map] tiles` and stills allowed the card's tile is one
more wanted image of the poller, fetched from Home Assistant's own map_tiles proxy; else the card
shows its text lines only. Fake tiles come from `tiles/<zoom>-<column>-<row>.png`. A location and
a tile number are never logged.

Room pop-up. A room link (`importer.room`, a navigate to "/homescape?room=<area_id>") opens a
surface with the area's entities (`_show_room`) when it is tapped in the home view, or when
the plan has no room of the area (above). It closes itself after `ROOM_SECONDS`. A navigate
does not pass the action gate and the tap sends nothing, so it also opens on a read-only panel;
the taps on its cards pass the gate like any other. A list cut at the bound logs a count,
never an area or an entity.
"""

import asyncio
import atexit
import collections
import dataclasses
import functools
import logging
import math
import os
import shutil
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

import aiohttp

from hapanel.engine.actions.pin import ATTEMPTS_FILE, PinGuard, read_pin_hash
from hapanel.engine.actions.session import (
    ActionSession,
    AlarmCode,
    CardAction,
    CardControl,
    CardItem,
    Dialog,
    DialogAnswer,
    DialogControl,
    EndOverride,
)
from hapanel.engine.blank import Blanker, Switch, wlopm_switch
from hapanel.engine.bridge import (
    REGISTER_ID,
    Bridge,
    ClosePushed,
    MoreInfo,
    Navigate,
    PushPopup,
    Refresh,
    Report,
    Screen,
    Step,
    Toast,
)
from hapanel.engine.config import (
    Config,
    TokenError,
    logical_width,
    read_token,
    resolve_ha_url,
)
from hapanel.engine.fake import FakeSource, Scenario, read_scenario
from hapanel.engine.format import clean_text
from hapanel.engine.ha.auth import BANNER_DAYS, AuthLatch, token_expiry
from hapanel.engine.ha.calendar import (
    CalendarSession,
    CalendarSnapshot,
    FakeCalendar,
    collect_calendars,
)
from hapanel.engine.ha.conn import HAConnection, HAConnectionError
from hapanel.engine.ha.forecast import (
    FakeForecast,
    ForecastSession,
    ForecastSnapshot,
    collect_forecasts,
)
from hapanel.engine.ha.history import (
    EnergyFetcher,
    EnergySnapshot,
    FakeEnergy,
    FakeHistory,
    FakeStatistics,
    HistoryFetcher,
    HistorySnapshot,
    Snapshot,
    StatisticsFetcher,
    collect_history,
    collect_statistics,
    needs_energy,
)
from hapanel.engine.ha.plan import FakePlan, Plan, PlanFetcher, needs_home
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.reload import ForcedReload
from hapanel.engine.ha.session import ChangeBatcher, EntitySession
from hapanel.engine.ha.startup import StartupSequence
from hapanel.engine.ha.stills import FakeStills, StillsFetcher, StillsPoller
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.ha.supervisor import ConnectionSupervisor, ConnState
from hapanel.engine.ha.templates import TemplateResult, TemplateSession
from hapanel.engine.health import (
    GuiHeartbeat,
    GuiStats,
    HealthCounters,
    HealthReporter,
    LoopTick,
    SdNotifier,
    run_ticker,
    run_watchdog,
    watchdog_interval,
)
from hapanel.engine.importer.cards import HOME_CARD, CardClass
from hapanel.engine.importer.model import (
    CardNode,
    Dashboard,
    PolicyInputs,
    build_model,
    home_path,
)
from hapanel.engine.importer.pipeline import import_dashboard
from hapanel.engine.importer.room import room_config, room_entities, room_link
from hapanel.engine.layer import (
    CONSOLE_STATES,
    Content,
    LayerInputs,
    LayerLoad,
    LayerStore,
    Power,
    PowerControl,
    resolve_layer,
)
from hapanel.engine.live_video import (
    LiveVideo,
    VideoCandidate,
    VideoOffer,
    VideoOrder,
    VideoReport,
    VideoState,
)
from hapanel.engine.popup import (
    FIRST_SLOT,
    POPUP,
    VIEW,
    ClosePopup,
    PopupSurface,
    PopupView,
    camera_model,
    popup_model,
    view_model,
)
from hapanel.engine.present.astro import Place, place_of
from hapanel.engine.present.frame import (
    CONSOLE_STATE_ENTITY,
    FRAME_INTERVAL,
    FrameThrottle,
    StillDelta,
    UiFrame,
    UiSink,
    conn_view,
    layer_view,
)
from hapanel.engine.present.home import Scene, build_scene, home_fields, missing_note
from hapanel.engine.present.items import entity_name
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.taps import named_entities
from hapanel.engine.present.views import map_spot, merge_structure
from hapanel.engine.switches import HA_URL_VAR, Switches, check_fake_switches, check_live_switches
from hapanel.engine.theme import ThemeTokens, flat_cards, load_fake_tokens
from hapanel.engine.translations import Translations

log = logging.getLogger(__name__)

LAYER_FILE = "layer.json"
MODEL_FILE = "model.json"  # the same names as hapanel.shadow; a test keeps them equal
LATCH_FILE = "auth-latch.json"
LIVE_TICK_SECONDS = 1.0  # the live loop re-resolves the layer at least this often (offline limit)
FAKE_DIR_PREFIX = "hapanel-fake-"
START_TIMEOUT = 10.0
STOP_TIMEOUT = 5.0
CLOCK_PERIOD = 60  # seconds between clock ticks when no clock card shows seconds
INPUT_HISTORY = 256
THREAD_NAME = "hapanel-runtime"
MAX_POPUP_TITLE = 120
CAMERA_KEY = "camera"  # the key of a surface that shows one tapped camera
CAMERA_SECONDS = 180.0  # it closes itself: live video is not for leaving on
MAP_KEY = "map"  # the key of a surface that shows where one entity is
MAP_SECONDS = 180.0  # it closes itself, as a camera does
MAP_DOMAINS = ("person", "device_tracker", "zone")  # a tap on one of these opens the map
ROOM_KEY = "room"  # the key of a surface that shows the entities of one area
ROOM_SECONDS = 180.0  # it closes itself, as the map does
HOME_KEY = "/homescape"  # the key of the surface that shows the house: the path that opens it
HOME_FOCUS = HOME_KEY + "?room="  # and of the one focused on a room: the area id follows
HOME_SECONDS = 180.0  # it closes itself, as the map does
HOME_TITLE = "Home"
PUSHED = "pushed"  # the key of a surface the bridge opened
DOORBELL_TAG = "doorbell_intercom"  # other pushed pop-ups wait for this one
BROADCAST_TAG = "security_broadcast"  # but not this one
RELOAD_FILE = "force-reload.json"
FAKE_VIEWPORT_WIDTH = 1920.0  # physical pixels; the panel size is not known yet (Q2)

Sleep = Callable[[float], Awaitable[None]]


def _remove_dir(path: Path) -> None:
    """The atexit handler: remove exactly this directory, never raising."""
    shutil.rmtree(path, ignore_errors=True)


class PanelRuntimeError(Exception):
    """The runtime cannot start or stop. The text names a key or a code, never a value."""


class PanelNotifier(Protocol):
    """What the live path needs from `SdNotifier`; tests inject a recording fake."""

    def ready(self) -> bool: ...
    def status(self, text: str) -> bool: ...
    def watchdog(self) -> bool: ...
    def stopping(self) -> bool: ...


@dataclass(frozen=True, slots=True)
class _Live:
    """The live source's inputs, resolved and checked in the constructor."""

    url: str
    token: str
    state_dir: Path
    env: Mapping[str, str]
    notifier: PanelNotifier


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


@dataclass(frozen=True, slots=True)
class ScrollWindow:
    """The visible part of the scroll area in physical pixels: `top` and `height`.

    The engine divides both by `[display] scale`; a non-finite or negative value is dropped.
    """

    top: float
    height: float


@dataclass(frozen=True, slots=True)
class Touched:
    """A press reached the window (sent at most once a second); it wakes a dark panel."""


@dataclass(frozen=True, slots=True)
class PopupInput:
    """A size, a card height, the scroll window, a gesture or a control of the surface `id`, not
    of the main view: its cards can have the same paths."""

    id: int
    message: Viewport | MeasuredHeight | ScrollWindow | CardAction | CardControl | CardItem


UiMessage = (
    UiInput | Viewport | MeasuredHeight | ScrollWindow
    | CardAction | CardControl | CardItem | DialogControl | DialogAnswer | AlarmCode
    | EndOverride | Touched
    | PopupInput | ClosePopup | VideoReport
)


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
        env: Mapping[str, str] | None = None,
        notifier: PanelNotifier | None = None,
        codepoints: Mapping[str, int] | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        stats: GuiStats | None = None,
        on_dialog: Callable[[Dialog | None], None] | None = None,
        on_power: Callable[[bool], None] | None = None,
        display: Switch | None = None,
        on_popup: Callable[[PopupView | None], None] | None = None,
        on_popup_frame: Callable[[UiFrame], None] | None = None,
        on_video: Callable[[VideoOrder], None] | None = None,
    ) -> None:
        live: _Live | None = None
        if switches.fake is None:
            live = _resolve_live(config, switches, state_dir, env, notifier)
        else:
            if switches.ha_url is not None:
                raise ValueError(f"HAPANEL_FAKE and {HA_URL_VAR} must not be set together")
            check_fake_switches(switches)
        self._live = live
        self._config = config
        self._sink = sink
        self._clock = clock
        self._sleep = sleep
        self._now = now
        self._power = PowerControl(config.idle_off_seconds, clock=clock)
        self._on_power = on_power
        self._was_on = True
        if display is None and live is not None and config.display_output is not None:
            display = wlopm_switch(config.display_output)
        self._display = display  # None: the GUI draws black and the output stays on
        self._blanker: Blanker | None = None
        self._stats = stats  # the bench counters; without them no health line is logged
        self._counters = HealthCounters()
        self._given_dir = state_dir
        self._state_dir: Path | None = state_dir
        self._made_dir = False
        self._atexit: Callable[[], None] | None = None
        self._scenario: Scenario | None = None
        self._model: Dashboard | None = None
        self._model_hash: str | None = None
        if switches.fake is not None:
            self._scenario = read_scenario(switches.fake)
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
        self._conn_now: HAConnection | None = None  # the live socket, for service calls only
        self._actions = ActionSession(
            store=self._store, config=config, switches=switches, sender=self._send_action,
            clock=clock, sleep=sleep, show=on_dialog if on_dialog is not None else _ignore,
            node=self._node_at, console_state=self._console_state, ready=self._actions_ready,
            locked=self._keypad_ready, pin=_pin_guard(live, clock), keypad=config.keypad,
            navigate=self._navigate,
            show_camera=self._show_camera,
            show_map=self._show_map,
        )
        self._on_popup = on_popup if on_popup is not None else _ignore
        self._video: LiveVideo | None = None
        self._video_lost = False  # the connection went away under a stream
        if live is not None and not switches.media_off and not switches.media_stills:
            self._video = LiveVideo(
                order=on_video if on_video is not None else _ignore,
                conn=lambda: self._conn_now, sleep=sleep, clock=clock,
            )
        self._popup = PopupSurface(
            show=self._show_popup,
            on_frame=on_popup_frame if on_popup_frame is not None else _ignore,
            new_presenter=self._popup_presenter, clock=clock, sleep=sleep,
        )
        self._waiting_tag = ""  # of the pop-up that waits for the doorbell in `_popup.then`
        self._bridge: Bridge | None = None
        self._reload: ForcedReload | None = None
        self._gui_size = (0, 0)
        if live is not None and not switches.bridge_off:
            if config.browser_id is None:
                raise PanelRuntimeError("HAPANEL_BRIDGE=on needs [bridge] browser_id")
            self._bridge = Bridge(
                config.browser_id, self._on_pushed, sleep,
                may_register=config.bridge_register and _may_register(config.browser_id, switches),
            )
            self._reload = ForcedReload(switches, live.state_dir / RELOAD_FILE)
        self._throttle = FrameThrottle(sink, clock)
        self._viewport_width = logical_width(FAKE_VIEWPORT_WIDTH, config.display_scale)
        self._tokens = flat_cards(ThemeTokens())
        self._translations = Translations()
        self._codepoints: Mapping[str, int] = codepoints or {}
        self._presenter_registries: Registries | None = None
        self._radar_warned: set[tuple[int, int]] = set()  # count pairs already in the journal
        self._presenter: Presenter | None = None
        self._sequence: StartupSequence | None = None
        self._presenter_user_id: str | None = None  # fake mode has none; never logged
        self._statistics: tuple[Snapshot, datetime] | None = None  # latest series, fetch time
        self._energy: EnergySnapshot | None = None  # latest energy snapshot
        self._calendar: CalendarSnapshot | None = None  # latest calendar snapshot
        self._history: HistorySnapshot | None = None  # latest history snapshot
        self._forecast: ForecastSnapshot | None = None  # latest forecast snapshot
        self._forecast_session: ForecastSession | None = None  # live only
        self._plan: Plan | None = None  # the latest Homescape plan
        self._scene: Scene | None = None  # built from it once, when it arrives
        self._plan_read = False  # an answer has arrived, with a plan or without
        if self._scenario is not None:
            self._tokens = flat_cards(load_fake_tokens(self._scenario.root))
            self._translations = self._scenario.translations
            self._presenter_registries = self._scenario.registries
            self._presenter = self._new_presenter(self._scenario.registries)
        self._outbox: PresenterUpdate | None = None
        self._relayout_queued = False
        self._templates_queued = False
        self._gui_has_tree = False
        self._layer_store: LayerStore | None = None
        self._last_known = LayerLoad.MISSING
        self._conn = ConnState.CONNECTING
        self._layer_content = Content.LIMITED
        self._snapshot_applied = False
        self._boot = True
        self._last_fresh: float | None = None
        self._pump: asyncio.Future[None] | None = None
        self._clock_task: asyncio.Future[None] | None = None
        self._token_logged: date | None = None  # the day the token's end was last logged
        self._token_expiry = token_expiry(live.token) if live is not None else None
        self._sent_notices: tuple[int | None, bool] = (None, False)
        self._clock_seconds = CLOCK_PERIOD  # the period the running ticker sleeps on
        # Stills (loop thread). `_window` is the logical scroll window; None until reported.
        self._stills_allowed = switches.stills_allowed
        self._window: tuple[float, float] | None = None
        self._poller: StillsPoller | None = None
        self._fake_statistics: FakeStatistics | None = None
        self._fake_energy: FakeEnergy | None = None
        self._fake_calendar: FakeCalendar | None = None
        self._fake_history: FakeHistory | None = None
        self._fake_forecast: FakeForecast | None = None
        self._fetcher: StillsFetcher | None = None
        self._pending_stills: dict[int, StillDelta] = {}
        self._journaled: str | None = None  # the event of the last evaluation, written once
        self._logged_kinds: set[str] = set()
        self._reloads: set[asyncio.Future[None]] = set()
        # Live-path state (loop thread).
        self._entities: EntitySession | None = None
        self._saved_state: str | None = None
        self._save_failed = False

    def _popup_presenter(
        self, emit: Callable[[PresenterUpdate], None], first_slot: int
    ) -> Presenter:
        registries = self._presenter_registries
        if registries is None:
            raise PanelRuntimeError("no registries")
        return self._new_presenter(registries, self._presenter_user_id, emit, first_slot)

    def _new_presenter(
        self, registries: Registries, user_id: str | None = None,
        emit: Callable[[PresenterUpdate], None] | None = None, first_slot: int = 0,
    ) -> Presenter:
        presenter = Presenter(
            self._store,
            registries,
            self._tokens,
            self._viewport_width,
            emit if emit is not None else self._on_present,
            user_id=user_id,
            translations=self._translations,
            codepoints=self._codepoints,
            now=self._now,
            time_zone=self._ha_time_zone(),
            place=self._ha_place(),
            template_lookup=self._template_lookup(),
            camera_allowlist=self._config.camera_allowlist,
            radar_cameras=self._config.radar_cameras,
            radar_warned=self._radar_warned,
            forecast_entity=self._config.forecast_entity,
            map_tiles=self._config.map_tiles and self._stills_allowed,
            miles=self._sequence is not None and self._sequence.miles,
            first_slot=first_slot,
            data_age=self._data_age,
        )
        if self._statistics is not None:  # a rebuilt presenter keeps the series already fetched
            presenter.set_statistics(*self._statistics)
        if self._energy is not None:
            presenter.set_energy(self._energy)
        if self._calendar is not None:
            presenter.set_calendar(self._calendar)
        if self._history is not None:
            presenter.set_history(self._history)
        if self._forecast is not None:
            presenter.set_forecast(self._forecast)
        return presenter

    def _data_age(self, node: CardNode) -> float | None:
        """Seconds since the fetched data of a graph card was last confirmed (live mode only)."""
        sequence = self._sequence
        if sequence is None:
            return None
        return sequence.data_age(node)

    def _template_lookup(self) -> Callable[[CardNode], TemplateResult | None] | None:
        if self._scenario is not None:
            return self._scenario.template_result
        if self._sequence is not None:
            return self._sequence.template_result
        return None

    def _ha_time_zone(self) -> str | None:
        sequence = self._sequence
        return sequence.time_zone if sequence is not None else None

    def _ha_place(self) -> Place | None:
        sequence = self._sequence
        return place_of(*sequence.location) if sequence is not None else None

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
        if self._live is not None:
            log.info("live mode: following Home Assistant read-only")
        else:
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
        state_dir = self._state_dir
        if state_dir is None:
            raise PanelRuntimeError("no state directory")
        self._layer_store = LayerStore(state_dir / LAYER_FILE)
        self._last_known = self._layer_store.load()
        if self._live is not None:
            await self._main_live(self._live)
        else:
            await self._main_fake()

    async def _main_fake(self) -> None:
        stop_event = self._stop_event
        scenario = self._scenario
        if stop_event is None or scenario is None:
            raise PanelRuntimeError("the fake source is not set up")
        batcher = ChangeBatcher(_Changes(self), self._clock, self._sleep)
        self._evaluate()
        self._start_clock()
        source = FakeSource(scenario)
        runner = asyncio.ensure_future(
            source.run(
                self._store, self._on_conn_state, batcher.add, self._sleep, self._clock
            )
        )
        runner.add_done_callback(_log_source_end)
        poll_tasks: list[asyncio.Future[None]] = []
        if self._stats is not None:
            for work in (
                self._reporter(self._stats).run(),
                run_ticker(
                    LoopTick(), self._clock, self._sleep, on_lag=self._stats.on_loop_lag
                ),
            ):
                poll_tasks.append(asyncio.ensure_future(work))
                poll_tasks[-1].add_done_callback(_log_helper_end)
        if scenario.statistics is not None and self._model is not None:
            fake_stats = FakeStatistics(
                scenario.statistics, _StatsSink(self), self._now, self._sleep
            )
            fake_stats.set_requests(collect_statistics(self._model))
            self._fake_statistics = fake_stats
            poll_tasks.append(asyncio.ensure_future(fake_stats.run()))
            poll_tasks[-1].add_done_callback(_log_helper_end)
        if (
            scenario.energy is not None
            and self._model is not None
            and needs_energy(self._model)
        ):
            fake_energy = FakeEnergy(
                scenario.energy, _EnergySink(self), self._now, self._sleep,
                time_zone=self._ha_time_zone,
            )
            self._fake_energy = fake_energy
            poll_tasks.append(asyncio.ensure_future(fake_energy.run()))
            poll_tasks[-1].add_done_callback(_log_helper_end)
        calendars = collect_calendars(self._model) if self._model is not None else ()
        if calendars:
            fake_calendar = FakeCalendar(
                scenario.calendar, _CalendarSink(self), self._now, self._sleep,
                time_zone=self._ha_time_zone,
            )
            fake_calendar.set_calendars(calendars)
            self._fake_calendar = fake_calendar
            poll_tasks.append(asyncio.ensure_future(fake_calendar.run()))
            poll_tasks[-1].add_done_callback(_log_helper_end)
        history_requests = collect_history(self._model) if self._model is not None else ()
        if scenario.history is not None and history_requests:
            fake_history = FakeHistory(
                scenario.history, _HistorySink(self), self._now, self._sleep
            )
            fake_history.set_requests(history_requests)
            self._fake_history = fake_history
            poll_tasks.append(asyncio.ensure_future(fake_history.run()))
            poll_tasks[-1].add_done_callback(_log_helper_end)
        forecast_ids = (
            collect_forecasts(self._model, self._config.forecast_entity)
            if self._model is not None else ()
        )
        if scenario.forecast is not None and forecast_ids:
            fake_forecast = FakeForecast(
                scenario.forecast, _ForecastSink(self), self._now, self._sleep,
                time_zone=self._ha_time_zone, features=self._scenario_features,
            )
            fake_forecast.set_entities(forecast_ids)
            self._fake_forecast = fake_forecast
            poll_tasks.append(asyncio.ensure_future(fake_forecast.run()))
            poll_tasks[-1].add_done_callback(_log_helper_end)
        if self._model is not None and needs_home(self._model):
            FakePlan(scenario.plan, _PlanSink(self)).fetch()
        if self._stills_allowed:
            poller = self._new_poller(
                FakeStills(scenario.root, self._config.camera_allowlist).fetch_source
            )
            poll_tasks.append(asyncio.ensure_future(poller.run()))
            poll_tasks[-1].add_done_callback(_log_helper_end)
        self._ready.set()
        try:
            await stop_event.wait()
        finally:
            runner.cancel()
            for task in poll_tasks:
                task.cancel()
            await asyncio.gather(runner, *poll_tasks, self._stop_clock(), return_exceptions=True)
            await batcher.aclose()
            await self._actions.aclose()
            await self._cancel_pump()

    def _reporter(self, stats: GuiStats) -> HealthReporter:
        return HealthReporter(
            self._counters, sleep=self._sleep, monotonic=self._clock, gui=stats
        )

    async def _main_live(self, live: _Live) -> None:
        """The real supervisor, entity session and startup sequence, as `hapanel shadow` builds
        them. The model and the layer are read before any network I/O, so the first frame is
        LIMITED (or LOCKED); a latched or refused panel keeps running and shows its screen."""
        stop_event = self._stop_event
        if stop_event is None:
            raise PanelRuntimeError("no stop event")
        entities = EntitySession(
            self._store, _Changes(self), clock=self._clock, sleep=self._sleep
        )
        hooks = _LiveHooks(self)
        forecast_session = ForecastSession(
            _ForecastSink(self), self._now, self._sleep, features=self._weather_features
        )
        self._forecast_session = forecast_session
        sequence = StartupSequence(
            self._config, entities, TemplateSession(self._on_template_update), hooks,
            model_path=live.state_dir / MODEL_FILE, state_logger=self._on_live_state,
            sleep=self._sleep, theme_sink=hooks, translation_sink=hooks,
            registry_sink=_RegistryHook(self), section_visibility=True, implicit_entities=True,
            statistics=StatisticsFetcher(_StatsSink(self), self._now, self._sleep),
            energy=EnergyFetcher(
                _EnergySink(self), self._now, self._sleep, time_zone=self._ha_time_zone
            ),
            calendars=CalendarSession(
                _CalendarSink(self), self._now, self._sleep, time_zone=self._ha_time_zone
            ),
            history=HistoryFetcher(_HistorySink(self), self._now, self._sleep),
            forecasts=forecast_session,
            plan=PlanFetcher(_PlanSink(self), self._sleep),
        )
        self._entities, self._sequence = entities, sequence
        sequence.load_last_good()
        self._evaluate()
        supervisor = ConnectionSupervisor(
            live.url, live.token, AuthLatch(live.state_dir / LATCH_FILE),
            aiohttp.ClientSession, lambda: datetime.now(UTC), sequence.on_state,
            on_connected=self._live_connected, on_closed=self._counters.on_closed,
            sleep=self._sleep, monotonic=self._clock,
        )
        tick = LoopTick()
        tick.beat(self._clock())
        tasks: list[asyncio.Future[None]] = [
            asyncio.ensure_future(supervisor.run()),
            asyncio.ensure_future(run_ticker(
                tick, self._clock, self._sleep,
                on_lag=None if self._stats is None else self._stats.on_loop_lag,
            )),
            asyncio.ensure_future(self._run_live_timer()),
        ]
        if self._display is not None:
            self._blanker = Blanker(self._display, self._sleep, self._on_lit)
            tasks.append(asyncio.ensure_future(self._blanker.run()))
        if self._stats is not None:
            tasks.append(asyncio.ensure_future(self._reporter(self._stats).run()))
        fetcher: StillsFetcher | None = None
        if self._stills_allowed:
            fetcher = StillsFetcher(
                live.url, live.token, self._config.camera_allowlist, supervisor.latch_and_stop
            )
            self._fetcher = fetcher
            tasks.append(asyncio.ensure_future(self._new_poller(fetcher.fetch_source).run()))
        self._start_clock()
        period = watchdog_interval(live.env, os.getpid())
        if period is not None:
            tasks.append(asyncio.ensure_future(run_watchdog(
                live.notifier, tick, period, self._clock, self._sleep, self._gui_beat.fresh
            )))
        for task in tasks:
            task.add_done_callback(_log_helper_end)
        live.notifier.ready()
        self._ready.set()
        try:
            await stop_event.wait()
        finally:
            live.notifier.stopping()
            await supervisor.stop()
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, self._stop_clock(), return_exceptions=True)
            if fetcher is not None:
                try:
                    await fetcher.close()
                except Exception as error:  # the WebSocket session below must still close
                    log.error("closing the stills fetcher raised %s", type(error).__name__)
            await entities.close()
            if self._video is not None:
                await self._video.aclose()
            await self._actions.aclose()
            if self._bridge is not None:
                await self._bridge.aclose()
            for reload in tuple(self._reloads):
                reload.cancel()
            await self._cancel_pump()

    async def _live_connected(self, conn: HAConnection) -> None:
        """The supervisor's on_connected: keep the socket for service calls while it is up."""
        sequence = self._sequence
        if sequence is None:
            return
        self._conn_now = conn
        bridge = None
        if self._bridge is not None:
            self._report()
            bridge = asyncio.ensure_future(self._bridge.run(conn))
            bridge.add_done_callback(_log_helper_end)
        try:
            await sequence.on_connected(conn)
        finally:
            self._conn_now = None
            if bridge is not None:
                bridge.cancel()
                await asyncio.gather(bridge, return_exceptions=True)

    # -- the Browser Mod bridge ----------------------------------------------------------

    def _report(self) -> None:
        """Tell Browser Mod what the panel shows; an unchanged report sends nothing."""
        if self._bridge is not None:
            state = self._console_state()
            self._bridge.report(Report(
                self._layer_content.value,
                state if state in CONSOLE_STATES else "unknown",
                self._was_on, *self._gui_size,
            ))

    def _on_pushed(self, command: Step) -> None:
        """Carry out one pushed command (already bounded by `bridge.parse`)."""
        if isinstance(command, Screen):
            if command.on:
                self._power.screen_on()
            else:
                self._power.screen_off()
            self._apply_power()
        elif isinstance(command, ClosePushed):
            if self._popup.key == PUSHED:
                if command.tag in ("", self._waiting_tag):
                    self._popup.then = None
                if command.tag in ("", self._popup.tag):
                    self._popup.leave()
        elif isinstance(command, Refresh):
            task = asyncio.ensure_future(self._forced_reload())
            self._reloads.add(task)
            task.add_done_callback(self._reloads.discard)
        elif not self._actions_ready():
            log.warning("bridge: refused a command: the main view is not shown")
        elif isinstance(command, PushPopup):
            self._open_pushed(command)
        elif isinstance(command, Navigate):
            # The console pages only mirror console_state, which the lock layer follows itself.
            if not command.path.startswith("/console-lock") and not self._navigate(command.path):
                log.warning("bridge: refused a command: no such page")
        elif isinstance(command, MoreInfo):
            if self._store.get(command.entity_id) is None:
                log.warning("bridge: refused a command: unknown entity")
            else:
                self._actions.show_info(command.entity_id)
        elif isinstance(command, Toast):
            self._actions.toast(command.text, command.seconds)

    def _open_pushed(self, command: PushPopup) -> None:
        """A pushed pop-up, built by the importer like a card of the dashboard. It lights a dark
        panel, replaces whatever surface is open, and is refused when it names an entity the
        panel does not subscribe to. While a pushed doorbell is open the newest other pop-up
        waits as its `then`, which every way of closing the doorbell but `leave` drops."""
        config = {"views": [{"path": PUSHED, "type": "sections", "sections": [
            {"type": "grid", "cards": [{**command.card, "grid_options": {"columns": "full"}}]},
        ]}]}
        model = build_model(
            config, self._presenter_registries or Registries(),
            {s.entity_id: s for s in self._store.states()}, PolicyInputs(self._config),
        )
        refs = {
            ref for node in model.live_nodes()
            for ref in (*node.entity_refs, *named_entities(node))
        }
        if any(self._store.get(ref) is None for ref in refs):
            log.warning("bridge: refused a pop-up: unknown entity")
            self._actions.toast("A pop-up was refused: it names an unknown entity", 5.0)
            return
        then = None
        if self._popup.key == PUSHED and self._popup.tag == DOORBELL_TAG:
            if command.tag == DOORBELL_TAG:
                then = self._popup.then  # a second ring: what waits goes on waiting
            elif command.tag != BROADCAST_TAG:
                until = None if command.seconds is None else self._clock() + command.seconds
                self._waiting_tag = command.tag
                self._popup.then = lambda: self._open_waiting(command, until)
                return
        self._power.screen_on()
        self._apply_power()
        self._popup.open(
            model, PUSHED, command.title, kind=VIEW if command.full_screen else POPUP,
            dismissable=command.dismissable, seconds=command.seconds, tag=command.tag, then=then,
        )

    def _open_waiting(self, command: PushPopup, until: float | None) -> None:
        """The doorbell has closed: open what waited, as if it were pushed now, for its rest."""
        if until is not None:
            left = until - self._clock()
            if left <= 0:
                return
            command = dataclasses.replace(command, seconds=left)
        self._on_pushed(command)

    async def _forced_reload(self) -> None:
        conn, reload = self._conn_now, self._reload
        if conn is None or reload is None:
            return
        try:
            outcome, _result = await reload.request(conn)
        except HAConnectionError as error:
            log.warning("bridge: the refresh failed: %s", type(error).__name__)
            return
        log.info("bridge: refresh %s", outcome.value)

    async def _send_action(self, message: dict[str, Any]) -> Any:
        conn = self._conn_now
        if conn is None:
            raise PanelRuntimeError("no connection")
        fields = {key: value for key, value in message.items() if key != "type"}
        return await conn.send_command(message["type"], **fields)

    def _node_at(self, path: str) -> CardNode | None:
        """The card a gesture may use: only those of the open surface while there is one."""
        presenter = self._popup.presenter or self._presenter
        return None if presenter is None else presenter.node(path)

    def _navigate(self, path: str) -> bool:
        """Open the pop-up or the view an imported navigate action names; False for neither."""
        model = self._model
        if model is None:
            return False
        area_id = room_link(path)
        if area_id is not None:
            if self._home_focus() is not None:
                return self._show_room(area_id)
            if area_id and self._show_home(area_id):
                return True
            # Without a Homescape link on the dashboard the plan is not read: nothing to explain.
            note = missing_note(self._scene, self._plan_read) if needs_home(model) else ""
            return self._show_room(area_id, note)
        if home_path(path, [view.path for view in model.views]):
            return self._show_home()
        if path.startswith("#"):
            for popup in model.popups:
                if popup.hash == path and popup.card_class is not CardClass.DROPPED:
                    entity = popup.header.fields.get("entity")
                    entity_id = entity if isinstance(entity, str) else ""
                    title = popup.name or (
                        entity_name(None, self._store.get(entity_id), entity_id)
                        if entity_id else path[1:]
                    )
                    return self._popup.open(
                        popup_model(popup, model), path, clean_text(title, MAX_POPUP_TITLE)
                    )
            return False
        name = path.rstrip("/").rpartition("/")[2]
        for index, view in enumerate(model.views):
            if view.path == name:
                if index == 0:  # the main view is what lies under every surface
                    self._popup.close()
                    return True
                title = name.replace("-", " ").replace("_", " ").capitalize()
                return self._popup.open(
                    view_model(view, model), path, clean_text(title, MAX_POPUP_TITLE), kind=VIEW
                )
        return False

    def _show_camera(self, node: CardNode) -> bool:
        """Open a pop-up with this camera card alone: its still, or live video when that is on.
        False for a camera outside the allowlist, which has no picture to show."""
        entity, model = node.fields.get("entity"), self._model
        if model is None or entity not in self._config.camera_allowlist:
            return False
        under = self._popup.key
        if under in (CAMERA_KEY, PUSHED):
            return True  # alone already, or a pop-up that Home Assistant closes itself
        title = entity_name(node.fields.get("name"), self._store.get(str(entity)), str(entity))
        return self._popup.open(
            camera_model(node, model), CAMERA_KEY, clean_text(title, MAX_POPUP_TITLE),
            seconds=CAMERA_SECONDS, then=(lambda: self._navigate(under)) if under else None,
        )

    def _show_map(self, entity_id: str) -> bool:
        """Open a pop-up with a map of where this person, tracker or zone is. False, and the
        caller shows the information dialog, for any other entity, for one without a location
        and in a pop-up that Home Assistant pushed."""
        state, under = self._store.get(entity_id), self._popup.key
        if (
            under == PUSHED
            or entity_id.partition(".")[0] not in MAP_DOMAINS
            or map_spot(state) is None
        ):
            return False
        config = {"views": [{"path": MAP_KEY, "type": "sections", "sections": [
            {"type": "grid", "cards": [
                {"type": "map", "entities": [entity_id], "grid_options": {"columns": "full"}},
            ]},
        ]}]}
        model = build_model(
            config, self._presenter_registries or Registries(),
            {s.entity_id: s for s in self._store.states()}, PolicyInputs(self._config),
        )
        return self._popup.open(
            model, MAP_KEY, clean_text(entity_name(None, state, entity_id), MAX_POPUP_TITLE),
            seconds=MAP_SECONDS, then=(lambda: self._navigate(under)) if under else None,
        )

    def _show_room(self, area_id: str, note: str = "") -> bool:
        """Open a pop-up with the entities of this area, where a browser would open Homescape;
        the `note` says in it why the home view did not open.
        False for an area the registries do not hold and in a pop-up that Home Assistant
        pushed. Leaving it over a focused home view shows that view again as a new plan
        would, the whole house once no room has the focus, never the focus as a room link."""
        registries, under = self._presenter_registries or Registries(), self._popup.key
        focus = self._home_focus() or ""
        area = registries.area(area_id)
        if under == PUSHED or area is None:
            return False
        cut = room_entities(area_id, registries).cut
        if cut:
            log.info("room: entities cut to the bound; %d not drawn", cut)
        model = build_model(
            room_config(area_id, registries, ROOM_KEY, note), registries,
            {s.entity_id: s for s in self._store.states()}, PolicyInputs(self._config),
        )
        back = (lambda: self._show_home(focus) or self._show_home()) if focus else (
            lambda: self._navigate(under)
        )
        return self._popup.open(
            model, ROOM_KEY, clean_text(area.name or area_id, MAX_POPUP_TITLE),
            seconds=ROOM_SECONDS, then=back if under else None,
        )

    def _home_focus(self) -> str | None:
        """The area the open home surface is focused on, "" for the whole house and None
        while the open surface is another or none."""
        key = self._popup.key
        if key == HOME_KEY:
            return ""
        return key.removeprefix(HOME_FOCUS) if key.startswith(HOME_FOCUS) else None

    def _show_home(self, area_id: str = "") -> bool:
        """Open the house as a full-screen surface; with an area, focused on its room and
        named after it. False in a pop-up that Home Assistant pushed, for a dashboard without
        a link to it or to a room, whose plan is not read, and for an area the registries do
        not hold or no room of the scene has. Leaving it leads nowhere: a new plan opens it
        again while it is open, so a `then` would open it under itself."""
        if self._popup.key == PUSHED or self._model is None or not needs_home(self._model):
            return False
        registries = self._presenter_registries or Registries()
        key, title = HOME_KEY, HOME_TITLE
        if area_id:
            area, rooms = registries.area(area_id), self._scene.rooms if self._scene else ()
            if area is None or all(room.area_id != area_id for room in rooms):
                return False
            key = HOME_FOCUS + area_id
            title = clean_text(area.name or area_id, MAX_POPUP_TITLE)
        card = {
            "type": HOME_CARD, "grid_options": {"columns": "full"},
            **home_fields(self._scene, registries, self._plan_read, area_id),
        }
        config = {"views": [{"path": "home", "type": "sections", "sections": [
            {"type": "grid", "cards": [card]},
        ]}]}
        model = build_model(
            config, registries,
            {s.entity_id: s for s in self._store.states()}, PolicyInputs(self._config),
        )
        return self._popup.open(model, key, title, kind=VIEW, seconds=HOME_SECONDS)

    def _on_plan(self, plan: Plan | None) -> None:
        """The Homescape plan, or None for none (loop thread): keep it, build the scene, have
        the areas of its rooms subscribed and show an open home surface again, with its
        focus while a room of the new scene has that area."""
        self._plan, self._plan_read = plan, True
        self._scene = None if plan is None else build_scene(plan)
        if self._sequence is not None:
            scene = self._scene or Scene((), ())
            self._sequence.set_home(
                tuple(dict.fromkeys(room.area_id for room in scene.rooms if room.area_id)),
                tuple(dict.fromkeys(e for d in scene.devices for e in d.item.entities)),
            )
        focus = self._home_focus()
        if focus is not None and not self._show_home(focus):
            self._show_home()

    def _show_popup(self, view: PopupView | None) -> None:
        """Tell the GUI what is open. The live picture of the surface before it stops first."""
        if self._video is not None:
            self._video.stop()
        self._actions.surface_changed()
        self._video_lost = False
        self._on_popup(view)
        if self._video is not None and view is not None:  # after the surface has sent its cards
            asyncio.get_running_loop().call_soon(self._start_video, view.id)

    def _follow_connection(self) -> None:
        """Home Assistant ends the stream with the socket: stop it, and start again after."""
        video, view = self._video, self._popup.view
        if video is None:
            return
        if not self._actions_ready():  # the values are stale: the socket is down
            if video.active:
                self._video_lost = True
                video.stop()
        elif self._video_lost and view is not None:
            self._video_lost = False
            self._start_video(view.id)

    def _start_video(self, surface_id: int) -> None:
        """Live video for the first allowed camera of a pop-up; another view keeps its stills."""
        surface, video = self._popup, self._video
        view, model = surface.view, surface.model
        if video is None or view is None or model is None or view.id != surface_id:
            return
        if view.kind == VIEW and surface.key != PUSHED:
            return
        for node in model.live_nodes():
            entity = node.fields.get("entity")
            if node.type == "picture-entity" and entity in self._config.camera_allowlist:
                video.start(str(entity), node.path, entity in self._config.sound_cameras)
                return

    def _on_card_input(self, message: CardAction | CardControl | CardItem) -> None:
        if isinstance(message, CardAction):
            self._actions.on_action(message)
        elif isinstance(message, CardItem):
            self._actions.on_item(message)
        else:
            self._actions.on_control(message)

    def _on_popup_input(self, message: PopupInput) -> None:
        """What the GUI measured of the open surface; one that has gone is ignored."""
        surface, inner = self._popup, message.message
        if surface.view is None or surface.view.id != message.id:
            return
        if isinstance(inner, Viewport):
            try:
                width = logical_width(inner.width, self._config.display_scale)
            except (ValueError, TypeError):
                return
            surface.feed(lambda presenter: presenter.set_viewport(width))
        elif isinstance(inner, CardAction | CardControl | CardItem):
            self._on_card_input(inner)
            return
        elif isinstance(inner, MeasuredHeight):
            surface.feed(lambda p: p.report_height(inner.path, inner.width, inner.height))
        else:
            surface.window = self._scroll_window(inner)
            return
        surface.relayout()

    def _console_state(self) -> str:
        entity = self._store.get(CONSOLE_STATE_ENTITY)
        return "" if entity is None else entity.state

    def _actions_ready(self) -> bool:
        """Taps count only on a main view that shows current data."""
        return self._layer_content is Content.FULL and not self._stale()

    def _keypad_ready(self) -> bool:
        """Alarm codes count only on the locked screen, over a live connection."""
        return self._layer_content is Content.LOCKED and not self._stale()

    async def _cancel_pump(self) -> None:
        self._popup.close()  # its time limit and its next frame are tasks too
        pump, self._pump = self._pump, None
        if pump is not None:
            pump.cancel()
            await asyncio.gather(pump, return_exceptions=True)

    async def _run_live_timer(self) -> None:
        """Re-resolve the layer on a timer: the offline limit has no event of its own."""
        while True:
            await self._sleep(LIVE_TICK_SECONDS)
            self._apply_power()
            self._evaluate()

    def _apply_power(self) -> None:
        """Pass a change between ON and DARK to the GUI and then to the display."""
        on = self._power.power is Power.ON
        if on is self._was_on:
            return
        self._was_on = on
        log.info("panel %s", "on" if on else "dark")
        if not on:
            self._popup.close()  # the next touch wakes the main view
        # On a wake the GUI stays black, and swallows touches, until the display shows a picture.
        waits = on and self._blanker is not None and self._blanker.dark
        if self._on_power is not None and not waits:
            self._on_power(on)
        if self._blanker is not None:
            self._blanker.want(on)
        self._report()

    def _on_lit(self) -> None:
        if self._was_on and self._on_power is not None:
            self._on_power(True)

    def _start_clock(self) -> None:
        """Start the clock ticker, replacing a running one (its period may have changed)."""
        old = self._clock_task
        if old is not None:
            old.cancel()
        self._clock_task = asyncio.ensure_future(self._run_clock())
        self._clock_task.add_done_callback(_log_helper_end)

    async def _stop_clock(self) -> None:
        task, self._clock_task = self._clock_task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _run_clock(self) -> None:
        """Wake once per wall minute boundary (per second while a clock shows seconds) and tick
        the presenter's clock cards. The delay comes from the injected wall clock, the wait from
        the injected sleep; a tick that changes no text sends nothing."""
        while True:
            presenter = self._presenter
            period = presenter.clock_period() if presenter is not None else CLOCK_PERIOD
            self._clock_seconds = period
            await self._sleep(period - self._now().timestamp() % period)
            self._tick_clock()

    def _tick_clock(self) -> None:
        presenter = self._presenter
        if presenter is None:
            return
        try:
            presenter.set_time_zone(self._ha_time_zone())
            presenter.set_place(self._ha_place())
            presenter.tick_clock()
            self._popup.feed(lambda p: p.tick_clock())
        except Exception as error:
            self._gui_has_tree = False
            log.error("the presenter raised %s; the next full frame resyncs", type(error).__name__)
        if self._outbox is not None or self._sent_notices != self._notices():
            self._evaluate()

    def _notices(self) -> tuple[int | None, bool]:
        """What the status lines say: the calendar days until the token expires, from
        `BANNER_DAYS` before the end (logged once a day) and -1 once it has, and whether the
        dashboard shown is an old one."""
        now, expiry, days = self._now(), self._token_expiry, None
        if expiry is not None:
            today = now.astimezone().date()
            left = -1 if expiry <= now else (expiry.astimezone().date() - today).days
            if left <= BANNER_DAYS:
                days = left
                if self._token_logged != today:
                    self._token_logged = today
                    if left < 0:
                        log.warning("the Home Assistant token has expired")
                    else:
                        log.warning("the Home Assistant token expires in %d days", left)
        return days, self._sequence is not None and self._sequence.import_failed

    def _on_input(self, message: UiMessage) -> None:
        if isinstance(message, VideoOffer | VideoCandidate | VideoState):
            if self._video is not None:  # not kept in the history: an offer holds stream keys
                self._video.on_report(message)
            return
        self._inputs.append(InputRecord(_without_code(message), threading.get_ident()))
        if isinstance(message, CardAction | CardControl | CardItem):
            if self._popup.view is None:  # sent before the pop-up that now covers the card
                self._on_card_input(message)
        elif isinstance(message, DialogControl):
            self._actions.on_dialog_control(message)
        elif isinstance(message, DialogAnswer):
            self._actions.on_answer(message)
        elif isinstance(message, Touched):
            self._power.touch()
            self._apply_power()
            if self._bridge is not None:
                self._bridge.touched()
        elif isinstance(message, PopupInput):
            self._on_popup_input(message)
            return
        elif isinstance(message, ClosePopup):
            self._popup.on_close(message)
            return
        elif isinstance(message, AlarmCode):
            self._actions.on_alarm_code(message)
        elif isinstance(message, EndOverride):
            self._actions.on_end_override()
        elif isinstance(message, Viewport):
            try:
                width = logical_width(message.width, self._config.display_scale)
            except (ValueError, TypeError):
                log.warning("ignored a viewport message with an unusable width")
                return
            self._viewport_width = width
            self._gui_size = (round(message.width), round(message.height))
            self._report()
            if self._presenter is not None:
                self._presenter.set_viewport(width)
        elif isinstance(message, MeasuredHeight):
            if self._presenter is not None:
                self._presenter.report_height(message.path, message.width, message.height)
        elif isinstance(message, ScrollWindow):
            self._set_window(message)
            return
        else:
            return
        if not self._relayout_queued and self._loop is not None:
            self._relayout_queued = True
            self._loop.call_soon(self._relayout)

    def _set_window(self, message: ScrollWindow) -> None:
        """Take the GUI's scroll window; the poller reads it at its next tick (no request is
        sent for a card that has left it)."""
        window = self._scroll_window(message)
        if window is not None:
            self._window = window

    def _scroll_window(self, message: ScrollWindow) -> tuple[float, float] | None:
        """The window in logical pixels, or None (logged once) for an unusable value."""
        try:
            top, height = float(message.top), float(message.height)
        except (ValueError, TypeError):
            top = height = math.nan
        if not (math.isfinite(top) and math.isfinite(height)) or top < 0 or height < 0:
            self._log_once(
                "scroll_window", logging.WARNING, "ignored a scroll window with an unusable value"
            )
            return None
        scale = self._config.display_scale
        return top / scale, height / scale

    def _log_once(self, kind: str, level: int, message: str, *args: object) -> None:
        """Log a fixed-words line at most once per kind."""
        if kind in self._logged_kinds:
            return
        self._logged_kinds.add(kind)
        log.log(level, message, *args)

    def _wanted_stills(self) -> tuple[tuple[int, str], ...]:
        presenter, window = self._presenter, self._window
        if self._popup.presenter is not None:  # a covered card is not worth a request
            presenter, window = self._popup.presenter, self._popup.window
        if presenter is None or window is None:
            return ()
        return presenter.wanted_stills(window[0], window[1])

    def _stills_open(self) -> bool:
        """The poller's gate: FULL, the panel not dark, CONNECTED with a fresh snapshot, token not
        latched."""
        fetcher = self._fetcher
        return (
            self._stills_allowed
            and self._was_on
            and self._layer_content is Content.FULL
            and self._conn is ConnState.CONNECTED
            and not self._stale()
            and (fetcher is None or fetcher.active)
        )

    def _on_still(self, slot: int, generation: int, data: bytes | None, age: float) -> None:
        upload = self._poller is not None and self._poller.uploaded(slot)
        if slot >= FIRST_SLOT:
            self._popup.on_still(slot, generation, data, age, upload)
            return
        presenter = self._presenter
        if presenter is None:
            return
        try:
            presenter.set_still(slot, generation, age)
        except Exception as error:
            self._gui_has_tree = False
            self._log_once(
                "still_presenter", logging.ERROR,
                "the presenter raised %s; the next full frame resyncs", type(error).__name__,
            )
            data = None  # the resync's tree frame carries the held stills instead
        if data is not None:
            self._pending_stills[slot] = StillDelta(slot, generation, data, age, upload)
        if self._outbox is not None or self._pending_stills:
            self._evaluate()

    def _sync_stills(self) -> None:
        """Before a tree frame: give the presenter and the frame the latest good stills.

        A tree renumbers the slots, so a still queued under the old tree is dropped here: it
        could belong to another camera's slot now."""
        self._pending_stills.clear()
        poller = self._poller
        presenter = self._presenter
        if poller is None or presenter is None:
            return
        for slot, generation, data, age in poller.resend():
            if slot >= FIRST_SLOT:
                continue  # the open surface keeps its own
            try:
                presenter.set_still(slot, generation, age)
            except Exception as error:
                self._log_once(
                    "still_presenter", logging.ERROR, "the presenter raised %s",
                    type(error).__name__,
                )
                return
            self._pending_stills[slot] = StillDelta(
                slot, generation, data, age, poller.uploaded(slot)
            )

    def _new_poller(self, fetch: Callable[[str], Awaitable[bytes | None]]) -> StillsPoller:
        poller = StillsPoller(
            fetch, self._wanted_stills, self._stills_open, self._on_still, self._clock, self._sleep,
            slow=self._config.radar_cameras, surface_slot=FIRST_SLOT, fast=self._still_fast,
        )
        self._poller = poller
        return poller

    def _still_fast(self) -> bool:
        """A camera alone in its pop-up with no live picture starting or playing: its still is
        fetched at the pop-up rate. The poller wants only the pop-up's camera then. A view whose
        path is the same word is not that pop-up."""
        view = self._popup.view
        return (
            self._popup.key == CAMERA_KEY and view is not None and view.kind != VIEW
            and (self._video is None or not self._video.active)
        )

    def _relayout(self) -> None:
        """Place once for every geometry input handled since the last time (one per batch)."""
        self._relayout_queued = False
        if self._presenter is None:
            return
        try:
            moved = self._presenter.relayout()
        except Exception as error:
            self._gui_has_tree = False
            log.error("the presenter raised %s; the next full frame resyncs", type(error).__name__)
            moved = True
        if moved:
            self._evaluate()

    def _on_template_update(self) -> None:
        """A template result changed (loop thread): queue one refresh for this loop turn."""
        if not self._templates_queued and self._loop is not None:
            self._templates_queued = True
            self._loop.call_soon(self._refresh_templates)

    def _refresh_templates(self) -> None:
        self._templates_queued = False
        self._popup.feed(lambda presenter: presenter.refresh_templates())
        if self._presenter is None:
            return
        try:
            changed = self._presenter.refresh_templates()
        except Exception as error:
            self._gui_has_tree = False
            log.error("the presenter raised %s; the next full frame resyncs", type(error).__name__)
            changed = True
        if changed:
            self._evaluate()

    def _on_statistics(self, snapshot: Snapshot) -> None:
        """Fresh series (loop thread): keep them, give them to the presenter and offer a frame."""
        series = self._statistics = (snapshot, self._now())
        self._popup.feed(lambda presenter: presenter.set_statistics(*series))
        presenter = self._presenter
        if presenter is None:
            return
        try:
            presenter.set_statistics(*self._statistics)
        except Exception as error:
            self._gui_has_tree = False
            self._log_once(
                "statistics_presenter", logging.ERROR,
                "the presenter raised %s; the next full frame resyncs", type(error).__name__,
            )
        if self._outbox is not None or not self._gui_has_tree:
            self._evaluate()

    def _on_energy(self, snapshot: EnergySnapshot) -> None:
        """A fresh energy snapshot (loop thread): keep it, give it to the presenter and offer a
        frame when it changed a card."""
        self._energy = snapshot
        self._popup.feed(lambda presenter: presenter.set_energy(snapshot))
        presenter = self._presenter
        if presenter is None:
            return
        try:
            emitted = presenter.set_energy(snapshot)
        except Exception as error:
            self._gui_has_tree = False
            self._log_once(
                "energy_presenter", logging.ERROR,
                "the presenter raised %s; the next full frame resyncs", type(error).__name__,
            )
            emitted = True
        if emitted or not self._gui_has_tree:
            self._evaluate()

    def _on_calendar(self, snapshot: CalendarSnapshot) -> None:
        """A fresh calendar snapshot (loop thread): keep it, give it to the presenter and offer a
        frame when it changed a card."""
        self._calendar = snapshot
        self._popup.feed(lambda presenter: presenter.set_calendar(snapshot))
        presenter = self._presenter
        if presenter is None:
            return
        try:
            emitted = presenter.set_calendar(snapshot)
        except Exception as error:
            self._gui_has_tree = False
            self._log_once(
                "calendar_presenter", logging.ERROR,
                "the presenter raised %s; the next full frame resyncs", type(error).__name__,
            )
            emitted = True
        if emitted or not self._gui_has_tree:
            self._evaluate()

    def _on_history(self, snapshot: HistorySnapshot) -> None:
        """A fresh history snapshot (loop thread): keep it, give it to the presenter and offer a
        frame when it changed a card."""
        self._history = snapshot
        self._popup.feed(lambda presenter: presenter.set_history(snapshot))
        presenter = self._presenter
        if presenter is None:
            return
        try:
            emitted = presenter.set_history(snapshot)
        except Exception as error:
            self._gui_has_tree = False
            self._log_once(
                "history_presenter", logging.ERROR,
                "the presenter raised %s; the next full frame resyncs", type(error).__name__,
            )
            emitted = True
        if emitted or not self._gui_has_tree:
            self._evaluate()

    def _on_forecast(self, snapshot: ForecastSnapshot) -> None:
        """A fresh forecast snapshot (loop thread): keep it, give it to the presenter and offer a
        frame when it changed a card."""
        self._forecast = snapshot
        self._popup.feed(lambda presenter: presenter.set_forecast(snapshot))
        presenter = self._presenter
        if presenter is None:
            return
        try:
            emitted = presenter.set_forecast(snapshot)
        except Exception as error:
            self._gui_has_tree = False
            self._log_once(
                "forecast_presenter", logging.ERROR,
                "the presenter raised %s; the next full frame resyncs", type(error).__name__,
            )
            emitted = True
        if emitted or not self._gui_has_tree:
            self._evaluate()

    def _weather_features(self, entity_id: str) -> int | None:
        """The store's supported_features of a weather entity; None while it is unknown, missing
        or not an int."""
        state = self._store.get(entity_id)
        if state is None:
            return None
        value = state.attributes.get("supported_features")
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def _scenario_features(self, entity_id: str) -> int | None:
        """The scenario's supported_features of a weather entity (fake mode); None when the state
        is missing or the value is not an int."""
        scenario = self._scenario
        state = scenario.states.get(entity_id) if scenario is not None else None
        value = state.attributes.get("supported_features") if state is not None else None
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def _refresh_forecast(self, changes: list[Change]) -> None:
        """Wake the forecast session when a change touches a weather entity it collects."""
        session = self._forecast_session
        if session is None or self._model is None:
            return
        wanted = collect_forecasts(self._model, self._config.forecast_entity)
        if any(change.entity_id in wanted for change in changes):
            session.refresh()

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

    def _on_live_state(self, state: ConnState) -> None:
        """The startup sequence's state logger: runs after `EntitySession.on_state`."""
        self._conn = state
        self._counters.on_state(state)
        if self._fetcher is not None:
            if state is ConnState.CONNECTED:
                self._fetcher.authenticated()
            else:
                self._fetcher.disconnected()
        live = self._live
        if live is not None:
            live.notifier.status(state.value)
        self._evaluate()

    def _on_live_model(self, model: Dashboard, model_hash: str) -> None:
        """A model the startup sequence imported: build the presenter and present it."""
        if model_hash != self._model_hash:
            self._popup.close()  # its cards belong to the old model
        self._model, self._model_hash = model, model_hash
        self._adopt_presenter()
        self._popup.refresh()
        self._present_model()
        self._evaluate()

    def _on_live_registries(self, model: Dashboard, model_hash: str) -> None:
        """The same dashboard after a registry edit: only the fields that differ are sent, so the
        scroll position and an open pop-up stay."""
        sequence, presenter = self._sequence, self._presenter
        registries = sequence.registries if sequence is not None else None
        if registries is None or presenter is None or model_hash != self._model_hash:
            return
        self._model = model
        if registries != self._presenter_registries:
            self._presenter_registries = registries
            presenter.set_registries(registries)
            self._popup.feed(lambda shown: shown.set_registries(registries))
            self._popup.refresh()
        self._present_model(same_dashboard=True)
        self._evaluate()

    def _on_live_theme(self, tokens: ThemeTokens) -> None:
        self._tokens = flat_cards(tokens)
        if self._adopt_presenter():
            self._present_model()
        self._evaluate()

    def _on_live_translations(self, translations: Translations) -> None:
        self._translations = translations
        if self._adopt_presenter():
            self._present_model()
        self._evaluate()

    def _adopt_presenter(self) -> bool:
        """Build the live presenter from the latest registries and tokens; True if it is new.

        The registries exist only after the first fetch, so the presenter does too. A changed
        registry set, user id, theme or length unit replaces it; the next FULL frame then carries
        a fresh tree.
        """
        sequence = self._sequence
        registries = sequence.registries if sequence is not None else None
        if sequence is None or registries is None:
            return False
        user_id = sequence.user_id
        presenter = self._presenter
        if (
            presenter is not None
            and self._presenter_registries == registries
            and self._presenter_user_id == user_id
            and presenter.tokens == self._tokens
            and presenter.translations == self._translations
            and presenter.miles == sequence.miles
        ):
            return False
        self._popup.close()
        self._presenter = self._new_presenter(registries, user_id)
        self._presenter_registries = registries
        self._presenter_user_id = user_id
        self._outbox = None
        self._gui_has_tree = False
        return True

    def _on_changes(self, changes: list[Change]) -> None:
        if not self._stale():
            self._last_fresh = self._clock()
        if self._presenter is not None:
            try:
                self._presenter.on_changes(changes)
            except Exception as error:
                self._gui_has_tree = False  # resync with a snapshot on the next FULL frame
                log.error(
                    "the presenter raised %s; the next full frame resyncs", type(error).__name__
                )
        self._popup.feed(lambda presenter: presenter.on_changes(changes))
        self._actions.on_changes(changes)
        self._refresh_forecast(changes)
        self._evaluate()

    def _present_model(self, *, same_dashboard: bool = False) -> None:
        if self._presenter is None or self._model is None or self._model_hash is None:
            return
        try:
            self._presenter.set_time_zone(self._ha_time_zone())
            self._presenter.set_place(self._ha_place())
            self._presenter.on_model(self._model, self._model_hash)
            if self._presenter_registries is not None:
                self._actions.set_model(
                    self._model, self._presenter_registries, self._translations,
                    keep_info=same_dashboard,
                )
            self._sync_stills()
            if (
                self._clock_task is not None
                and self._presenter.clock_period() != self._clock_seconds
            ):
                self._start_clock()  # a model that shows seconds, or stopped showing them
        except Exception as error:
            self._gui_has_tree = False
            log.error("the presenter raised %s; the next full frame resyncs", type(error).__name__)

    def _on_present(self, update: PresenterUpdate) -> None:
        """Collect what the presenter emitted until the next `_evaluate` offers it."""
        held = self._outbox
        if update.tree is not None or held is None:
            self._outbox = update
        else:
            deltas, subtrees = merge_structure(
                held.deltas, held.subtrees, update.deltas, update.subtrees
            )
            self._outbox = PresenterUpdate(
                update.model_hash, held.tree, held.views, deltas, subtrees
            )

    def _stale(self) -> bool:
        if self._entities is not None:
            return self._entities.is_stale  # live: true until this connection's snapshot
        return not (self._conn is ConnState.CONNECTED and self._snapshot_applied)

    def _save_layer(self, console_state: str) -> None:
        """Live: persist a fresh console state before it is resolved (D33, D36)."""
        store = self._layer_store
        if store is None or console_state == self._saved_state:
            return
        try:
            store.save(console_state, datetime.now(UTC))
        except OSError as error:
            if not self._save_failed:  # one line per failure run, retried on the next evaluate
                log.error("layer.json not written (%s)", type(error).__name__)
            self._save_failed = True
            return
        self._save_failed = False
        self._saved_state = console_state

    def _evaluate(self) -> None:
        """Resolve the layer from the current inputs and offer one frame to the throttle."""
        stale = self._stale()
        entity = self._store.get(CONSOLE_STATE_ENTITY)
        if self._boot and not stale and entity is not None:
            self._boot = False
        if self._live is not None and not stale:
            self._last_fresh = self._clock()
            if entity is not None:
                self._save_layer(entity.state)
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
                persisted_unreadable=(layer_store is not None and layer_store.unreadable)
                or (self._sequence is not None and self._sequence.model_unreadable)
                or (self._reload is not None and self._reload.persisted_unreadable),
                limited_after_seconds=self._config.limited_after_seconds,
            )
        )
        if result.journal is not None and result.journal != self._journaled:
            log.warning("journal %s", result.journal)
        self._journaled = result.journal
        self._layer_content = result.content
        if result.content is not Content.FULL:
            self._popup.close()
        self._follow_connection()
        self._report()
        if not self._actions_ready():
            # An open question must not outlive the screen it was asked on.
            self._actions.close(keep_notice=self._keypad_ready())
        if self._poller is not None and not self._stills_open():
            self._poller.forget()  # C30: the held bytes go at once, not at the next tick
        if result.content is Content.FULL and not self._gui_has_tree:
            self._sync_stills()
        update, self._outbox = self._outbox, None
        if result.content is not Content.FULL:
            update = None
            self._gui_has_tree = False
            self._pending_stills.clear()
        elif not self._gui_has_tree:
            try:
                update = self._presenter.snapshot() if self._presenter is not None else None
            except Exception as error:
                update = None
                log.error("the presenter raised %s; the next full frame resyncs",
                          type(error).__name__)
            self._gui_has_tree = update is not None
        if update is not None and update.tree is not None and self._poller is not None:
            self._poller.tree_sent()
        stills = tuple(self._pending_stills[slot] for slot in sorted(self._pending_stills))
        self._pending_stills = {}
        self._sent_notices = self._notices()
        try:
            self._throttle.offer(
                layer_view(
                    result, self._conn, self._store, self._last_fresh, *self._sent_notices
                ),
                conn_view(self._conn, stale, self._last_fresh),
                self._model_hash,
                update.tree if update is not None else None,
                update.views if update is not None else (),
                update.deltas if update is not None else (),
                self._tokens if update is not None and update.tree is not None else None,
                update.subtrees if update is not None else (),
                stills,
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


def _without_code(message: UiMessage) -> UiMessage:
    """The message as the input history keeps it: no PIN and no alarm code."""
    if isinstance(message, DialogAnswer):
        return DialogAnswer(message.id, message.accepted)
    return AlarmCode("") if isinstance(message, AlarmCode) else message


def _pin_guard(live: _Live | None, clock: Callable[[], float]) -> PinGuard | None:
    hashed = None if live is None else read_pin_hash(live.env)
    if live is None or hashed is None:
        return None
    return PinGuard(hashed, live.state_dir / ATTEMPTS_FILE, clock)


def _ignore(_value: object) -> None:
    """No GUI asked for dialogs."""


class _Changes:
    """The ChangeBatcher's sink: forwards to the runtime on the loop thread."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_changes(self, changes: list[Change]) -> None:
        self._runtime._on_changes(changes)  # noqa: SLF001  (same module, one owner)


class _StatsSink:
    """The fetcher's sink: forwards the merged series to the runtime on the loop thread."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_statistics(self, snapshot: Snapshot) -> None:
        self._runtime._on_statistics(snapshot)  # noqa: SLF001


class _EnergySink:
    """The energy fetcher's sink: forwards the snapshot to the runtime on the loop thread."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_energy(self, snapshot: EnergySnapshot) -> None:
        self._runtime._on_energy(snapshot)  # noqa: SLF001


class _CalendarSink:
    """The calendar session's sink: forwards the snapshot to the runtime on the loop thread."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_calendar(self, snapshot: CalendarSnapshot) -> None:
        self._runtime._on_calendar(snapshot)  # noqa: SLF001


class _PlanSink:
    """The plan fetcher's sink: forwards the plan to the runtime on the loop thread."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_plan(self, plan: Plan | None) -> None:
        self._runtime._on_plan(plan)  # noqa: SLF001


class _ForecastSink:
    """The forecast session's sink: forwards the snapshot to the runtime on the loop thread."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_forecast(self, snapshot: ForecastSnapshot) -> None:
        self._runtime._on_forecast(snapshot)  # noqa: SLF001


class _HistorySink:
    """The history fetcher's sink: forwards the snapshot to the runtime on the loop thread."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_history(self, snapshot: HistorySnapshot) -> None:
        self._runtime._on_history(snapshot)  # noqa: SLF001


def _log_source_end(task: asyncio.Future[None]) -> None:
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        log.error("the fake source failed: %s", type(error).__name__)


class _RegistryHook:
    """The startup sequence's registry sink."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_model(self, model: Dashboard, model_hash: str) -> None:
        self._runtime._on_live_registries(model, model_hash)  # noqa: SLF001


class _LiveHooks:
    """The startup sequence's model, theme and translation sinks, forwarded on the loop thread."""

    def __init__(self, runtime: PanelRuntime) -> None:
        self._runtime = runtime

    def on_model(self, model: Dashboard, model_hash: str) -> None:
        self._runtime._on_live_model(model, model_hash)  # noqa: SLF001  (same module, one owner)

    def on_theme(self, tokens: ThemeTokens) -> None:
        self._runtime._on_live_theme(tokens)  # noqa: SLF001

    def on_translations(self, translations: Translations) -> None:
        self._runtime._on_live_translations(translations)  # noqa: SLF001


def _may_register(browser_id: str, switches: Switches) -> bool:
    """Whether a panel with `[bridge] register` may register its id; a refusal is logged."""
    if switches.readonly:
        log.warning("bridge: not registering while read-only")
        return False
    if not REGISTER_ID.fullmatch(browser_id):
        log.warning(
            "bridge: not registering: [bridge] browser_id must be lowercase letters, digits "
            "and underscores only"
        )
        return False
    return True


def _log_helper_end(task: asyncio.Future[None]) -> None:
    """Log a live helper task that died on its own: the class name only, never the message."""
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        log.error("live helper task failed: %s", type(error).__name__)


def _resolve_live(
    config: Config,
    switches: Switches,
    state_dir: Path | None,
    env: Mapping[str, str] | None,
    notifier: PanelNotifier | None,
) -> _Live:
    """Check the live switches, the address, the token and the state directory (never echoed)."""
    check_live_switches(switches)
    if env is None:
        raise PanelRuntimeError("the live source needs the process environment")
    if state_dir is None:
        raise PanelRuntimeError("the live source needs a state directory")
    resolved = resolve_ha_url(config, switches)
    if resolved is None:
        raise PanelRuntimeError("no HA address: set HAPANEL_HA_URL or [ha] url in config.toml")
    try:
        token = read_token(env)
    except TokenError as error:
        raise PanelRuntimeError(str(error)) from None
    return _Live(
        resolved[0], token, state_dir, env,
        SdNotifier.from_env(env) if notifier is None else notifier,
    )
