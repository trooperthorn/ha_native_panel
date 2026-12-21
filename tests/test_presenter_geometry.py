"""Card placement inside the presenter: viewport, measured heights, deltas (E21, GUI-DESIGN 6.3)."""

from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.fake import read_scenario
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.importer.auto_entities import is_live, live_child
from hapanel.engine.importer.model import CardNode, Dashboard, PolicyInputs
from hapanel.engine.importer.pipeline import import_dashboard
from hapanel.engine.layout import (
    BADGES_HEIGHT,
    CONTAINER_TYPES,
    GRAPH_HEIGHT,
    Placement,
    content_height,
    place_cards,
    place_descendants,
    place_sections,
    rows_height,
)
from hapanel.engine.present.presenter import Presenter, PresenterUpdate, resolve_drawn
from hapanel.engine.present.rows import build_rows
from hapanel.engine.present.views import NO_RECT, Rect
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.visibility import EvalContext

SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
TOKENS = ThemeTokens()


class _NoActions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def _import(raw: Any, registries: Registries, states: Any) -> tuple[Dashboard, str]:
    result = import_dashboard(raw, registries, states, PolicyInputs(_NoActions()))
    assert result.model is not None
    return result.model, result.model_hash


class Rig:
    def __init__(
        self,
        model: Dashboard,
        digest: str,
        width: float,
        registries: Registries,
        store: EntityStore | None = None,
    ) -> None:
        self.model = model
        self.store = store if store is not None else EntityStore()
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(self.store, registries, TOKENS, width, self.updates.append)
        self.presenter.on_model(model, digest)
        self.full = self.updates.pop()

    def rects(self) -> dict[str, Rect]:
        out = {v.path: v.rect for v in self.full.views}
        for update in self.updates:
            for delta in update.deltas:
                for name, value in delta.changes:
                    if name == "rect":
                        out[delta.path] = value
        return out

    def moved(self) -> set[str]:
        self.updates.clear()
        self.presenter.relayout()
        return {d.path for u in self.updates for d in u.deltas}


def _scenario_rig(width: float) -> Rig:
    scenario = read_scenario(SCENARIO)
    model, digest = _import(scenario.dashboard, scenario.registries, scenario.states)
    store = EntityStore()
    store.replace(scenario.snapshot())  # the auto-entities list shows only with members
    return Rig(model, digest, width, scenario.registries, store)


DOOR_WRAPPER = "views[0].sections[1].cards[8]"  # the synthetic conditional; its door starts off


def _direct(
    model: Dashboard, width: float, hidden: frozenset[str] = frozenset({DOOR_WRAPPER})
) -> dict[str, Rect]:
    """The rectangles place_sections and place_cards give when called directly. `hidden` holds
    section cards that take no cell (the synthetic conditional, its door being off)."""
    view = model.views[0]

    scenario = read_scenario(SCENARIO)
    store = EntityStore()
    store.replace(scenario.snapshot())

    def drawn_of(node: CardNode) -> CardNode:
        """What is drawn for a section card: an auto-entities wrapper draws its live child."""
        drawn = resolve_drawn(node)[0]
        child = live_child(drawn, scenario.registries, store) if is_live(drawn) else None
        return child if child is not None else drawn

    def height(node: Any, w: float) -> float:
        drawn = drawn_of(node)
        if drawn.type == "entities":  # as tall as its drawn rows (the scenario's one card)
            rows = build_rows(
                drawn.fields.get("entities"), store, scenario.registries, TOKENS,
                EvalContext(width, None),
            )
            return rows_height(drawn.fields.get("title"), [row.kind for row in rows])
        return content_height(drawn, w, None)

    def section_height(sec: Any, w: float) -> float:
        placed = place_cards(sec, w, height, lambda n: n.path not in hidden)
        return max((p.y + p.height for p in placed), default=0.0)

    header = BADGES_HEIGHT if view.badges else 0.0  # every badge of the fixtures shows
    grid = place_sections(width, view, section_height, lambda _s: True, header_height=header)
    out: dict[str, Rect] = {}
    if view.badges:
        out[f"{view.node_path}.badges"] = Rect(0.0, 0.0, width, header)
    for placed in grid.sections:
        section = next(s for s in view.sections if s.path == placed.path)
        for p in place_cards(section, placed.width, height, lambda n: n.path not in hidden):
            node = next(c for c in section.cards if c.path == p.path)
            drawn = drawn_of(node)
            out[drawn.path] = rect = Rect(
                round(placed.x + p.x, 2), round(placed.y + p.y, 2), p.width, p.height
            )
            if drawn.type in CONTAINER_TYPES:  # every child at its absolute rectangle
                spot = Placement(drawn.path, rect.x, rect.y, rect.width, rect.height, 0, 0, 1, None)
                for child in place_descendants(drawn, spot, height):
                    out[child.path] = Rect(child.x, child.y, child.width, child.height)
    return out


def test_rects_equal_direct_geometry_at_three_columns() -> None:
    rig = _scenario_rig(1000.0)
    layout = place_sections(1000.0, rig.model.views[0], lambda _s, _w: 0.0, lambda _s: True)
    assert layout.layout.columns == 3
    shown = {v.path: v.rect for v in rig.full.views if v.visible}
    assert shown == _direct(rig.model, 1000.0)
    assert shown


def test_viewport_change_moves_only_affected_cards() -> None:
    rig = _scenario_rig(1000.0)
    before = rig.rects()
    rig.presenter.set_viewport(1000.0)  # same width: nothing to do
    assert rig.moved() == set()
    rig.presenter.set_viewport(1300.0)
    moved = rig.moved()
    after = rig.rects()
    assert moved == {p for p in before if before[p] != after[p]}
    assert moved
    assert after == {**before, **_direct(rig.model, 1300.0)}


def _sectioned(extra: list[dict[str, Any]]) -> tuple[Dashboard, str]:
    other = {"type": "grid", "cards": [{"type": "tile", "entity": "light.z"}]}
    first = {"type": "grid", "cards": [
        {"type": "tile", "entity": "light.a"},
        {"type": "markdown", "content": "x"},
        *extra,
    ]}
    raw = {"views": [{"type": "sections", "max_columns": 2, "sections": [first, other]}]}
    return _import(raw, Registries(), {})


def test_measured_height_moves_only_cards_below_in_the_section() -> None:
    model, digest = _sectioned([{"type": "tile", "entity": "light.b"}])
    rig = Rig(model, digest, 1000.0, Registries())
    tile_a, md, tile_b = (c.path for c in model.views[0].sections[0].cards)
    other = model.views[0].sections[1].cards[0].path
    width = rig.rects()[md].width
    before = rig.rects()
    rig.presenter.report_height(md, width, 56.5)  # 0.5 px from the height in use
    assert rig.moved() == set()
    rig.presenter.report_height(md, width, 76.0)  # 20 px taller
    assert rig.moved() == {md, tile_b}
    after = rig.rects()
    assert after[md].height == 76.0
    assert after[tile_b].y == before[tile_b].y + 20.0
    assert after[tile_a] == before[tile_a]
    assert after[other] == before[other]
    rig.presenter.report_height(md, width, 76.4)  # under 1 px from the stored height
    assert rig.moved() == set()


def test_relayout_runs_once_for_a_batch() -> None:
    model, digest = _sectioned([{"type": "tile", "entity": "light.b"}])
    rig = Rig(model, digest, 1000.0, Registries())
    md = model.views[0].sections[0].cards[1].path
    width = rig.rects()[md].width
    rig.updates.clear()
    rig.presenter.report_height(md, width, 100.0)
    rig.presenter.report_height(md, width, 120.0)
    rig.presenter.set_viewport(900.0)
    assert rig.presenter.relayout() is True
    assert len(rig.updates) == 1
    assert rig.presenter.relayout() is False


def test_hidden_and_disabled_cards_take_no_cell() -> None:
    model, digest = _sectioned([{"type": "tile", "entity": "light.b", "disabled": True}])
    rig = Rig(model, digest, 1000.0, Registries())
    disabled = model.views[0].sections[0].cards[2]
    view = next(v for v in rig.full.views if v.path == disabled.path)
    assert not view.visible
    assert disabled.path not in _direct(model, 1000.0)
    assert {v.path: v.rect for v in rig.full.views if v.visible} == _direct(model, 1000.0)


def test_scale_two_halves_the_logical_width() -> None:
    from hapanel.engine.config import logical_width

    assert logical_width(1920.0, 2.0) == 960.0
    physical = _scenario_rig(logical_width(1920.0, 2.0))
    assert {v.path: v.rect for v in physical.full.views if v.visible} == _direct(
        physical.model, 960.0
    )


def test_runtime_viewport_message_places_at_the_scaled_width(tmp_path: Path) -> None:
    import threading

    from hapanel.engine.config import Config
    from hapanel.engine.layer import Content
    from hapanel.engine.present.frame import UiFrame
    from hapanel.engine.runtime import PanelRuntime, Viewport
    from hapanel.engine.switches import Switches

    class Sink:
        def __init__(self) -> None:
            self.frames: list[UiFrame] = []
            self.changed = threading.Condition()

        def on_frame(self, frame: UiFrame) -> None:
            with self.changed:
                self.frames.append(frame)
                self.changed.notify_all()

        def wait(self, predicate: Any) -> bool:
            with self.changed:
                return self.changed.wait_for(lambda: predicate(list(self.frames)), 10.0)

    sink = Sink()
    switches = Switches(readonly=True, actions_off=True, bridge_off=True, media_off=True,
                        ha_url=None, fake=SCENARIO)
    runtime = PanelRuntime(Config(display_scale=2.0), switches, tmp_path / "state", sink)
    try:
        runtime.start()
        assert sink.wait(lambda fs: any(f.layer.content is Content.FULL and f.views for f in fs))
        assert runtime.ui_input(Viewport(0.0, 0.0))  # unusable: ignored
        assert runtime.ui_input(Viewport(2000.0, 800.0))  # 1000 logical at scale 2.0
        assert sink.wait(
            lambda fs: any(n == "rect" for f in fs for d in f.cards for n, _v in d.changes)
        )
    finally:
        runtime.stop()
    rects: dict[str, Rect] = {}
    for frame in sink.frames:
        for view in frame.views:
            rects[view.path] = view.rect
        for delta in frame.cards:
            for name, value in delta.changes:
                if name == "rect":
                    rects[delta.path] = value
    scenario = read_scenario(SCENARIO)
    model, _digest = _import(scenario.dashboard, scenario.registries, scenario.states)
    expected = _direct(model, 1000.0)
    assert {p: r for p, r in rects.items() if p in expected} == expected


def test_relayout_failure_keeps_rects_consistent(monkeypatch: pytest.MonkeyPatch) -> None:
    from hapanel.engine.present import presenter as presenter_module

    rig = _scenario_rig(1000.0)
    before = rig.rects()
    real = presenter_module.tile_view
    armed = [True]

    def failing(*args: Any, **kwargs: Any) -> Any:
        if armed[0]:
            armed[0] = False
            raise RuntimeError("view fault")
        return real(*args, **kwargs)

    monkeypatch.setattr(presenter_module, "tile_view", failing)
    rig.presenter.set_viewport(1300.0)  # a new column count: cards move
    with pytest.raises(RuntimeError):
        rig.presenter.relayout()
    assert rig.updates == []
    assert rig.presenter.relayout() is True  # the failed pass left the work pending
    after = rig.rects()
    assert after != before
    assert after == {**before, **_direct(rig.model, 1300.0)}


# --- visibility closes and reopens gaps (E12) -----------------------------------------------------

SWITCH = "input_boolean.switch"
SWITCH_ON = {"condition": "state", "entity": SWITCH, "state": "on"}


def _switch_store(state: str = "on") -> EntityStore:
    store = EntityStore()
    store.replace({SWITCH: {"s": state, "a": {}, "lc": 1.0, "lu": 1.0, "c": "x"}})
    return store


def _flip(rig: Rig, state: str) -> None:
    rig.updates.clear()
    rig.presenter.on_changes(
        rig.store.apply({"c": {SWITCH: {"+": {"s": state, "lu": 2.0}}}})
    )


def _tiles(*ids: str, visibility: list[Any] | None = None) -> list[dict[str, Any]]:
    extra: dict[str, Any] = {"visibility": visibility} if visibility else {}
    return [{"type": "tile", "entity": f"light.{i}", **extra} for i in ids]


def test_following_cards_and_sections_close_the_gap_and_reopen_it() -> None:
    first = {"type": "grid", "cards": [
        {"type": "tile", "entity": "light.a", "visibility": [SWITCH_ON]},
        *_tiles("b", "c"),
    ]}
    second = {"type": "grid", "cards": _tiles("d")}
    raw = {"views": [{"type": "sections", "max_columns": 2, "sections": [first, second]}]}
    model, digest = _import(raw, Registries(), {})
    rig = Rig(model, digest, 1000.0, Registries(), _switch_store())
    a, b, c = (f"views[0].sections[0].cards[{i}]" for i in range(3))
    d = "views[0].sections[1].cards[0]"
    before = rig.rects()
    _flip(rig, "off")
    after = rig.rects()
    assert after[b] == before[a] and after[c] == before[b] and after[d] == before[d]
    assert after[a] == NO_RECT
    _flip(rig, "on")
    assert rig.rects() == before


def test_a_section_hidden_by_its_own_conditions_closes_the_gap_and_reopens_it() -> None:
    first = {"type": "grid", "visibility": [SWITCH_ON], "cards": _tiles("a")}
    second = {"type": "grid", "cards": _tiles("b")}
    raw = {"views": [{"type": "sections", "max_columns": 2, "sections": [first, second]}]}
    model, digest = _import(raw, Registries(), {})
    rig = Rig(model, digest, 1000.0, Registries(), _switch_store())
    a, b = "views[0].sections[0].cards[0]", "views[0].sections[1].cards[0]"
    before = rig.rects()
    assert before[b].x > before[a].x
    _flip(rig, "off")
    assert rig.rects()[b] != before[b] and rig.rects()[b].x < before[b].x
    assert rig.rects()[a] == NO_RECT
    assert {d.path: dict(d.changes) for u in rig.updates for d in u.deltas}[a]["visible"] is False
    _flip(rig, "on")
    assert rig.rects() == before


def test_a_section_with_all_cards_hidden_takes_no_cell() -> None:
    first = {"type": "grid", "cards": _tiles("a", "b", visibility=[SWITCH_ON])}
    empty = {"type": "grid", "cards": []}
    last = {"type": "grid", "cards": _tiles("c")}
    raw = {"views": [{"type": "sections", "max_columns": 3, "sections": [first, empty, last]}]}
    model, digest = _import(raw, Registries(), {})
    c = "views[0].sections[2].cards[0]"
    shown = Rig(model, digest, 1500.0, Registries(), _switch_store())
    assert shown.rects()[c].x > 0
    hidden = Rig(model, digest, 1500.0, Registries(), _switch_store("off"))
    for card in ("views[0].sections[0].cards[0]", "views[0].sections[0].cards[1]"):
        view = next(v for v in hidden.full.views if v.path == card)
        assert not view.visible and view.rect.width == 0.0
    # The empty section is not hidden by that rule, so it keeps the first cell.
    assert 0 < hidden.rects()[c].x < shown.rects()[c].x


def test_a_disabled_card_does_not_keep_a_section_shown() -> None:
    # hui-card hides a disabled card, so a section of one disabled card and one card hidden by
    # its condition is hidden (hui-section.ts) and takes no cell.
    first = {"type": "grid", "cards": [
        {"type": "tile", "entity": "light.a", "disabled": True},
        {"type": "tile", "entity": "light.b", "visibility": [SWITCH_ON]},
    ]}
    last = {"type": "grid", "cards": _tiles("c")}
    raw = {"views": [{"type": "sections", "max_columns": 2, "sections": [first, last]}]}
    model, digest = _import(raw, Registries(), {})
    c = "views[0].sections[1].cards[0]"
    shown = Rig(model, digest, 1000.0, Registries(), _switch_store())
    hidden = Rig(model, digest, 1000.0, Registries(), _switch_store("off"))
    assert shown.rects()[c].x > hidden.rects()[c].x


def test_a_viewport_change_flips_a_screen_condition() -> None:
    wide = {"condition": "screen", "media_query": "(min-width: 800px)"}
    section = {"type": "grid", "cards": [
        {"type": "tile", "entity": "light.a", "visibility": [wide]}, *_tiles("b")]}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [section]}]}
    model, digest = _import(raw, Registries(), {})
    rig = Rig(model, digest, 1000.0, Registries())
    a, b = "views[0].sections[0].cards[0]", "views[0].sections[0].cards[1]"
    old = rig.rects()
    assert next(v for v in rig.full.views if v.path == a).visible
    rig.presenter.set_viewport(700.0)
    assert rig.moved() == {a, b}
    deltas = {d.path: dict(d.changes) for u in rig.updates for d in u.deltas}
    assert deltas[a]["visible"] is False
    assert rig.presenter.relayout() is False
    rig.presenter.set_viewport(1000.0)
    assert rig.moved() == {a, b}
    assert rig.rects()[a] == old[a] and rig.rects()[b] == old[b]


@pytest.mark.parametrize("condition", [
    {"condition": 5, "entity": "light.a", "state": "on"},
    {"condition": "state", "entity": "light.a", "attribute": 5, "state": "on"},
    "not a map",
])
def test_a_section_with_a_malformed_condition_stays_visible(condition: Any) -> None:
    raw = {"views": [{"type": "sections", "sections": [{
        "type": "grid",
        "visibility": [condition],
        "cards": [{"type": "tile", "entity": "light.a"}],
    }]}]}
    model, digest = _import(raw, Registries(), {})
    assert any(p.startswith("views[0].sections[0].visibility[0]") for p in model.side_table)
    rig = Rig(model, digest, 1000.0, Registries())
    assert [v.visible for v in rig.full.views] == [True]


# --- a conditional card's child takes the wrapper's cell (M3.4 part 2) ---------------------------

GATE = "binary_sensor.gate"


WRAPPER = {"type": "conditional", "card": {"type": "tile", "entity": "light.b"},
           "conditions": [{"condition": "state", "entity": GATE, "state": "on"}]}


def _conditional_rig(sections: list[list[dict[str, Any]]], gate: str) -> Rig:
    raw = {"views": [{"type": "sections", "max_columns": 1,
                      "sections": [{"type": "grid", "cards": cards} for cards in sections]}]}
    model, digest = _import(raw, Registries(), {})
    store = EntityStore()
    store.replace({GATE: {"s": gate, "a": {}, "lc": 1.0, "lu": 1.0, "c": "x"},
                   "binary_sensor.gate2": {"s": "off", "a": {}, "lc": 1.0, "lu": 1.0, "c": "x"}})
    return Rig(model, digest, 1000.0, Registries(), store)


def _gate(rig: Rig, state: str) -> None:
    rig.updates.clear()
    changes = rig.store.apply({"c": {GATE: {"+": {"s": state, "lu": 2.0}}}})
    rig.presenter.on_changes(changes)


def test_the_following_card_closes_and_reopens_the_gap_around_a_conditional() -> None:
    tile = {"type": "tile", "entity": "light.a"}
    rig = _conditional_rig([[tile, WRAPPER, {"type": "tile", "entity": "light.c"}]], "off")
    first, wrapper, last = (c.path for c in rig.model.views[0].sections[0].cards)
    child = wrapper + ".card"
    closed = rig.rects()
    assert closed[child] == NO_RECT
    _gate(rig, "on")
    opened = rig.rects()
    assert opened[child] != NO_RECT and opened[child].height > 0
    assert opened[last] != closed[last]  # the card after it opened a gap
    assert opened[first] == closed[first]
    _gate(rig, "off")
    assert rig.rects()[last] == closed[last]  # and closed it again


def test_a_section_holding_only_a_false_conditional_takes_no_cell() -> None:
    other = {"type": "tile", "entity": "light.z"}
    rig = _conditional_rig([[WRAPPER], [other]], "off")
    only, second = rig.model.views[0].sections
    assert only.path in rig.presenter._hidden
    solo = _conditional_rig([[other]], "off")
    assert rig.rects()[second.cards[0].path] == next(iter(solo.rects().values()))
    child = only.cards[0].path + ".card"
    _gate(rig, "on")
    assert rig.rects()[child] != NO_RECT
    assert rig.rects()[second.cards[0].path] != next(iter(solo.rects().values()))


def test_report_height_on_the_child_path_moves_the_cards_below() -> None:
    wrapper = {"type": "conditional", "card": {"type": "markdown", "content": "x"},
               "conditions": [{"condition": "state", "entity": GATE, "state": "on"}]}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [{"type": "grid",
        "cards": [wrapper, {"type": "tile", "entity": "light.c"}]}]}]}
    model, digest = _import(raw, Registries(), {})
    store = EntityStore()
    store.replace({GATE: {"s": "on", "a": {}, "lc": 1.0, "lu": 1.0, "c": "x"}})
    rig = Rig(model, digest, 1000.0, Registries(), store)
    cards = model.views[0].sections[0].cards
    child, below = cards[0].path + ".card", cards[1].path
    assert rig.presenter.tree.paths == (child, below)
    width = rig.rects()[child].width
    before = rig.rects()
    rig.presenter.report_height(cards[0].path, width, 200.0)  # the wrapper has no height
    assert rig.moved() == set()
    rig.presenter.report_height(child, width, before[child].height + 20.0)
    assert rig.moved() == {child, below}
    after = rig.rects()
    assert after[child].height == before[child].height + 20.0
    assert after[below].y == before[below].y + 20.0


# --- the view badges row shifts the sections (M3.4 part 2) -----------------------------------

BADGE_ROW = "views[0].badges"


def _badged(badges: list[Any]) -> tuple[Dashboard, str]:
    first = {"type": "grid", "cards": _tiles("a", "b")}
    second = {"type": "grid", "cards": _tiles("c")}
    raw = {"views": [{"type": "sections", "max_columns": 2, "badges": badges,
                      "sections": [first, second]}]}
    return _import(raw, Registries(), {})


def _tile_rects(rig: Rig) -> dict[str, Rect]:
    return {p: r for p, r in rig.rects().items() if p != BADGE_ROW}


def test_all_sections_shift_by_the_header_height_and_the_row_spans_the_viewport() -> None:
    plain, plain_digest = _badged([])
    badged, badged_digest = _badged([{"type": "entity", "entity": "light.a"}])
    base = Rig(plain, plain_digest, 1000.0, Registries(), _switch_store())
    shifted = Rig(badged, badged_digest, 1000.0, Registries(), _switch_store())
    before, after = _tile_rects(base), _tile_rects(shifted)
    assert after.keys() == before.keys() and before
    for path, rect in before.items():
        moved = Rect(rect.x, round(rect.y + BADGES_HEIGHT, 2), rect.width, rect.height)
        assert after[path] == moved
    assert shifted.rects()[BADGE_ROW] == Rect(0.0, 0.0, 1000.0, BADGES_HEIGHT)
    assert BADGE_ROW not in base.rects()


def test_a_view_without_badges_keeps_the_rectangles_it_had() -> None:
    plain, digest = _badged([])
    rig = Rig(plain, digest, 1000.0, Registries(), _switch_store())
    assert rig.rects() == _direct(plain, 1000.0)
    first = rig.rects()["views[0].sections[0].cards[0]"]
    assert first.y == place_sections(
        1000.0, plain.views[0], lambda _s, _w: 0.0, lambda _s: True
    ).layout.row_gap


def test_hiding_the_last_badge_closes_the_space_and_showing_it_reopens_it() -> None:
    model, digest = _badged([{"type": "entity", "entity": "light.a", "visibility": [SWITCH_ON]}])
    rig = Rig(model, digest, 1000.0, Registries(), _switch_store())
    tile = "views[0].sections[0].cards[0]"
    open_y = rig.rects()[tile].y
    assert rig.full.views[0].path == BADGE_ROW and rig.full.views[0].visible
    _flip(rig, "off")
    closed = {d.path: dict(d.changes) for u in rig.updates for d in u.deltas}
    assert closed[BADGE_ROW]["rect"] == Rect(0.0, 0.0, 1000.0, 0.0)
    assert closed[BADGE_ROW]["visible"] is False
    assert rig.rects()[tile].y == round(open_y - BADGES_HEIGHT, 2)
    _flip(rig, "on")
    assert rig.rects()[tile].y == open_y
    assert rig.rects()[BADGE_ROW] == Rect(0.0, 0.0, 1000.0, BADGES_HEIGHT)


def test_the_row_follows_the_viewport_width() -> None:
    model, digest = _badged([{"type": "entity", "entity": "light.a"}])
    rig = Rig(model, digest, 1000.0, Registries(), _switch_store())
    rig.presenter.set_viewport(1300.0)
    assert BADGE_ROW in rig.moved()
    assert rig.rects()[BADGE_ROW].width == 1300.0


def test_a_measured_height_report_for_the_row_is_ignored() -> None:
    model, digest = _badged([{"type": "entity", "entity": "light.a"}])
    rig = Rig(model, digest, 1000.0, Registries(), _switch_store())
    rig.presenter.report_height(BADGE_ROW, 1000.0, 300.0)
    assert rig.moved() == set()
    assert rig.rects()[BADGE_ROW].height == BADGES_HEIGHT


# --- an entities card follows its drawn rows (M3.4 part 2) ---------------------------------------

ROW_GATE = {"condition": "state", "entity": GATE, "state": "on"}
GATE2 = "binary_sensor.gate2"
ROW_GATE_2 = {"condition": "state", "entity": GATE2, "state": "on"}
ENTITIES_CARD = "views[0].sections[0].cards[0]"
BELOW_IN_SECTION = "views[0].sections[0].cards[1]"
SECOND_SECTION_CARD = "views[0].sections[1].cards[0]"


def _rows_rig(gate: str) -> Rig:
    entities = {
        "type": "entities",
        "title": "Rows",
        "entities": [
            "light.a",
            {"type": "conditional", "conditions": [ROW_GATE], "row": {"entity": "light.b"}},
            {"type": "divider"},
        ],
        "grid_options": {"columns": "full"},
    }
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [entities, {"type": "tile", "entity": "light.c"}]},
        {"type": "grid", "cards": [{"type": "tile", "entity": "light.d"}]},
    ]}]}
    model, digest = _import(raw, Registries(), {})
    store = EntityStore()
    store.replace({GATE: {"s": gate, "a": {}, "lc": 1.0, "lu": 1.0, "c": "x"}})
    return Rig(model, digest, 1000.0, Registries(), store)


def test_a_conditional_row_flip_moves_only_the_cards_and_sections_below() -> None:
    from hapanel.engine.layout import ENTITIES_ROW_HEIGHT

    rig = _rows_rig("off")
    closed = rig.rects()
    _gate(rig, "on")
    opened = rig.rects()
    assert opened[ENTITIES_CARD].height == closed[ENTITIES_CARD].height + ENTITIES_ROW_HEIGHT
    assert opened[ENTITIES_CARD].y == closed[ENTITIES_CARD].y
    for below in (BELOW_IN_SECTION, SECOND_SECTION_CARD):
        assert opened[below].y == round(closed[below].y + ENTITIES_ROW_HEIGHT, 2)
        assert opened[below].height == closed[below].height
    moved = {
        d.path for u in rig.updates for d in u.deltas if any(n == "rect" for n, _ in d.changes)
    }
    assert moved == {ENTITIES_CARD, BELOW_IN_SECTION, SECOND_SECTION_CARD}
    # The flip is one update: the rows and the moved rectangles arrive together.
    assert len(rig.updates) == 1
    _gate(rig, "off")
    assert rig.rects() == closed


def test_no_flip_gives_no_rect_delta() -> None:
    rig = _rows_rig("off")
    rig.updates.clear()
    # The gate changes but still reads off, and a drawn row changes its state: items only.
    rig.presenter.on_changes(rig.store.apply({"c": {GATE: {"+": {"s": "off", "lu": 2.0}}}}))
    changes = rig.store.apply({"c": {"light.a": {"+": {"s": "on", "lu": 2.0}}}})
    rig.presenter.on_changes(changes)
    rect_deltas = [
        d.path for u in rig.updates for d in u.deltas if any(n == "rect" for n, _ in d.changes)
    ]
    assert rect_deltas == []
    assert rig.moved() == set()


def test_a_raise_restores_rectangles_hidden_set_and_row_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hapanel.engine.present import presenter as presenter_module

    rig = _rows_rig("off")
    before = rig.rects()
    old = (rig.presenter._rects, rig.presenter._hidden, rig.presenter._kinds)
    real = presenter_module.entities_view
    armed = [True]

    def failing(*args: Any, **kwargs: Any) -> Any:
        if armed[0]:
            armed[0] = False
            raise RuntimeError("view fault")
        return real(*args, **kwargs)

    monkeypatch.setattr(presenter_module, "entities_view", failing)
    rig.updates.clear()
    changes = rig.store.apply({"c": {GATE: {"+": {"s": "on", "lu": 2.0}}}})
    with pytest.raises(RuntimeError):
        rig.presenter.on_changes(changes)
    assert rig.updates == []
    assert (rig.presenter._rects, rig.presenter._hidden, rig.presenter._kinds) == old
    assert rig.rects() == before
    # The next pass sees the row again and places everything once.
    rig.presenter.on_model(rig.model, rig.full.model_hash)
    assert rig.rects()[ENTITIES_CARD].height > before[ENTITIES_CARD].height
    assert rig.rects()[SECOND_SECTION_CARD].y > before[SECOND_SECTION_CARD].y


def test_a_measured_height_report_for_an_entities_card_is_ignored() -> None:
    rig = _rows_rig("off")
    before = rig.rects()
    rig.updates.clear()
    rig.presenter.report_height(ENTITIES_CARD, 1000.0, before[ENTITIES_CARD].height + 90.0)
    rig.presenter.relayout()
    assert rig.rects() == before
    assert rig.updates == []


def test_an_entities_card_under_a_conditional_follows_its_rows() -> None:
    from hapanel.engine.layout import ENTITIES_ROW_HEIGHT
    from hapanel.engine.present.views import ENTITIES_TYPE

    wrapper = {
        "type": "conditional",
        "conditions": [{"condition": "state", "entity": GATE, "state": "on"}],
        "card": {
            "type": "entities",
            "title": "Kid",
            "entities": [
                "light.a",
                {"type": "conditional", "conditions": [ROW_GATE_2], "row": {"entity": "light.b"}},
            ],
        },
    }
    rig = _conditional_rig([[wrapper, {"type": "tile", "entity": "light.c"}]], "on")
    rig.updates.clear()
    rig.presenter.on_changes(
        rig.store.apply({"c": {GATE2: {"+": {"s": "on", "lu": 3.0}}}})
    )
    tree = rig.presenter.tree
    child = next(p for p, t in zip(tree.paths, tree.types, strict=True) if t == ENTITIES_TYPE)
    below = next(p for p in tree.paths if p != child)
    before = {v.path: v.rect for v in rig.full.views}
    after = rig.rects()
    assert after[child].height == before[child].height + ENTITIES_ROW_HEIGHT
    assert after[below].y == round(before[below].y + ENTITIES_ROW_HEIGHT, 2)


# --- containers: nested rectangles (M3.5 part 2) -----------------------------------------------

GOLDEN_FILE = Path(__file__).parent / "fixtures" / "geometry.golden.json"
NESTED_WIDTH = 493.5  # one column of a one-column view: 477.5 wide, the width of the golden cases


def _tool() -> Any:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "regen_geometry_golden", Path(__file__).parent.parent / "tools" / "regen_geometry_golden.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _golden() -> dict[str, Any]:
    import json

    nested: dict[str, Any] = json.loads(GOLDEN_FILE.read_text(encoding="ascii"))["nested"]
    return nested


def _one_card(
    config: dict[str, Any], registries: Registries, states: Any, store: EntityStore
) -> Rig:
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [config]}]}]}
    model, digest = _import(raw, registries, states)
    return Rig(model, digest, NESTED_WIDTH, registries, store)


def _assert_golden(rig: Rig, root: str, golden: dict[str, Any]) -> None:
    """The presenter's rectangles below `root` equal the golden ones, moved by the container's
    own origin (the goldens are relative to a container at 0, 0), within a hundredth."""
    box = next(v for v in rig.full.views if v.path == root)
    assert box.rect.width == pytest.approx(golden["width"], abs=0.01)
    assert box.rect.height == pytest.approx(golden["height"], abs=0.01)
    shown = [
        v for v in rig.full.views if v.path.startswith(f"{root}.") and v.visible
    ]  # tree order is document order, as in the golden list
    assert len(shown) == len(golden["children"])
    for view, want in zip(shown, golden["children"], strict=True):
        assert view.rect.x == pytest.approx(box.rect.x + want["x"], abs=0.01), view.path
        assert view.rect.y == pytest.approx(box.rect.y + want["y"], abs=0.01), view.path
        assert view.rect.width == pytest.approx(want["width"], abs=0.01), view.path
        assert view.rect.height == pytest.approx(want["height"], abs=0.01), view.path


@pytest.mark.parametrize(
    "name", ["grid_clock_weather", "two_deep_stack", "hidden_child_closes_gap"]
)
def test_built_nested_rectangles_equal_the_golden_through_the_presenter(name: str) -> None:
    import copy

    config, _width, hidden = _tool().BUILT[name]
    config = copy.deepcopy(config)
    for index in hidden:  # hidden by a condition: the switch below is off
        config["cards"][index]["visibility"] = [SWITCH_ON]
    rig = _one_card(config, Registries(), {}, _switch_store("off"))
    _assert_golden(rig, "views[0].sections[0].cards[0]", _golden()[name])


def _raw_card(node: Any, kind: str, columns: int | None = None) -> dict[str, Any] | None:
    """The first card config of the scenario's raw dashboard with this type (and columns)."""
    if isinstance(node, dict):
        if node.get("type") == kind and (columns is None or node.get("columns") == columns):
            return node
        node = list(node.values())
    if isinstance(node, list):
        for item in node:
            found = _raw_card(item, kind, columns)
            if found is not None:
                return found
    return None


@pytest.mark.parametrize(
    ("name", "kind", "columns"),
    [
        ("scenario_horizontal_stack", "horizontal-stack", None),
        ("scenario_vertical_stack", "vertical-stack", None),
        ("scenario_vertical_stack_in_card", "custom:vertical-stack-in-card", None),
        ("scenario_grid_two_columns_square", "grid", 2),
    ],
)
def test_scenario_nested_rectangles_equal_the_golden_through_the_presenter(
    name: str, kind: str, columns: int | None
) -> None:
    scenario = read_scenario(SCENARIO)
    config = _raw_card(scenario.dashboard, kind, columns)
    assert config is not None
    store = EntityStore()
    store.replace(scenario.snapshot())
    rig = _one_card(config, scenario.registries, scenario.states, store)
    _assert_golden(rig, "views[0].sections[0].cards[0]", _golden()[name])


def _nested_hidden_rig(state: str = "on") -> tuple[Rig, str, str, str, str]:
    """A vertical stack of three tiles whose middle one hides with its own entity (host = its own
    entity: the condition names no entity), then a tile after the stack."""
    own = {"condition": "state", "state": "on"}
    middle = {"type": "tile", "entity": SWITCH, "visibility": [own]}
    config = {"type": "vertical-stack", "cards": [*_tiles("a"), middle, *_tiles("c")]}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [config, *_tiles("after")]}]}]}
    model, digest = _import(raw, Registries(), {})
    rig = Rig(model, digest, 1000.0, Registries(), _switch_store(state))
    stack = "views[0].sections[0].cards[0]"
    return rig, stack, f"{stack}.cards[0]", f"{stack}.cards[1]", f"{stack}.cards[2]"


def test_a_hidden_nested_child_moves_its_siblings_and_the_cards_below_in_one_update() -> None:
    rig, stack, a, middle, c = _nested_hidden_rig()
    after = "views[0].sections[0].cards[1]"
    before = rig.rects()
    assert before[middle].height == 56.0 and before[c].y == before[middle].y + 64.0
    assert rig.presenter.index.paths_for(SWITCH) >= {middle}
    _flip(rig, "off")
    assert len(rig.updates) == 1 and rig.updates[0].tree is None  # one update
    changed = {d.path: dict(d.changes) for d in rig.updates[0].deltas}
    assert set(changed) == {stack, middle, c, after}
    assert changed[middle]["visible"] is False and changed[middle]["rect"] == NO_RECT
    now = rig.rects()
    assert now[c] == Rect(before[c].x, before[middle].y, before[c].width, 56.0)  # closed the gap
    assert now[a] == before[a]
    assert now[stack].height == before[stack].height - 64.0
    assert now[after].y == before[after].y - 64.0
    _flip(rig, "on")
    assert rig.rects() == before


def test_a_container_hidden_by_its_own_condition_takes_its_children_with_it() -> None:
    config = {"type": "vertical-stack", "visibility": [SWITCH_ON], "cards": _tiles("a", "b")}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [config, *_tiles("after")]}]}]}
    model, digest = _import(raw, Registries(), {})
    rig = Rig(model, digest, 1000.0, Registries(), _switch_store())
    stack = "views[0].sections[0].cards[0]"
    before = rig.rects()
    _flip(rig, "off")
    now = rig.rects()
    assert {now[stack], now[f"{stack}.cards[0]"], now[f"{stack}.cards[1]"]} == {NO_RECT}
    assert now["views[0].sections[0].cards[1]"].y == before[stack].y
    _flip(rig, "on")
    assert rig.rects() == before


def test_a_disabled_nested_child_takes_no_cell() -> None:
    config = {"type": "vertical-stack", "cards": [
        {"type": "tile", "entity": "light.a", "disabled": True}, *_tiles("b")]}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [config]}]}]}
    model, digest = _import(raw, Registries(), {})
    rig = Rig(model, digest, 1000.0, Registries())
    stack = "views[0].sections[0].cards[0]"
    first = next(v for v in rig.full.views if v.path == f"{stack}.cards[0]")
    second = next(v for v in rig.full.views if v.path == f"{stack}.cards[1]")
    assert not first.visible and first.rect == NO_RECT
    assert second.visible and second.rect.y == rig.rects()[stack].y
    assert rig.rects()[stack].height == 56.0


def test_a_viewport_change_moves_the_nested_children_with_their_container() -> None:
    config = {"type": "horizontal-stack", "cards": _tiles("a", "b")}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [config]}]}]}
    model, digest = _import(raw, Registries(), {})
    rig = Rig(model, digest, 1000.0, Registries())
    stack = "views[0].sections[0].cards[0]"
    first, second = f"{stack}.cards[0]", f"{stack}.cards[1]"
    before = rig.rects()
    rig.presenter.set_viewport(400.0)
    assert rig.moved() == {stack, first, second}
    now = rig.rects()
    assert now[stack].width == 384.0
    assert now[first].width == now[second].width == (now[stack].width - 8.0) / 2
    assert now[second].x == now[first].x + now[first].width + 8.0
    rig.presenter.set_viewport(1000.0)
    assert rig.moved() == {stack, first, second}
    assert rig.rects() == before


def _md_height(width: float, chars: int) -> float:
    """A fake GUI's `implicitHeight` for a markdown card: 20 px lines plus 40 px padding."""
    per_line = max(1, int(width // 8))
    lines = -(-chars // per_line)
    return 40.0 + 20.0 * lines  # one line is 60: above the 56 px track minimum


class _FakeGui:
    """Measures every markdown card and posts `MeasuredHeight` through the runtime's input."""

    def __init__(self, rig: Rig, paths: dict[str, int], tmp_path: Path) -> None:
        from hapanel.engine.config import Config
        from hapanel.engine.runtime import PanelRuntime
        from hapanel.engine.switches import Switches

        class _Sink:
            def on_frame(self, frame: Any) -> None:
                pass

        switches = Switches(readonly=True, actions_off=True, bridge_off=True, media_off=True,
                            ha_url=None, fake=SCENARIO)
        self.runtime = PanelRuntime(Config(), switches, tmp_path / "state", _Sink())
        self.runtime._presenter = rig.presenter
        self.rig = rig
        self.paths = paths

    def round(self) -> bool:
        """One GUI measurement pass; True when the engine sent any rectangle delta back."""
        from hapanel.engine.runtime import MeasuredHeight

        rects = self.rig.rects()
        start = len(self.rig.updates)  # rects() folds every update, so keep them
        for path, chars in self.paths.items():
            width = rects[path].width
            self.runtime._on_input(MeasuredHeight(path, width, _md_height(width, chars)))
        self.runtime._relayout()
        new = self.rig.updates[start:]
        return any(n == "rect" for u in new for d in u.deltas for n, _v in d.changes)

    def settle(self, limit: int = 6) -> int:
        for rounds in range(limit + 1):
            if not self.round():
                return rounds
        raise AssertionError("the height loop did not settle")


def _md_rig(chars: list[int]) -> tuple[Rig, dict[str, int]]:
    cards = [{"type": "markdown", "content": "x"} for _ in chars]
    raw = {"views": [{"type": "sections", "max_columns": 2, "sections": [
        {"type": "grid", "cards": [{"type": "tile", "entity": "light.a"}, *cards]},
        {"type": "grid", "cards": [{"type": "tile", "entity": "light.z"}]},
    ]}]}
    model, digest = _import(raw, Registries(), {})
    rig = Rig(model, digest, 1000.0, Registries())
    paths = {c.path: n for c, n in zip(model.views[0].sections[0].cards[1:], chars, strict=True)}
    return rig, paths


@pytest.mark.parametrize("viewport", [400.0, 700.0, 1000.0, 1600.0])
@pytest.mark.parametrize("chars", [[10], [400, 2500], [5000, 10, 900]])
def test_the_height_loop_settles_in_two_rounds(
    tmp_path: Path, viewport: float, chars: list[int]
) -> None:
    rig, paths = _md_rig(chars)
    gui = _FakeGui(rig, paths, tmp_path)
    rig.presenter.set_viewport(viewport)
    rig.presenter.relayout()
    assert gui.settle() <= 2
    rects = rig.rects()
    for path, count in paths.items():
        assert rects[path].height == _md_height(rects[path].width, count)
    assert gui.round() is False  # a repeat report emits nothing


def test_a_calendar_with_rows_auto_settles_through_the_measured_height_loop(
    tmp_path: Path,
) -> None:
    card = {"type": "calendar", "entities": ["calendar.home"],
            "grid_options": {"rows": "auto", "columns": "full"}}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [card]}]}]}
    model, digest = _import(raw, Registries(), {})
    path = model.views[0].sections[0].cards[0].path
    rig = Rig(model, digest, 1000.0, Registries())
    assert rig.rects()[path].height > 0  # the fallback until the GUI measures it
    gui = _FakeGui(rig, {path: 900}, tmp_path)
    assert gui.settle() <= 2
    assert rig.rects()[path].height == _md_height(rig.rects()[path].width, 900)
    assert gui.round() is False  # a repeat report emits nothing
    from hapanel.engine.present.presenter import MAX_MEASURED_HEIGHT

    width = rig.rects()[path].width
    rig.presenter.report_height(path, width, MAX_MEASURED_HEIGHT + 1.0)
    assert rig.moved() == set()  # above the cap: ignored, as for any auto-row card


def test_the_loop_settles_again_after_a_viewport_change(tmp_path: Path) -> None:
    rig, paths = _md_rig([3000, 700])
    gui = _FakeGui(rig, paths, tmp_path)
    assert gui.settle() <= 2
    widths = {rig.rects()[p].width for p in paths}
    rig.presenter.set_viewport(500.0)
    rig.presenter.relayout()
    assert {rig.rects()[p].width for p in paths} != widths  # the measured height changes with it
    assert gui.settle() <= 2
    for path, count in paths.items():
        assert rig.rects()[path].height == _md_height(rig.rects()[path].width, count)
    assert gui.round() is False


def test_a_height_above_the_cap_is_ignored() -> None:
    from hapanel.engine.present.presenter import MAX_MEASURED_HEIGHT

    model, digest = _sectioned([{"type": "tile", "entity": "light.b"}])
    rig = Rig(model, digest, 1000.0, Registries())
    md = model.views[0].sections[0].cards[1].path
    width = rig.rects()[md].width
    before = rig.rects()
    rig.presenter.report_height(md, width, MAX_MEASURED_HEIGHT + 1.0)
    rig.presenter.report_height(md, width, float("inf"))
    assert rig.moved() == set()
    assert rig.rects() == before
    rig.presenter.report_height(md, width, MAX_MEASURED_HEIGHT)  # the cap itself is allowed
    assert rig.moved()
    assert rig.rects()[md].height == MAX_MEASURED_HEIGHT


def test_two_reports_in_one_batch_give_one_relayout(tmp_path: Path) -> None:
    rig, paths = _md_rig([400, 2500])
    gui = _FakeGui(rig, paths, tmp_path)
    assert gui.round() is True
    assert len(rig.updates) == 1  # both cards, one update
    assert gui.round() is False


def test_an_auto_rows_camera_picture_is_sixteen_by_nine_and_a_numeric_row_count_is_kept() -> None:
    def raw(**options: Any) -> dict[str, Any]:
        card = {"type": "picture-entity", "entity": "camera.porch", "grid_options": options}
        return {"views": [{"type": "sections", "max_columns": 1, "sections": [
            {"type": "grid", "cards": [card]}]}]}

    model, digest = _import(raw(rows="auto", columns="full"), Registries(), {})
    node = model.views[0].sections[0].cards[0]
    assert content_height(node, 320.0, 999.0) == 180.0  # the measured height is ignored
    rig = Rig(model, digest, 1000.0, Registries())
    rect = rig.rects()[node.path]
    assert rect.height == pytest.approx(rect.width * 9 / 16, abs=0.01)
    numeric, digest = _import(raw(rows=4, columns="full"), Registries(), {})
    fixed = Rig(numeric, digest, 1000.0, Registries()).rects()[node.path]
    assert fixed.height == pytest.approx(4 * 56.0 + 3 * 2.0, abs=0.01)
    # an image entity is not a camera: it keeps the measured-or-fallback height
    other, _ = _import(
        {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
            {"type": "picture-entity", "entity": "image.photo"}]}]}]}, Registries(), {}
    )
    assert content_height(other.views[0].sections[0].cards[0], 320.0, None) == 56.0


def test_an_auto_rows_graph_is_a_fixed_height_and_follows_the_viewport() -> None:
    def raw(**options: Any) -> dict[str, Any]:
        card = {"type": "statistics-graph", "entities": ["sensor.a"], "grid_options": options}
        return {"views": [{"type": "sections", "max_columns": 1, "sections": [
            {"type": "grid", "cards": [card]}]}]}

    model, digest = _import(raw(rows="auto", columns="full"), Registries(), {})
    node = model.views[0].sections[0].cards[0]
    assert content_height(node, 320.0, 999.0) == GRAPH_HEIGHT  # the measured height is ignored
    rig = Rig(model, digest, 1000.0, Registries())
    wide = rig.rects()[node.path]
    assert wide.height == GRAPH_HEIGHT
    rig.presenter.set_viewport(500.0)
    assert node.path in rig.moved()
    assert rig.presenter.snapshot() is not None


def test_an_auto_rows_energy_card_is_a_fixed_height_and_follows_the_viewport() -> None:
    from hapanel.engine.layout import ENERGY_HEIGHT

    card = {"type": "energy-usage-graph", "grid_options": {"rows": "auto", "columns": "full"}}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [card]}]}]}
    model, digest = _import(raw, Registries(), {})
    node = model.views[0].sections[0].cards[0]
    assert content_height(node, 320.0, 999.0) == ENERGY_HEIGHT  # the measured height is ignored
    rig = Rig(model, digest, 1000.0, Registries())
    assert rig.rects()[node.path].height == ENERGY_HEIGHT
    rig.presenter.set_viewport(500.0)
    assert node.path in rig.moved()
