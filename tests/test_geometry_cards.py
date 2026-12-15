"""Card grid sizes and the section grid (PLAN.md 5.6, cards review G2)."""

from dataclasses import dataclass, replace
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
    Placement,
    content_height,
    default_grid_options,
    effective_grid_options,
    place_cards,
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


def test_heading_height_is_fixed() -> None:
    node = section([{"type": "heading", "heading": "x"}]).cards[0]
    assert content_height(node, float("nan"), 500.0) == HEADING_HEIGHT
