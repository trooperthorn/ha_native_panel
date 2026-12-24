"""Card grid sizes and the section grid (PLAN.md 5.6, cards review G2)."""

import importlib.util
import json
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.importer.model import (
    CardNode,
    GridOptions,
    PolicyInputs,
    Section,
    build_model,
)
from hapanel.engine.layout import (
    HEADING_HEIGHT,
    MAX_CONTAINER_CHILDREN,
    MAX_CONTAINER_DEPTH,
    ROSE_BAR_HEIGHT,
    ROW_HEIGHT,
    Placement,
    content_height,
    default_grid_options,
    effective_grid_options,
    grid_columns,
    place_cards,
    place_children,
    place_descendants,
)


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def section(cards: list[dict[str, Any]], column_span: int = 1) -> Section:
    config = {
        "views": [{
            "path": "home", "type": "sections",
            "sections": [{"column_span": column_span, "cards": cards}],
        }]
    }
    model = build_model(config, Registries.from_payloads(), {}, PolicyInputs(_Actions()))
    return model.views[0].sections[0]


def auto_height(height: float) -> Any:
    return lambda node, width: height


def always(node: CardNode) -> bool:
    return True


def place(sec: Section, width: float = 1000.0, height: float = 100.0) -> tuple[Placement, ...]:
    return place_cards(sec, width, auto_height(height), always)


def opts(type_: str, **fields: Any) -> GridOptions:
    return default_grid_options(type_, fields)


def test_tile_defaults() -> None:
    assert opts("tile") == GridOptions(columns=6, rows=1, min_columns=6, min_rows=1)
    assert opts("tile", vertical=True) == GridOptions(
        columns=6, rows=2, min_columns=3, min_rows=2
    )
    assert opts("tile", features=[{}, {}]) == GridOptions(
        columns=6, rows=3, min_columns=6, min_rows=3
    )
    assert opts("tile", features=[{}, {}], vertical=True).rows == 4


def test_tile_features_inline_two_features() -> None:
    # One feature sits beside the name, the other fills one row below; inline needs 12 columns.
    got = opts("tile", features=[{}, {}], features_position="inline")
    assert got == GridOptions(columns=6, rows=2, min_columns=12, min_rows=2)
    # A single inline feature adds no row.
    one = opts("tile", features=[{}], features_position="inline")
    assert one == GridOptions(columns=6, rows=1, min_columns=12, min_rows=1)
    # Inline with no features keeps min_columns 6.
    assert opts("tile", features_position="inline").min_columns == 6
    # Four features: three below in two columns is two rows.
    assert opts("tile", features=[{}] * 4, features_position="inline").rows == 3


def test_tile_vertical() -> None:
    # Vertical forces the bottom position and min_columns 3.
    got = opts("tile", vertical=True, features=[{}, {}], features_position="inline")
    assert got == GridOptions(columns=6, rows=4, min_columns=3, min_rows=4)


def test_table_defaults() -> None:
    assert opts("heading") == GridOptions(columns="full", rows="auto")
    assert opts("calendar") == GridOptions(columns=12, rows=6, min_rows=4)
    assert opts("clock") == GridOptions(columns=6, rows=1, max_rows=4)
    assert opts("clock", clock_size="small").rows == 1
    assert opts("clock", clock_size="medium").rows == 2
    assert opts("clock", clock_size="large").rows == 2
    assert opts("weather-forecast", show_forecast=False) == GridOptions(columns=12, rows=2)
    assert opts("weather-forecast").rows == "auto"
    assert opts("weather-forecast", show_current=False, show_forecast=False).rows == "auto"
    assert opts("thermostat") == GridOptions(columns=12, rows=5)
    assert opts("humidifier") == GridOptions(columns=12, rows=5)
    assert opts("entities") == GridOptions(columns=12, rows="auto")
    assert opts("statistics-graph") == GridOptions(columns=12, rows="auto", min_rows=3)
    assert opts("gauge") == GridOptions(min_rows=2)
    assert opts("markdown") == GridOptions(columns=12, rows="auto")
    assert opts("conditional") == GridOptions(columns=12, rows="auto")


def test_bubble_defaults() -> None:
    assert opts("custom:bubble-card") == GridOptions(columns=12, rows="auto")
    assert opts("custom:bubble-card", columns=2, rows=1.5) == GridOptions(columns=6, rows=1.5)
    assert opts("custom:bubble-card", columns=4).columns == 12


def test_bubble_columns_survive_the_model() -> None:
    node = section([{"type": "custom:bubble-card", "card_type": "button", "columns": 2,
                     "rows": 1.5}]).cards[0]
    assert effective_grid_options(node.type, node.fields, node.grid_options) == GridOptions(
        columns=6, rows=1.5
    )


def test_for_each_defaults() -> None:
    eff = effective_grid_options("custom:decluttering-card", {}, GridOptions(), for_each=True)
    assert eff == GridOptions(columns=12, rows="auto", min_columns=1)


def test_gauge_effective_gets_columns_12() -> None:
    eff = effective_grid_options("gauge", {}, GridOptions())
    assert eff == GridOptions(columns=12, rows="auto", min_rows=2)


def test_config_overlays_key_by_key() -> None:
    eff = effective_grid_options("tile", {}, GridOptions(columns=8))
    assert eff == GridOptions(columns=8, rows=1, min_columns=6, min_rows=1)
    # min_columns 6 clamps a tile narrower than half the grid.
    assert effective_grid_options("tile", {}, GridOptions(columns=3)).columns == 6
    eff = effective_grid_options("tile", {}, GridOptions(rows="auto"))
    assert eff.rows == "auto" and eff.columns == 6


def test_clamping() -> None:
    assert effective_grid_options("tile", {}, GridOptions(columns=2, min_columns=4)).columns == 4
    assert effective_grid_options("tile", {}, GridOptions(columns=12, max_columns=8)).columns == 8
    assert effective_grid_options("tile", {}, GridOptions(rows=1)).rows == 1  # min_rows 1
    assert effective_grid_options("calendar", {}, GridOptions(rows=2)).rows == 4
    assert effective_grid_options("clock", {}, GridOptions(rows=9)).rows == 4
    assert effective_grid_options("tile", {}, GridOptions(columns="full")).columns == "full"


def test_missing_columns_default_is_12_not_full() -> None:
    assert effective_grid_options("custom:other", {}, GridOptions()).columns == 12


def test_tile_with_two_features_is_three_rows_tall() -> None:
    (p,) = place(section([{"type": "tile", "entity": "light.a", "features": [{}, {}]}]))
    assert p.rows == 3 and p.height == 3 * 58 - 2


def test_full_width() -> None:
    sec = section([{"type": "tile", "entity": "light.a", "grid_options": {"columns": "full"}}])
    (p,) = place(sec)
    assert (p.x, p.width, p.columns) == (0.0, 1000.0, 12)


def test_two_tiles_side_by_side_and_thirds() -> None:
    cards = [{"type": "tile", "entity": f"light.{i}"} for i in "ab"]
    a, b = place(section(cards), width=1000.0)
    assert (a.x, a.width, a.y) == (0.0, 499.0, 0.0)
    assert (b.x, b.width, b.y) == (501.0, 499.0, 0.0)
    thirds = [{"type": "tile", "entity": f"light.{i}", "vertical": True,
               "grid_options": {"columns": 4}}
              for i in "abc"]
    a, b, c = place(section(thirds), width=1000.0)
    assert a.y == b.y == c.y == 0.0
    assert a.width == b.width == c.width == pytest.approx(332.0, abs=0.01)
    assert c.x == pytest.approx(2 * (a.width + 2), abs=0.01)


def test_fixed_row_heights() -> None:
    cards = [
        {"type": "tile", "entity": "light.a", "grid_options": {"rows": 2}},
        {"type": "tile", "entity": "light.b", "grid_options": {"rows": 10}},
    ]
    a, b = place(section(cards))
    assert a.height == 114.0
    assert b.height == 578.0
    assert (a.approximate, b.approximate) == (False, False)


def test_span_two_section_default_is_half_width() -> None:
    (p,) = place(section([{"type": "entities", "entities": ["light.a"],
                           "grid_options": {"rows": 1}}], column_span=2), width=1000.0)
    assert p.columns == 12
    assert p.width == pytest.approx((1000.0 - 23 * 2) / 24 * 12 + 11 * 2, abs=0.01)
    assert p.width == 499.0


def test_row_major_placement_without_dense_packing() -> None:
    cards = [
        {"type": "tile", "entity": "light.a", "grid_options": {"columns": 8, "rows": 2}},
        {"type": "tile", "entity": "light.b", "grid_options": {"columns": 8}},
        {"type": "tile", "entity": "light.c", "vertical": True,
         "grid_options": {"columns": 4}},
    ]
    a, b, c = place(section(cards))
    assert (a.row, a.column) == (0, 0)
    assert (b.row, b.column) == (2, 0)  # does not fit beside a; next free row
    assert (c.row, c.column) == (0 + 2, 8)  # no backfill of the hole at row 0, column 8


def test_auto_card_takes_content_height() -> None:
    (p,) = place(section([{"type": "markdown", "content": "x"}]), height=130.0)
    assert p.height == 130.0 and p.rows is None and not p.approximate
    (p,) = place(section([{"type": "markdown", "content": "x"}]), height=10.0)
    assert p.height == 56.0


def _rose_card(**grid: Any) -> dict[str, Any]:
    return {
        "type": "custom:windrose-card",
        "wind_direction_entity": {"entity": "sensor.dir"},
        "windspeed_entities": [{"entity": "sensor.spd"}],
        "grid_options": grid,
    }


def test_windrose_with_auto_rows_follows_its_width_and_configured_rows_are_respected() -> None:
    auto = section([_rose_card(rows="auto", columns="full")]).cards[0]
    assert content_height(auto, 320.0, 999.0) == 320.0 + ROSE_BAR_HEIGHT  # not measured
    assert content_height(auto, 320.0) == 320.0 + ROSE_BAR_HEIGHT
    def measured(node: CardNode, width: float) -> float:
        return content_height(node, width, 999.0)

    (placed,) = place_cards(
        section([_rose_card(rows="auto", columns="full")]), 1000.0, measured, always
    )
    assert placed.rows is None and placed.height == 1000.0 + ROSE_BAR_HEIGHT
    (fixed,) = place_cards(
        section([_rose_card(rows=4, columns="full")]), 1000.0, measured, always
    )
    assert fixed.rows == 4 and fixed.height == pytest.approx(4 * 56.0 + 3 * 2.0, abs=0.01)


def test_auto_cards_push_following_rows_down() -> None:
    cards = [{"type": "markdown", "content": "x"}, {"type": "tile", "entity": "light.a"}]
    a, b = place(section(cards), height=130.0)
    assert b.y == 132.0


def test_hidden_and_disabled_take_no_cell() -> None:
    cards = [
        {"type": "tile", "entity": "light.a"},
        {"type": "tile", "entity": "light.b"},
        {"type": "tile", "entity": "light.c", "disabled": True},
    ]
    sec = section(cards)
    hide = sec.cards[0].path
    out = place_cards(sec, 1000.0, auto_height(100.0), lambda n: n.path != hide)
    assert [p.path for p in out] == [sec.cards[1].path]
    assert (out[0].x, out[0].y) == (0.0, 0.0)


def test_mixed_track_is_approximate() -> None:
    cards = [
        {"type": "tile", "entity": "light.a", "grid_options": {"rows": 2}},
        {"type": "markdown", "content": "x", "grid_options": {"columns": 6}},
    ]
    a, b = place(section(cards), height=200.0)
    assert a.approximate and b.approximate
    assert b.height == 200.0
    assert a.height == 200.0 + 2 + 56.0  # the grown track plus the second track it spans


def test_purity() -> None:
    sec = section([{"type": "tile", "entity": "light.a"}, {"type": "markdown", "content": "x"}])
    assert place(sec, 777.7, 91.3) == place(sec, 777.7, 91.3)
    assert place(replace(sec), 777.7, 91.3) == place(sec, 777.7, 91.3)


def test_conditional_ignores_inner_grid_options() -> None:
    sec = section([{
        "type": "conditional",
        "conditions": [{"condition": "state", "entity": "light.a", "state": "on"}],
        "card": {"type": "tile", "entity": "light.a", "grid_options": {"columns": 3, "rows": 4}},
    }])
    (card,) = sec.cards
    eff = effective_grid_options(card.type, {}, card.grid_options)
    assert eff.columns == 12
    assert eff.rows == "auto"


def test_results_rounded_to_hundredths() -> None:
    cards = [{"type": "tile", "entity": f"light.{i}", "vertical": True,
               "grid_options": {"columns": 4}}
             for i in "abc"]
    for p in place(section(cards), width=1001.0):
        assert p.width == round(p.width, 2) and p.x == round(p.x, 2)


@pytest.mark.parametrize("value", [1e308, 10**400, 6e307, float("inf"), -5, 0])
def test_huge_bubble_values_fall_back(value: float) -> None:
    card = {"type": "custom:bubble-card", "card_type": "button", "columns": value, "rows": value}
    placed = place(section([card]))
    assert len(placed) == 1
    assert placed[0].columns == 12 and placed[0].rows is None


def test_clamped_values_place_quickly() -> None:
    cards = [
        {"type": "tile", "entity": "light.a", "grid_options": {"rows": 1000000000}},
        {"type": "tile", "entity": "light.a", "grid_options": {"rows": float("nan")}},
    ]
    placed = place(section(cards))
    assert len(placed) == 2
    assert all(p.rows is None or p.rows <= 100 for p in placed)


# ---------------------------------------------------------------------------------------------
# Glance content height (E21). Every constant is UNVERIFIED until the M3.13 browser dump.
# ---------------------------------------------------------------------------------------------


def _glance_node(**fields: Any) -> CardNode:
    return section([{"type": "glance", **fields}]).cards[0]


def _glance_height(**fields: Any) -> float:
    return content_height(_glance_node(**fields), 400.0)


ENTITIES_2 = ["sensor.a", "sensor.b"]


def test_glance_height_one_row_no_title() -> None:
    # 16 top + (22.4 name + 56 icon (40 badge + 2 x 8 margin) + 20 state + 12 gap) + 4 bottom
    assert _glance_height(entities=ENTITIES_2) == pytest.approx(16.0 + 110.4 + 4.0)


def test_glance_height_title_replaces_top_padding() -> None:
    assert _glance_height(title="T", entities=ENTITIES_2) == pytest.approx(72.8 + 110.4 + 4.0)
    assert _glance_height(title="  ", entities=ENTITIES_2) == _glance_height(entities=ENTITIES_2)


def test_glance_height_two_rows() -> None:
    three = ["sensor.a", "sensor.b", "sensor.c"]
    assert _glance_height(entities=three, columns=2) == pytest.approx(16.0 + 2 * 110.4 + 4.0)
    two_rows = pytest.approx(16.0 + 2 * 110.4 + 4.0)
    assert _glance_height(entities=three * 2, columns=3) == two_rows
    assert _glance_height(entities=three * 2, columns=0) == two_rows  # default 5


@pytest.mark.parametrize(
    ("flag", "cell"),
    [("show_name", 76.0), ("show_icon", 42.4), ("show_state", 78.4)],
)
def test_glance_height_each_show_flag_off(flag: str, cell: float) -> None:
    height = _glance_height(entities=ENTITIES_2, **{flag: False})
    assert height == pytest.approx(16.0 + cell + 12.0 + 4.0)


def test_glance_height_all_flags_off_leaves_row_gap_only() -> None:
    height = _glance_height(
        entities=ENTITIES_2, show_name=False, show_icon=False, show_state=False
    )
    assert height == 16.0 + 12.0 + 4.0


def test_glance_height_huge_columns_are_capped() -> None:
    four = ["sensor.a", "sensor.b", "sensor.c", "sensor.d"]
    huge = _glance_height(entities=four, columns=10**400)
    assert huge == _glance_height(entities=four, columns=4)
    assert huge > 20.0


def test_glance_height_without_entities_is_padding_only() -> None:
    assert _glance_height(entities=[]) == 20.0


def test_glance_height_skips_malformed_elements() -> None:
    assert _glance_height(entities=[1, None, "sensor.a"]) == _glance_height(entities=["sensor.a"])


def test_glance_height_ignores_width_and_measured() -> None:
    glance_node = _glance_node(entities=ENTITIES_2)
    base = content_height(glance_node, 400.0)
    for width in (float("nan"), float("inf"), -float("inf"), 0.0, -5.0):
        assert content_height(glance_node, width) == base
    assert content_height(glance_node, 400.0, 500.0) == base


def test_a_heading_is_one_line_unless_it_measured_more() -> None:
    node = section([{"type": "heading", "heading": "x"}]).cards[0]
    assert content_height(node, float("nan")) == HEADING_HEIGHT
    assert content_height(node, 400.0, 10.0) == HEADING_HEIGHT
    assert content_height(node, 400.0, float("nan")) == HEADING_HEIGHT
    assert content_height(node, 400.0, 96.0) == 96.0


# --- containers: nested child rectangles ------------------------------------------------------

REPO = Path(__file__).resolve().parent.parent
GOLDEN = Path(__file__).parent / "fixtures" / "geometry.golden.json"


def tile(entity: str) -> dict[str, Any]:
    return {"type": "tile", "entity": entity}


def card(config: dict[str, Any]) -> CardNode:
    return section([config]).cards[0]


def stack(kind: str, children: int, **fields: Any) -> CardNode:
    cards = [tile(f"light.l{i}") for i in range(children)]
    return card({"type": kind, "cards": cards, **fields})


def rect_of(node: CardNode, width: float = 400.0, height: float = 0.0) -> Placement:
    return Placement(node.path, 10.0, 20.0, width, height, 0, 0, 1, None)


def children(node: CardNode, width: float = 400.0, height: float = 0.0, **kw: Any):
    return place_children(node, rect_of(node, width, height), content_height, **kw)


def boxes(placed: Any) -> list[tuple[float, float, float, float]]:
    return [(p.x, p.y, p.width, p.height) for p in placed]


def test_vertical_stack_is_full_width_with_the_frontend_gap() -> None:
    node = stack("vertical-stack", 3)
    assert boxes(children(node)) == [
        (10.0, 20.0, 400.0, 56.0), (10.0, 84.0, 400.0, 56.0), (10.0, 148.0, 400.0, 56.0),
    ]
    assert content_height(node, 400.0) == 3 * 56.0 + 2 * 8.0


def test_horizontal_stack_has_equal_columns_and_a_gap() -> None:
    node = stack("horizontal-stack", 3)
    got = boxes(children(node, 400.0))
    assert got == [(10.0, 20.0, 128.0, 56.0), (146.0, 20.0, 128.0, 56.0),
                   (282.0, 20.0, 128.0, 56.0)]  # (400 - 2 x 8) / 3
    assert content_height(node, 400.0) == 56.0


def test_horizontal_stack_children_stretch_to_a_taller_container() -> None:
    node = stack("horizontal-stack", 2)
    assert {p.height for p in children(node, 400.0, 100.0)} == {100.0}
    assert {p.height for p in children(node, 400.0, 10.0)} == {56.0}


def test_horizontal_stack_height_is_the_tallest_child() -> None:
    node = stack("horizontal-stack", 2)
    heights = {node.children[0].path: 30.0, node.children[1].path: 90.0}

    def height(child: CardNode, _w: float) -> float:
        return heights[child.path]

    placed = place_children(node, rect_of(node), height)
    assert {p.height for p in placed} == {90.0}


@pytest.mark.parametrize(
    ("fields", "columns"),
    [({}, 3), ({"columns": 2}, 2), ({"columns": 0}, 3), ({"columns": -1}, 3),
     ({"columns": True}, 3), ({"columns": "2"}, 3), ({"columns": 2.7}, 2),
     ({"columns": 10**9}, 100)],
)
def test_grid_columns(fields: dict[str, Any], columns: int) -> None:
    assert grid_columns(fields) == columns


def test_grid_default_is_three_square_columns() -> None:
    node = stack("grid", 4)
    cell = (400.0 - 2 * 8.0) / 3
    placed = children(node)
    assert [(p.column, p.row) for p in placed] == [(0, 0), (1, 0), (2, 0), (0, 1)]
    assert all(p.width == pytest.approx(cell, abs=0.01) for p in placed)
    assert all(p.height == pytest.approx(cell, abs=0.01) for p in placed)  # square
    assert placed[3].y == pytest.approx(20.0 + cell + 8.0, abs=0.01)
    assert content_height(node, 400.0) == pytest.approx(2 * cell + 8.0, abs=0.01)


def test_grid_not_square_rows_follow_the_tallest_cell() -> None:
    node = stack("grid", 3, columns=2, square=False)
    heights = {node.children[0].path: 30.0, node.children[1].path: 70.0,
               node.children[2].path: 40.0}

    def height(child: CardNode, _w: float) -> float:
        return heights[child.path]

    placed = place_children(node, rect_of(node), height)
    assert boxes(placed) == [
        (10.0, 20.0, 196.0, 70.0), (214.0, 20.0, 196.0, 70.0), (10.0, 98.0, 196.0, 40.0),
    ]


def test_grid_square_false_only_in_the_config_turns_squares_off() -> None:
    assert children(stack("grid", 2, columns=2, square=True))[0].height == 196.0
    assert children(stack("grid", 2, columns=2))[0].height == 196.0
    assert children(stack("grid", 2, columns=2, square=False))[0].height == ROW_HEIGHT


def test_vertical_stack_in_card_has_no_gaps() -> None:
    node = stack("custom:vertical-stack-in-card", 3)
    assert boxes(children(node)) == [
        (10.0, 20.0, 400.0, 56.0), (10.0, 76.0, 400.0, 56.0), (10.0, 132.0, 400.0, 56.0),
    ]
    assert content_height(node, 400.0) == 168.0


def test_vertical_stack_in_card_horizontal_has_no_gaps() -> None:
    node = stack("custom:vertical-stack-in-card", 2, horizontal=True)
    assert boxes(children(node)) == [(10.0, 20.0, 200.0, 56.0), (210.0, 20.0, 200.0, 56.0)]
    assert content_height(node, 400.0) == 56.0
    off = stack("custom:vertical-stack-in-card", 2, horizontal=False)
    assert content_height(off, 400.0) == 112.0


@pytest.mark.parametrize("kind", ["vertical-stack", "horizontal-stack", "grid"])
def test_hidden_child_takes_no_space(kind: str) -> None:
    node = stack(kind, 3, **({"columns": 3} if kind == "grid" else {}))
    hidden = node.children[1].path

    def visible(child: CardNode) -> bool:
        return child.path != hidden

    placed = children(node, visible=visible)
    assert [p.path for p in placed] == [node.children[0].path, node.children[2].path]
    full = children(node)
    if kind == "vertical-stack":
        assert placed[1].y == placed[0].y + 56.0 + 8.0  # the gap closes
        assert content_height(node, 400.0, visible=visible) == 2 * 56.0 + 8.0
    elif kind == "horizontal-stack":  # the remaining two share the width
        assert placed[0].width > full[0].width
        assert placed[1].column == 1
    else:  # the grid keeps its three columns; the second remaining child moves up a cell
        assert placed[0].width == full[0].width
        assert placed[1].column == 1


def test_disabled_child_takes_no_space() -> None:
    node = stack("vertical-stack", 3)
    off = replace(node.children[0], disabled=True)
    node = replace(node, children=(off, *node.children[1:]))
    assert [p.path for p in children(node)] == [c.path for c in node.children[1:]]
    assert content_height(node, 400.0) == 2 * 56.0 + 8.0


def test_empty_container_is_zero_tall() -> None:
    node = stack("vertical-stack", 0)
    assert children(node) == ()
    assert content_height(node, 400.0) == 0.0
    hidden_all = stack("horizontal-stack", 2)
    assert content_height(hidden_all, 400.0, visible=lambda _n: False) == 0.0


def test_placeholder_child_keeps_row_height() -> None:
    node = card({"type": "vertical-stack", "cards": [{"type": "no-such-card"}, tile("light.a")]})
    assert content_height(node, 400.0) == 2 * 56.0 + 8.0
    assert [p.height for p in children(node)] == [56.0, 56.0]


def test_nested_children_use_the_nested_container_height() -> None:
    node = card({"type": "vertical-stack", "cards": [
        {"type": "horizontal-stack", "cards": [tile("light.a"), tile("light.b")]},
        {"type": "vertical-stack", "cards": [tile("light.c"), tile("light.d")]},
    ]})
    assert content_height(node, 400.0) == 56.0 + 8.0 + (2 * 56.0 + 8.0)
    placed = place_children(node, rect_of(node), content_height)
    assert [p.height for p in placed] == [56.0, 120.0]


def test_place_descendants_walks_every_level() -> None:
    node = card({"type": "vertical-stack", "cards": [
        {"type": "horizontal-stack", "cards": [tile("light.a"), tile("light.b")]},
        tile("light.c"),
    ]})
    placed = place_descendants(node, rect_of(node), content_height)
    assert [p.path for p in placed] == [
        node.children[0].path, node.children[0].children[0].path,
        node.children[0].children[1].path, node.children[1].path,
    ]
    assert placed[1].x == 10.0 and placed[2].x == 10.0 + 196.0 + 8.0


HEADER = 68.8  # the card header of a titled stack or grid (hui-stack-card.ts)
TITLED = ["vertical-stack", "horizontal-stack", "grid", "custom:vertical-stack-in-card"]


@pytest.mark.parametrize("kind", TITLED)
def test_a_title_moves_the_children_down_and_is_counted_once(kind: str) -> None:
    plain, titled = stack(kind, 4), stack(kind, 4, title="Batteries")
    before, after = boxes(children(plain)), boxes(children(titled))
    for (x, y, width, height), moved in zip(before, after, strict=True):
        assert moved == (x, pytest.approx(y + HEADER, abs=0.01), width, height)
    assert content_height(titled, 400.0) == pytest.approx(
        content_height(plain, 400.0) + HEADER, abs=0.01
    )


@pytest.mark.parametrize("title", ["", "   ", None, 5])
def test_only_a_non_blank_string_title_takes_a_header(title: Any) -> None:
    node = replace(stack("vertical-stack", 2), fields={"title": title})
    assert children(node)[0].y == 20.0
    assert content_height(node, 400.0) == 2 * 56.0 + 8.0


def test_a_titled_horizontal_stack_stretches_its_children_below_the_header() -> None:
    node = stack("horizontal-stack", 2, title="Batteries")
    placed = children(node, 400.0, 200.0)
    assert [p.height for p in placed] == pytest.approx([200.0 - HEADER] * 2, abs=0.01)
    assert [p.y + p.height for p in placed] == pytest.approx([20.0 + 200.0] * 2, abs=0.01)
    assert {p.height for p in children(node, 400.0, 10.0)} == {56.0}


def test_a_titled_stack_in_a_titled_stack_counts_one_header_per_level() -> None:
    node = card({"type": "vertical-stack", "title": "Batteries", "cards": [
        {"type": "vertical-stack", "title": "Spares", "cards": [tile("light.a")]},
    ]})
    assert content_height(node, 400.0) == pytest.approx(56.0 + 2 * HEADER, abs=0.01)
    outer, inner = place_descendants(
        node, rect_of(node, height=content_height(node, 400.0)), content_height
    )
    assert outer.y == pytest.approx(20.0 + HEADER, abs=0.01)
    assert outer.height == pytest.approx(56.0 + HEADER, abs=0.01)
    assert inner.y == pytest.approx(20.0 + 2 * HEADER, abs=0.01)
    assert inner.height == 56.0


def test_a_titled_container_with_no_shown_child_is_its_header() -> None:
    empty = stack("vertical-stack", 0, title="Batteries")
    assert children(empty) == ()
    assert content_height(empty, 400.0) == HEADER
    hidden_all = stack("horizontal-stack", 2, title="Batteries")
    assert content_height(hidden_all, 400.0, visible=lambda _n: False) == HEADER
    assert children(hidden_all, visible=lambda _n: False) == ()


def test_a_titled_container_past_the_depth_bound_has_no_header() -> None:
    node = stack("vertical-stack", 1, title="Batteries")
    assert content_height(node, 400.0, depth=MAX_CONTAINER_DEPTH) == ROW_HEIGHT


def nest(depth: int) -> CardNode:
    config: dict[str, Any] = tile("light.deep")
    for _ in range(depth):
        config = {"type": "vertical-stack", "cards": [config]}
    return card(config)


def test_depth_bound_stops_expanding() -> None:
    inside = nest(MAX_CONTAINER_DEPTH)  # 8 containers, the innermost holds the tile
    assert len(place_descendants(inside, rect_of(inside), content_height)) == (
        MAX_CONTAINER_DEPTH
    )
    assert content_height(inside, 400.0) == 56.0
    beyond = nest(MAX_CONTAINER_DEPTH + 3)
    placed = place_descendants(beyond, rect_of(beyond), content_height)
    assert len(placed) == MAX_CONTAINER_DEPTH  # the containers past the bound are not expanded
    assert content_height(beyond, 400.0) == 56.0  # ROW_HEIGHT stands for the unexpanded part
    assert place_children(inside, rect_of(inside), content_height, depth=MAX_CONTAINER_DEPTH) == ()


def test_child_count_is_bounded() -> None:
    node = stack("vertical-stack", MAX_CONTAINER_CHILDREN + 5)
    assert len(children(node)) == MAX_CONTAINER_CHILDREN


def test_a_card_that_is_not_a_container_has_no_children() -> None:
    node = card(tile("light.a"))
    assert children(node) == ()


def test_hostile_widths_do_not_raise() -> None:
    node = stack("grid", 3, columns=2)
    for width in (float("nan"), float("inf"), -50.0, 0.0):
        placed = children(node, width)
        assert all(p.width >= 0 and p.height >= 0 for p in placed)
        assert content_height(node, width) >= 0.0


def _tool() -> Any:
    spec = importlib.util.spec_from_file_location(
        "regen_geometry_golden", REPO / "tools" / "regen_geometry_golden.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _flat(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            out.update(_flat(item, f"{prefix}.{key}"))
        return out
    if isinstance(value, list):
        out = {}
        for i, item in enumerate(value):
            out.update(_flat(item, f"{prefix}[{i}]"))
        return out
    return {prefix: value}


def test_nested_rectangles_match_the_golden_within_a_hundredth() -> None:
    golden = json.loads(GOLDEN.read_text(encoding="ascii"))["nested"]
    actual = _tool().nested_cases()
    want, got = _flat(golden), _flat(actual)
    assert want.keys() == got.keys()
    for key, value in want.items():
        if isinstance(value, float):
            assert got[key] == pytest.approx(value, abs=0.01), key
        else:
            assert got[key] == value, key


def test_golden_nested_values_checked_by_hand() -> None:
    nested = json.loads(GOLDEN.read_text(encoding="ascii"))["nested"]
    horizontal = nested["scenario_horizontal_stack"]["children"]
    assert [c["width"] for c in horizontal] == [234.75, 234.75]  # (477.5 - 8) / 2
    assert horizontal[1]["x"] == 242.75
    deep = nested["two_deep_stack"]
    assert deep["height"] == 56.0 + 8 + 120.0 + 8 + 56.0  # the grid is two 56 px rows and a gap
    assert nested["hidden_child_closes_gap"]["children"][1]["y"] == 64.0
    assert nested["scenario_grid_two_columns_square"]["height"] == 477.5

