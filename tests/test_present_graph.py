"""The statistics-graph card's view from fetched series (M3.8, E20, C56)."""

import math
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.layout import GRAPH_HEIGHT, content_height
from hapanel.engine.present.charts import StatPoint
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    GRAPH_PALETTE,
    MAX_GRAPH_SERIES,
    GraphSeries,
    GraphTick,
    GraphView,
    Rect,
    graph_view,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

TOKENS = ThemeTokens()
A, B = "sensor.a", "sensor.b"
ROOT = "views[0].sections[0].cards[0]"
END = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
NOW = END.timestamp()
RECT = Rect(0.0, 0.0, 400.0, 240.0)


def _raw(**fields: Any) -> dict[str, Any]:
    card = {"type": "statistics-graph", "entities": [A], "days_to_show": 1, **fields}
    return {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [card]}]}]}


def _node(**fields: Any) -> CardNode:
    model, _digest = _import(_raw(**fields), Registries(), {})
    return model.views[0].sections[0].cards[0]


def _store() -> EntityStore:
    store = EntityStore()
    store._set(EntityState(A, "1", {"friendly_name": "Alpha"}))
    return store


def _series(*values: float | None) -> tuple[StatPoint, ...]:
    step = 3600.0
    return tuple(
        StatPoint(NOW - 86400.0 + (i + 1) * step, v) for i, v in enumerate(values)
    )


def _snap(**series: tuple[StatPoint, ...]) -> dict[tuple[str, str], tuple[StatPoint, ...]]:
    return {(f"sensor.{name}", "mean"): points for name, points in series.items()}


def _view(snapshot: Any, rect: Rect = RECT, **fields: Any) -> GraphView:
    return graph_view(
        _node(stat_types="mean", **fields), rect, True, _store(), TOKENS, snapshot, NOW, "UTC"
    )


def _inside(view: GraphView) -> bool:
    box = view.plot
    for item in view.series:
        for line in item.polylines:
            for x, y in zip(line[0::2], line[1::2], strict=True):
                ok = (
                    math.isfinite(x) and math.isfinite(y)
                    and box.x <= x <= box.x + box.width
                    and box.y <= y <= box.y + box.height
                )
                if not ok:
                    return False
    return True


# --- the view golden ------------------------------------------------------------------------------


def test_one_series_golden() -> None:
    view = _view(_snap(a=_series(0.0, 10.0, 20.0)), title="Power")
    # plot: x 60 + 324 wide (400 - 2 * 16 - 44); y 48 (16 + title 32) + 132 (240 - 48 - 60)
    assert view.plot == Rect(60.0, 48.0, 324.0, 132.0)
    assert view.title == "Power" and view.has_data and view.show_legend
    assert view.type == "graph" and not view.interactive
    (series,) = view.series
    assert series == GraphSeries("Alpha", GRAPH_PALETTE[0], series.polylines)
    (line,) = series.polylines
    # t0 is 24 h before the fetch; the points are at +1 h, +2 h, +3 h: x = 60 + 324 * k / 24
    assert line == (
        pytest.approx(60 + 324 / 24, abs=0.01), 180.0,
        pytest.approx(60 + 324 * 2 / 24, abs=0.01), pytest.approx(48 + 132 / 2, abs=0.01),
        pytest.approx(60 + 324 * 3 / 24, abs=0.01), 48.0,
    )
    assert view.y_labels == (
        GraphTick(180.0, "0"), GraphTick(147.0, "5"), GraphTick(114.0, "10"),
        GraphTick(81.0, "15"), GraphTick(48.0, "20"),
    )
    assert view.x_ticks and view.x_ticks[0].text.endswith(("AM", "PM"))
    assert view.x_ticks and all(60.0 <= t.pos <= 384.0 for t in view.x_ticks)


def test_two_series_get_the_palette_in_order_and_names_follow_the_entity_rule() -> None:
    node = _node(
        stat_types="mean",
        entities=[A, {"entity": B, "name": "Beta cfg"}, "sensor.c"],
    )
    snapshot = _snap(a=_series(1.0, 2.0), b=_series(5.0, 6.0), c=_series(3.0))
    view = graph_view(node, RECT, True, _store(), TOKENS, snapshot, NOW, "UTC")
    assert [s.name for s in view.series] == ["Alpha", "Beta cfg", "sensor.c"]
    assert [s.color for s in view.series] == list(GRAPH_PALETTE[:3])
    assert _inside(view)
    # both series share one y axis: 1 .. 6, widened to round steps
    assert view.y_labels[0].text == "0" and view.y_labels[-1].text == "6"


def test_several_stat_types_add_the_type_to_the_name() -> None:
    node = _node(stat_types=["mean", "max"])
    snapshot = {(A, "mean"): _series(1.0, 2.0), (A, "max"): _series(2.0, 3.0)}
    view = graph_view(node, RECT, True, _store(), TOKENS, snapshot, NOW, "UTC")
    assert [s.name for s in view.series] == ["Alpha mean", "Alpha max"]


def test_a_long_name_is_capped() -> None:
    view = _view(_snap(a=_series(1.0, 2.0)), entities=[{"entity": A, "name": "x" * 500}])
    assert len(view.series[0].name) <= 64


def test_hide_legend_gives_the_plot_the_legend_row() -> None:
    shown = _view(_snap(a=_series(1.0, 2.0)))
    hidden = _view(_snap(a=_series(1.0, 2.0)), hide_legend=True)
    assert not hidden.show_legend and hidden.plot.height == shown.plot.height + 24.0


# --- no data, bad data ----------------------------------------------------------------------------


def test_no_data_gives_no_polylines() -> None:
    for snapshot in ({}, _snap(a=()), _snap(a=_series(None, None))):
        view = _view(snapshot)
        assert not view.has_data
        assert view.series == () and view.y_labels == () and view.x_ticks == ()
    no_time = graph_view(_node(), RECT, True, _store(), TOKENS, _snap(a=_series(1.0)), None, None)
    assert not no_time.has_data and no_time.series == ()


def test_nan_inf_and_huge_values_stay_inside_the_axis_box() -> None:
    values = (1.0, math.nan, math.inf, -math.inf, 1e300, -1e300, 5.0, 2.0)
    view = _view(_snap(a=_series(*values)))
    assert view.has_data and _inside(view)
    # the non-finite values are gaps: they split the series, they are not drawn at the edge
    points = sum(len(line) // 2 for line in view.series[0].polylines)
    assert points == 5
    for tick in (*view.y_labels, *view.x_ticks):
        assert math.isfinite(tick.pos) and "nan" not in tick.text and "inf" not in tick.text


def test_nonfinite_times_and_a_hostile_box_stay_finite() -> None:
    hostile = (StatPoint(math.nan, 1.0), StatPoint(math.inf, 2.0), *_series(1.0, 2.0))
    view = _view(_snap(a=hostile), min_y_axis=1e300, max_y_axis=-1e300)
    assert _inside(view)
    tiny = _view(_snap(a=_series(1.0, 2.0)), rect=Rect(0.0, 0.0, 10.0, 10.0))
    assert tiny.plot.width == 0.0 and tiny.plot.height == 0.0 and _inside(tiny)


def test_a_series_over_the_cap_is_dropped() -> None:
    ids = [f"sensor.s{i}" for i in range(MAX_GRAPH_SERIES + 3)]
    node = _node(stat_types="mean", entities=ids)
    snapshot = {(sid, "mean"): _series(1.0, 2.0) for sid in ids}
    view = graph_view(node, RECT, True, _store(), TOKENS, snapshot, NOW, "UTC")
    assert len(view.series) == MAX_GRAPH_SERIES
    assert [s.name for s in view.series] == ids[:MAX_GRAPH_SERIES]


# --- layout ---------------------------------------------------------------------------------------


def test_an_auto_rows_graph_has_a_fixed_height() -> None:
    assert content_height(_node(), 300.0, 999.0) == GRAPH_HEIGHT


# --- the presenter --------------------------------------------------------------------------------


class _Rig:
    def __init__(self, width: float = 1000.0) -> None:
        self.updates: list[PresenterUpdate] = []
        self.store = _store()
        model, digest = _import(_raw(stat_types="mean", entities=[A, B]), Registries(), {})
        self.presenter = Presenter(
            self.store, Registries(), TOKENS, width, self.updates.append, time_zone="UTC"
        )
        self.presenter.on_model(model, digest)
        self.updates.clear()

    def deltas(self) -> list[dict[str, Any]]:
        out = [dict(d.changes) for u in self.updates for d in u.deltas]
        self.updates.clear()
        return out


def test_a_graph_is_drawn_not_a_placeholder() -> None:
    rig = _Rig()
    snap = rig.presenter.snapshot()
    assert snap is not None and snap.tree is not None
    assert snap.tree.types == ("graph",) and isinstance(snap.views[0], GraphView)
    assert snap.views[0].rect.height == GRAPH_HEIGHT and not snap.views[0].has_data


def test_the_same_snapshot_again_emits_nothing() -> None:
    rig = _Rig()
    snapshot = _snap(a=_series(1.0, 2.0))
    assert rig.presenter.set_statistics(snapshot, END) is True
    assert rig.deltas() != []
    assert rig.presenter.set_statistics(dict(snapshot), END) is False
    assert rig.updates == []


def test_a_new_snapshot_emits_only_the_graph_fields_that_changed() -> None:
    rig = _Rig()
    rig.presenter.set_statistics(_snap(a=_series(1.0, 2.0)), END)
    rig.deltas()
    rig.presenter.set_statistics(_snap(a=_series(1.0, 2.0), b=_series(4.0, 8.0)), END)
    (changes,) = rig.deltas()
    assert "series" in changes
    assert set(changes) <= {"series", "y_labels", "x_ticks", "has_data"}
    assert len(changes["series"]) == 2


def test_a_viewport_change_resends_points_that_stay_inside_the_new_box() -> None:
    rig = _Rig(1000.0)
    rig.presenter.set_statistics(_snap(a=_series(1.0, 5.0, 2.0)), END)
    rig.deltas()
    rig.presenter.set_viewport(500.0)
    assert rig.presenter.relayout() is True
    (changes,) = rig.deltas()
    assert {"rect", "plot", "series"} <= set(changes)
    snap = rig.presenter.snapshot()
    assert snap is not None
    view = snap.views[0]
    assert isinstance(view, GraphView) and _inside(view)
    assert view.plot.width < 500.0 and view.plot.x + view.plot.width <= view.rect.width


def test_an_entity_name_change_renames_the_series() -> None:
    rig = _Rig()
    rig.presenter.set_statistics(_snap(a=_series(1.0, 2.0)), END)
    rig.deltas()
    rig.presenter.on_changes(rig.store.apply({"c": {A: {"+": {"a": {"friendly_name": "Gamma"}}}}}))
    (changes,) = rig.deltas()
    assert set(changes) == {"series"}
    assert changes["series"][0].name == "Gamma"


def test_a_fetch_time_later_than_the_live_clock_is_the_only_time_input() -> None:
    later = END + timedelta(hours=1)
    rig = _Rig()
    rig.presenter.set_statistics(_snap(a=_series(1.0, 2.0)), END)
    first = rig.presenter.snapshot()
    rig.presenter.set_statistics(_snap(a=_series(1.0, 2.0)), later)
    second = rig.presenter.snapshot()
    assert first is not None and second is not None
    assert first.views[0] != second.views[0]  # the window moved with the fetch time


def test_an_absurdly_wide_card_keeps_the_plot_box_bounded() -> None:
    from hapanel.engine.present.charts import MAX_BOX_PX

    view = _view(_snap(a=_series(1.0, 2.0, 3.0)), Rect(0.0, 0.0, 1e300, 1e300))
    box = view.plot
    for edge in (box.x, box.y, box.x + box.width, box.y + box.height):
        assert math.isfinite(edge) and abs(edge) <= 2 * MAX_BOX_PX


@pytest.mark.parametrize(
    ("units", "card", "suffix"),
    [(("km/h", "km/h"), {}, " km/h"), (("%", "%"), {}, "%"), (("C", "%"), {}, ""),
     (("km/h", None), {}, ""), (("C", "%"), {"unit": "x"}, " x"), (("W", "W"), {"unit": 3}, " W")],
)
def test_the_value_labels_name_a_shared_unit(units: Any, card: dict[str, Any], suffix: str) -> None:
    store = EntityStore()
    ids = ("sensor.a", "sensor.b")
    for sid, unit in zip(ids, units, strict=True):
        store._set(EntityState(sid, "1", {"unit_of_measurement": unit} if unit else {}))
    snapshot = {(sid, "mean"): _series(0.0, 10.0) for sid in ids}
    node = _node(stat_types="mean", entities=list(ids), **card)
    view = graph_view(node, RECT, True, store, TOKENS, snapshot, NOW, "UTC")
    assert view.y_labels[0].text == f"0{suffix}"


def test_a_graph_says_how_old_its_data_is_after_two_missed_refreshes() -> None:
    card = {"type": "statistics-graph", "entities": ["sensor.a"], "stat_types": ["mean"]}
    energy = {"type": "energy-usage-graph"}
    raw = {"views": [{"type": "sections", "sections": [
        {"type": "grid", "cards": [card, energy, {"type": "tile", "entity": "sensor.a"}]}]}]}
    model, digest = _import(raw, Registries(), {})
    updates: list[PresenterUpdate] = []
    age, now = [0.0], [datetime.fromtimestamp(NOW, UTC)]
    asked: list[str] = []

    def data_age(node: CardNode) -> float:
        asked.append(node.type)
        return age[0]

    presenter = Presenter(
        _store(), Registries(), TOKENS, 1000.0, updates.append, now=lambda: now[0],
        data_age=data_age,
    )
    presenter.on_model(model, digest)
    assert [getattr(v, "note", "") for v in updates[-1].views] == ["", "", ""]
    plots = [v.plot.y for v in updates[-1].views[:2]]
    age[0] = 7200.0
    now[0] += timedelta(hours=2)
    assert not presenter.tick_clock()
    age[0] = 10800.0
    now[0] += timedelta(hours=1)
    assert presenter.tick_clock()
    changes = [dict(d.changes) for d in updates[-1].deltas]
    assert [c["note"] for c in changes] == ["Last update 3 hours ago"] * 2
    # These cards have no title: the plot makes room for the note.
    assert [c["plot"].y for c in changes] == [y + 32 for y in plots]
    asked.clear()
    now[0] += timedelta(seconds=1)
    assert not presenter.tick_clock() and asked == []  # a clock with seconds costs no redraw
    age[0] = 0.0
    now[0] += timedelta(minutes=1)
    assert presenter.tick_clock()
    assert [dict(d.changes)["note"] for d in updates[-1].deltas] == ["", ""]
