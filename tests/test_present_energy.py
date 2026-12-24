"""The energy-usage-graph card's view from today's energy statistics (M3.9, E18, C56)."""

import math
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hapanel.engine.ha.history import EnergyPrefs, EnergySnapshot
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.layout import ENERGY_HEIGHT, content_height
from hapanel.engine.present import presenter as presenter_module
from hapanel.engine.present import views as views_module
from hapanel.engine.present.charts import StatPoint
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    ENERGY_CATEGORIES,
    ENERGY_COLOR_TO_BATTERY,
    ENERGY_COLOR_TO_GRID,
    ENERGY_COLOR_USED_BATTERY,
    ENERGY_COLOR_USED_GRID,
    ENERGY_COLOR_USED_SOLAR,
    EnergyLegendEntry,
    EnergyView,
    GraphTick,
    Rect,
    energy_view,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

TOKENS = ThemeTokens()
START = datetime(2026, 12, 20, tzinfo=UTC)
END = START + timedelta(days=1)
RECT = Rect(0.0, 0.0, 400.0, 300.0)
HOUR = 3600.0
FIXED_WORDS = {"Battery in", "Grid return", "Solar", "Battery out", "Grid"}
ENERGY_PATH = "views[0].sections[0].cards[0]"


def _node(**fields: Any) -> CardNode:
    card = {"type": "energy-usage-graph", **fields}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [card]}]}]}
    model, _digest = _import(raw, Registries(), {})
    return model.views[0].sections[0].cards[0]


def _snap(prefs: EnergyPrefs, **hours: dict[int, float]) -> EnergySnapshot:
    """`hours` maps a statistic id with `.` written as `__` to {hour of the day: kWh}."""
    series = {
        (name.replace("__", "."), "change"): tuple(
            StatPoint(START.timestamp() + h * HOUR, v) for h, v in sorted(per.items())
        )
        for name, per in hours.items()
    }
    return EnergySnapshot(prefs, series, START, END)


def _view(snapshot: EnergySnapshot | None, rect: Rect = RECT, **fields: Any) -> EnergyView:
    return energy_view(_node(**fields), rect, True, TOKENS, snapshot, "UTC")


def _inside(view: EnergyView) -> bool:
    box = view.plot
    for bar in view.bars:
        if not (math.isfinite(bar.x) and box.x - 1e-6 <= bar.x
                and bar.x + bar.width <= box.x + box.width + 1e-6):
            return False
        for seg in bar.segments:
            if not (math.isfinite(seg.y) and math.isfinite(seg.height)
                    and box.y - 1e-6 <= seg.y
                    and seg.y + seg.height <= box.y + box.height + 1e-6):
                return False
    return True


# --- the view goldens -----------------------------------------------------------------------------


def test_grid_only_golden() -> None:
    snap = _snap(EnergyPrefs(from_grid=("sensor.grid",)), sensor__grid={1: 2.0, 2: 4.0})
    view = _view(snap, title="Energy")
    # plot: x 60 + 324 wide (400 - 2 * 16 - 44); y 48 (16 + title 32) + 192 (300 - 48 - 60)
    assert view.plot == Rect(60.0, 48.0, 324.0, 192.0)
    assert view.type == "energy" and not view.interactive and view.has_data and view.show_legend
    assert view.title == "Energy"
    first, second = view.bars
    # one hour is 13.5 px, a bar is 80 % of it, centred: 60 + 13.5 * hour + 1.35
    assert first.x == pytest.approx(74.85, abs=0.01)
    assert first.width == pytest.approx(10.8, abs=0.01)
    assert second.x == pytest.approx(88.35, abs=0.01)
    (seg,) = first.segments
    assert seg.color == ENERGY_COLOR_USED_GRID
    assert (seg.y, seg.height) == (144.0, 96.0)  # 2 of 4 kWh
    (top,) = second.segments
    assert (top.y, top.height) == (48.0, 192.0)
    assert view.y_labels == (
        GraphTick(240.0, "0 kWh"), GraphTick(192.0, "1 kWh"), GraphTick(144.0, "2 kWh"),
        GraphTick(96.0, "3 kWh"), GraphTick(48.0, "4 kWh"),
    )
    assert view.x_ticks and view.x_ticks[0].text == "12 AM"
    assert all(60.0 <= t.pos <= 384.0 for t in view.x_ticks)
    assert view.legend == (EnergyLegendEntry("Grid", ENERGY_COLOR_USED_GRID),)
    assert _inside(view)


def test_solar_with_export_golden() -> None:
    # hour 3: 3 kWh of solar, 1 exported, 0.5 charged into the battery: 1.5 used from solar
    prefs = EnergyPrefs(
        from_grid=("sensor.g",), to_grid=("sensor.ex",), solar=("sensor.s",),
        to_battery=("sensor.bi",), from_battery=("sensor.bo",),
    )
    snap = _snap(prefs, sensor__s={3: 3.0}, sensor__ex={3: 1.0}, sensor__bi={3: 0.5})
    (bar,) = _view(snap).bars
    assert [s.color for s in bar.segments] == [
        ENERGY_COLOR_TO_BATTERY, ENERGY_COLOR_TO_GRID, ENERGY_COLOR_USED_SOLAR
    ]
    # y span -1.5 .. 1.5, widened to -2 .. 2, over 224 px (no title): 56 px per kWh,
    # zero at 16 + 112
    battery, export, solar = bar.segments
    assert battery.y == pytest.approx(128.0, abs=0.01)
    assert battery.height == pytest.approx(28.0, abs=0.02)  # 0.5 kWh below zero
    assert export.y == pytest.approx(156.0, abs=0.02)  # the export stacks below the charge
    assert export.height == pytest.approx(56.0, abs=0.02)
    assert solar.y == pytest.approx(44.0, abs=0.01)  # 1.5 kWh used from solar, above zero
    assert solar.height == pytest.approx(84.0, abs=0.02)


def test_a_battery_hour_stacks_battery_then_grid_above_zero() -> None:
    prefs = EnergyPrefs(from_grid=("sensor.g",), from_battery=("sensor.bo",))
    snap = _snap(prefs, sensor__g={4: 1.0}, sensor__bo={4: 2.0})
    view = _view(snap)
    (bar,) = view.bars
    assert [s.color for s in bar.segments] == [ENERGY_COLOR_USED_BATTERY, ENERGY_COLOR_USED_GRID]
    battery, grid = bar.segments
    assert grid.y == pytest.approx(16.0, abs=0.02)  # 3 kWh fill the span: grid sits on top
    assert battery.y == pytest.approx(grid.y + grid.height, abs=0.02)
    assert battery.height == pytest.approx(2 * grid.height, abs=0.05)
    assert [e.name for e in view.legend] == ["Battery out", "Grid"]


# --- no data, bounds, hostile data ----------------------------------------------------------------


def test_an_empty_snapshot_has_no_data() -> None:
    for snap in (None, EnergySnapshot(EnergyPrefs(), {}, START, END)):
        view = _view(snap)
        assert not view.has_data
        assert view.bars == () and view.legend == () and view.y_labels == ()
        assert view.x_ticks == ()
        assert view.plot == Rect(60.0, 16.0, 324.0, 224.0)


def test_prefs_without_statistics_has_no_data() -> None:
    assert not _view(_snap(EnergyPrefs(from_grid=("sensor.grid",)))).has_data


def test_legend_words_are_fixed_whatever_the_ids_or_card_title() -> None:
    prefs = EnergyPrefs(from_grid=("sensor.<b>evil</b>",), solar=("sensor.s",))
    snap = _snap(prefs, **{"sensor__<b>evil</b>": {1: 1.0}, "sensor__s": {1: 2.0}})
    view = _view(snap, title="<b>x</b>")
    assert {e.name for e in view.legend} == {"Grid", "Solar"}
    assert {e.name for e in view.legend} <= FIXED_WORDS
    assert {name for _key, name, _color in ENERGY_CATEGORIES} == FIXED_WORDS
    assert len({color for _key, _name, color in ENERGY_CATEGORIES}) == 5


def test_hostile_values_never_leave_the_box() -> None:
    prefs = EnergyPrefs(from_grid=("sensor.g",), solar=("sensor.s",), to_grid=("sensor.e",))
    snap = _snap(
        prefs,
        sensor__g={1: math.nan, 2: math.inf, 3: 1e300, 4: -5.0, 5: 2.0},
        sensor__s={1: 1e300, 2: math.nan, 3: 4.0},
        sensor__e={3: 1e300},
    )
    view = _view(snap)
    assert view.has_data and _inside(view)
    for tick in view.y_labels:
        assert math.isfinite(tick.pos) and "nan" not in tick.text and "inf" not in tick.text


def test_points_outside_the_day_are_ignored() -> None:
    prefs = EnergyPrefs(from_grid=("sensor.g",))
    series = {("sensor.g", "change"): (
        StatPoint(START.timestamp() - HOUR, 5.0), StatPoint(END.timestamp(), 5.0),
    )}
    assert not _view(EnergySnapshot(prefs, series, START, END)).has_data


def test_a_dst_day_of_25_hours_fits_the_bar_bound() -> None:
    prefs = EnergyPrefs(from_grid=("sensor.g",))
    end = START + timedelta(hours=25)
    series = {("sensor.g", "change"): tuple(
        StatPoint(START.timestamp() + h * HOUR, 1.0) for h in range(25)
    )}
    view = _view(EnergySnapshot(prefs, series, START, end))
    assert len(view.bars) == 25 and _inside(view)


def test_a_tiny_card_keeps_every_rect_inside_a_zero_size_plot() -> None:
    snap = _snap(EnergyPrefs(from_grid=("sensor.g",)), sensor__g={1: 1.0})
    view = _view(snap, Rect(0.0, 0.0, 30.0, 30.0))
    assert view.plot.width == 0.0 and view.bars == () and not view.has_data


# --- the presenter --------------------------------------------------------------------------------


class _Rig:
    def __init__(self) -> None:
        self.updates: list[PresenterUpdate] = []
        self.store = EntityStore()
        self.store._set(EntityState("sensor.a", "1", {"friendly_name": "Alpha"}))
        cards = [
            {"type": "energy-usage-graph", "grid_options": {"rows": 4, "columns": "full"}},
            {"type": "statistics-graph", "entities": ["sensor.a"], "days_to_show": 1},
            {"type": "tile", "entity": "sensor.a"},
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


SNAP = _snap(EnergyPrefs(from_grid=("sensor.g",)), sensor__g={1: 2.0})


def test_an_energy_card_is_drawn_not_a_placeholder() -> None:
    rig = _Rig()
    snap = rig.presenter.snapshot()
    assert snap is not None and snap.tree is not None
    assert snap.tree.types[0] == "energy"
    view = snap.views[0]
    assert isinstance(view, EnergyView) and not view.has_data


def test_set_energy_touches_only_energy_paths() -> None:
    rig = _Rig()
    assert rig.presenter.set_energy(SNAP) is True
    assert rig.paths() == [ENERGY_PATH]
    snap = rig.presenter.snapshot()
    assert snap is not None
    assert isinstance(snap.views[0], EnergyView) and snap.views[0].has_data


def test_set_energy_rebuilds_only_energy_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig()
    built: list[str] = []
    for name in ("energy_view", "tile_view", "graph_view"):
        real = getattr(presenter_module, name)

        def spy(*args: Any, _real: Any = real, _name: str = name) -> Any:
            built.append(_name)
            return _real(*args)

        monkeypatch.setattr(presenter_module, name, spy)
    rig.presenter.set_energy(SNAP)
    assert built == ["energy_view"]


def test_show_legend_follows_the_card_option() -> None:
    snap = _snap(EnergyPrefs(from_grid=("sensor.g",)), sensor__g={1: 2.0})
    shown = _view(snap)
    hidden = _view(snap, show_legend=False)
    assert shown.show_legend is True and hidden.show_legend is False
    assert hidden.plot.height > shown.plot.height
    assert _view(snap, show_legend=True).show_legend is True


def test_more_time_points_than_the_bound_keep_the_newest() -> None:
    per = {i / 3: 1.0 for i in range(60)}  # every 20 minutes, 60 points
    snap = _snap(EnergyPrefs(from_grid=("sensor.g",)), sensor__g=per)  # type: ignore[arg-type]
    view = _view(snap)
    assert len(view.bars) == views_module.MAX_BARS
    newest_x = view.plot.x + view.plot.width * (59 / 3) / 24
    assert view.bars[-1].x >= newest_x - 1.0


def test_the_same_snapshot_twice_emits_nothing() -> None:
    rig = _Rig()
    rig.presenter.set_energy(SNAP)
    rig.updates.clear()
    assert rig.presenter.set_energy(_snap(
        EnergyPrefs(from_grid=("sensor.g",)), sensor__g={1: 2.0}
    )) is False
    assert rig.updates == []


def test_a_new_snapshot_emits_only_the_energy_fields_that_changed() -> None:
    rig = _Rig()
    rig.presenter.set_energy(SNAP)
    rig.updates.clear()
    more = _snap(EnergyPrefs(from_grid=("sensor.g",)), sensor__g={1: 2.0, 2: 1.0})
    rig.presenter.set_energy(more)
    (delta,) = [d for u in rig.updates for d in u.deltas]
    assert {name for name, _ in delta.changes} <= {"bars", "y_labels", "x_ticks", "legend"}
    assert "bars" in dict(delta.changes)


def test_a_raise_restores_the_previous_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig()
    rig.presenter.set_energy(SNAP)
    rig.updates.clear()

    def boom(*_args: Any) -> EnergyView:
        raise RuntimeError("boom")

    monkeypatch.setattr(presenter_module, "energy_view", boom)
    other = _snap(EnergyPrefs(from_grid=("sensor.g",)), sensor__g={5: 1.0})
    with pytest.raises(RuntimeError):
        rig.presenter.set_energy(other)
    assert rig.presenter._energy is SNAP  # noqa: SLF001
    assert rig.updates == []


def test_set_energy_before_a_model_stores_it_and_sends_nothing() -> None:
    updates: list[PresenterUpdate] = []
    presenter = Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append)
    assert presenter.set_energy(SNAP) is False and updates == []


def test_an_auto_row_energy_card_is_a_fixed_height() -> None:
    node = _node()
    assert content_height(node, 320.0, 999.0) == ENERGY_HEIGHT  # the measurement is ignored


def test_bars_of_a_day_that_has_ended_are_not_shown() -> None:
    snap = _snap(EnergyPrefs(from_grid=("sensor.grid",)), sensor__grid={1: 2.0})
    today = energy_view(_node(), RECT, True, TOKENS, snap, "UTC", END - timedelta(minutes=1))
    assert today.has_data
    after = energy_view(_node(), RECT, True, TOKENS, snap, "UTC", END)
    assert not after.has_data and after.bars == () and after.x_ticks == ()
