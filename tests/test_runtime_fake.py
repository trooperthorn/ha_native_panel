"""PanelRuntime on the fake source: layer frames, state directory, threads (GUI-DESIGN.md 5, E4)."""

import asyncio
import atexit
import json
import logging
import math
import shutil
import struct
import threading
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine import runtime as runtime_module
from hapanel.engine.config import Config
from hapanel.engine.fake import ScenarioError, read_scenario
from hapanel.engine.ha.calendar import CalendarSnapshot, FakeCalendar
from hapanel.engine.ha.forecast import (
    FakeForecast,
    ForecastSnapshot,
)
from hapanel.engine.ha.history import (
    HISTORY_SECONDS,
    FakeEnergy,
    FakeHistory,
    FakeStatistics,
    HistoryRequest,
    energy_delay,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.stills import FakeStills, StillsPoller
from hapanel.engine.ha.subscriptions import subscription_ids
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.layer import Content, LayerStore
from hapanel.engine.present.frame import StillDelta, UiFrame
from hapanel.engine.present.presenter import Presenter
from hapanel.engine.present.views import (
    PICTURE_TYPE,
    RADAR_NOTE_UNSUPPORTED,
    RADAR_NOTE_WAITING,
    ROW_DAY,
    ROW_EVENT,
    TRANSPARENT,
    BubbleButtonView,
    CalendarRow,
    CalendarView,
    EnergyView,
    FlowView,
    GraphView,
    HorizonView,
    MarkdownView,
    RadarView,
    TileView,
    WindroseView,
)
from hapanel.engine.runtime import (
    FAKE_DIR_PREFIX,
    MeasuredHeight,
    PanelRuntime,
    PanelRuntimeError,
    ScrollWindow,
    UiInput,
    Viewport,
)
from hapanel.engine.switches import Switches
from test_stills_validate import png

SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
WAIT = 10.0


class ManualClock:
    """An injected clock. Each sleeper advances it in small steps and yields, so sleepers wake
    in the order of their targets and no real time passes."""

    STEP = 0.002

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        target = self.now + max(0.0, seconds)
        while self.now < target:
            self.now += self.STEP
            await asyncio.sleep(0)
        await asyncio.sleep(0)


class Recorder:
    """A UiSink that records frames and lets a test wait for a content."""

    def __init__(self) -> None:
        self.frames: list[UiFrame] = []
        self.threads: set[int] = set()
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)

    def on_frame(self, frame: UiFrame) -> None:
        with self._changed:
            self.frames.append(frame)
            self.threads.add(threading.get_ident())
            self._changed.notify_all()

    def wait_for(self, content: Content) -> bool:
        with self._changed:
            return self._changed.wait_for(
                lambda: any(f.layer.content is content for f in self.frames), WAIT
            )

    def wait_frame(self, predicate: Callable[[UiFrame], bool]) -> bool:
        with self._changed:
            return self._changed.wait_for(lambda: any(predicate(f) for f in self.frames), WAIT)

    def contents(self) -> list[Content]:
        with self._lock:
            out: list[Content] = []
            for frame in self.frames:
                if not out or out[-1] is not frame.layer.content:
                    out.append(frame.layer.content)
            return out


def _scenario(
    tmp_path: Path,
    script: list[dict[str, object]],
    *,
    statistics: bool = False,
    energy: bool = False,
    calendar: bool = False,
    history: bool = False,
    forecast: bool = False,
) -> Path:
    """A copy of the synthetic scenario with `script`. Without `statistics` the copy has no
    statistics.json, so the frames never depend on the wall clock (graph data draws only while
    the clock is within `days_to_show` of the fixture's times). Without `calendar` the calendar
    card lists no calendar entity, so no calendar helper runs and no calendar frame is drawn.
    Without `forecast` the copy has no forecast.json, so the radar card sends no forecast frame."""
    target = tmp_path / "scenario"
    shutil.copytree(SCENARIO, target)
    if not statistics:
        (target / "statistics.json").unlink()
    if not energy:
        (target / "energy.json").unlink()
    if not history:
        (target / "history.json").unlink()
    if not forecast:
        (target / "forecast.json").unlink()
    if not calendar:
        yaml_file = target / "dashboard" / "overview.yaml"
        text = yaml_file.read_text(encoding="utf-8")
        assert text.count("- calendar.fx_family") == 1
        yaml_file.write_text(
            text.replace("- calendar.fx_family", "- sensor.fx_not_a_calendar"), encoding="utf-8"
        )
    lines = [json.dumps(entry) for entry in script]
    (target / "script.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


BETA_CARD = "views[0].sections[1].cards[2]"  # tile, light.fx_beta
GAMMA_CARD = "views[0].sections[1].cards[3]"  # the tile after it, light.fx_gamma


def _hiding_scenario(tmp_path: Path, script: list[dict[str, object]]) -> Path:
    """A temporary scenario whose beta tile shows only while light.fx_beta is on."""
    target = _scenario(tmp_path, script)
    yaml_file = target / "dashboard" / "overview.yaml"
    text = yaml_file.read_text(encoding="utf-8")
    old = "          - type: tile\n            entity: light.fx_beta\n"
    assert text.count(old) >= 1
    shown_when_on = (
        "            visibility:\n              - condition: state\n                state: 'on'\n"
    )
    new = old + shown_when_on
    yaml_file.write_text(text.replace(old, new, 1), encoding="utf-8")
    return target


def _switches(scenario: Path, **over: object) -> Switches:
    base: dict[str, object] = {
        "readonly": True,
        "actions_off": True,
        "bridge_off": True,
        "media_off": True,
        "ha_url": None,
        "fake": scenario,
    }
    base.update(over)
    return Switches(**base)  # type: ignore[arg-type]


@pytest.fixture
def clock() -> ManualClock:
    return ManualClock()


@pytest.fixture
def made() -> Iterator[list[PanelRuntime]]:
    runtimes: list[PanelRuntime] = []
    yield runtimes
    for runtime in runtimes:
        runtime.stop()


def _runtime(
    made: list[PanelRuntime],
    clock: ManualClock,
    scenario: Path,
    state_dir: Path | None = None,
    sink: Recorder | None = None,
    config: Config | None = None,
    now: Callable[[], datetime] | None = None,
) -> PanelRuntime:
    extra = {} if now is None else {"now": now}
    runtime = PanelRuntime(
        config or Config(),
        _switches(scenario),
        state_dir,
        sink or Recorder(),
        clock,
        sleep=clock.sleep,
        **extra,  # type: ignore[arg-type]
    )
    made.append(runtime)
    return runtime


def _live_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "hapanel-runtime"]


# --- the frames -----------------------------------------------------------------------------


def test_layers_go_limited_then_full_then_token_rejected(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    scenario = _scenario(
        tmp_path,
        [
            {"at": 1.0, "conn": "RECONNECTING"},
            {"at": 2.0, "conn": "CONNECTED"},
            {"at": 3.0, "conn": "LATCHED"},
        ],
    )
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_for(Content.TOKEN_REJECTED)
    runtime.stop()
    assert sink.contents() == [Content.LIMITED, Content.FULL, Content.TOKEN_REJECTED]
    first, *rest = sink.frames
    assert first.layer.conn_state == "connecting"
    assert first.conn.stale is True
    assert first.model_hash is not None
    assert [f.seq for f in sink.frames] == list(range(1, len(sink.frames) + 1))
    # The drop to RECONNECTING keeps FULL with the reconnecting marker (L2), then clears it.
    assert [f.layer.reconnecting for f in rest if f.layer.content is Content.FULL] == [
        False,
        True,
        False,
    ]
    # Frames come from the loop thread, never the caller's.
    assert sink.threads == {runtime.thread_id}
    assert runtime.thread_id != threading.get_ident()


def test_a_console_event_changes_the_frame(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    event = {"c": {"input_select.console_state": {"+": {"s": "away_locked", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": event}])
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_for(Content.LOCKED)
    runtime.stop()
    assert sink.contents() == [Content.LIMITED, Content.FULL, Content.LOCKED]
    assert sink.frames[-1].layer.locked_kind == "away"


def test_the_first_full_frame_carries_the_tree_and_a_change_carries_one_delta(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    event = {"c": {"light.fx_beta": {"+": {"s": "off", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": event}])
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: bool(f.cards))
    runtime.stop()
    with_tree = [f for f in sink.frames if f.tree is not None]
    assert len(with_tree) == 1
    full = with_tree[0]
    assert full.layer.content is Content.FULL
    assert full.model_hash is not None
    assert full.tree is not None
    assert len(full.views) == len(full.tree.paths) == 66
    assert full.cards == ()
    assert full.theme is not None
    assert [f.theme for f in sink.frames if f.theme is not None] == [full.theme]
    delta_frames = [f for f in sink.frames if f.cards]
    assert len(delta_frames) == 1
    (delta,) = [c for c in delta_frames[0].cards if c.path == "views[0].sections[1].cards[2]"]
    assert dict(delta.changes) == {
        "state_text": "Off", "icon_color": "#666666",  # the tile stays on the page colour
        "name_color": "#727272", "state_color": "#727272", "icon": "mdi:lightbulb-off",
    }
    assert delta_frames[0].tree is None
    assert sink.frames.index(delta_frames[0]) > sink.frames.index(full)


def test_cards_are_the_page_colour_and_only_a_room_that_is_off_is_grey(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    event = {"c": {"light.fx_beta": {"+": {"s": "off", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": event}])
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: bool(f.cards))
    runtime.stop()
    (full,) = [f for f in sink.frames if f.tree is not None]
    theme = full.theme
    assert theme is not None
    assert (theme.page_background, theme.card_background, theme.card_on) == ("#000000",) * 3
    assert (theme.card_off, theme.card_unavailable) == ("#121212", "#330000")
    rooms = {v.path for v in full.views if isinstance(v, BubbleButtonView)}
    others = [v for v in full.views if v.path not in rooms]
    # On tiles, off tiles, graphs, lists and the rest: nothing is a grey card any more.
    assert {type(v) for v in others} >= {TileView, MarkdownView, GraphView}
    assert {v.state_text for v in others if isinstance(v, TileView)} >= {"On", "Off"}
    assert {v.style.background for v in others} == {"#000000", TRANSPARENT}
    # The lit rooms of the scenario are switch buttons, filled with the accent colour.
    assert {v.style.background for v in full.views if v.path in rooms} == {theme.accent_color}
    greyed = {c.path for f in sink.frames for c in f.cards
              if dict(c.changes).get("background") == "#121212"}
    assert greyed and greyed <= rooms
    assert all("background" not in dict(c.changes)
               for f in sink.frames for c in f.cards if c.path not in rooms)


STATS_START = datetime(2026, 12, 20, 13, 19, 0, tzinfo=UTC)  # 60 s before the next HH:20


def _graph_paths(frame: UiFrame) -> set[str]:
    """Paths of graph cards this frame gives polylines to, in a tree frame or as a delta."""
    paths = {v.path for v in frame.views if isinstance(v, GraphView) and v.has_data}
    for card in frame.cards:
        series = dict(card.changes).get("series")
        if series and any(s.polylines for s in series):
            paths.add(card.path)
    return paths


def test_the_graph_views_carry_polylines_and_a_scheduled_tick_with_the_same_data_sends_nothing(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], monkeypatch: pytest.MonkeyPatch
) -> None:
    fetched = threading.Condition()
    fetches: list[int] = []
    sets: list[int] = []
    real_fetch = FakeStatistics.fetch
    real_set = Presenter.set_statistics

    def counting_fetch(self: FakeStatistics) -> None:
        real_fetch(self)
        with fetched:
            fetches.append(1)
            fetched.notify_all()

    def counting_set(self: Presenter, *args: Any, **kwargs: Any) -> bool:
        sets.append(1)
        return real_set(self, *args, **kwargs)

    monkeypatch.setattr(FakeStatistics, "fetch", counting_fetch)
    monkeypatch.setattr(Presenter, "set_statistics", counting_set)
    scenario = _scenario(tmp_path, [], statistics=True)
    sink = Recorder()
    runtime = _runtime(
        made, clock, scenario, tmp_path / "state", sink,
        now=lambda: STATS_START + timedelta(seconds=clock.now - 1000.0),
    )
    runtime.start()
    with fetched:  # the second fetch is the tick at 13:20, 60 virtual seconds later
        assert fetched.wait_for(lambda: len(fetches) >= 2, WAIT)
    runtime.stop()
    assert len(sets) == 1  # the same data again never reached the presenter
    # Both graph cards of the scenario (the two temperatures and the delta) got polylines, in
    # frames that came after the tree frame, and only in one frame each.
    tree = next(i for i, f in enumerate(sink.frames) if f.tree is not None)
    given = [(i, p) for i, f in enumerate(sink.frames) for p in sorted(_graph_paths(f))]
    assert len({p for _i, p in given}) == 2
    assert len(given) == 2 and all(i >= tree for i, _p in given)


def test_a_scenario_without_statistics_has_no_statistics_helper(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    scenario = _scenario(tmp_path, [])
    assert not (scenario / "statistics.json").exists()
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_for(Content.FULL)
    runtime.stop()
    assert runtime._fake_statistics is None  # noqa: SLF001
    assert not any(_graph_paths(f) for f in sink.frames)


def test_a_scripted_event_hides_a_card_and_closes_the_gap(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    event = {"c": {"light.fx_beta": {"+": {"s": "off", "lu": 1796205601.0}}}}
    scenario = _hiding_scenario(tmp_path, [{"at": 1.0, "event": event}])
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: bool(f.cards))
    runtime.stop()
    (full,) = [f for f in sink.frames if f.tree is not None]
    before = {v.path: v for v in full.views}
    assert before[BETA_CARD].visible
    delta_frames = [f for f in sink.frames if f.cards]
    assert len(delta_frames) == 1
    deltas = {d.path: dict(d.changes) for d in delta_frames[0].cards}
    assert deltas[BETA_CARD]["visible"] is False
    assert deltas[BETA_CARD]["rect"].width == 0.0
    assert deltas[GAMMA_CARD] == {"rect": before[BETA_CARD].rect}


def test_a_scripted_door_event_draws_the_conditional_child_and_moves_the_next_card(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    door = {"c": {"binary_sensor.fx_alpha_door": {"+": {"s": "on", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": door}])
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: bool(f.cards))
    runtime.stop()
    (full,) = [f for f in sink.frames if f.tree is not None]
    before = {v.path: v for v in full.views}
    wrapper = "views[0].sections[1].cards[8]"
    child, after_it = wrapper + ".card", "views[0].sections[1].cards[9]"
    assert before[child].visible is False
    deltas = {d.path: dict(d.changes) for f in sink.frames if f.cards for d in f.cards}
    assert deltas[child]["visible"] is True
    # Only the door moved, so the card after the wrapper is pushed down by the child's row.
    assert deltas[after_it]["rect"].y > before[after_it].rect.y


LIGHTS_CARD = "views[0].sections[4].cards[1].card"  # the "Lights on" list, drawn for its wrapper
LIGHTS_NEXT = "views[0].sections[4].cards[2]"  # the card after it


def test_a_scripted_timeline_toggles_the_list_membership_with_deltas_only(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    def event(entity: str, state: str, at: float) -> dict[str, object]:
        return {"at": at, "event": {"c": {f"light.fx_{entity}": {"+": {"s": state, "lu": at}}}}}

    off = ("beta", "alpha", "gamma", "delta", "epsilon")
    script = [event(name, "off", float(at)) for at, name in enumerate(off, 1)]
    script.append(event("gamma", "on", 6.0))
    scenario = _scenario(tmp_path, script)
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    ids_before = subscription_ids(runtime._model, Config(), section_visibility=True).ids
    runtime.start()
    assert sink.wait_frame(
        lambda f: any(d.path == LIGHTS_CARD and dict(d.changes).get("visible") is True
                      for d in f.cards)
    )
    runtime.stop()
    (full,) = [f for f in sink.frames if f.tree is not None]
    before = {v.path: v for v in full.views}
    assert before[LIGHTS_CARD].visible and len(before[LIGHTS_CARD].items) == 5
    later = sink.frames[sink.frames.index(full) + 1 :]
    assert all(f.tree is None and f.views == () for f in later)  # deltas only, no new tree
    changes = [dict(d.changes) for f in later for d in f.cards if d.path == LIGHTS_CARD]
    assert [len(c["items"]) for c in changes] == [4, 3, 2, 1, 0, 1]
    assert [c.get("visible") for c in changes] == [None, None, None, None, False, True]
    moved = [dict(d.changes) for f in later for d in f.cards if d.path == LIGHTS_NEXT]
    assert moved[-2]["rect"].y == before[LIGHTS_CARD].rect.y  # the gap closed while it was empty
    assert moved[-1]["rect"].y > before[LIGHTS_CARD].rect.y  # and reopened for one row
    # Membership needs no new subscription: every candidate was in the set from the start.
    ids_after = subscription_ids(runtime._model, Config(), section_visibility=True).ids
    assert ids_after == ids_before
    assert {f"light.fx_{name}" for name in off} <= set(ids_before)


class _Sequence:
    """The properties `_adopt_presenter` reads from the startup sequence."""

    def __init__(self, registries: Registries, user_id: str | None) -> None:
        self.registries = registries
        self.user_id = user_id
        self.time_zone: str | None = None
        self.location = (None, None, None)
        self.miles = False


def test_the_live_presenter_takes_the_sequence_user_id_and_rebuilds_when_it_changes(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    runtime = _runtime(made, clock, _scenario(tmp_path, []), tmp_path / "state")
    registries = Registries()
    runtime._sequence = _Sequence(registries, "u-1")  # type: ignore[assignment]
    assert runtime._adopt_presenter() is True
    first = runtime._presenter
    assert first is not None and first._user_id == "u-1"
    assert runtime._adopt_presenter() is False and runtime._presenter is first
    runtime._sequence = _Sequence(registries, "u-2")  # type: ignore[assignment]
    assert runtime._adopt_presenter() is True
    assert runtime._presenter is not first
    assert runtime._presenter is not None and runtime._presenter._user_id == "u-2"
    second = runtime._presenter
    runtime._sequence.miles = True  # Home Assistant's unit system changed
    assert runtime._adopt_presenter() is True
    assert runtime._presenter is not second and runtime._presenter.miles is True
    assert runtime._adopt_presenter() is False


def _console(state: str, at: float) -> dict[str, object]:
    event = {"c": {"input_select.console_state": {"+": {"s": state, "lu": 1796205601.0}}}}
    return {"at": at, "event": event}


def test_cards_ride_only_full_frames_and_a_return_to_full_resends_them(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    beta = {"c": {"light.fx_beta": {"+": {"s": "off", "lu": 1796205602.0}}}}
    scenario = _scenario(
        tmp_path,
        [_console("away_locked", 1.0), {"at": 2.0, "event": beta}, _console("normal", 3.0)],
    )
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(
        lambda f: f.layer.content is Content.FULL and f.tree is not None and f.seq > 3
    )
    runtime.stop()
    assert sink.contents() == [Content.LIMITED, Content.FULL, Content.LOCKED, Content.FULL]
    for frame in sink.frames:
        if frame.layer.content is not Content.FULL:
            assert (frame.tree, frame.views, frame.cards) == (None, (), ())
    with_tree = [f for f in sink.frames if f.tree is not None]
    assert len(with_tree) == 2
    first, again = with_tree
    assert again.layer.content is Content.FULL
    assert again.tree == first.tree
    assert len(again.views) == len(first.views) == 66
    off = next(v for v in again.views if v.path == "views[0].sections[1].cards[2]")
    assert isinstance(off, TileView) and off.state_text == "Off"


def test_a_connect_while_locked_sends_no_cards_until_full(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    scenario = _scenario(tmp_path, [_console("normal", 2.0)])
    states = scenario / "states.json"
    text = states.read_text(encoding="utf-8")
    entity = text.index('"input_select.console_state"')
    start = text.index('"state": "normal"', entity)
    states.write_text(
        text[:start] + '"state": "away_locked"' + text[start + len('"state": "normal"'):],
        encoding="utf-8",
    )
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.layer.content is Content.FULL and f.tree is not None)
    runtime.stop()
    assert Content.LOCKED in sink.contents()
    for frame in sink.frames:
        if frame.layer.content is not Content.FULL:
            assert (frame.tree, frame.views, frame.cards) == (None, (), ())
    (full,) = [f for f in sink.frames if f.tree is not None]
    assert full.layer.content is Content.FULL
    assert len(full.views) == 66


# --- the state directory --------------------------------------------------------------------


def test_the_made_directory_is_removed_on_stop(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]))
    assert runtime.state_dir is None
    runtime.start()
    made_dir = runtime.state_dir
    assert made_dir is not None
    assert made_dir.name.startswith(FAKE_DIR_PREFIX)
    assert made_dir.is_dir()
    runtime.stop()
    assert not made_dir.exists()


def test_a_given_directory_survives_stop(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    given = tmp_path / "state"
    given.mkdir()
    (given / "keep.txt").write_text("x", encoding="utf-8")
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]), given)
    runtime.start()
    assert runtime.state_dir == given
    runtime.stop()
    assert (given / "keep.txt").is_file()


def _record_atexit(monkeypatch: pytest.MonkeyPatch) -> tuple[list[object], list[object]]:
    registered: list[object] = []
    unregistered: list[object] = []
    monkeypatch.setattr(atexit, "register", lambda func, *a, **k: registered.append(func) or func)
    monkeypatch.setattr(atexit, "unregister", lambda func: unregistered.append(func))
    return registered, unregistered


def test_a_made_directory_has_an_atexit_handler_that_removes_exactly_it(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], monkeypatch: pytest.MonkeyPatch
) -> None:
    registered, unregistered = _record_atexit(monkeypatch)
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]))
    assert registered == []  # nothing before start
    runtime.start()
    made_dir = runtime.state_dir
    assert made_dir is not None
    assert len(registered) == 1
    neighbour = made_dir.parent / (made_dir.name + "-neighbour")
    neighbour.mkdir()
    try:
        handler = registered[0]
        assert callable(handler)
        handler()  # the process is "exiting" without stop()
        assert not made_dir.exists()
        assert neighbour.is_dir()
        handler()  # a second call on a missing directory does not raise
    finally:
        neighbour.rmdir()
    runtime.stop()
    assert unregistered == registered  # stop() drops the handler it registered


def test_a_given_directory_registers_no_atexit_handler(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], monkeypatch: pytest.MonkeyPatch
) -> None:
    registered, unregistered = _record_atexit(monkeypatch)
    given = tmp_path / "state"
    given.mkdir()
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]), given)
    runtime.start()
    runtime.stop()
    assert registered == []
    assert unregistered == []
    assert given.is_dir()


def test_state_directory_env_is_ignored(
    tmp_path: Path,
    clock: ManualClock,
    made: list[PanelRuntime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from_env = tmp_path / "from-env"
    from_env.mkdir()
    monkeypatch.setenv("STATE_DIRECTORY", str(from_env))
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]))
    runtime.start()
    assert runtime.state_dir is not None
    assert runtime.state_dir != from_env
    assert runtime.state_dir.name.startswith(FAKE_DIR_PREFIX)
    runtime.stop()
    assert list(from_env.iterdir()) == []


# --- the entry points and the thread --------------------------------------------------------


def test_input_and_heartbeat_reach_the_loop_from_another_thread(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    sink = Recorder()
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]),
                       tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_for(Content.FULL)
    message = UiInput("touch")
    results: list[bool] = []
    caller = threading.Thread(
        target=lambda: results.extend([runtime.ui_input(message), runtime.gui_heartbeat()])
    )
    caller.start()
    caller.join(WAIT)
    assert results == [True, True]
    # Callbacks run in order on the loop, so once stop() has joined, both were handled.
    runtime.stop()
    (record,) = runtime.inputs
    assert record.message is message
    assert record.thread_id == runtime.thread_id
    assert record.thread_id not in (caller.ident, threading.get_ident())
    assert runtime.last_heartbeat is not None
    # The beat also feeds the watchdog gate: fresh now, stale 11 s later, fresh again on a beat.
    beat = runtime.last_heartbeat
    assert runtime.gui_freshness.fresh(beat)
    assert runtime.gui_freshness.fresh(beat + 10.0)
    assert not runtime.gui_freshness.fresh(beat + 10.5)
    assert runtime.ui_input(message) is False
    assert runtime.gui_heartbeat() is False


def test_stop_joins_and_leaves_no_thread(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    before = len(threading.enumerate())
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]),
                       tmp_path / "state")
    runtime.start()
    assert len(_live_threads()) == 1
    runtime.stop(timeout=WAIT)
    assert _live_threads() == []
    assert len(threading.enumerate()) == before
    runtime.stop()  # idempotent


def test_start_twice_is_refused(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    from hapanel.engine.runtime import PanelRuntimeError

    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]),
                       tmp_path / "state")
    runtime.start()
    with pytest.raises(PanelRuntimeError):
        runtime.start()
    runtime.stop()


def test_abort_keeps_state_dir_while_loop_alive(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], monkeypatch: pytest.MonkeyPatch
) -> None:
    from hapanel.engine.runtime import PanelRuntimeError

    registered, unregistered = _record_atexit(monkeypatch)
    monkeypatch.setattr(runtime_module, "START_TIMEOUT", 0.2)
    monkeypatch.setattr(runtime_module, "STOP_TIMEOUT", 0.2)
    release = threading.Event()
    real_load = LayerStore.load

    def hung_load(self: LayerStore) -> object:
        release.wait(WAIT)
        return real_load(self)

    monkeypatch.setattr(LayerStore, "load", hung_load)
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]))
    try:
        with pytest.raises(PanelRuntimeError):
            runtime.start()
        made_dir = runtime.state_dir
        assert made_dir is not None
        assert made_dir.is_dir()  # the hung loop may still use it
        assert len(registered) == 1  # the atexit handler stays for process exit
        assert unregistered == []
    finally:
        release.set()
        for thread in _live_threads():
            thread.join(WAIT)
    assert _live_threads() == []
    runtime.stop()  # now nothing holds the directory
    assert not made_dir.exists()
    assert unregistered == registered


def test_inputs_bounded(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    sink = Recorder()
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]),
                       tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_for(Content.FULL)
    for index in range(300):
        assert runtime.ui_input(Viewport(1000.0 + index, 800.0))
    reached = threading.Event()
    loop = runtime._loop
    assert loop is not None
    loop.call_soon_threadsafe(reached.set)  # callbacks run in order: all 300 are handled
    assert reached.wait(WAIT)
    inputs = runtime.inputs
    assert len(inputs) == 256
    assert inputs[-1].message == Viewport(1299.0, 800.0)
    assert inputs[0].message == Viewport(1044.0, 800.0)


def test_a_measured_height_is_recorded_and_reaches_the_presenter_only(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    sink = Recorder()
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]),
                       tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.layer.content is Content.FULL and bool(f.views))
    with sink._lock:
        path = next(f for f in sink.frames if f.views).views[0].path
    message = MeasuredHeight(path, 1000.0, 300.0)
    assert runtime.ui_input(message)
    runtime.stop()  # callbacks run in order, so the input was handled once stop() has joined
    assert [record.message for record in runtime.inputs] == [message]
    # The runtime has no sender to Home Assistant at all; the report only feeds the geometry.
    assert not hasattr(runtime, "send") and not hasattr(runtime, "_sender")


def test_one_relayout_per_batch(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], monkeypatch: pytest.MonkeyPatch
) -> None:
    sink = Recorder()
    runtime = _runtime(made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]),
                       tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.layer.content is Content.FULL and bool(f.views))
    with sink._lock:
        first = next(f for f in sink.frames if f.views)
        known = len(sink.frames)
    paths = [view.path for view in first.views][:2]
    assert len(paths) == 2
    presenter = runtime._presenter
    calls: list[bool] = []
    real_relayout = presenter.relayout

    def counting() -> bool:
        moved = real_relayout()
        calls.append(moved)
        return moved

    monkeypatch.setattr(presenter, "relayout", counting)
    loop = runtime._loop
    assert loop is not None

    def batch() -> None:
        runtime._on_input(MeasuredHeight(paths[0], 1000.0, 5000.0))
        runtime._on_input(MeasuredHeight(paths[1], 1000.0, 4000.0))
        runtime._on_input(Viewport(1000.0, 800.0))

    loop.call_soon_threadsafe(batch)

    def has_rects(frame: UiFrame) -> bool:
        return any(name == "rect" for delta in frame.cards for name, _v in delta.changes)

    with sink._changed:
        assert sink._changed.wait_for(
            lambda: any(has_rects(f) for f in sink.frames[known:]), WAIT
        )
        later = list(sink.frames[known:])
    assert calls == [True]  # one placement for the whole batch
    carrying = [f for f in later if has_rects(f)]
    assert len(carrying) == 1
    moved = {
        delta.path
        for delta in carrying[0].cards
        if any(name == "rect" for name, _v in delta.changes)
    }
    assert moved >= set(paths)


# --- the switch rules and the config url ----------------------------------------------------


def test_a_config_url_is_ignored_and_the_start_line_says_so(
    tmp_path: Path,
    clock: ManualClock,
    made: list[PanelRuntime],
    caplog: pytest.LogCaptureFixture,
) -> None:
    url = "ws://192.0.2.7:8123/api/websocket"
    runtime = _runtime(
        made, clock, _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}]),
        tmp_path / "state", config=Config(ha_url=url),
    )
    with caplog.at_level(logging.INFO, logger="hapanel.engine.runtime"):
        runtime.start()
    runtime.stop()
    assert "[ha] url in config.toml is ignored" in caplog.text
    assert url not in caplog.text


def test_the_live_path_needs_its_own_inputs(tmp_path: Path, clock: ManualClock) -> None:
    # Without fake mode the runtime is the live one (tests/test_runtime_live.py); it refuses to
    # be built without the environment it reads the token from, and opens no socket.
    switches = _switches(tmp_path, fake=None)
    with pytest.raises(PanelRuntimeError, match="process environment"):
        PanelRuntime(Config(), switches, None, Recorder(), clock)


@pytest.mark.parametrize(
    ("over", "needle"),
    [
        ({"ha_url": "ws://127.0.0.1:8123/api/websocket"}, "HAPANEL_HA_URL"),
        ({"readonly": False}, "HAPANEL_READONLY"),
        ({"actions_off": False}, "HAPANEL_ACTIONS"),
        ({"bridge_off": False}, "HAPANEL_BRIDGE"),
    ],
)
def test_switch_rules_refuse_before_anything_runs(
    tmp_path: Path, clock: ManualClock, over: dict[str, object], needle: str
) -> None:
    missing = tmp_path / "no-such-scenario"  # a scenario read would raise a different error
    switches = _switches(missing, **over)
    with pytest.raises(ValueError, match=needle):
        PanelRuntime(Config(), switches, None, Recorder(), clock)
    assert not [p for p in tmp_path.iterdir()]


def test_locked_frame_resent_after_sink_error(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    class FailsOnFirstLocked(Recorder):
        def __init__(self) -> None:
            super().__init__()
            self.failed = threading.Event()

        def on_frame(self, frame: UiFrame) -> None:
            if frame.layer.content is Content.LOCKED and not self.failed.is_set():
                self.failed.set()
                raise RuntimeError("sink down")
            super().on_frame(frame)

    scenario = _scenario(tmp_path, [_console("away_locked", 1.0)])
    sink = FailsOnFirstLocked()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.failed.wait(WAIT)
    # Re-evaluate with no new data: last_fresh is unchanged, so the LOCKED layer offered here is
    # identical to the frame the sink failed on and only the reset of the throttle lets it out.
    loop = runtime._loop  # noqa: SLF001
    assert loop is not None
    loop.call_soon_threadsafe(runtime._evaluate)  # noqa: SLF001
    assert sink.wait_for(Content.LOCKED)
    runtime.stop()
    assert sink.frames[-1].layer.content is Content.LOCKED


def test_presenter_error_does_not_kill_source(
    tmp_path: Path,
    clock: ManualClock,
    made: list[PanelRuntime],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    scenario = _scenario(tmp_path, [_console("away_locked", 1.0), _console("normal", 2.0)])
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    real_on_model = runtime._presenter.on_model  # noqa: SLF001
    real_snapshot = runtime._presenter.snapshot  # noqa: SLF001
    raised: list[str] = []

    def failing_on_model(*args: object, **kwargs: object) -> None:
        if not raised:
            raised.append("on_model")
            raise RuntimeError("presenter fault")
        real_on_model(*args, **kwargs)  # type: ignore[arg-type]

    def failing_snapshot() -> object:
        if "snapshot" not in raised:
            raised.append("snapshot")
            raise KeyError("views[0].sections[0].cards[0]")
        return real_snapshot()

    monkeypatch.setattr(runtime._presenter, "on_model", failing_on_model)  # noqa: SLF001
    monkeypatch.setattr(runtime._presenter, "snapshot", failing_snapshot)  # noqa: SLF001
    with caplog.at_level(logging.INFO, logger="hapanel.engine.runtime"):
        runtime.start()
        # The source ran on through the fault: it reached both scripted console states.
        assert sink.wait_frame(lambda f: f.layer.content is Content.LOCKED)
        assert sink.wait_frame(
            lambda f: f.layer.content is Content.FULL and f.layer.locked_kind is None
            and f.seq > 3
        )
        assert [t for t in _live_threads() if t.is_alive()]
        runtime.stop()
    assert raised == ["on_model", "snapshot"]
    assert "the presenter raised KeyError" in caplog.text
    assert "the presenter raised RuntimeError" in caplog.text
    assert "the fake source failed" not in caplog.text
    assert runtime._error is None  # noqa: SLF001


def test_the_codepoint_table_reaches_the_tiles(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    sink = Recorder()
    runtime = PanelRuntime(
        Config(), _switches(_scenario(tmp_path, [])), tmp_path / "state", sink, clock,
        sleep=clock.sleep, codepoints={"lightbulb": 0xF0335},
    )
    made.append(runtime)
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    runtime.stop()
    full = next(f for f in sink.frames if f.tree is not None)
    glyphs = {getattr(v, "icon_glyph", "") for v in full.views}
    assert chr(0xF0335) in glyphs


# --- the clock tick -------------------------------------------------------------------------


class WallClock:
    """An injected wall clock and sleep in one. A sleep of a second or more is a ticker wake: it
    moves the wall time at once. After `limit` wakes the ticker parks, so the test sees a fixed
    span. The frame pump's short sleeps only move the monotonic clock, so wake times stay exact."""

    def __init__(self, limit: int) -> None:
        self.at = datetime(2026, 12, 20, 18, 5, 0, tzinfo=UTC)
        self.extra = 0.0
        self.limit = limit
        self.wakes: list[datetime] = []
        self.parked = threading.Event()
        self.full = threading.Event()  # set once the first FULL frame is out

    def now(self) -> datetime:
        return self.at

    def monotonic(self) -> float:
        return self.at.timestamp() + self.extra

    async def sleep(self, seconds: float) -> None:
        if seconds >= 1.0:
            while not self.full.is_set():
                await asyncio.sleep(0)  # the first minute starts once the model is on screen
            if len(self.wakes) >= self.limit:
                self.parked.set()
                await asyncio.Event().wait()  # until the runtime cancels the task
            self.at += timedelta(seconds=seconds)
            self.wakes.append(self.at)
        else:
            self.extra += seconds
        await asyncio.sleep(0)


class FullRecorder(Recorder):
    def __init__(self, wall: WallClock) -> None:
        super().__init__()
        self._wall = wall

    def on_frame(self, frame: UiFrame) -> None:
        super().on_frame(frame)
        if frame.tree is not None:
            self._wall.full.set()


def test_an_idle_panel_ticks_once_a_minute_and_draws_one_frame_per_minute(
    tmp_path: Path, made: list[PanelRuntime]
) -> None:
    wall = WallClock(limit=10)
    sink = FullRecorder(wall)
    runtime = PanelRuntime(
        Config(), _switches(_scenario(tmp_path, [])), tmp_path / "state", sink,
        wall.monotonic, sleep=wall.sleep, now=wall.now,
    )
    made.append(runtime)
    runtime.start()
    assert wall.parked.wait(WAIT)
    runtime.stop()
    # Ten wakes, one per wall minute, each on a minute boundary.
    assert len(wall.wakes) == 10
    assert {w.second for w in wall.wakes} == {0}
    gaps = {(b - a).total_seconds() for a, b in zip(wall.wakes, wall.wakes[1:], strict=False)}
    assert gaps == {60.0}
    # The frames after the first full one: exactly ten, each a single clock delta.
    first = next(i for i, f in enumerate(sink.frames) if f.tree is not None)
    ticks = sink.frames[first + 1 :]
    assert len(ticks) == 10
    clock_path = "views[0].sections[0].cards[1]"
    texts = []
    for frame in ticks:
        assert frame.tree is None and frame.subtrees == ()
        (delta,) = frame.cards
        assert delta.path == clock_path
        texts.append(dict(delta.changes)["time_text"])
    assert len(set(texts)) == 10  # a new minute every time


def test_a_clock_with_seconds_wakes_each_second(tmp_path: Path, made: list[PanelRuntime]) -> None:
    scenario = _scenario(tmp_path, [])
    yaml_file = scenario / "dashboard" / "overview.yaml"
    text = yaml_file.read_text(encoding="utf-8")
    assert "show_seconds: false" in text
    yaml_file.write_text(text.replace("show_seconds: false", "show_seconds: true"),
                         encoding="utf-8")
    wall = WallClock(limit=3)
    sink = FullRecorder(wall)
    runtime = PanelRuntime(
        Config(), _switches(scenario), tmp_path / "state", sink,
        wall.monotonic, sleep=wall.sleep, now=wall.now,
    )
    made.append(runtime)
    runtime.start()
    # Sleeps of one second or more count as wakes: a seconds clock sleeps exactly one.
    assert wall.parked.wait(WAIT)
    runtime.stop()
    gaps = {(b - a).total_seconds() for a, b in zip(wall.wakes, wall.wakes[1:], strict=False)}
    assert gaps == {1.0}


MARKDOWN_CARD = "views[0].sections[2].cards[4]"


def test_the_synthetic_markdown_card_arrives_with_the_scenario_text(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    sink = Recorder()
    runtime = _runtime(made, clock, SCENARIO, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    runtime.stop()
    full = next(f for f in sink.frames if f.tree is not None)
    assert full.tree is not None
    assert full.tree.types[full.tree.paths.index(MARKDOWN_CARD)] == "markdown"
    view = next(v for v in full.views if v.path == MARKDOWN_CARD)
    assert isinstance(view, MarkdownView)
    words = "".join(w.text for b in view.blocks for w in b.words)
    assert "<script>alert(1)</script>" in words and "![pic](" in words
    assert view.template_stale is False and view.error_text == ""


def test_an_injected_update_leads_to_exactly_one_refresh_per_loop_turn(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    sink = Recorder()
    runtime = _runtime(made, clock, SCENARIO, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    presenter = runtime._presenter  # noqa: SLF001
    loop = runtime._loop  # noqa: SLF001
    assert presenter is not None and loop is not None
    calls: list[int] = []
    real = presenter.refresh_templates
    done = threading.Event()

    def counted() -> bool:
        calls.append(1)
        return real()

    presenter.refresh_templates = counted  # type: ignore[method-assign]

    def burst() -> None:
        for _ in range(3):
            runtime._on_template_update()  # noqa: SLF001
        loop.call_soon(done.set)  # queued behind the one refresh

    loop.call_soon_threadsafe(burst)
    assert done.wait(WAIT)
    assert calls == [1]
    done.clear()
    loop.call_soon_threadsafe(burst)  # the flag was cleared: the next turn refreshes once more
    assert done.wait(WAIT)
    runtime.stop()
    assert calls == [1, 1]


# --- stills (M3.7 stills-poll) --------------------------------------------------------------

PORCH = "camera.fx_porch"
WINDOW = ScrollWindow(0.0, 100000.0)


def _still_jpeg(width: int = 8, height: int = 8) -> bytes:
    sof = b"\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\x00"
    seg = b"\xff\xc0" + struct.pack(">H", len(sof) + 2) + sof
    return b"\xff\xd8" + b"\xff\xe0\x00\x04JF" + seg + b"\xff\xda\x00\x03\x00\xff\xd9"


def _stills_scenario(tmp_path: Path, data: bytes | None) -> Path:
    """A temporary copy of the synthetic scenario with generated bytes as the porch still."""
    target = _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}])
    if data is not None:
        (target / "stills").mkdir()
        (target / "stills" / f"{PORCH}.jpg").write_bytes(data)
    return target


def _stills_runtime(
    made: list[PanelRuntime], clock: ManualClock, scenario: Path, tmp_path: Path,
    sink: Recorder, *, allowed: bool = True, allowlist: tuple[str, ...] = (PORCH,),
) -> PanelRuntime:
    runtime = PanelRuntime(
        Config(camera_allowlist=allowlist),
        _switches(scenario, media_off=not allowed, media_stills=allowed),
        tmp_path / "state", sink, clock, sleep=clock.sleep,
    )
    made.append(runtime)
    return runtime


def _count_fetches(monkeypatch: pytest.MonkeyPatch) -> tuple[list[str], threading.Event]:
    calls: list[str] = []
    seen = threading.Event()
    real = FakeStills.fetch

    async def counting(self: FakeStills, entity: str) -> bytes | None:
        result = await real(self, entity)
        calls.append(entity)
        seen.set()
        return result

    monkeypatch.setattr(FakeStills, "fetch", counting)
    return calls, seen


def _count_ticks(
    monkeypatch: pytest.MonkeyPatch, enough: int
) -> tuple[Callable[[], None], threading.Event]:
    """Count finished poller ticks from the moment `arm()` is called; the event is set once
    `enough` have run."""
    state = {"armed": 0, "ticks": 0}
    seen = threading.Event()
    real = StillsPoller.tick

    async def counting(self: StillsPoller) -> None:
        await real(self)
        if state["armed"]:
            state["ticks"] += 1
            if state["ticks"] >= enough:
                seen.set()

    monkeypatch.setattr(StillsPoller, "tick", counting)
    return (lambda: state.__setitem__("armed", 1)), seen


def test_a_fake_scenario_still_arrives_as_a_still_delta(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    data = _still_jpeg(16, 9)
    sink = Recorder()
    runtime = _stills_runtime(made, clock, _stills_scenario(tmp_path, data), tmp_path, sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    assert runtime.ui_input(WINDOW)
    assert sink.wait_frame(lambda f: bool(f.stills))
    runtime.stop()
    with sink._lock:
        frames = list(sink.frames)
    still = next(f for f in frames if f.stills).stills[0]
    assert still.data == data and still.generation >= 1 and still.age == 0.0
    assert not still.upload  # a camera's: the GUI takes only a JPEG
    assert all(f.layer.content is Content.FULL for f in frames if f.stills)
    tree = next(f for f in frames if f.tree is not None)
    picture = next(v for v in tree.views if getattr(v, "slot", None) == still.slot)
    assert tree.tree is not None
    assert tree.tree.types[tree.tree.paths.index(picture.path)] == PICTURE_TYPE
    flagged = [  # the card's own state follows in the deltas that came with the still
        value
        for f in frames for d in f.cards if d.path == picture.path
        for name, value in d.changes if name == "has_still"
    ]
    assert flagged == [True]
    assert "xff" not in repr(frames[-1]) and repr(data) not in repr(still)


def test_png_bytes_in_a_jpg_are_refused(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls, seen = _count_fetches(monkeypatch)
    sink = Recorder()
    scenario = _stills_scenario(tmp_path, b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    runtime = _stills_runtime(made, clock, scenario, tmp_path, sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    assert runtime.ui_input(WINDOW)
    assert seen.wait(WAIT)
    runtime.stop()
    assert calls[0] == PORCH
    assert not any(f.stills for f in sink.frames)


@pytest.mark.parametrize("case", ["off", "not_allowlisted"])
def test_no_still_is_read_when_stills_are_off_or_the_camera_is_not_allowlisted(
    case: str, tmp_path: Path, clock: ManualClock, made: list[PanelRuntime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls, _seen = _count_fetches(monkeypatch)
    arm, ticked = _count_ticks(monkeypatch, 3)
    sink = Recorder()
    runtime = _stills_runtime(
        made, clock, _stills_scenario(tmp_path, _still_jpeg()), tmp_path, sink,
        allowed=case != "off", allowlist=() if case == "not_allowlisted" else (PORCH,),
    )
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    arm()
    assert runtime.ui_input(WINDOW)
    if case != "off":
        assert ticked.wait(WAIT)  # the poller ran, and refused
    runtime.stop()
    assert calls == []
    assert not any(f.stills for f in sink.frames)
    assert (runtime._poller is None) is (case == "off")  # noqa: SLF001


def test_without_a_scroll_window_nothing_is_wanted(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls, _seen = _count_fetches(monkeypatch)
    arm, ticked = _count_ticks(monkeypatch, 3)
    sink = Recorder()
    runtime = _stills_runtime(made, clock, _stills_scenario(tmp_path, _still_jpeg()), tmp_path,
                              sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    arm()
    assert ticked.wait(WAIT)
    runtime.stop()
    assert calls == [] and not any(f.stills for f in sink.frames)


def test_a_window_below_the_card_fetches_nothing(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls, _seen = _count_fetches(monkeypatch)
    arm, ticked = _count_ticks(monkeypatch, 3)
    sink = Recorder()
    runtime = _stills_runtime(made, clock, _stills_scenario(tmp_path, _still_jpeg()), tmp_path,
                              sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    arm()
    assert runtime.ui_input(ScrollWindow(1.0e9, 100.0))
    assert ticked.wait(WAIT)
    runtime.stop()
    assert calls == [] and not any(f.stills for f in sink.frames)


@pytest.mark.parametrize(
    "message",
    [
        ScrollWindow(-1.0, 100.0), ScrollWindow(0.0, -1.0), ScrollWindow(math.nan, 100.0),
        ScrollWindow(0.0, math.inf), ScrollWindow(-math.inf, 1.0),
        ScrollWindow("x", 1.0),  # type: ignore[arg-type]
    ],
)
def test_a_bad_scroll_window_is_dropped_and_a_good_one_is_scaled(
    message: ScrollWindow, tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    runtime = PanelRuntime(
        Config(display_scale=2.0), _switches(SCENARIO), tmp_path / "state", Recorder(), clock,
        sleep=clock.sleep,
    )
    made.append(runtime)
    runtime.start()
    assert runtime.ui_input(ScrollWindow(100.0, 300.0))
    assert runtime.ui_input(message)
    runtime.stop()
    assert runtime._window == (50.0, 150.0)  # noqa: SLF001  (the bad message changed nothing)
    assert len(runtime.inputs) == 2


def test_a_locked_panel_fetches_nothing_and_full_resumes(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The layer is LOCKED from the start until script time 40; 10 s refreshes would fall inside
    it. Every fetch must happen on a FULL layer, and fetching starts once FULL returns."""
    layers: list[Content] = []
    real = FakeStills.fetch
    resumed = threading.Event()
    holder: list[PanelRuntime] = []

    async def counting(self: FakeStills, entity: str) -> bytes | None:
        layers.append(holder[0]._layer_content)  # noqa: SLF001
        resumed.set()
        return await real(self, entity)

    monkeypatch.setattr(FakeStills, "fetch", counting)
    scenario = _stills_scenario(tmp_path, _still_jpeg())
    script = [
        _console("away_locked", 0.5), {"at": 1.0, "conn": "CONNECTED"}, _console("normal", 40.0),
    ]
    (scenario / "script.jsonl").write_text(
        "\n".join(json.dumps(entry) for entry in script) + "\n", encoding="utf-8"
    )
    sink = Recorder()
    runtime = _stills_runtime(made, clock, scenario, tmp_path, sink)
    holder.append(runtime)
    runtime.start()
    assert runtime.ui_input(WINDOW)
    assert sink.wait_for(Content.LOCKED)
    assert resumed.wait(WAIT)  # only possible once FULL returned
    runtime.stop()
    assert layers and all(layer is Content.FULL for layer in layers)
    contents = sink.contents()
    assert contents.index(Content.LOCKED) < len(contents) - 1 and contents[-1] is Content.FULL
    with sink._lock:  # noqa: SLF001
        assert all(f.layer.content is Content.FULL for f in sink.frames if f.stills)


@pytest.mark.parametrize("content", [Content.FULL, Content.LIMITED, Content.LOCKED])
def test_the_stills_gate_follows_the_layer(
    content: Content, tmp_path: Path, clock: ManualClock
) -> None:
    runtime = PanelRuntime(
        Config(camera_allowlist=(PORCH,)),
        _switches(SCENARIO, media_off=False, media_stills=True), tmp_path / "state", Recorder(),
        clock, sleep=clock.sleep,
    )
    runtime._conn = ConnState.CONNECTED  # noqa: SLF001
    runtime._snapshot_applied = True  # noqa: SLF001
    runtime._layer_content = content  # noqa: SLF001
    assert runtime._stills_open() is (content is Content.FULL)  # noqa: SLF001
    runtime._layer_content = Content.FULL  # noqa: SLF001
    runtime._conn = ConnState.RECONNECTING  # noqa: SLF001
    assert runtime._stills_open() is False  # noqa: SLF001


def test_a_resync_frame_resends_the_latest_still(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    data = _still_jpeg(16, 9)
    sink = Recorder()
    runtime = _stills_runtime(made, clock, _stills_scenario(tmp_path, data), tmp_path, sink)
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    assert runtime.ui_input(WINDOW)
    assert sink.wait_frame(lambda f: bool(f.stills))

    def resync() -> None:
        runtime._gui_has_tree = False  # noqa: SLF001
        runtime._evaluate()  # noqa: SLF001

    assert runtime._call(resync)  # noqa: SLF001
    assert sink.wait_frame(lambda f: f.tree is not None and bool(f.stills))
    runtime.stop()
    with sink._lock:  # noqa: SLF001
        frame = next(f for f in sink.frames if f.tree is not None and f.stills)
    assert frame.stills[0].data == data and frame.stills[0].generation >= 1


def test_a_bad_scroll_window_is_logged_once(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime],
    caplog: pytest.LogCaptureFixture,
) -> None:
    runtime = PanelRuntime(
        Config(), _switches(SCENARIO), tmp_path / "state", Recorder(), clock, sleep=clock.sleep
    )
    made.append(runtime)
    runtime.start()
    with caplog.at_level(logging.WARNING, logger="hapanel.engine.runtime"):
        for _ in range(3):
            assert runtime.ui_input(ScrollWindow(-1.0, 1.0))
        runtime.stop()
    assert sum("scroll window" in r.getMessage() for r in caplog.records) == 1


def test_a_still_queued_under_an_old_tree_is_dropped_before_the_next_tree(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    # A tree renumbers the slots: a still queued for slot 0 may belong to another camera now.
    sink = Recorder()
    runtime = _stills_runtime(made, clock, _stills_scenario(tmp_path, None), tmp_path, sink)
    stale = StillDelta(0, 1, _still_jpeg(), 0.0)
    runtime._pending_stills[0] = stale  # noqa: SLF001
    runtime._sync_stills()  # noqa: SLF001
    assert runtime._pending_stills == {}  # noqa: SLF001


def test_a_still_the_presenter_could_not_record_is_not_queued(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], monkeypatch: pytest.MonkeyPatch
) -> None:
    sink = Recorder()
    runtime = _stills_runtime(made, clock, _stills_scenario(tmp_path, None), tmp_path, sink)

    class Raising:
        def set_still(self, *_args: object) -> bool:
            raise RuntimeError("presenter")

    monkeypatch.setattr(runtime, "_presenter", Raising())
    monkeypatch.setattr(runtime, "_evaluate", lambda: None)
    runtime._on_still(0, 1, _still_jpeg(), 0.0)  # noqa: SLF001
    assert runtime._pending_stills == {}  # noqa: SLF001


# --- energy (M3.9 energy-wire) ---------------------------------------------------------------


def _energy_data(frames: list[UiFrame]) -> list[bool]:
    """`has_data` of every energy view in the tree frames and of every energy card delta."""
    out = [v.has_data for f in frames for v in f.views if isinstance(v, EnergyView)]
    for frame in frames:
        for card in frame.cards:
            changes = dict(card.changes)
            if "has_data" in changes:
                out.append(bool(changes["has_data"]))
            elif "bars" in changes:
                out.append(bool(changes["bars"]))
    return out


@pytest.mark.parametrize(
    "now",
    [datetime(2026, 12, 20, 13, 5, tzinfo=UTC), datetime(2031, 3, 9, 17, 40, tzinfo=UTC)],
)
def test_the_synthetic_scenario_draws_an_energy_view_with_data_whatever_the_date(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], now: datetime
) -> None:
    scenario = _scenario(tmp_path, [], energy=True)
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink, now=lambda: now)
    runtime.start()
    assert sink.wait_frame(lambda f: any(isinstance(v, EnergyView) for v in f.views))
    assert sink.wait_frame(lambda f: any(isinstance(v, EnergyView) and v.has_data for v in f.views)
                           or any(dict(c.changes).get("bars") for c in f.cards))
    runtime.stop()
    assert runtime._fake_energy is not None  # noqa: SLF001


def _fake_energy_snapshots(now: datetime) -> list[Any]:
    snapshots: list[Any] = []

    class Sink:
        def on_energy(self, snapshot: Any) -> None:
            snapshots.append(snapshot)

    scenario = read_scenario(SCENARIO)
    assert scenario.energy is not None
    FakeEnergy(scenario.energy, Sink(), lambda: now, asyncio.sleep).fetch()
    return snapshots


def test_the_energy_fixture_shifts_to_the_current_hour_and_keeps_only_today() -> None:
    now = datetime(2031, 3, 9, 17, 40, tzinfo=UTC)
    (snapshot,) = _fake_energy_snapshots(now)
    assert snapshot.day_start == datetime(2031, 3, 9, tzinfo=UTC)
    times = sorted({p.t for points in snapshot.series.values() for p in points})
    assert times[-1] == datetime(2031, 3, 9, 17, tzinfo=UTC).timestamp()  # the current hour
    assert times[0] == snapshot.day_start.timestamp()  # the 24 hourly entries, cut at midnight
    assert len(times) == 18
    assert all(b - a == 3600.0 for a, b in zip(times, times[1:], strict=False))
    # Just after midnight only the current hour of the fixture is left.
    early = datetime(2031, 3, 9, 0, 30, tzinfo=UTC)
    (snapshot,) = _fake_energy_snapshots(early)
    assert {p.t for points in snapshot.series.values() for p in points} == {
        datetime(2031, 3, 9, tzinfo=UTC).timestamp()
    }


def test_a_scenario_without_energy_json_leaves_the_energy_card_without_data(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    scenario = _scenario(tmp_path, [])
    assert not (scenario / "energy.json").exists()
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: any(isinstance(v, EnergyView) for v in f.views))
    runtime.stop()
    assert runtime._fake_energy is None  # noqa: SLF001
    assert _energy_data(sink.frames) == [False]


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("not json", "energy.json"),
        ("[]", "prefs and statistics"),
        ('{"prefs": []}', "prefs is not an object"),
        ('{"prefs": {}, "statistics": []}', "statistics is not an object"),
        ('{"prefs": {}, "statistics": {"sensor.a": {}}}', "statistics is not an object"),
        ('{"prefs": {}, "statistics": {"sensor.a": [1]}}', "statistics is not an object"),
        ('{"prefs": {}, "other": 1}', "prefs and statistics"),
    ],
)
def test_a_bad_energy_json_raises_a_scenario_error_naming_the_key(
    tmp_path: Path, text: str, named: str
) -> None:
    scenario = _scenario(tmp_path, [])
    (scenario / "energy.json").write_text(text, encoding="utf-8")
    with pytest.raises(ScenarioError, match="energy.json") as error:
        read_scenario(scenario)
    assert named in str(error.value)
    assert "sensor.a" not in str(error.value)
    assert "other" not in str(error.value)


def test_an_energy_start_too_large_for_a_float_is_dropped() -> None:
    data = {
        "prefs": {"energy_sources": [{"type": "grid", "flow_from": [
            {"stat_energy_from": "sensor.a"}], "flow_to": [], "cost_adjustment_day": 0}]},
        "statistics": {"sensor.a": [{"start": 10**400, "change": 1.0}]},
    }
    seen: list[Any] = []

    class Sink:
        def on_energy(self, snapshot: Any) -> None:
            seen.append(snapshot)

    now = datetime(2031, 3, 9, 17, 40, tzinfo=UTC)
    FakeEnergy(data, Sink(), lambda: now, asyncio.sleep).fetch()
    assert all(not points for snapshot in seen for points in snapshot.series.values())


async def test_the_fake_energy_refreshes_on_the_energy_schedule() -> None:
    now = datetime(2031, 3, 9, 17, 40, tzinfo=UTC)
    scenario = read_scenario(SCENARIO)
    assert scenario.energy is not None
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 2:
            raise asyncio.CancelledError

    class Sink:
        def on_energy(self, snapshot: Any) -> None:
            pass

    fake_energy = FakeEnergy(scenario.energy, Sink(), lambda: now, sleep)
    with pytest.raises(asyncio.CancelledError):
        await fake_energy.run()
    assert fake_energy.fetches == 2
    assert waits == [energy_delay(now, None)] * 2
    assert waits[0] == 40 * 60.0  # the next HH:20 is 18:20


def test_an_oversized_energy_json_is_refused(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path, [])
    (scenario / "energy.json").write_text(" " * 1_048_577, encoding="utf-8")
    with pytest.raises(ScenarioError, match="energy.json: too large"):
        read_scenario(scenario)


# --- wind history (M3.10 wind-runtime) -------------------------------------------------------


def _rose_data(frames: list[UiFrame]) -> list[bool]:
    """`has_data` of every windrose view in the tree frames and of every windrose card delta."""
    out = [v.has_data for f in frames for v in f.views if isinstance(v, WindroseView)]
    out += [
        bool(changes["has_data"])
        for f in frames for c in f.cards if "has_data" in (changes := dict(c.changes))
    ]
    return out


def _rose_notes(frames: list[UiFrame]) -> list[str]:
    return [v.note for f in frames for v in f.views if isinstance(v, WindroseView)]


@pytest.mark.parametrize(
    "now",
    [datetime(2026, 12, 20, 13, 5, tzinfo=UTC), datetime(2031, 3, 9, 17, 40, tzinfo=UTC)],
)
def test_the_synthetic_scenario_draws_a_windrose_with_data_whatever_the_date(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], now: datetime
) -> None:
    scenario = _scenario(tmp_path, [], history=True)
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink, now=lambda: now)
    runtime.start()
    assert sink.wait_frame(lambda f: any(isinstance(v, WindroseView) for v in f.views))
    assert sink.wait_frame(
        lambda f: any(isinstance(v, WindroseView) and v.has_data for v in f.views)
        or any(dict(c.changes).get("has_data") for c in f.cards)
    )
    runtime.stop()
    assert runtime._fake_history is not None  # noqa: SLF001
    assert "No wind history" not in _rose_notes(sink.frames)


def _history_snapshots(now: datetime) -> tuple[list[Any], FakeHistory]:
    snapshots: list[Any] = []

    class Sink:
        def on_history(self, snapshot: Any) -> None:
            snapshots.append(snapshot)

    scenario = read_scenario(SCENARIO)
    assert scenario.history is not None
    fake_history = FakeHistory(scenario.history, Sink(), lambda: now, asyncio.sleep)
    fake_history.set_requests((
        HistoryRequest("sensor.fx_wind_direction", 24), HistoryRequest("sensor.fx_wind_speed", 24),
    ))
    return snapshots, fake_history


def test_the_history_fixture_is_shifted_so_the_newest_row_is_now() -> None:
    now = datetime(2031, 3, 9, 17, 40, tzinfo=UTC)
    snapshots, fake_history = _history_snapshots(now)
    fake_history.fetch()
    (snapshot,) = snapshots
    series = snapshot.get("sensor.fx_wind_direction", 24)
    assert series is not None and len(series.points) == 49
    assert series.points[-1].t == now.timestamp()
    assert series.points[0].t == now.timestamp() - 48 * 1800
    assert [p.state is None for p in series.points].count(True) == 3  # the unavailable gap


def test_a_second_fake_history_fetch_900_seconds_later_sends_no_frame(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    moving = [datetime(2026, 12, 20, 13, 5, tzinfo=UTC)]
    scenario = _scenario(tmp_path, [], history=True)
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink, now=lambda: moving[0])
    runtime.start()
    assert sink.wait_frame(
        lambda f: any(isinstance(v, WindroseView) and v.has_data for v in f.views)
        or any(dict(c.changes).get("has_data") for c in f.cards)
    )
    loop, fake_history = runtime._loop, runtime._fake_history  # noqa: SLF001
    assert loop is not None and fake_history is not None
    before_snapshot = runtime._history  # noqa: SLF001
    assert before_snapshot is not None
    presenter = runtime._presenter  # noqa: SLF001
    assert presenter is not None

    def sent() -> list[int]:
        """The identity of each windrose view last sent: a changed card replaces its view."""
        views = presenter._sent.values()  # noqa: SLF001
        return [id(v) for v in views if isinstance(v, WindroseView)]

    compared: list[list[int]] = []
    # The real fake runtime's now moves on: every fixture time is re-based, so the sink IS told,
    # and only the presenter's field diff keeps a frame from following.
    moving[0] += timedelta(seconds=HISTORY_SECONDS)
    done = threading.Event()

    def again() -> None:
        compared.append(sent())
        fake_history.fetch()
        compared.append(sent())
        done.set()

    loop.call_soon_threadsafe(again)
    assert done.wait(WAIT)
    assert fake_history.fetches >= 2
    assert runtime._history is not before_snapshot  # noqa: SLF001  the sink was told
    runtime.stop()
    assert len(compared) == 2 and compared[0] and compared[0] == compared[1]


def test_a_scenario_without_history_json_leaves_the_windrose_unknown(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    scenario = _scenario(tmp_path, [])
    assert not (scenario / "history.json").exists()
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: any(isinstance(v, WindroseView) for v in f.views))
    runtime.stop()
    assert runtime._fake_history is None  # noqa: SLF001
    assert _rose_data(sink.frames) == [False]
    assert set(_rose_notes(sink.frames)) == {""}  # unknown, not "No wind history"


# --- sun (M3.10 horizon-view) -----------------------------------------------------------------


@pytest.mark.parametrize(
    "now",
    [datetime(2026, 12, 20, 13, 5, tzinfo=UTC), datetime(2031, 7, 9, 2, 40, tzinfo=UTC)],
)
def test_the_synthetic_scenario_draws_the_arc_and_times_whatever_the_date(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], now: datetime
) -> None:
    scenario = _scenario(tmp_path, [])
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink, now=lambda: now)
    runtime.start()
    assert sink.wait_frame(lambda f: any(isinstance(v, HorizonView) for v in f.views))
    runtime.stop()
    views = [v for f in sink.frames for v in f.views if isinstance(v, HorizonView)]
    view = views[0]
    assert all(v == view for v in views)
    assert view.has_data and view.note == "" and view.has_marker and view.day and view.night
    # The fixture's sun.sun, read in UTC (the fake mode has no HA zone): 13:05 and 22:32.
    assert (view.sunrise_text, view.sunset_text) == ("1:05 PM", "10:32 PM")
    assert view.next_text == "Sunset 10:32 PM"  # the marker is `last_updated`, not the clock


# --- power flow (M3.10 flow-view) -------------------------------------------------------------


def test_the_synthetic_scenario_shows_node_values_and_a_pushed_event_updates_them(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    event = {"c": {"sensor.fx_solar_power": {"+": {"s": "900", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": event}])
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(
        lambda f: any(dict(c.changes).get("nodes") for c in f.cards)
    )
    runtime.stop()
    (first,) = [v for f in sink.frames for v in f.views if isinstance(v, FlowView)]
    assert {n.key: n.value_text for n in first.nodes} == {
        "grid": "In 300 W", "solar": "1.2 kW", "battery": "In 200 W", "home": "1.1 kW",
        "individual0": "150 W", "individual1": "50 W",
    }
    changes = [dict(c.changes) for f in sink.frames for c in f.cards if "nodes" in dict(c.changes)]
    assert len(changes) == 1 and set(changes[0]) == {"nodes", "edges"}  # only what changed
    nodes = {n.key: n.value_text for n in changes[0]["nodes"]}
    assert (nodes["solar"], nodes["home"]) == ("900 W", "800 W")


# --- calendar (M3.9 calendar-wire) -----------------------------------------------------------


def _calendar_state(frames: list[UiFrame]) -> dict[str, Any]:
    """The newest `rows` and `empty_text` of the calendar card over the tree frames and deltas."""
    state: dict[str, Any] = {"rows": (), "empty_text": "", "seen": False}
    for frame in frames:
        for view in frame.views:
            if isinstance(view, CalendarView):
                state.update(rows=view.rows, empty_text=view.empty_text, seen=True)
        for card in frame.cards:
            changes = dict(card.changes)
            if "rows" in changes or "empty_text" in changes:
                state["rows"] = changes.get("rows", state["rows"])
                state["empty_text"] = changes.get("empty_text", state["empty_text"])
    return state


def _calendar_rows(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], now: datetime
) -> tuple[CalendarRow, ...]:
    scenario = _scenario(tmp_path, [], calendar=True)
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink, now=lambda: now)
    runtime.start()
    assert sink.wait_frame(lambda f: bool(_calendar_state([f])["rows"]))
    runtime.stop()
    assert runtime._fake_calendar is not None  # noqa: SLF001
    rows: tuple[CalendarRow, ...] = _calendar_state(sink.frames)["rows"]
    return rows


def test_the_synthetic_calendar_draws_events_whatever_the_date_and_only_the_dates_differ(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    december = _calendar_rows(
        tmp_path / "a", clock, made, datetime(2026, 12, 23, 13, 5, tzinfo=UTC)
    )
    february = _calendar_rows(
        tmp_path / "b", clock, made, datetime(2027, 1, 23, 13, 5, tzinfo=UTC)
    )
    events = [r for r in december if r.kind == ROW_EVENT]
    assert [r.text for r in events] == [
        "Fixture open day", "<b>Fixture</b> planning & <i>review</i>", "Fixture sync",
        "Fixture long break", "Fixture long break",
    ]
    assert events[1].location == "Room <1>"  # markup stays literal text
    assert events[0].time_text == "All day" and events[1].time_text != ""
    assert len([r for r in december if r.kind == ROW_DAY]) == 5
    # The same rows a month later; only the dates differ.
    assert [replace(r, when="") for r in december if r.kind == ROW_EVENT] == [
        replace(r, when="") for r in february if r.kind == ROW_EVENT
    ]
    headings = [(r.text, r.time_text) for r in december if r.kind == ROW_DAY]
    later = [(r.text, r.time_text) for r in february if r.kind == ROW_DAY]
    assert headings[0] == ("Today", "December 23")
    assert later[0] == ("Today", "January 23")


def test_a_scenario_without_calendar_json_shows_the_calendar_as_empty(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    scenario = _scenario(tmp_path, [], calendar=True)
    (scenario / "calendar.json").unlink()
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink)
    runtime.start()
    assert sink.wait_frame(lambda f: bool(_calendar_state([f])["empty_text"]))
    runtime.stop()
    state = _calendar_state(sink.frames)
    assert state["rows"] == () and state["empty_text"]


@pytest.mark.parametrize(
    ("text", "named"),
    [
        ("not json", "not valid JSON"),
        ("[]", "keys anchor and calendars"),
        ('{"anchor": "2026-12-20"}', "keys anchor and calendars"),
        ('{"anchor": "2026-12-20", "calendars": {}, "other": 1}', "keys anchor and calendars"),
        ('{"anchor": 5, "calendars": {}}', "anchor is not"),
        ('{"anchor": "2026-13-45", "calendars": {}}', "anchor is not"),
        ('{"anchor": "20261220", "calendars": {}}', "anchor is not"),
        ('{"anchor": "2026-12-20", "calendars": []}', "calendars is not"),
        ('{"anchor": "2026-12-20", "calendars": {"calendar.a": {}}}', "calendars is not"),
        ('{"anchor": "2026-12-20", "calendars": {"calendar.a": [1]}}', "calendars is not"),
        (
            '{"anchor": "2026-12-20", "calendars": {"calendar.a": [' + "{}," * 100 + "{}]}}",
            "calendars is not",
        ),
        (
            '{"anchor": "2026-12-20", "calendars": {'
            + ",".join(f'"calendar.c{i}": []' for i in range(9)) + "}}",
            "calendars is not",
        ),
    ],
)
def test_a_bad_calendar_json_raises_a_scenario_error_naming_the_key(
    tmp_path: Path, text: str, named: str
) -> None:
    scenario = _scenario(tmp_path, [], calendar=True)
    (scenario / "calendar.json").write_text(text, encoding="utf-8")
    with pytest.raises(ScenarioError, match="calendar.json") as error:
        read_scenario(scenario)
    assert named in str(error.value)
    assert "calendar.a" not in str(error.value)
    assert "other" not in str(error.value)


def test_an_oversized_calendar_json_is_refused(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path, [], calendar=True)
    (scenario / "calendar.json").write_text(" " * 262_145, encoding="utf-8")
    with pytest.raises(ScenarioError, match="calendar.json: too large"):
        read_scenario(scenario)


def test_the_fake_calendar_answers_only_the_models_calendars_and_republishes_at_the_boundary() -> (
    None
):
    scenario = read_scenario(SCENARIO)
    assert scenario.calendar is not None
    seen: list[CalendarSnapshot] = []

    class Sink:
        def on_calendar(self, snapshot: CalendarSnapshot) -> None:
            seen.append(snapshot)

    now = [datetime(2026, 12, 23, 13, 5, tzinfo=UTC)]
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 3:
            raise asyncio.CancelledError
        now[0] = datetime(2026, 12, 27, 0, 0, 1, tzinfo=UTC)  # past the boundary

    data = {**scenario.calendar, "calendars": {
        **scenario.calendar["calendars"], "calendar.not_in_the_model": [
            {"start": "2026-12-21", "end": "2026-12-21", "summary": "x"}]}}
    fake_calendar = FakeCalendar(data, Sink(), lambda: now[0], sleep)
    fake_calendar.set_calendars(("calendar.fx_family", "calendar.empty"))

    async def go() -> None:
        with pytest.raises(asyncio.CancelledError):
            await fake_calendar.run()

    asyncio.run(go())
    assert fake_calendar.fetches == 3
    assert [s.window[0] for s in seen] == [
        datetime(2026, 12, 23, tzinfo=UTC), datetime(2026, 12, 27, tzinfo=UTC)
    ]
    assert [c for c, _ in seen[0].events] == ["calendar.fx_family", "calendar.empty"]
    assert dict(seen[0].events)["calendar.empty"] == ()
    assert waits[0] == 3600.0  # at least hourly
    first = dict(seen[0].events)["calendar.fx_family"]
    second = dict(seen[1].events)["calendar.fx_family"]
    assert first[0].start == "2026-12-23" and second[0].start == "2026-12-27"
    assert first[1].start == "2026-12-24T09:00:00+00:00"
    assert second[1].start == "2026-12-28T09:00:00+00:00"


# --- forecast (M3.11 forecast-fake) -----------------------------------------------------------

WEATHER = "weather.fx_home"


def _radar_view(runtime: PanelRuntime) -> RadarView:
    """The radar card as last sent (read after `stop()`, so no loop thread is writing)."""
    presenter = runtime._presenter  # noqa: SLF001
    assert presenter is not None
    (view,) = [v for v in presenter._sent.values() if isinstance(v, RadarView)]  # noqa: SLF001
    return view


def _radar_run(
    tmp_path: Path,
    clock: ManualClock,
    made: list[PanelRuntime],
    now: datetime,
    *,
    forecast: bool = True,
    features: int | None = None,
    until_slots: bool = True,
) -> RadarView:
    scenario = _scenario(tmp_path, [], forecast=forecast)
    if features is not None:
        states = scenario / "states.json"
        text = states.read_text(encoding="utf-8")
        assert text.count('"supported_features": 2') == 1
        states.write_text(
            text.replace('"supported_features": 2', f'"supported_features": {features}'),
            encoding="utf-8",
        )
    sink = Recorder()
    runtime = _runtime(made, clock, scenario, tmp_path / "state", sink, now=lambda: now)
    runtime.start()
    if until_slots:
        assert sink.wait_frame(
            lambda f: any(isinstance(v, RadarView) and v.slots for v in f.views)
            or any(dict(c.changes).get("slots") for c in f.cards)
        )
    else:
        assert sink.wait_frame(lambda f: any(isinstance(v, RadarView) for v in f.views))
    runtime.stop()
    return _radar_view(runtime)


def test_the_synthetic_strip_draws_the_same_slots_for_a_december_and_a_february_now(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    december = _radar_run(
        tmp_path / "dec", clock, made, datetime(2026, 12, 20, 13, 5, tzinfo=UTC)
    )
    february = _radar_run(
        tmp_path / "feb", clock, made, datetime(2031, 2, 9, 13, 40, tzinfo=UTC)
    )
    assert december.slots and december.slots == february.slots
    assert december.strip_label == february.strip_label == "Hourly forecast"
    assert december.note == february.note == ""
    assert december.slots[0].time_text == "1:00 PM"


def test_a_scenario_without_forecast_json_shows_the_fixed_note(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    now = datetime(2026, 12, 20, 13, 5, tzinfo=UTC)
    view = _radar_run(tmp_path, clock, made, now, forecast=False, until_slots=False)
    assert not (tmp_path / "scenario" / "forecast.json").exists()
    assert made[-1]._fake_forecast is None  # noqa: SLF001
    assert view.slots == () and view.note == RADAR_NOTE_WAITING


@pytest.mark.parametrize(
    ("features", "label"),
    [(2, "Hourly forecast"), (6, "Hourly forecast"), (4, "Twice daily forecast"),
     (1, "Daily forecast")],
)
def test_the_scenario_state_chooses_the_forecast_kind_and_its_label(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime], features: int, label: str
) -> None:
    now = datetime(2026, 12, 20, 13, 5, tzinfo=UTC)
    view = _radar_run(tmp_path, clock, made, now, features=features)
    assert view.strip_label == label and view.slots and view.note == ""
    if features == 1:
        assert view.slots[0].time_text == "Sun"  # 2026-12-20 is a Sunday: the anchor's day
    if features == 4:
        assert view.slots[0].time_text == "Sun"


def test_a_state_without_a_forecast_feature_shows_the_unsupported_note(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    now = datetime(2026, 12, 20, 13, 5, tzinfo=UTC)
    view = _radar_run(tmp_path, clock, made, now, features=0, until_slots=False)
    assert view.slots == () and view.note == RADAR_NOTE_UNSUPPORTED


def test_fake_mode_answers_the_configured_forecast_entity(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    scenario = _scenario(tmp_path, [], forecast=True)
    states = json.loads((scenario / "states.json").read_text(encoding="utf-8"))
    (home,) = [s for s in states if s["entity_id"] == WEATHER]
    states.append({**home, "entity_id": "weather.hourly"})
    (scenario / "states.json").write_text(json.dumps(states), encoding="utf-8")
    data = json.loads((scenario / "forecast.json").read_text(encoding="utf-8"))
    data["forecasts"]["weather.hourly"] = {
        "hourly": [{"datetime": data["anchor"], "condition": "sunny", "temperature": 77}]
    }
    (scenario / "forecast.json").write_text(json.dumps(data), encoding="utf-8")
    sink = Recorder()
    now = datetime(2026, 12, 20, 13, 5, tzinfo=UTC)
    runtime = _runtime(
        made, clock, scenario, tmp_path / "state", sink,
        config=Config(forecast_entity="weather.hourly"), now=lambda: now,
    )
    runtime.start()
    assert sink.wait_frame(
        lambda f: any(isinstance(v, RadarView) and v.slots for v in f.views)
        or any(dict(c.changes).get("slots") for c in f.cards)
    )
    runtime.stop()
    (slot,) = _radar_view(runtime).slots
    assert slot.temperature_text.startswith("77")


def _fake_forecast(
    now: datetime, ids: tuple[str, ...] = (WEATHER,), features: int | None = 2,
    data: dict[str, Any] | None = None,
) -> tuple[list[ForecastSnapshot], FakeForecast]:
    snapshots: list[ForecastSnapshot] = []

    class Sink:
        def on_forecast(self, snapshot: ForecastSnapshot) -> None:
            snapshots.append(snapshot)

    scenario = read_scenario(SCENARIO)
    assert scenario.forecast is not None
    fake = FakeForecast(
        data or scenario.forecast, Sink(), lambda: now, asyncio.sleep,
        features=lambda _entity: features,
    )
    fake.set_entities(ids)
    return snapshots, fake


def test_fake_forecast_answers_only_the_collected_entities() -> None:
    now = datetime(2026, 12, 20, 13, 5, tzinfo=UTC)
    scenario = read_scenario(SCENARIO)
    assert scenario.forecast is not None
    data = {
        "anchor": scenario.forecast["anchor"],
        "forecasts": {**scenario.forecast["forecasts"], "weather.other": {"hourly": []}},
    }
    snapshots, fake = _fake_forecast(now, data=data)
    fake.fetch()
    (snapshot,) = snapshots
    assert [f.entity_id for f in snapshot.forecasts] == [WEATHER]
    assert snapshot.errors == () and snapshot.unsupported == ()
    snapshots2, none = _fake_forecast(now, ids=())
    none.fetch()
    assert snapshots2 == []


def test_fake_forecast_marks_a_missing_entity_or_type_and_a_missing_feature() -> None:
    now = datetime(2026, 12, 20, 13, 5, tzinfo=UTC)
    snapshots, fake = _fake_forecast(now, ids=(WEATHER, "weather.nothing"))
    fake.fetch()
    assert snapshots[-1].errors == ("weather.nothing",)
    only_daily = {
        "anchor": "2026-12-20T12:00:00+00:00",
        "forecasts": {WEATHER: {"daily": [{"datetime": "2026-12-20T00:00:00+00:00"}]}},
    }
    snapshots, fake = _fake_forecast(now, data=only_daily)  # hourly chosen, only daily held
    fake.fetch()
    assert snapshots[-1].errors == (WEATHER,) and snapshots[-1].forecasts == ()
    snapshots, fake = _fake_forecast(now, features=0)
    fake.fetch()
    assert snapshots[-1].unsupported == (WEATHER,)
    snapshots, fake = _fake_forecast(now, features=None)  # unknown: nothing is answered
    fake.fetch()
    assert snapshots[-1] == ForecastSnapshot()


def test_a_new_hour_drops_the_first_slot_and_the_same_hour_sends_nothing() -> None:
    first = datetime(2026, 12, 20, 13, 5, tzinfo=UTC)
    now = [first]
    snapshots, fake = _fake_forecast(first)
    fake._now = lambda: now[0]  # noqa: SLF001
    fake.fetch()
    now[0] = first + timedelta(minutes=30)
    fake.fetch()
    assert len(snapshots) == 1  # the same hour: the same entries
    now[0] = first + timedelta(hours=1)
    fake.fetch()
    before, after = (s.forecasts[0].entries for s in snapshots)
    assert before[0].datetime.startswith("2026-12-20T13:00:00")
    assert after[0].datetime == before[1].datetime  # the first slot is gone
    assert len(after) == len(before)


def test_fake_forecast_shifts_daily_entries_by_whole_local_days() -> None:
    now = datetime(2031, 2, 9, 23, 30, tzinfo=UTC)
    snapshots, fake = _fake_forecast(now, features=1)
    fake.fetch()
    entries = snapshots[-1].forecasts[0].entries
    assert snapshots[-1].forecasts[0].forecast_type == "daily"
    assert entries[0].datetime.startswith("2031-02-09T12:00:00")
    assert entries[1].datetime.startswith("2031-02-10T12:00:00")


_FORECAST_CASES = {
    "not an object": "[]",
    "extra key": '{"anchor": "2026-12-20T12:00:00+00:00", "forecasts": {}, "x": 1}',
    "no anchor": '{"forecasts": {}}',
    "bad anchor": '{"anchor": "yesterday", "forecasts": {}}',
    "anchor not text": '{"anchor": 5, "forecasts": {}}',
    "anchor at the first day": '{"anchor": "0001-01-01T00:00:00+14:00", "forecasts": {}}',
    "anchor at the last day": '{"anchor": "9999-12-31T23:59:59-12:00", "forecasts": {}}',
    "forecasts is a list": '{"anchor": "2026-12-20T12:00:00+00:00", "forecasts": []}',
    "entity holds a list": (
        '{"anchor": "2026-12-20T12:00:00+00:00", "forecasts": {"weather.s": []}}'
    ),
    "unknown type": (
        '{"anchor": "2026-12-20T12:00:00+00:00", "forecasts": {"weather.s": {"weekly": []}}}'
    ),
    "type holds an object": (
        '{"anchor": "2026-12-20T12:00:00+00:00", "forecasts": {"weather.s": {"hourly": {}}}}'
    ),
    "entry not an object": (
        '{"anchor": "2026-12-20T12:00:00+00:00", "forecasts": {"weather.s": {"hourly": [1]}}}'
    ),
    "too many entities": json.dumps({
        "anchor": "2026-12-20T12:00:00+00:00",
        "forecasts": {f"weather.s{i}": {} for i in range(5)},
    }),
    "too many entries": json.dumps({
        "anchor": "2026-12-20T12:00:00+00:00",
        "forecasts": {"weather.s": {"hourly": [{"datetime": "x"}] * 73}},
    }),
    "empty entity id": '{"anchor": "2026-12-20T12:00:00+00:00", "forecasts": {"": {}}}',
    "not json": "{",
}


@pytest.mark.parametrize("name", sorted(_FORECAST_CASES))
def test_a_malformed_forecast_json_is_refused_naming_the_file_and_no_id(
    tmp_path: Path, name: str
) -> None:
    scenario = _scenario(tmp_path, [], forecast=True)
    (scenario / "forecast.json").write_text(_FORECAST_CASES[name], encoding="ascii")
    with pytest.raises(ScenarioError) as raised:
        read_scenario(scenario)
    message = str(raised.value)
    assert message.startswith("forecast.json:")
    assert "weather." not in message and "weekly" not in message and "yesterday" not in message


def test_an_oversized_forecast_json_is_refused(tmp_path: Path) -> None:
    scenario = _scenario(tmp_path, [], forecast=True)
    (scenario / "forecast.json").write_text(" " * 262_145, encoding="ascii")
    with pytest.raises(ScenarioError, match="forecast.json: too large"):
        read_scenario(scenario)


# --- picture-glance images (M3.11 picture-glance-view) --------------------------------------

GLANCE_IMAGE_ID = "ab" * 16
GLANCE_IMAGE = f"/api/image/serve/{GLANCE_IMAGE_ID}/512x512"
_GLANCE_OLD = "            image: /local/fx_porch.jpg\n            camera_image: camera.fx_porch\n"


def _glance_image_scenario(tmp_path: Path, image: str | None, data: bytes | None) -> Path:
    """A temporary scenario copy whose picture-glance card has `image` (the card's camera_image
    is removed so the image applies) and, when `data` is given, images/<id>.jpg."""
    target = _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}])
    yaml_file = target / "dashboard" / "overview.yaml"
    text = yaml_file.read_text(encoding="utf-8")
    assert text.count(_GLANCE_OLD) == 1
    if image is not None:
        yaml_file.write_text(text.replace(_GLANCE_OLD, f"            image: {image}\n"),
                             encoding="utf-8")
    if data is not None:
        (target / "images").mkdir()
        (target / "images" / f"{GLANCE_IMAGE_ID}.jpg").write_bytes(data)
    return target


def test_a_picture_glance_image_arrives_as_a_still_delta(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    data = _still_jpeg(16, 9)
    sink = Recorder()
    scenario = _glance_image_scenario(tmp_path, GLANCE_IMAGE, data)
    runtime = _stills_runtime(made, clock, scenario, tmp_path, sink, allowlist=())
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    assert runtime.ui_input(WINDOW)
    assert sink.wait_frame(lambda f: bool(f.stills))
    runtime.stop()
    with sink._lock:
        frames = list(sink.frames)
    still = next(f for f in frames if f.stills).stills[0]
    assert still.data == data and still.generation >= 1
    tree = next(f for f in frames if f.tree is not None)
    assert tree.tree is not None
    card = next(v for v in tree.views if getattr(v, "slot", None) == still.slot)
    assert tree.tree.types[tree.tree.paths.index(card.path)] == "picture_glance"


def test_an_uploaded_png_arrives_marked_as_an_upload(
    tmp_path: Path, clock: ManualClock, made: list[PanelRuntime]
) -> None:
    data = png(16, 9)
    sink = Recorder()
    scenario = _glance_image_scenario(tmp_path, GLANCE_IMAGE, None)
    (scenario / "images").mkdir()
    (scenario / "images" / f"{GLANCE_IMAGE_ID}.png").write_bytes(data)
    runtime = _stills_runtime(made, clock, scenario, tmp_path, sink, allowlist=())
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    assert runtime.ui_input(WINDOW)
    assert sink.wait_frame(lambda f: bool(f.stills))
    runtime.stop()
    still = next(f for f in sink.frames if f.stills).stills[0]
    assert still.data == data and still.upload


@pytest.mark.parametrize("case", ["media_off", "local_image", "no_file"])
def test_no_picture_glance_image_is_delivered_without_media_a_valid_path_or_a_file(
    case: str, tmp_path: Path, clock: ManualClock, made: list[PanelRuntime],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    arm, ticked = _count_ticks(monkeypatch, 3)
    image = "/local/fx_porch.jpg" if case == "local_image" else GLANCE_IMAGE
    data = None if case == "no_file" else _still_jpeg()
    sink = Recorder()
    scenario = _glance_image_scenario(tmp_path, image, data)
    runtime = _stills_runtime(made, clock, scenario, tmp_path, sink, allowed=case != "media_off",
                              allowlist=())
    runtime.start()
    assert sink.wait_frame(lambda f: f.tree is not None)
    arm()
    assert runtime.ui_input(WINDOW)
    if case != "media_off":
        assert ticked.wait(WAIT)
    runtime.stop()
    assert not any(f.stills for f in sink.frames)
