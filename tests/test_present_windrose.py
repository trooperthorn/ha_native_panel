"""The windrose card's view from the fetched history (M3.10, C56)."""

import math
from typing import Any

import pytest

from hapanel.engine.ha.history import HistoryPoint, HistorySeries, HistorySnapshot
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.layout import ROSE_BAR_HEIGHT, content_height
from hapanel.engine.present import presenter as presenter_module
from hapanel.engine.present import views as views_module
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.rose import MAX_ROSE_SAMPLES, beaufort_color, rose_geometry
from hapanel.engine.present.views import (
    Rect,
    WindroseView,
    windrose_view,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

TOKENS = ThemeTokens()
RECT = Rect(0.0, 0.0, 400.0, 300.0)
ROSE_PATH = "views[0].sections[0].cards[0]"
NOTES = {
    "", "No wind history", "Some wind history is missing", "Wind data not supported",
}


def _series(rows: list[tuple[float, str | None]], truncated: bool = False) -> HistorySeries:
    return HistorySeries(tuple(HistoryPoint(t, s) for t, s in rows), truncated)


# Directions N, E, E, S; the speed in force is class 2, 2, 4 and 0 (calm).
DIRECTION = _series([(10.0, "0"), (20.0, "90"), (30.0, "90"), (40.0, "180")])
SPEED = _series([(0.0, "2.0"), (25.0, "6"), (35.0, "0.1")])


def _snap(
    direction: HistorySeries = DIRECTION, speed: HistorySeries = SPEED, hours: int = 24
) -> HistorySnapshot:
    return HistorySnapshot({("sensor.dir", hours): direction, ("sensor.spd", hours): speed})


def _store(unit: str | None = "m/s", speed: str = "3") -> EntityStore:
    store = EntityStore()
    attrs: dict[str, Any] = {"friendly_name": "Wind"}
    if unit is not None:
        attrs["unit_of_measurement"] = unit
    store._set(EntityState("sensor.spd", speed, attrs))
    return store


def _node(**fields: Any) -> CardNode:
    return _nodes(_card(**fields))[0]


def _card(**fields: Any) -> dict[str, Any]:
    return {
        "type": "custom:windrose-card",
        "wind_direction_entity": {"entity": "sensor.dir"},
        "windspeed_entities": [{"entity": "sensor.spd"}],
        **fields,
    }


def _nodes(*cards: dict[str, Any]) -> list[CardNode]:
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": list(cards)}]}]}
    model, _digest = _import(raw, Registries(), {})
    return list(model.views[0].sections[0].cards)


def _view(
    snapshot: HistorySnapshot | None,
    store: EntityStore | None = None,
    rect: Rect = RECT,
    cache: dict[str, tuple[Any, ...]] | None = None,
    **fields: Any,
) -> WindroseView:
    return windrose_view(
        _node(**fields), rect, True, _store() if store is None else store, TOKENS, snapshot, cache
    )


# --- the view goldens -----------------------------------------------------------------------------


def test_bins_labels_and_legend_golden() -> None:
    view = _view(_snap())
    assert view.has_data and view.note == ""
    assert view.type == "windrose" and not view.interactive
    # N once at class 2, E at classes 2 and 4, S calm: three arcs and 25 percent calm.
    assert len(view.segments) == 3
    assert [s.color for s in view.segments] == [
        beaufort_color(2), beaufort_color(2), beaufort_color(4)
    ]
    assert [s.start for s in view.segments] == [-97.75, -7.75, -7.75]
    assert view.calm_text == "25%"
    assert [label.text for label in view.labels] == ["N", "E", "S", "W"]
    assert view.calm_color == beaufort_color(0) and view.calm_text_color == "#ffffff"
    (bar,) = view.speed_bars
    assert bar.name == "Wind" and bar.unit == "Beaufort" and len(bar.cells) == 13
    assert [c.label for c in bar.cells if c.percent] == ["4"]  # the only one wide enough
    assert view.rings and view.radius > view.hole > 0
    # The geometry is the engine's, inside the box under the card padding.
    assert view.segments == rose_geometry(
        views_module.bin_wind(
            [(10.0, "0"), (20.0, "90"), (30.0, "90"), (40.0, "180")],
            [(0.0, "2.0"), (25.0, "6"), (35.0, "0.1")], "m/s",
        ),  # type: ignore[arg-type]
        views_module.ChartBox(16.0, 16.0, 368.0, 268.0 - ROSE_BAR_HEIGHT),
    ).segments


def test_direction_compensation_turns_the_rose() -> None:
    plain = _view(_snap())
    turned = _view(
        _snap(), wind_direction_entity={"entity": "sensor.dir", "direction_compensation": 90}
    )
    assert [s.start for s in plain.segments] != [s.start for s in turned.segments]
    assert len(turned.segments) == 3


def test_every_coordinate_is_finite_and_inside_the_card() -> None:
    for rect in (RECT, Rect(0.0, 0.0, 30.0, 30.0), Rect(0.0, 0.0, 0.0, 0.0)):
        view = _view(_snap(), rect=rect)
        for seg in view.segments:
            edge = seg.radius + seg.width / 2
            assert all(math.isfinite(v) for v in (seg.cx, seg.cy, seg.radius, seg.width))
            assert 0.0 <= seg.cx - edge and seg.cx + edge <= rect.width + 1e-6
            assert 0.0 <= seg.cy - edge and seg.cy + edge <= rect.height + 1e-6


def test_a_tiny_card_has_no_rose_and_no_text_of_a_rose() -> None:
    view = _view(_snap(), rect=Rect(0.0, 0.0, 20.0, 20.0))
    assert not view.has_data and view.segments == () and view.speed_bars == ()
    assert view.calm_text == ""


def test_all_calm_is_a_rose_with_no_petal() -> None:
    view = _view(_snap(speed=_series([(0.0, "0")])))
    assert view.has_data and view.segments == () and len(view.speed_bars) == 1
    assert view.calm_text == "100%"


def test_speed_unit_is_read_from_the_speed_sensor() -> None:
    kmh = _view(_snap(), _store("km/h"))
    ms = _view(_snap(), _store("m/s"))
    assert kmh.segments != ms.segments  # 6 km/h is class 2, not class 4


def test_title_is_cleaned_plain_text() -> None:
    view = _view(_snap(), title="  Wind <b>rose</b>\x00 ")
    assert view.title.isprintable() and view.title.startswith("Wind <b>rose</b>")
    assert _view(_snap(), title=7).title == ""  # type: ignore[arg-type]


def test_title_makes_room_above_the_rose() -> None:
    plain = _view(_snap())
    titled = _view(_snap(), title="Wind")
    assert titled.cy > plain.cy - 1e-9 and titled.radius < plain.radius


# --- the notes ------------------------------------------------------------------------------------


def test_note_is_empty_while_the_history_is_unknown() -> None:
    for snapshot in (
        None,
        HistorySnapshot({}),
        HistorySnapshot({("sensor.dir", 24): DIRECTION}),  # the speed never answered
    ):
        view = _view(snapshot)
        assert view.note == "" and not view.has_data and view.segments == ()
        assert view.calm_text == "" and view.speed_bars == ()


def test_note_says_no_wind_history_when_known_empty() -> None:
    empty = _series([])
    assert _view(_snap(empty, empty)).note == "No wind history"
    gaps = _series([(10.0, None), (20.0, None)])
    assert _view(_snap(gaps, SPEED)).note == "No wind history"
    assert not _view(_snap(empty, empty)).has_data


def test_note_says_some_history_is_missing_when_truncated() -> None:
    view = _view(_snap(_series([(10.0, "0"), (20.0, "90")], truncated=True)))
    assert view.note == "Some wind history is missing"
    assert view.has_data  # the rose of what was kept is still drawn


def test_note_says_some_history_is_missing_when_capped() -> None:
    rows = [(float(i), "90") for i in range(MAX_ROSE_SAMPLES + 5)]
    view = _view(_snap(_series(rows), _series([(0.0, "3")])))
    assert view.note == "Some wind history is missing" and view.has_data


def test_note_says_some_history_is_missing_when_the_period_is_cut() -> None:
    # A 30 day card is fetched for the 168 h bound: the rose of one week says so.
    snap = _snap(hours=168)
    cut = _view(snap, data_period={"period_back": "-30d"})
    assert cut.note == "Some wind history is missing" and cut.has_data
    assert _view(snap, data_period={"period_back": "-7d"}).note == ""
    empty = _series([])
    assert _view(_snap(empty, empty, hours=168), data_period={"period_back": "-30d"}).note == (
        "Some wind history is missing"
    )  # a bound never turns into "no history"


def test_a_huge_direction_compensation_is_ignored() -> None:
    view = _view(_snap(), wind_direction_entity={
        "entity": "sensor.dir", "direction_compensation": 10**400})
    assert view.has_data and view == _view(_snap())


def test_note_says_not_supported_for_an_unusable_unit() -> None:
    for store in (_store("parsecs"), _store(None), EntityStore()):
        view = _view(_snap(), store)
        assert view.note == "Wind data not supported"
        assert not view.has_data and view.segments == ()


def test_note_says_not_supported_for_an_attribute_entity() -> None:
    direction = _view(_snap(), wind_direction_entity={"entity": "sensor.dir", "attribute": "a"})
    speed = _view(_snap(), windspeed_entities=[{"entity": "sensor.spd", "attribute": "w"}])
    assert direction.note == "Wind data not supported"
    assert speed.note == "Wind data not supported"
    assert _view(None, wind_direction_entity={"entity": "sensor.dir", "attribute": "a"}).note == (
        "Wind data not supported"
    )  # a config problem does not wait for the history


def test_a_note_is_always_a_fixed_word() -> None:
    hostile = _series([(1.0, "<b>x</b>"), (2.0, "9" * 300)])
    for snapshot in (None, _snap(hostile, hostile), _snap(hostile, SPEED)):
        assert _view(snapshot).note in NOTES


# --- the presenter --------------------------------------------------------------------------------


class _Rig:
    def __init__(self, unit: str | None = "m/s") -> None:
        self.updates: list[PresenterUpdate] = []
        self.store = _store(unit)
        self.store._set(EntityState("sensor.dir", "180", {}))
        cards = [
            _card(grid_options={"rows": 4, "columns": "full"}),
            {"type": "tile", "entity": "sensor.spd"},
            {"type": "vertical-stack", "cards": [_card(title="Stacked")]},
        ]
        raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
            {"type": "grid", "cards": cards}]}]}
        model, digest = _import(raw, Registries(), {})
        self.presenter = Presenter(
            self.store, Registries(), TOKENS, 1000.0, self.updates.append, time_zone="UTC"
        )
        self.presenter.on_model(model, digest)
        self.updates.clear()

    def paths(self) -> list[str]:
        out = [d.path for u in self.updates for d in u.deltas]
        self.updates.clear()
        return out


def rose_paths(rig: _Rig) -> list[str]:
    """The delta paths of windrose cards (the tile on the wind sensor changes by itself)."""
    return [p for p in rig.paths() if p != "views[0].sections[0].cards[1]"]


def _count_bins(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    calls: list[int] = []
    real = views_module.bin_wind

    def spy(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(views_module, "bin_wind", spy)
    return calls


def test_a_windrose_card_is_drawn_not_a_placeholder() -> None:
    rig = _Rig()
    snap = rig.presenter.snapshot()
    assert snap is not None and snap.tree is not None
    assert snap.tree.types[0] == "windrose"
    view = snap.views[0]
    assert isinstance(view, WindroseView) and not view.has_data and view.note == ""


def test_set_history_touches_only_windrose_paths_and_the_stacked_one() -> None:
    rig = _Rig()
    assert rig.presenter.set_history(_snap()) is True
    paths = rig.paths()
    assert ROSE_PATH in paths
    assert "views[0].sections[0].cards[1]" not in paths  # the tile
    snap = rig.presenter.snapshot()
    assert snap is not None
    roses = [v for v in snap.views if isinstance(v, WindroseView)]
    assert len(roses) == 2 and all(v.has_data for v in roses)  # the second sits in a stack
    assert sorted(paths) == sorted(v.path for v in roses)


def test_set_history_rebuilds_only_windrose_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig()
    built: list[str] = []
    for name in ("windrose_view", "tile_view", "container_view"):
        real = getattr(presenter_module, name)

        def spy(*args: Any, _real: Any = real, _name: str = name) -> Any:
            built.append(_name)
            return _real(*args)

        monkeypatch.setattr(presenter_module, name, spy)
    rig.presenter.set_history(_snap())
    assert built == ["windrose_view", "windrose_view"]


def test_the_same_snapshot_twice_emits_nothing() -> None:
    rig = _Rig()
    snapshot = _snap()
    rig.presenter.set_history(snapshot)
    rig.updates.clear()
    assert rig.presenter.set_history(snapshot) is False
    assert rig.presenter.set_history(_snap()) is False  # an equal one too
    assert rig.updates == []


def test_a_new_snapshot_emits_only_the_fields_that_changed() -> None:
    rig = _Rig()
    rig.presenter.set_history(_snap())
    rig.updates.clear()
    more = _snap(_series([(10.0, "0"), (20.0, "90"), (30.0, "90"), (40.0, "180"), (50.0, "0")]))
    assert rig.presenter.set_history(more) is True
    deltas = [d for u in rig.updates for d in u.deltas]
    assert deltas
    for delta in deltas:
        names = {name for name, _ in delta.changes}
        assert names <= {"cx", "cy", "radius", "hole", "rings", "segments", "calm_text",
                         "speed_bars", "ring_labels"}
        assert "segments" in names or "rings" in names or "calm_text" in names


def test_clearing_the_snapshot_goes_back_to_unknown() -> None:
    rig = _Rig()
    rig.presenter.set_history(_snap())
    rig.updates.clear()
    assert rig.presenter.set_history(None) is True
    snap = rig.presenter.snapshot()
    assert snap is not None
    assert isinstance(snap.views[0], WindroseView) and not snap.views[0].has_data


def test_a_wind_sensor_change_sends_nothing_and_does_not_bin_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig()
    rig.presenter.set_history(_snap())
    rig.updates.clear()
    calls = _count_bins(monkeypatch)
    for value in ("4", "5", "6"):
        rig.presenter.on_changes(rig.store.apply({"c": {"sensor.spd": {"+": {"s": value}}}}))
    assert calls == []  # the cache serves both cards
    assert rose_paths(rig) == []
    rig.presenter.on_changes(rig.store.apply({"c": {"sensor.dir": {"+": {"s": "270"}}}}))
    assert calls == [] and rose_paths(rig) == []


def test_a_unit_change_bins_again(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig()
    rig.presenter.set_history(_snap())
    rig.updates.clear()
    calls = _count_bins(monkeypatch)
    rig.presenter.on_changes(rig.store.apply({
        "c": {"sensor.spd": {"+": {"s": "3", "a": {"unit_of_measurement": "km/h"}}}}
    }))
    assert len(calls) == 2  # one per card
    assert set(rig.paths()) >= {ROSE_PATH, "views[0].sections[0].cards[2].cards[0]"}
    again = rig.presenter.snapshot()
    assert again is not None and isinstance(again.views[0], WindroseView)
    assert again.views[0].segments != _view(_snap()).segments


def test_a_new_snapshot_bins_again_once_per_card(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig()
    calls = _count_bins(monkeypatch)
    rig.presenter.set_history(_snap())
    assert len(calls) == 2
    rig.presenter.set_history(_snap())  # equal, not the same object
    assert len(calls) == 4
    rig.presenter.set_history(rig.presenter._history)  # noqa: SLF001
    assert len(calls) == 4


def test_a_raise_restores_the_previous_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig()
    first = _snap()
    rig.presenter.set_history(first)
    rig.updates.clear()

    def boom(*_args: Any) -> WindroseView:
        raise RuntimeError("boom")

    monkeypatch.setattr(presenter_module, "windrose_view", boom)
    with pytest.raises(RuntimeError):
        rig.presenter.set_history(_snap(_series([(10.0, "0")])))
    assert rig.presenter._history is first  # noqa: SLF001
    assert rig.updates == []


def test_set_history_before_a_model_stores_it_and_sends_nothing() -> None:
    updates: list[PresenterUpdate] = []
    presenter = Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append)
    assert presenter.set_history(_snap()) is False and updates == []


def test_a_rebuilt_presenter_given_the_snapshot_draws_it() -> None:
    rig = _Rig()
    other = Presenter(rig.store, Registries(), TOKENS, 1000.0, lambda _u: None, time_zone="UTC")
    other.set_history(_snap())
    model = rig.presenter._model  # noqa: SLF001
    assert model is not None
    other.on_model(model, rig.presenter._hash or "")  # noqa: SLF001
    snap = other.snapshot()
    assert snap is not None
    assert isinstance(snap.views[0], WindroseView) and snap.views[0].has_data


def test_a_card_hidden_by_a_condition_gets_no_delta_until_it_shows() -> None:
    gate = {"condition": "state", "entity": "binary_sensor.gate", "state": "on"}
    store = _store()
    store._set(EntityState("sensor.dir", "180", {}))
    store._set(EntityState("binary_sensor.gate", "off", {}))
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [_card(visibility=[gate])]}]}]}
    model, digest = _import(raw, Registries(), {})
    updates: list[PresenterUpdate] = []
    presenter = Presenter(store, Registries(), TOKENS, 1000.0, updates.append, time_zone="UTC")
    presenter.on_model(model, digest)
    updates.clear()
    presenter.set_history(_snap())
    assert [d.path for u in updates for d in u.deltas] == []
    hidden = presenter.snapshot()
    assert hidden is not None
    assert isinstance(hidden.views[0], WindroseView) and not hidden.views[0].visible
    store._set(EntityState("binary_sensor.gate", "on", {}))
    presenter.on_changes([Change("binary_sensor.gate", ChangeKind.CHANGED)])
    shown = presenter.snapshot()
    assert shown is not None
    assert isinstance(shown.views[0], WindroseView)
    assert shown.views[0].visible and shown.views[0].has_data


def test_a_disabled_card_is_built_but_not_visible() -> None:
    node = _nodes(_card(disabled=True))[0]
    view = windrose_view(node, RECT, False, _store(), TOKENS, _snap())
    assert not view.visible


def test_a_shared_sensor_with_another_period_uses_the_longer_fetch() -> None:
    # Two cards sharing the sensors are fetched once with the longer period.
    view = _view(_snap(hours=48))
    assert view.has_data and view.note == ""


def test_the_cache_is_dropped_for_paths_a_new_model_no_longer_has() -> None:
    rig = _Rig()
    rig.presenter.set_history(_snap())
    assert len(rig.presenter._rose_cache) == 2  # noqa: SLF001
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [{"type": "tile", "entity": "sensor.spd"}]}]}]}
    model, digest = _import(raw, Registries(), {})
    rig.presenter.on_model(model, digest)
    assert rig.presenter._rose_cache == {}  # noqa: SLF001


def test_an_auto_row_windrose_is_as_high_as_wide_plus_its_bars() -> None:
    node = _node()
    assert content_height(node, 320.0, 999.0) == 320.0 + ROSE_BAR_HEIGHT  # not measured
    two = _node(title="Wind", windspeed_entities=[{"entity": "sensor.a"}, {"entity": "sensor.b"}])
    assert content_height(two, 320.0) == 320.0 + 32.0 + 2 * ROSE_BAR_HEIGHT


GUST = _series([(0.0, "9"), (25.0, "15")])


def _gusty(gust: HistorySeries | None = GUST) -> tuple[HistorySnapshot, EntityStore]:
    store = _store()
    store._set(EntityState("sensor.gust", "9", {"unit_of_measurement": "m/s"}))
    series = {("sensor.dir", 24): DIRECTION, ("sensor.spd", 24): SPEED}
    if gust is not None:
        series[("sensor.gust", 24)] = gust
    return HistorySnapshot(series), store


SPEEDS = [
    {"entity": "sensor.spd", "name": "Speed", "windspeed_bar_full": False},
    {"entity": "sensor.gust", "name": "Gust", "bar_render_scale": "absolute"},
]


def test_each_speed_sensor_has_its_own_bar_below_the_rose() -> None:
    snapshot, store = _gusty()
    view = _view(snapshot, store, Rect(0.0, 0.0, 400.0, 500.0), windspeed_entities=SPEEDS)
    speed, gust = view.speed_bars
    assert (speed.name, gust.name) == ("Speed", "Gust")
    assert len(speed.cells) == 5 and len(gust.cells) == 13  # speeds reach class 4
    assert [c.label for c in gust.cells if c.percent] == ["5", "7"]
    assert view.cy + view.radius < speed.y and gust.y == speed.y + ROSE_BAR_HEIGHT
    assert gust.y + ROSE_BAR_HEIGHT <= 500.0 - 16.0
    # The rose is the first sensor's alone.
    assert view.segments and {s.color for s in view.segments} == {
        beaufort_color(2), beaufort_color(4)
    }


def test_a_missing_second_sensor_or_a_short_card_drops_its_bar_only() -> None:
    snapshot, store = _gusty(None)
    tall = Rect(0.0, 0.0, 400.0, 500.0)
    assert [b.name for b in _view(
        snapshot, store, tall, windspeed_entities=SPEEDS).speed_bars] == ["Speed"]
    snapshot, store = _gusty()
    short = _view(snapshot, store, Rect(0.0, 0.0, 400.0, 248.0), windspeed_entities=SPEEDS)
    assert [b.name for b in short.speed_bars] == ["Speed"] and short.radius > 40
