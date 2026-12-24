"""The gauge card's view: value, fraction, severity colours and the disabled look (M3.8, D40)."""

import logging
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.layout import GAUGE_HEIGHT, content_height
from hapanel.engine.present import views
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    MAX_SEGMENT_LABEL,
    MAX_SEGMENTS,
    NO_RECT,
    GaugeLevel,
    GaugeView,
    diff_fields,
    gauge_view,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

TOKENS = ThemeTokens()
ENTITY = "sensor.temp"
ROOT = "views[0].sections[0].cards[0]"


@pytest.fixture(autouse=True)
def _fresh_log() -> None:
    views._logged.clear()


def _raw(**fields: Any) -> dict[str, Any]:
    card = {"type": "gauge", "entity": ENTITY, **fields}
    return {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [card]}]}]}


def _node(**fields: Any) -> CardNode:
    model, _digest = _import(_raw(**fields), Registries(), {})
    return model.views[0].sections[0].cards[0]


def _store(state: str | None, **attributes: Any) -> EntityStore:
    store = EntityStore()
    if state is not None:
        store._set(EntityState(ENTITY, state, {"friendly_name": "Temp", **attributes}))
    return store


def _view(state: str | None, attrs: dict[str, Any] | None = None, **fields: Any) -> GaugeView:
    store = _store(state, **(attrs or {}))
    return gauge_view(_node(**fields), NO_RECT, True, store.get(ENTITY), Registries(), TOKENS)


# --- value and fraction -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "fields", "fraction", "text"),
    [
        ("50", {}, 0.5, "50"),
        ("25", {"min": 0, "max": 200}, 0.125, "25"),
        ("-5", {"min": 0, "max": 40}, 0.0, "-5"),  # below min
        ("90", {"min": 0, "max": 40}, 1.0, "90"),  # above max
        ("0", {"min": -10, "max": 10}, 0.5, "0"),
        ("5", {"min": 5, "max": 5}, 0.0, "5"),  # min == max
        ("7", {"min": 10, "max": 0}, 0.0, "7"),  # min > max
        ("1e300", {}, 1.0, "1e300"),
        ("-1e300", {}, 0.0, "-1e300"),
        ("1e300", {"min": -1e308, "max": 1e308}, 0.5, "1e300"),  # the span overflows
    ],
)
def test_fraction_and_text(state: str, fields: dict[str, Any], fraction: float, text: str) -> None:
    view = _view(state, **fields)
    assert view.available and view.type == "gauge"
    assert view.fraction == pytest.approx(fraction, abs=1e-6)
    assert 0.0 <= view.fraction <= 1.0
    assert view.value_text == text


@pytest.mark.parametrize("state", ["nan", "inf", "-inf", "1e400", "9" * 400, "abc", "1_0", ""])
def test_hostile_state_strings_are_not_available(state: str) -> None:
    view = _view(state)
    assert not view.available
    assert view.fraction == 0.0
    assert view.value_text == "Unknown"


def test_the_unit_comes_from_the_config_then_the_state() -> None:
    assert _view("21.5", {"unit_of_measurement": "\u00b0C"}).value_text == "21.5 \u00b0C"
    assert _view("21.5", {"unit_of_measurement": "\u00b0C"}, unit="F").value_text == "21.5 F"
    assert _view("40", {"unit_of_measurement": "x"}, unit="%").value_text == "40%"


def test_an_attribute_is_the_value_instead_of_the_state() -> None:
    view = _view("on", {"level": 25}, attribute="level", unit="%")
    assert view.available and view.fraction == 0.25 and view.value_text == "25%"
    assert not _view("on", {"level": True}, attribute="level").available
    assert not _view("on", {}, attribute="level").available
    assert not _view("unavailable", {"level": 25}, attribute="level").available


def test_a_bad_range_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        _view("5", min=3, max=3)
        _view("5", min=9, max=3)
        _view("5", min=0, max=10)
    lines = [r.getMessage() for r in caplog.records]
    assert lines == [views._LOG_LINES["gauge_range"]]


# --- colours ------------------------------------------------------------------------------------

SEVERITY = {"green": 0, "yellow": 50, "red": 80}


@pytest.mark.parametrize(
    ("state", "colour"),
    [
        ("10", TOKENS.success_color),
        ("50", TOKENS.warning_color),
        ("79.9", TOKENS.warning_color),
        ("80", TOKENS.error),
        ("100", TOKENS.error),
        ("-5", TOKENS.info_color),  # below the lowest bound: normal
    ],
)
def test_severity_bands_without_a_needle(state: str, colour: str) -> None:
    assert _view(state, severity=SEVERITY).value_color == colour


def test_severity_order_follows_the_values_not_the_names() -> None:
    reversed_map = {"red": 0, "yellow": 50, "green": 80}
    assert _view("10", severity=reversed_map).value_color == TOKENS.error
    assert _view("90", severity=reversed_map).value_color == TOKENS.success_color


def test_a_severity_with_a_bad_bound_is_normal() -> None:
    assert _view("90", severity={"green": 0, "red": "x"}).value_color == TOKENS.info_color


def test_no_severity_and_no_segments_is_info() -> None:
    assert _view("50").value_color == TOKENS.info_color


SEGMENTS = [
    {"from": 50, "color": "#00ff00", "label": "ok"},
    {"from": 0, "color": "#0000ff", "label": "cold"},
    {"from": 80, "color": "var(--error-color)"},
]


def test_segments_win_over_severity_without_a_needle() -> None:
    assert _view("10", segments=SEGMENTS, severity=SEVERITY).value_color == "#0000ff"
    assert _view("60", segments=SEGMENTS, severity=SEVERITY).value_color == "#00ff00"
    assert _view("99", segments=SEGMENTS).value_color == TOKENS.error
    assert _view("-4", segments=SEGMENTS).value_color == TOKENS.info_color
    assert _view("10", segments=SEGMENTS).levels == ()


def test_a_needle_gauge_has_levels_from_the_segments_sorted_by_from() -> None:
    view = _view("10", segments=SEGMENTS, needle=True)
    assert view.needle and view.value_color == TOKENS.info_color
    assert view.levels == (
        GaugeLevel(0.0, 0.5, "#0000ff", "cold"),
        GaugeLevel(0.5, 0.8, "#00ff00", "ok"),
        GaugeLevel(0.8, 1.0, TOKENS.error, ""),
    )


def test_a_needle_gauge_levels_from_severity_start_with_info_below_the_first_bound() -> None:
    view = _view("10", severity={"green": 20, "yellow": 50, "red": 80}, needle=True)
    assert view.levels == (
        GaugeLevel(0.0, 0.2, TOKENS.info_color, ""),
        GaugeLevel(0.2, 0.5, TOKENS.success_color, ""),
        GaugeLevel(0.5, 0.8, TOKENS.warning_color, ""),
        GaugeLevel(0.8, 1.0, TOKENS.error, ""),
    )


def test_a_needle_gauge_without_levels_has_one_info_band() -> None:
    assert _view("10", needle=True).levels == (GaugeLevel(0.0, 1.0, TOKENS.info_color, ""),)


@pytest.mark.parametrize(
    "colour",
    ["url(http://example.invalid/x)", "red; background: url(x)", 12, None, "var(--nope)",
     "#" + "f" * 80, "\u00e9"],
)
def test_a_hostile_segment_colour_falls_back_to_info(colour: Any) -> None:
    view = _view("10", segments=[{"from": 0, "color": colour}], needle=True)
    assert view.levels == (GaugeLevel(0.0, 1.0, TOKENS.info_color, ""),)


def test_segment_labels_are_plain_capped_text_and_segments_are_bounded() -> None:
    hostile = "<b>x</b>\u0007" * 40
    segs = [{"from": i, "color": "#ffffff", "label": hostile} for i in range(MAX_SEGMENTS + 10)]
    view = _view("10", segments=segs, needle=True)
    assert len(view.levels) == MAX_SEGMENTS
    assert all(len(level.label) <= MAX_SEGMENT_LABEL and level.label.isprintable()
               for level in view.levels)
    bad = _view("10", segments=[1, "x", {"from": "nan"}, {"from": True}, {"color": "#fff"}],
                needle=True)
    assert bad.levels == (GaugeLevel(0.0, 1.0, TOKENS.info_color, ""),)


def test_levels_stay_inside_the_arc_and_ordered() -> None:
    view = _view("10", segments=[{"from": -50}, {"from": 1e300}, {"from": 20}], needle=True)
    previous = 0.0
    for level in view.levels:
        assert 0.0 <= level.start <= level.end <= 1.0
        assert level.start >= previous
        previous = level.start


# --- the disabled look (D40) --------------------------------------------------------------------


@pytest.mark.parametrize(
    ("state", "word"),
    [("unavailable", "Unavailable"), ("unknown", "Unknown"), ("off", "Off"), (None, "Unavailable")],
)
def test_unavailable_unknown_off_and_missing_draw_disabled(state: str | None, word: str) -> None:
    for fields in ({"severity": SEVERITY}, {"needle": True, "segments": SEGMENTS}):
        view = _view(state, **fields)
        assert not view.available and not view.interactive
        assert view.value_text == word
        assert view.fraction == 0.0 and view.levels == ()
        assert view.value_color == TOKENS.state_icon
        assert view.style.name_color == TOKENS.disabled_text
        assert view.style.icon_color == TOKENS.state_icon
        assert TOKENS.error not in (
            view.style.background, view.style.icon_color, view.style.name_color,
            view.style.state_color,
        )
        assert view.value_color != TOKENS.error


def test_red_applies_only_to_a_real_number() -> None:
    assert _view("100", severity=SEVERITY).value_color == TOKENS.error
    assert _view("abc", severity={"red": 0}).value_color == TOKENS.state_icon


def test_the_name_is_the_config_then_the_friendly_name() -> None:
    assert _view("1").name == "Temp"
    assert _view("1", name="Living").name == "Living"


# --- layout, theme and presenter ----------------------------------------------------------------


def test_the_gauge_height_is_fixed_and_ignores_the_measurement() -> None:
    node = _node()
    assert content_height(node, 300.0) == GAUGE_HEIGHT
    assert content_height(node, 300.0, 999.0) == GAUGE_HEIGHT


def test_a_gauge_is_drawn_not_a_placeholder() -> None:
    model, digest = _import(_raw(), Registries(), {})
    updates: list[PresenterUpdate] = []
    Presenter(_store("5"), Registries(), TOKENS, 1000.0, updates.append).on_model(model, digest)
    (view,) = updates[0].views
    assert isinstance(view, GaugeView) and view.visible
    assert updates[0].tree is not None and updates[0].tree.types == ("gauge",)


def test_a_state_change_sends_only_the_changed_fields() -> None:
    store = _store("20", unit_of_measurement="%")
    model, digest = _import(_raw(min=0, max=100), Registries(), {})
    updates: list[PresenterUpdate] = []
    presenter = Presenter(store, Registries(), TOKENS, 1000.0, updates.append)
    presenter.on_model(model, digest)
    updates.clear()
    presenter.on_changes(store.apply({"c": {ENTITY: {"+": {"s": "60"}}}}))
    (update,) = updates
    (delta,) = update.deltas
    assert delta.path == ROOT
    assert dict(delta.changes) == {"value_text": "60%", "fraction": 0.6}
    assert update.views == () and update.tree is None


def test_a_state_change_to_unavailable_changes_the_look_only() -> None:
    old = _view("20", severity=SEVERITY)
    new = _view("unavailable", severity=SEVERITY)
    names = {n for n, _ in diff_fields(old, new)}
    assert {"available", "value_text", "fraction", "value_color"} <= names
    assert "name" not in names and "needle" not in names


@pytest.mark.parametrize(("action", "interactive"), [("more-info", True), ("none", False)])
def test_a_gauge_takes_touch_only_with_an_action(action: str, interactive: bool) -> None:
    view = _view("50", tap_action={"action": action})
    assert view.available and view.interactive is interactive
