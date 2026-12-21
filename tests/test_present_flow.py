"""The static power flow card's node values, home balance, geometry and view (M3.10, C56)."""

import math
from collections.abc import Mapping
from typing import Any

import pytest

from hapanel.engine.ha.registries import EntityEntry, Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.layout import FLOW_HEIGHT, content_height
from hapanel.engine.present.charts import ChartBox
from hapanel.engine.present.flow import (
    MAX_FLOW_INDIVIDUALS,
    MAX_SCANNED_INDIVIDUALS,
    FlowNode,
    flow_geometry,
    read_flow,
)
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    FLOW_NOTE_CUT,
    FLOW_NOTE_EMPTY,
    FlowView,
    Rect,
    flow_view,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

TOKENS = ThemeTokens()
FLOW_PATH = "views[0].sections[0].cards[0]"


def _store(**states: tuple[str, str | None]) -> EntityStore:
    """`name=(state, unit)` becomes `sensor.name`."""
    store = EntityStore()
    for name, (state, unit) in states.items():
        attributes: dict[str, Any] = {"friendly_name": f"Friendly {name}"}
        if unit is not None:
            attributes["unit_of_measurement"] = unit
        store._set(EntityState(f"sensor.{name}", state, attributes))
    return store


def _texts(fields: Mapping[str, Any], store: EntityStore, regs: Registries | None = None) -> Any:
    data = read_flow({"entities": fields}, store, regs or Registries())
    return {n.key: n.value_text for n in data.nodes}


def _node(entities: Any = None, **fields: Any) -> CardNode:
    """The card as the importer freezes it (lists become tuples)."""
    card: dict[str, Any] = {"type": "custom:power-flow-card-plus", **fields}
    if entities is not None:
        card["entities"] = entities
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [card]}]}]}
    model, _digest = _import(raw, Registries(), {})
    return model.views[0].sections[0].cards[0]


def _home(fields: Mapping[str, Any], store: EntityStore) -> str:
    return str(_texts(fields, store)["home"])


# --- node values -----------------------------------------------------------------------------


def test_string_entities_show_their_own_state_text_with_unit() -> None:
    store = _store(g=("300", "W"), s=("1200", "W"), b=("-200", "W"), h=("1100", "W"))
    fields = {
        "grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"},
        "battery": {"entity": "sensor.b"}, "home": {"entity": "sensor.h"},
    }
    data = read_flow({"entities": fields}, store, Registries())
    assert [n.key for n in data.nodes] == ["grid", "solar", "battery", "home"]
    assert [n.value_text for n in data.nodes[:3]] == ["300 W", "1200 W", "-200 W"]  # signed, as is
    assert [n.name for n in data.nodes] == ["Grid", "Solar", "Battery", "Home"]
    assert all(n.available for n in data.nodes[:3])


def test_registry_precision_is_used_and_nothing_is_rescaled() -> None:
    store = _store(g=("1234.5678", "W"), s=("2", "kW"))
    regs = Registries(entities={"sensor.g": EntityEntry("sensor.g", display_precision=1)})
    texts = _texts({"grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"}}, store, regs)
    assert (texts["grid"], texts["solar"]) == ("1234.6 W", "2 kW")


def test_a_map_entity_shows_both_texts() -> None:
    store = _store(i=("400", "W"), o=("100", "W"))
    data = read_flow(
        {"entities": {"grid": {"entity": {"consumption": "sensor.i", "production": "sensor.o"}}}},
        store, Registries(),
    )
    grid = data.nodes[0]
    assert (grid.value_text, grid.extra_text, grid.available) == ("400 W", "100 W", True)


def test_a_map_with_one_side_and_a_map_with_none() -> None:
    store = _store(o=("100", "W"))
    one = read_flow({"entities": {"grid": {"entity": {"production": "sensor.o"}}}}, store,
                    Registries())
    assert (one.nodes[0].value_text, one.nodes[0].extra_text) == ("", "100 W")  # not an import
    none = read_flow({"entities": {"grid": {"entity": {"consumption": 5}}}}, store, Registries())
    assert [(n.key, n.value_text) for n in none.nodes] == [("home", "Unknown")]  # never a sum


def test_configured_names_and_friendly_names_are_cleaned() -> None:
    store = _store(a=("5", "W"))
    data = read_flow(
        {"entities": {
            "grid": {"entity": "sensor.a", "name": "  Mains\x00\n  "},
            "individual": [{"entity": "sensor.a"}, {"entity": "sensor.a", "name": "Oven"}],
        }},
        store, Registries(),
    )
    names = {n.key: n.name for n in data.nodes}
    assert names["grid"] == "Mains"
    assert "\x00" not in names["grid"] and "\n" not in names["grid"]
    assert (names["individual0"], names["individual1"]) == ("Friendly a", "Oven")


def test_unavailable_unknown_and_missing_nodes() -> None:
    store = _store(a=("unavailable", "W"), u=("unknown", "W"), t=("on", None))
    fields = {
        "grid": {"entity": "sensor.a"}, "solar": {"entity": "sensor.u"},
        "battery": {"entity": "sensor.missing"},
        "individual": [{"entity": "sensor.t"}],
    }
    data = read_flow({"entities": fields}, store, Registries())
    by_key = {n.key: n for n in data.nodes}
    assert (by_key["grid"].value_text, by_key["grid"].available) == ("Unavailable", False)
    assert (by_key["solar"].value_text, by_key["solar"].available) == ("Unknown", False)
    assert (by_key["battery"].value_text, by_key["battery"].available) == ("Unavailable", False)
    assert by_key["individual0"].value_text == "on" and by_key["individual0"].available


# --- the home balance ---------------------------------------------------------------------------

BALANCE = [
    # (states, fields, home text)
    pytest.param(
        {"g": ("500", "W")}, {"grid": "g"}, "500 W", id="import"),
    pytest.param(
        {"g": ("-300", "W"), "s": ("1000", "W")}, {"grid": "g", "solar": "s"}, "700 W",
        id="export"),
    pytest.param(
        {"b": ("-200", "W"), "s": ("1000", "W")}, {"battery": "b", "solar": "s"}, "800 W",
        id="charging"),
    pytest.param(
        {"b": ("300", "W"), "s": ("1000", "W")}, {"battery": "b", "solar": "s"}, "1300 W",
        id="discharging"),
    pytest.param(
        {"g": ("0.5", "kW"), "s": ("200", "W")}, {"grid": "g", "solar": "s"}, "0.70 kW",
        id="mixed W and kW"),
    pytest.param(
        {"g": ("1", "MW"), "s": ("500", "kW")}, {"grid": "g", "solar": "s"}, "1.50 MW",
        id="MW and kW"),
    pytest.param(
        {"g": ("1", "kWh"), "s": ("500", "Wh")}, {"grid": "g", "solar": "s"}, "1.50 kWh",
        id="energy"),
    pytest.param(
        {"g": ("500", "W"), "s": ("5", "kWh")}, {"grid": "g", "solar": "s"}, "Unknown",
        id="power with energy"),
    pytest.param(
        {"g": ("500", "W"), "s": ("unavailable", "W")}, {"grid": "g", "solar": "s"}, "Unknown",
        id="one source unavailable"),
    pytest.param(
        {"g": ("500", "W"), "s": ("unknown", "W")}, {"grid": "g", "solar": "s"}, "Unknown",
        id="one source unknown"),
    pytest.param(
        {"g": ("500", None)}, {"grid": "g"}, "Unknown", id="no unit"),
    pytest.param(
        {"g": ("500", "A")}, {"grid": "g"}, "Unknown", id="not a power unit"),
    pytest.param(
        {"g": ("abc", "W")}, {"grid": "g"}, "Unknown", id="not a number"),
    pytest.param(
        {"g": ("-500", "W")}, {"grid": "g"}, "0 W", id="clamped at 0"),
    pytest.param(
        {"g": ("nan", "W")}, {"grid": "g"}, "Unknown", id="nan"),
    pytest.param(
        {"g": ("1e999", "W")}, {"grid": "g"}, "Unknown", id="out of range"),
]


@pytest.mark.parametrize(("states", "sources", "expected"), BALANCE)
def test_the_home_balance(
    states: dict[str, tuple[str, str | None]], sources: dict[str, str], expected: str
) -> None:
    fields = {key: {"entity": f"sensor.{name}"} for key, name in sources.items()}
    assert _home(fields, _store(**states)) == expected


def test_the_home_balance_with_map_entities() -> None:
    store = _store(i=("400", "W"), o=("100", "W"), s=("200", "W"), bi=("50", "W"), bo=("30", "W"))
    fields = {
        "grid": {"entity": {"consumption": "sensor.i", "production": "sensor.o"}},
        "solar": {"entity": "sensor.s"},
        "battery": {"entity": {"consumption": "sensor.bo", "production": "sensor.bi"}},
    }
    assert _home(fields, store) == "480 W"  # 400 - 100 + 200 + 30 - 50


def test_a_home_with_no_sources_is_unknown() -> None:
    store = _store(h=("5", "W"))
    data = read_flow({"entities": {"home": {"entity": "sensor.h"}}}, store, Registries())
    assert [(n.key, n.value_text) for n in data.nodes] == [("home", "Unknown")]


def test_an_unusable_unit_never_gives_a_partial_sum() -> None:
    store = _store(g=("500", "W"), s=("5", "kWh"), t=("100", "W"))
    fields = {"grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"},
              "battery": {"entity": "sensor.t"}}
    data = read_flow({"entities": fields}, store, Registries())
    home = data.nodes[-1]
    assert (home.value_text, home.available) == ("Unknown", False)


def test_subtract_individual() -> None:
    store = _store(g=("1000", "W"), a=("150", "W"), b=("0.1", "kW"))
    fields = {
        "grid": {"entity": "sensor.g"}, "home": {"subtract_individual": True},
        "individual": [{"entity": "sensor.a"}, {"entity": "sensor.b"}],
    }
    assert _home(fields, store) == "750 W"
    fields["home"] = {}
    assert _home(fields, store) == "1000 W"  # not subtracted by default


def test_subtract_individual_clamps_and_needs_every_individual() -> None:
    store = _store(g=("100", "W"), a=("150", "W"), n=("unavailable", "W"))
    fields = {"grid": {"entity": "sensor.g"}, "home": {"subtract_individual": True},
              "individual": [{"entity": "sensor.a"}]}
    assert _home(fields, store) == "0 W"
    fields["individual"] = [{"entity": "sensor.a"}, {"entity": "sensor.n"}]
    assert _home(fields, store) == "Unknown"


def test_override_state_shows_the_home_entity() -> None:
    store = _store(g=("1000", "W"), h=("1.5", "kW"), x=("unavailable", "W"))
    fields = {"grid": {"entity": "sensor.g"},
              "home": {"entity": "sensor.h", "override_state": True}}
    assert _home(fields, store) == "1.5 kW"
    fields["home"] = {"entity": "sensor.h"}  # without the flag the balance is used
    assert _home(fields, store) == "1000 W"
    fields["home"] = {"entity": "sensor.x", "override_state": True}
    data = read_flow({"entities": fields}, store, Registries())
    assert (data.nodes[-1].value_text, data.nodes[-1].available) == ("Unavailable", False)
    fields["home"] = {"override_state": True}  # no entity to show: the balance
    assert _home(fields, store) == "1000 W"


# --- bounds and malformed options --------------------------------------------------------------


def _many(count: int) -> tuple[EntityStore, dict[str, Any]]:
    store = _store(**{f"d{i}": ("10", "W") for i in range(count)})
    return store, {"individual": [{"entity": f"sensor.d{i}"} for i in range(count)]}


def test_individuals_are_bounded_and_the_cut_is_reported() -> None:
    store, fields = _many(MAX_FLOW_INDIVIDUALS)
    data = read_flow({"entities": fields}, store, Registries())
    assert len(data.nodes) == 1 + MAX_FLOW_INDIVIDUALS and not data.cut
    store, fields = _many(MAX_FLOW_INDIVIDUALS + 1)
    data = read_flow({"entities": fields}, store, Registries())
    assert len(data.nodes) == 1 + MAX_FLOW_INDIVIDUALS and data.cut
    assert sum(n.key.startswith("individual") for n in data.nodes) == MAX_FLOW_INDIVIDUALS


def test_the_most_nodes_is_four_plus_the_individual_bound() -> None:
    store, fields = _many(500)
    fields |= {key: {"entity": "sensor.d0"} for key in ("grid", "solar", "battery", "home")}
    data = read_flow({"entities": fields}, store, Registries())
    assert len(data.nodes) == 4 + MAX_FLOW_INDIVIDUALS and data.cut


def test_a_cut_list_keeps_subtracting_the_scanned_devices_and_a_scan_overflow_is_unknown() -> None:
    store, fields = _many(MAX_FLOW_INDIVIDUALS + 2)
    store._set(EntityState("sensor.g", "1000", {"unit_of_measurement": "W"}))
    fields |= {"grid": {"entity": "sensor.g"}, "home": {"subtract_individual": True}}
    texts = _texts(fields, store)
    assert texts["home"] == f"{1000 - 10 * (MAX_FLOW_INDIVIDUALS + 2)} W"  # the dropped ones too
    store, more = _many(MAX_SCANNED_INDIVIDUALS + 1)
    store._set(EntityState("sensor.g", "1000", {"unit_of_measurement": "W"}))
    more |= {"grid": {"entity": "sensor.g"}, "home": {"subtract_individual": True}}
    assert _texts(more, store)["home"] == "Unknown"  # never a partial sum


@pytest.mark.parametrize(
    "entities",
    [
        None, 5, "x", [], {}, {"grid": 5}, {"grid": {"entity": 5}}, {"grid": {"entity": []}},
        {"grid": {"entity": {"consumption": None, "production": {}}}},
        {"solar": {"entity": {"consumption": "sensor.a"}}},
        {"battery": {"entity": ""}}, {"home": 7}, {"home": {"entity": ["x"]}},
        {"individual": 5}, {"individual": [None, 5, "x", {}, {"entity": 3}, {"entity": ""}]},
        {"individual": {"entity": "sensor.a"}},
        {"grid": {"entity": "x" * 1000, "name": 7}},
        {"grid": {"entity": "sensor.a", "name": ["list"]}, "home": {"subtract_individual": "yes"}},
    ],
)
def test_malformed_entities_never_raise(entities: object) -> None:
    store = _store(a=("5", "W"))
    data = read_flow({"entities": entities}, store, Registries())
    assert len(data.nodes) <= 4 + MAX_FLOW_INDIVIDUALS
    assert read_flow({}, store, Registries()).nodes == ()
    assert all(isinstance(n.value_text, str) and len(n.value_text) <= 64 for n in data.nodes)


def _home_of(entities: dict[str, Any], **states: tuple[str, str | None]) -> tuple[str, str]:
    data = read_flow({"entities": entities}, _store(**states), Registries())
    home = next(n for n in data.nodes if n.key == "home")
    return home.value_text, ",".join(n.key for n in data.nodes)


def test_an_unreadable_source_makes_home_unknown_not_a_partial_sum() -> None:
    grid = {"entity": "sensor.g"}
    states = {"g": ("300", "W"), "s": ("5", "W")}
    assert _home_of({"grid": grid}, **states)[0] == "300 W"
    bad_solars: list[object] = [
        {"entity": {"consumption": 5}}, {"entity": 5}, "text", {"entity": {"production": 7}},
    ]
    for solar in bad_solars:
        assert _home_of({"grid": grid, "solar": solar}, **states)[0] == "Unknown"
    assert _home_of({"grid": {"entity": {"consumption": "sensor.g", "production": 5}}},
                 **states)[0] == "Unknown"
    for bad in ({"entity": 5}, "text", {"entity": {}}, {"entity": {"consumption": 5}}):
        assert _home_of({"grid": grid, "battery": bad}, **states)[0] == "Unknown"
    unset: list[Any] = [None, {}, {"name": "x"}]
    for config in unset:  # not configured: no source to lose
        assert _home_of({"grid": grid, "solar": config}, **states)[0] == "300 W"


def test_a_map_for_solar_and_for_an_individual_is_read() -> None:
    states = {"g": ("300", "W"), "p": ("100", "W"), "d": ("40", "W")}
    text, keys = _home_of(
        {"grid": {"entity": "sensor.g"}, "solar": {"entity": {"consumption": "sensor.p"}}}, **states
    )
    assert (text, keys) == ("400 W", "grid,solar,home")
    both = {"home": {"subtract_individual": True},
            "individual": [{"entity": {"consumption": "sensor.d"}}]}
    text, keys = _home_of({"grid": {"entity": "sensor.g"}, **both}, **states)
    assert (text, keys) == ("260 W", "grid,home,individual0")
    broken = {"home": {"subtract_individual": True}, "individual": [{"entity": {"consumption": 5}}]}
    assert _home_of({"grid": {"entity": "sensor.g"}, **broken}, **states)[0] == "Unknown"
    broken["individual"] = [5]
    assert _home_of({"grid": {"entity": "sensor.g"}, **broken}, **states)[0] == "Unknown"


def test_a_half_available_map_is_drawn_disabled() -> None:
    store = _store(i=("100", "W"), o=("unavailable", "W"))
    data = read_flow(
        {"entities": {"grid": {"entity": {"consumption": "sensor.o", "production": "sensor.i"}}}},
        store, Registries(),
    )
    grid = data.nodes[0]
    assert (grid.value_text, grid.extra_text, grid.available) == ("Unavailable", "100 W", False)


@pytest.mark.parametrize("size", [(335.0, 268.0), (150.0, 100.0), (20.0, 20.0), (468.0, 120.0),
                                  (336.0, 268.0), (468.0, 166.0)])
def test_nodes_never_overlap_nor_leave_the_box(size: tuple[float, float]) -> None:
    box = ChartBox(8.0, 8.0, *size)
    placed, _ = flow_geometry(_full(MAX_FLOW_INDIVIDUALS), box)
    for i, a in enumerate(placed):
        assert box.x <= a.x and a.x + a.width <= box.x + box.width + 0.01
        assert box.y <= a.y and a.y + a.height <= box.y + box.height + 0.01
        for b in placed[i + 1:]:
            assert not _overlap(a, b), (a.key, b.key)


# --- geometry ----------------------------------------------------------------------------------

BOX = ChartBox(16.0, 16.0, 368.0, 268.0)


def _full(individuals: int = 2) -> tuple[FlowNode, ...]:
    keys = ["grid", "solar", "battery", "home"] + [f"individual{i}" for i in range(individuals)]
    return tuple(FlowNode(k, k, "1 W", "", True) for k in keys)


def _overlap(a: FlowNode, b: FlowNode) -> bool:
    return (
        a.x < b.x + b.width and b.x < a.x + a.width
        and a.y < b.y + b.height and b.y < a.y + a.height
    )


@pytest.mark.parametrize("individuals", [0, 1, 2, MAX_FLOW_INDIVIDUALS])
def test_nodes_are_inside_the_box_and_do_not_overlap(individuals: int) -> None:
    placed, edges = flow_geometry(_full(individuals), BOX)
    for n in placed:
        assert BOX.x <= n.x and n.x + n.width <= BOX.x + BOX.width + 0.01, n.key
        assert BOX.y <= n.y and n.y + n.height <= BOX.y + BOX.height + 0.01, n.key
        assert n.width > 0 and n.height > 0
    for i, a in enumerate(placed):
        assert not any(_overlap(a, b) for b in placed[i + 1:]), a.key
    assert len(edges) == len(placed) - 1  # one edge to home from every other node


def test_edges_are_straight_to_the_home_centre_and_inside_the_box() -> None:
    placed, edges = flow_geometry(_full(2), BOX)
    home = next(n for n in placed if n.key == "home")
    centre = (round(home.x + home.width / 2, 2), round(home.y + home.height / 2, 2))
    for edge in edges:
        assert len(edge.points) == 4  # straight: two points
        assert edge.points[2:] == pytest.approx(centre, abs=0.01)
        xs, ys = edge.points[0::2], edge.points[1::2]
        assert all(BOX.x <= x <= BOX.x + BOX.width for x in xs)
        assert all(BOX.y <= y <= BOX.y + BOX.height for y in ys)


@pytest.mark.parametrize(
    "box",
    [
        ChartBox(0, 0, 0, 0), ChartBox(0, 0, 20, 20), ChartBox(math.nan, math.inf, -5, math.nan),
        ChartBox(1e12, -1e12, 1e15, 1e15), ChartBox(5, 5, 3000, 3000),
    ],
)
def test_geometry_is_finite_and_clamped_for_any_box(box: ChartBox) -> None:
    from hapanel.engine.present.charts import sane_box

    bx, by, bw, bh = sane_box(box)
    placed, edges = flow_geometry(_full(MAX_FLOW_INDIVIDUALS), box)
    for n in placed:
        for value in (n.x, n.y, n.width, n.height):
            assert math.isfinite(value)
        assert bx <= n.x <= bx + bw and by <= n.y <= by + bh
        assert 0.0 <= n.width <= bw and 0.0 <= n.height <= bh
    for edge in edges:
        assert all(math.isfinite(c) for c in edge.points)


def test_no_home_node_means_no_edges() -> None:
    placed, edges = flow_geometry((FlowNode("grid", "g", "1", "", True),), BOX)
    assert len(placed) == 1 and edges == ()


# --- the view ----------------------------------------------------------------------------------


def test_the_view_colours_unavailable_nodes_with_the_disabled_colours() -> None:
    store = _store(g=("300", "W"), s=("unavailable", "W"))
    node = _node({"grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"}})
    view = flow_view(node, Rect(0, 0, 400, 300), True, store, Registries(), TOKENS)
    by_key = {n.key: n for n in view.nodes}
    assert by_key["grid"].value_color == TOKENS.primary_text
    assert by_key["grid"].name_color == TOKENS.secondary_text
    solar = by_key["solar"]
    assert solar.value_color == solar.name_color == TOKENS.disabled_text
    assert solar.icon_color == TOKENS.state_icon
    assert by_key["home"].value_color == TOKENS.disabled_text  # Unknown: not red
    assert all(TOKENS.error not in (n.value_color, n.name_color, n.icon_color)
               for n in view.nodes)
    assert view.has_data and view.note == "" and not view.interactive


def test_the_view_gives_each_node_kind_its_fixed_glyph_and_none_without_a_table() -> None:
    store = _store(g=("300", "W"))
    node = _node({"grid": {"entity": "sensor.g"}, "individual": [{"entity": "sensor.g"}]})
    table = {"transmission-tower": 0xF0001, "home": 0xF0002, "power-plug": 0xF0003}
    view = flow_view(node, Rect(0, 0, 400, 300), True, store, Registries(), TOKENS, table)
    assert {n.key: n.icon_glyph for n in view.nodes} == {
        "grid": chr(0xF0001), "home": chr(0xF0002), "individual0": chr(0xF0003),
    }
    bare = flow_view(node, Rect(0, 0, 400, 300), True, store, Registries(), TOKENS)
    assert {n.icon_glyph for n in bare.nodes} == {""}


def test_the_view_notes() -> None:
    store, fields = _many(MAX_FLOW_INDIVIDUALS + 1)
    view = flow_view(_node(fields), Rect(0, 0, 400, 300), True, store, Registries(), TOKENS)
    assert view.note == FLOW_NOTE_CUT == "Some devices are not shown"
    empty = flow_view(
        _node({}), Rect(0, 0, 400, 300), True, EntityStore(), Registries(), TOKENS,
    )
    assert empty.note == FLOW_NOTE_EMPTY and not empty.has_data and empty.nodes == ()


def test_the_view_stays_inside_the_card_for_any_rect() -> None:
    store, fields = _many(3)
    for rect in (Rect(0, 0, 400, 300), Rect(0, 0, 10, 10), Rect(0, 0, 0, 0),
                 Rect(0, 0, math.nan, math.inf)):
        view = flow_view(_node(fields), rect, True, store, Registries(), TOKENS)
        px, py, pw, ph = view.plot.x, view.plot.y, view.plot.width, view.plot.height
        for n in view.nodes:
            assert px <= n.x and n.x + n.width <= px + pw + 0.01
            assert py <= n.y and n.y + n.height <= py + ph + 0.01


def test_the_view_does_not_depend_on_anything_but_the_store() -> None:
    store, fields = _many(2)
    one = flow_view(_node(fields), Rect(0, 0, 400, 300), True, store, Registries(), TOKENS)
    two = flow_view(_node(fields), Rect(0, 0, 400, 300), True, store, Registries(), TOKENS)
    assert one == two


def test_a_power_flow_card_is_a_fixed_height() -> None:
    node = _node({"grid": {"entity": "sensor.g"}})
    assert content_height(node, 320.0, 999.0) == FLOW_HEIGHT


# --- the presenter -----------------------------------------------------------------------------


def _model() -> Any:
    cards = [
        {
            "type": "custom:power-flow-card-plus", "title": "Flow", "grid_options": {"rows": 4},
            "entities": {
                "grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"},
                "home": {"subtract_individual": True},
                "individual": [{"entity": "sensor.a"}],
            },
        },
        {"type": "tile", "entity": "light.a"},
    ]
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": cards}]}]}
    return _import(raw, Registries(), {})


class _Rig:
    def __init__(self, codepoints: dict[str, int] | None = None) -> None:
        self.updates: list[PresenterUpdate] = []
        self.store = _store(g=("300", "W"), s=("1200", "W"), a=("200", "W"))
        self.store._set(EntityState("light.a", "on", {}))
        self.presenter = Presenter(
            self.store, Registries(), TOKENS, 1000.0, self.updates.append, codepoints=codepoints
        )
        self.presenter.on_model(*_model())
        self.updates.clear()

    def push(self, state: EntityState) -> list[Any]:
        self.store._set(state)
        self.presenter.on_changes([Change(state.entity_id, ChangeKind.CHANGED)])
        deltas = [d for u in self.updates for d in u.deltas]
        self.updates.clear()
        return deltas

    def view(self) -> FlowView:
        snap = self.presenter.snapshot()
        assert snap is not None
        (view,) = [v for v in snap.views if isinstance(v, FlowView)]
        return view


def test_a_flow_card_is_drawn_not_a_placeholder() -> None:
    rig = _Rig()
    snap = rig.presenter.snapshot()
    assert snap is not None and snap.tree is not None
    assert snap.tree.types[0] == "flow"
    assert {n.key: n.value_text for n in rig.view().nodes}["home"] == "1300 W"


def test_the_presenter_gives_its_codepoint_table_to_the_flow_view() -> None:
    table = {"transmission-tower": 0xF0001, "solar-power": 0xF0004, "home": 0xF0002,
             "power-plug": 0xF0003}
    rig = _Rig(table)
    glyphs = {n.key: n.icon_glyph for n in rig.view().nodes}
    assert glyphs == {
        "grid": chr(0xF0001), "solar": chr(0xF0004), "home": chr(0xF0002),
        "individual0": chr(0xF0003),
    }
    assert {n.icon_glyph for n in _Rig().view().nodes} == {""}


def test_a_change_of_one_entity_updates_only_the_flow_card_and_its_changed_fields() -> None:
    rig = _Rig()
    deltas = rig.push(EntityState("sensor.s", "900", {"unit_of_measurement": "W"}))
    assert [d.path for d in deltas] == [FLOW_PATH]
    assert set(dict(deltas[0].changes)) == {"nodes"}  # edges, plot and note are unchanged
    nodes = {n.key: n.value_text for n in rig.view().nodes}
    assert (nodes["solar"], nodes["home"]) == ("900 W", "1000 W")


def test_an_unrelated_change_and_a_repeated_state_send_nothing() -> None:
    rig = _Rig()
    assert FLOW_PATH not in [d.path for d in rig.push(EntityState("light.a", "off", {}))]
    rig.push(EntityState("sensor.s", "900", {"unit_of_measurement": "W"}))
    assert rig.push(EntityState("sensor.s", "900", {"unit_of_measurement": "W"})) == []


def test_a_rebuilt_presenter_shows_the_stored_values() -> None:
    rig = _Rig()
    rig.presenter.on_model(*_model())
    assert {n.key: n.value_text for n in rig.view().nodes}["grid"] == "300 W"


# --- the synthetic scenario ----------------------------------------------------------------------


def test_the_scenarios_only_placeholder_left_is_the_picture_glance_card() -> None:
    from hapanel.engine.present.views import PlaceholderView, RadarView
    from test_presenter import Rig

    snap = Rig().presenter.snapshot()
    assert snap is not None
    left = sorted(v.type_name for v in snap.views if isinstance(v, PlaceholderView))
    assert left == ["picture-glance"]  # M3.11 picture-glance; the radar card is a RadarView
    assert sum(isinstance(v, RadarView) for v in snap.views) == 1


def test_the_scenarios_flow_card_has_values_and_nodes_that_do_not_overlap() -> None:
    from test_presenter import Rig

    rig = Rig()
    snap = rig.presenter.snapshot()
    assert snap is not None
    (view,) = [v for v in snap.views if isinstance(v, FlowView)]
    texts = {n.key: (n.name, n.value_text) for n in view.nodes}
    assert texts == {
        "grid": ("Grid", "300 W"), "solar": ("Solar", "1200 W"),
        "battery": ("Battery", "-200 W"), "home": ("Home", "1100 W"),  # 1300 less 150 and 50
        "individual0": ("Device A", "150 W"), "individual1": ("Fixture flow device b", "50 W"),
    }
    for i, a in enumerate(view.nodes):
        assert not any(_overlap(a, b) for b in view.nodes[i + 1:]), a.key
        assert view.plot.x <= a.x and a.x + a.width <= view.plot.x + view.plot.width + 0.01
        assert view.plot.y <= a.y and a.y + a.height <= view.plot.y + view.plot.height + 0.01


def test_an_individual_option_that_is_not_a_list_never_gives_a_wrong_home_value() -> None:
    store = _store(g=("300", "W"), a=("100", "W"))
    fields: dict[str, Any] = {
        "grid": {"entity": "sensor.g"}, "individual": {"entity": "sensor.a"},
    }
    assert _home(fields, store) == "300 W"
    assert read_flow({"entities": fields}, store, Registries()).cut
    assert _home(fields | {"home": {"subtract_individual": True}}, store) == "Unknown"


def test_an_unreadable_individual_is_said() -> None:
    store = _store(g=("300", "W"), a=("100", "W"))
    fields = {"grid": {"entity": "sensor.g"}, "individual": [{"entity": "sensor.a"}, 5]}
    data = read_flow({"entities": fields}, store, Registries())
    assert data.cut and [n.key for n in data.nodes] == ["grid", "home", "individual0"]


def test_invert_state_makes_the_home_balance_unknown() -> None:
    store = _store(g=("300", "W"), a=("100", "W"), h=("7", "W"))
    fields: dict[str, Any] = {"grid": {"entity": "sensor.g", "invert_state": True}}
    assert _texts(fields, store) == {"grid": "300 W", "home": "Unknown"}
    own = {"home": {"entity": "sensor.h", "override_state": True}}
    assert _home(fields | own, store) == "7 W"
    device: dict[str, Any] = {
        "grid": {"entity": "sensor.g"},
        "individual": [{"entity": "sensor.a", "invert_state": True}],
    }
    assert _home(device, store) == "300 W"
    assert _home(device | {"home": {"subtract_individual": True}}, store) == "Unknown"
