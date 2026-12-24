"""The power flow card's node values, home balance, geometry and view (M3.10, C56)."""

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
    NAME_HEIGHT,
    Flow,
    FlowNode,
    dot_seconds,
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


def test_one_entity_shows_the_size_and_the_direction() -> None:
    store = _store(g=("300", "W"), s=("1200", "W"), b=("-200", "W"), h=("1100", "W"))
    fields = {
        "grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"},
        "battery": {"entity": "sensor.b"}, "home": {"entity": "sensor.h"},
    }
    data = read_flow({"entities": fields}, store, Registries())
    assert [n.key for n in data.nodes] == ["grid", "solar", "battery", "home"]
    assert [n.value_text for n in data.nodes[:3]] == ["In 300 W", "1.2 kW", "In 200 W"]
    assert [n.name for n in data.nodes] == ["Grid", "Solar", "Battery", "Home"]
    assert all(n.available for n in data.nodes[:3])


def test_sizes_are_written_in_the_unit_that_fits() -> None:
    store = _store(g=("1234.5678", "W"), s=("2", "kW"))
    regs = Registries(entities={"sensor.g": EntityEntry("sensor.g", display_precision=1)})
    fields = {"grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"}}
    texts = _texts(fields, store, regs)
    assert (texts["grid"], texts["solar"]) == ("In 1.2 kW", "2.0 kW")
    options = {"entities": fields, "kilo_threshold": 1500, "w_decimals": 1, "kilo_decimals": 3}
    data = read_flow(options, store, regs)
    assert [n.value_text for n in data.nodes[:2]] == ["In 1234.6 W", "2.000 kW"]
    odd = {"entities": fields, "kilo_threshold": "x", "kilo_decimals": 1e99, "w_decimals": True}
    assert [n.value_text for n in read_flow(odd, store, regs).nodes[:2]] == [
        "In 1.23457 kW", "2.00000 kW"
    ]


def test_a_map_entity_shows_both_texts() -> None:
    store = _store(i=("400", "W"), o=("100", "W"))
    data = read_flow(
        {"entities": {"grid": {"entity": {"consumption": "sensor.i", "production": "sensor.o"}}}},
        store, Registries(),
    )
    grid = data.nodes[0]
    assert (grid.value_text, grid.extra_text, grid.available) == ("In 400 W", "Out 100 W", True)


def test_a_map_with_one_side_and_a_map_with_none() -> None:
    store = _store(o=("100", "W"))
    one = read_flow({"entities": {"grid": {"entity": {"production": "sensor.o"}}}}, store,
                    Registries())
    assert (one.nodes[0].value_text, one.nodes[0].extra_text) == ("Out 100 W", "")  # not an import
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
        {"b": ("300", "W"), "s": ("1000", "W")}, {"battery": "b", "solar": "s"}, "1.3 kW",
        id="discharging"),
    pytest.param(
        {"g": ("0.5", "kW"), "s": ("200", "W")}, {"grid": "g", "solar": "s"}, "700 W",
        id="mixed W and kW"),
    pytest.param(
        {"g": ("1", "MW"), "s": ("500", "kW")}, {"grid": "g", "solar": "s"}, "1.50 MW",
        id="MW and kW"),
    pytest.param(
        {"g": ("1", "kWh"), "s": ("500", "Wh")}, {"grid": "g", "solar": "s"}, "1.5 kWh",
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
    assert _home(fields, store) == "1.0 kW"  # not subtracted by default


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
    assert _home(fields, store) == "1.0 kW"
    fields["home"] = {"entity": "sensor.x", "override_state": True}
    data = read_flow({"entities": fields}, store, Registries())
    assert (data.nodes[-1].value_text, data.nodes[-1].available) == ("Unavailable", False)
    fields["home"] = {"override_state": True}  # no entity to show: the balance
    assert _home(fields, store) == "1.0 kW"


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
    assert (grid.value_text, grid.extra_text, grid.available) == ("Unavailable", "", False)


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


def _flows(individuals: int = 2) -> tuple[Flow, ...]:
    return tuple(Flow(k, "home", "#ffffff", 5.0) for k in ("grid", "solar", "battery")) + tuple(
        Flow("home", f"individual{i}", "#ffffff", 5.0) for i in range(individuals)
    )


def _overlap(a: FlowNode, b: FlowNode) -> bool:
    return (
        a.x < b.x + b.width and b.x < a.x + a.width
        and a.y < b.y + b.height and b.y < a.y + a.height
    )


@pytest.mark.parametrize("individuals", [0, 1, 2, MAX_FLOW_INDIVIDUALS])
def test_nodes_are_inside_the_box_and_do_not_overlap(individuals: int) -> None:
    placed, edges = flow_geometry(_full(individuals), BOX, _flows(individuals))
    for n in placed:
        assert BOX.x <= n.x and n.x + n.width <= BOX.x + BOX.width + 0.01, n.key
        assert BOX.y <= n.y and n.y + n.height <= BOX.y + BOX.height + 0.01, n.key
        assert n.width > 0 and n.height > 0
    for i, a in enumerate(placed):
        assert not any(_overlap(a, b) for b in placed[i + 1:]), a.key
    assert len(edges) == len(placed) - 1  # one edge to home from every other node


def test_edges_run_along_the_flow_between_the_circles_and_inside_the_box() -> None:
    placed, edges = flow_geometry(_full(2), BOX, _flows(2))
    home = next(n for n in placed if n.key == "home")
    centre = (home.x + home.width / 2, home.y + (home.height - NAME_HEIGHT) / 2)
    assert len(edges) == 5
    for index, edge in enumerate(edges):
        end = edge.points[2:] if index < 3 else edge.points[:2]  # home feeds the devices
        assert end == pytest.approx(centre, abs=0.01)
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
    placed, edges = flow_geometry(
        _full(MAX_FLOW_INDIVIDUALS), box, _flows(MAX_FLOW_INDIVIDUALS)
    )
    for n in placed:
        for value in (n.x, n.y, n.width, n.height):
            assert math.isfinite(value)
        assert bx <= n.x <= bx + bw and by <= n.y <= by + bh
        assert 0.0 <= n.width <= bw and 0.0 <= n.height <= bh
    for edge in edges:
        assert all(math.isfinite(c) for c in edge.points)


def test_without_a_battery_home_is_on_the_right_and_without_devices_at_the_bottom() -> None:
    nodes = tuple(n for n in _full(1) if n.key != "battery")
    by_key = {n.key: n for n in flow_geometry(nodes, BOX)[0]}
    assert by_key["home"].x + by_key["home"].width == BOX.x + BOX.width
    assert by_key["individual0"].y > by_key["home"].y == by_key["grid"].y
    by_key = {n.key: n for n in flow_geometry(nodes[:-1], BOX)[0]}
    assert by_key["home"].y + by_key["home"].height == BOX.y + BOX.height


def test_no_home_node_means_no_edges() -> None:
    placed, edges = flow_geometry((FlowNode("grid", "g", "1", "", True),), BOX, _flows(0))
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
    assert solar.icon_color == solar.color == TOKENS.disabled_text
    assert by_key["grid"].icon_color == by_key["grid"].color == "#488fc2"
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
    assert {n.key: n.value_text for n in rig.view().nodes}["home"] == "1.3 kW"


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
    assert set(dict(deltas[0].changes)) == {"nodes", "edges"}  # the solar dots slow down
    deltas = rig.push(EntityState("sensor.s", "901", {"unit_of_measurement": "W"}))
    assert set(dict(deltas[0].changes)) == {"nodes"}  # too small a step to restart the dots
    nodes = {n.key: n.value_text for n in rig.view().nodes}
    assert (nodes["solar"], nodes["home"]) == ("901 W", "1.0 kW")


def test_an_unrelated_change_and_a_repeated_state_send_nothing() -> None:
    rig = _Rig()
    assert FLOW_PATH not in [d.path for d in rig.push(EntityState("light.a", "off", {}))]
    rig.push(EntityState("sensor.s", "900", {"unit_of_measurement": "W"}))
    assert rig.push(EntityState("sensor.s", "900", {"unit_of_measurement": "W"})) == []


def test_a_rebuilt_presenter_shows_the_stored_values() -> None:
    rig = _Rig()
    rig.presenter.on_model(*_model())
    assert {n.key: n.value_text for n in rig.view().nodes}["grid"] == "In 300 W"


# --- the synthetic scenario ----------------------------------------------------------------------


def test_the_scenario_has_no_placeholder_left_and_one_radar_and_one_picture_glance() -> None:
    from hapanel.engine.present.views import PictureGlanceView, PlaceholderView, RadarView
    from test_presenter import Rig

    snap = Rig().presenter.snapshot()
    assert snap is not None
    assert not [v for v in snap.views if isinstance(v, PlaceholderView)]
    assert sum(isinstance(v, RadarView) for v in snap.views) == 1
    assert sum(isinstance(v, PictureGlanceView) for v in snap.views) == 1


def test_the_scenarios_flow_card_has_values_and_nodes_that_do_not_overlap() -> None:
    from test_presenter import Rig

    rig = Rig()
    snap = rig.presenter.snapshot()
    assert snap is not None
    (view,) = [v for v in snap.views if isinstance(v, FlowView)]
    texts = {n.key: (n.name, n.value_text) for n in view.nodes}
    assert texts == {
        "grid": ("Grid", "In 300 W"), "solar": ("Solar", "1.2 kW"),
        "battery": ("Battery", "In 200 W"), "home": ("Home", "1.1 kW"),  # 1300 less 150 and 50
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


# --- the card's own rules (v0.6.1) ----------------------------------------------------------------


def _flow_sizes(fields: Mapping[str, Any], store: EntityStore) -> dict[tuple[str, str], float]:
    flows = read_flow({"entities": fields}, store, Registries()).flows
    return {(f.source, f.target): f.amount for f in flows}


def test_invert_state_swaps_the_direction() -> None:
    store = _store(g=("300", "W"), s=("-900", "W"))
    fields: dict[str, Any] = {
        "grid": {"entity": "sensor.g", "invert_state": True},
        "solar": {"entity": "sensor.s", "invert_state": True},
    }
    assert _texts(fields, store) == {"grid": "Out 300 W", "solar": "900 W", "home": "600 W"}


def test_a_negative_solar_reading_counts_as_zero() -> None:
    store = _store(i=("10", "kWh"), o=("4", "kWh"), s=("-20", "kWh"))
    fields: dict[str, Any] = {
        "grid": {"entity": {"consumption": "sensor.i", "production": "sensor.o"}},
        "solar": {"entity": "sensor.s"},
    }
    assert _texts(fields, store) == {"grid": "In 10.0 kWh", "solar": "0 Wh", "home": "6.0 kWh"}
    fields["solar"]["invert_state"] = True
    assert _texts(fields, store)["solar"] == "20.0 kWh"
    assert _home(fields, store) == "26.0 kWh"


def test_exported_solar_is_a_flow_of_its_own() -> None:
    store = _store(g=("-900", "W"), s=("1000", "W"))
    fields = {"grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"}}
    assert _flow_sizes(fields, store) == {
        ("grid", "home"): 0.0, ("solar", "home"): 100.0, ("solar", "grid"): 900.0,
    }
    by_key = {n.key: n for n in read_flow({"entities": fields}, store, Registries()).nodes}
    assert (by_key["grid"].color, by_key["home"].color) == ("#8353d1", "#ff9800")


@pytest.mark.parametrize("grid", [-800.0, 0.0, 700.0])
@pytest.mark.parametrize("solar", [0.0, 500.0])
@pytest.mark.parametrize("battery", [-600.0, 0.0, 400.0])
def test_the_flows_never_give_more_than_the_sources(
    grid: float, solar: float, battery: float
) -> None:
    store = _store(g=(str(grid), "W"), s=(str(solar), "W"), b=(str(battery), "W"))
    fields = {"grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"},
              "battery": {"entity": "sensor.b"}}
    sizes = _flow_sizes(fields, store)
    for key, have in (("grid", grid), ("solar", solar), ("battery", battery)):
        assert sum(v for (source, _), v in sizes.items() if source == key) <= max(have, 0.0)
    home = sum(v for (_, sink), v in sizes.items() if sink == "home")
    assert home == pytest.approx(max(grid + solar + battery, 0.0))


def test_an_idle_device_is_left_out_unless_the_card_asks_for_it() -> None:
    store = _store(g=("300", "W"), a=("0.0", "W"), b=("-40", "W"), c=("3", "W"))
    fields = {"grid": {"entity": "sensor.g"}, "individual": [
        {"entity": "sensor.a"}, {"entity": "sensor.b"},
        {"entity": "sensor.c", "display_zero_tolerance": 5},
    ]}
    data = read_flow({"entities": fields}, store, Registries())
    assert [(n.name, n.value_text) for n in data.nodes[2:]] == [("Friendly b", "40 W")]
    assert not data.cut
    fields["individual"][0]["display_zero"] = True  # type: ignore[index]
    assert list(_texts(fields, store)) == ["grid", "home", "individual0", "individual1"]


def test_configured_colours_and_icons_are_read_and_bad_ones_are_not() -> None:
    store = _store(g=("300", "W"), s=("5", "W"), a=("9", "W"))
    fields = {
        "grid": {"entity": "sensor.g", "color": {"consumption": "#112233"}, "icon": "mdi:x"},
        "solar": {"entity": "sensor.s", "color": [255, 0, 300]},
        "individual": [{"entity": "sensor.a", "color": [1, 2, 3], "icon": ["mdi:y"]}],
    }
    nodes = {n.key: n for n in read_flow({"entities": fields}, store, Registries()).nodes}
    assert (nodes["grid"].color, nodes["grid"].icon) == ("#112233", "mdi:x")
    assert nodes["solar"].color == "#ff9800"
    assert (nodes["individual0"].color, nodes["individual0"].icon) == ("#010203", "")


def test_the_dots_are_faster_with_more_power_and_can_be_turned_off() -> None:
    assert dot_seconds(0.01, 175.0, {}) == 6.0
    assert dot_seconds(1000.0, 175.0, {}) == 3.5  # 3.38 in the README, in steps of 0.25
    assert dot_seconds(2000.0, 175.0, {}) == dot_seconds(9e9, 175.0, {}) == 0.75
    assert dot_seconds(0.0, 175.0, {}) == dot_seconds(500.0, 0.0, {}) == 0.0
    assert dot_seconds(500.0, 175.0, {"disable_dots": True}) == 0.0
    for value in (0, -5, 1e300, math.nan, "x"):
        for key in ("min_flow_rate", "max_flow_rate", "min_expected_power", "max_expected_power"):
            assert 0.5 <= dot_seconds(500.0, 175.0, {key: value}) <= 30.0


def test_unknown_values_stop_the_dots() -> None:
    store = _store(g=("300", "W"), s=("unavailable", "W"))
    node = _node({"grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"}})
    view = flow_view(node, Rect(0, 0, 400, 340), True, store, Registries(), TOKENS)
    assert [(e.active, e.seconds) for e in view.edges] == [(False, 0.0), (False, 0.0)]


def _outage(state: str = "on", **options: Any) -> Any:
    store = _store(g=("unavailable", "W"), s=("500", "W"), gen=("2000", "W"), out=(state, None))
    fields = {
        "grid": {"entity": "sensor.g", "power_outage": {"entity": "sensor.out", **options}},
        "solar": {"entity": "sensor.s"},
    }
    return read_flow({"entities": fields}, store, Registries())


def test_a_power_outage_takes_over_the_grid() -> None:
    data = _outage()
    grid, home = data.nodes[0], data.nodes[-1]
    assert (grid.value_text, grid.icon, grid.available) == (
        "Power outage", "mdi:transmission-tower-off", True
    )
    assert home.value_text == "500 W"
    assert [f.amount for f in data.flows if "grid" in (f.source, f.target)] == [0.0]
    named = _outage(label_alert="No <b>grid</b>", icon_alert="mdi:alert", color_alert=[219, 68, 55])
    assert (named.nodes[0].value_text, named.nodes[0].icon, named.nodes[0].color) == (
        "No <b>grid</b>", "mdi:alert", "#db4437"
    )


def test_a_generator_feeds_the_home_during_an_outage() -> None:
    data = _outage(entity_generator="sensor.gen")
    assert (data.nodes[0].value_text, data.nodes[-1].value_text) == ("2.0 kW", "2.5 kW")


def test_without_an_outage_the_grid_is_as_before() -> None:
    for data in (_outage("off"), _outage("unavailable"), _outage(state_alert="lost")):
        assert data.nodes[0].value_text == "Unavailable"
    assert _outage("lost", state_alert="lost").nodes[0].value_text == "Power outage"


def test_the_entities_of_an_outage_are_followed() -> None:
    node = _node({"grid": {"entity": "sensor.g", "power_outage": {
        "entity": "sensor.out", "entity_generator": "sensor.gen"}}})
    assert {"sensor.g", "sensor.out", "sensor.gen"} <= set(node.entity_refs)


def test_the_importer_keeps_the_unit_and_dot_options() -> None:
    store = _store(g=("1299", "W"))
    node = _node({"grid": {"entity": "sensor.g"}}, max_expected_power=10000, kilo_threshold=5000)
    assert (node.fields["max_expected_power"], node.fields["kilo_threshold"]) == (10000, 5000)
    view = flow_view(node, Rect(0, 0, 400, 340), True, store, Registries(), TOKENS)
    assert [n.value_text for n in view.nodes] == ["In 1299 W", "1299 W"]
    (edge,) = view.edges
    length = math.dist(edge.points[:2], edge.points[2:])
    assert edge.seconds == dot_seconds(1299.0, length, {"max_expected_power": 10000})
    assert edge.seconds != dot_seconds(1299.0, length, {})


def test_the_older_threshold_name_alone_keeps_the_default_threshold() -> None:
    store = _store(g=("1299", "W"))
    node = _node({"grid": {"entity": "sensor.g"}}, watt_threshold=5000)
    assert "watt_threshold" not in node.fields
    view = flow_view(node, Rect(0, 0, 400, 340), True, store, Registries(), TOKENS)
    assert [n.value_text for n in view.nodes] == ["In 1.3 kW", "1.3 kW"]


def test_a_number_too_large_for_a_float_gives_the_default() -> None:
    huge = 10**400
    store = _store(g=("1299", "W"))
    names = (
        "kilo_threshold", "mega_threshold", "base_decimals", "kilo_decimals", "mega_decimals",
        "min_flow_rate", "max_flow_rate", "min_expected_power", "max_expected_power",
    )
    node = _node({"grid": {"entity": "sensor.g"}}, **dict.fromkeys(names, huge))
    view = flow_view(node, Rect(0, 0, 400, 340), True, store, Registries(), TOKENS)
    assert [n.value_text for n in view.nodes] == ["In 1.3 kW", "1.3 kW"]
    (edge,) = view.edges
    assert edge.seconds == dot_seconds(1299.0, math.dist(edge.points[:2], edge.points[2:]), {})


def test_a_very_large_flow_rate_keeps_the_dots_in_their_range() -> None:
    for name in ("min_flow_rate", "max_flow_rate"):
        for huge in (1e308, -1e308, 10**308, -(10**308), 4e307):
            for amount in (50.0, 1299.0, 5000.0):
                assert 0.5 <= dot_seconds(amount, 250.0, {name: huge}) <= 30.0, (name, huge, amount)
    assert dot_seconds(50.0, 250.0, {"max_flow_rate": 1e308}) == 30.0
    assert dot_seconds(50.0, 250.0, {"max_flow_rate": -1e308}) == 0.5
    store = _store(g=("50", "W"))
    node = _node({"grid": {"entity": "sensor.g"}}, max_flow_rate=1e308)
    assert node.fields["max_flow_rate"] == 1e308
    view = flow_view(node, Rect(0, 0, 400, 340), True, store, Registries(), TOKENS)
    assert [e.seconds for e in view.edges] == [30.0]


# --- what a card switches off --------------------------------------------------------------------


def test_a_zero_solar_value_can_be_switched_off() -> None:
    def solar(state: str, **options: Any) -> str:
        fields = {"solar": {"entity": "sensor.s", **options}}
        return str(_texts(fields, _store(s=(state, "W")))["solar"])

    assert solar("-14", display_zero_state=False) == ""
    assert solar("-14") == solar("-14", display_zero_state=True) == "0 W"
    assert solar("3", display_zero_state=False, display_zero_tolerance=5) == ""
    assert solar("14", display_zero_state=False) == "14 W"
    assert solar("unavailable", display_zero_state=False) == "Unavailable"
    for other in (None, 0, "", "false"):  # only a literal false switches it off, as in the card
        assert solar("0", display_zero_state=other) == "0 W", other
    # solar only: the grid and the battery keep their value at 0
    off = {"entity": "sensor.s", "display_zero_state": False}
    texts = _texts({"grid": off, "solar": off, "battery": off}, _store(s=("0", "W")))
    assert texts == {"grid": "0 W", "solar": "", "battery": "0 W", "home": "0 W"}


def test_idle_lines_are_hidden_in_mode_hide() -> None:
    entities = {
        "grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s"},
        "battery": {"entity": "sensor.b"},
        "individual": [{"entity": "sensor.a", "display_zero": True}],
    }

    def lines(store: EntityStore, **options: Any) -> list[tuple[str, str]]:
        node = _node(entities, **options)
        data = read_flow(node.fields, store, Registries())
        view = flow_view(node, Rect(0, 0, 400, 340), True, store, Registries(), TOKENS)
        assert len(view.edges) == len(data.flows)
        return [(f.source, f.target) for f in data.flows]

    def store(g: str, s: str = "0", b: str = "0", a: str = "0") -> EntityStore:
        return _store(g=(g, "W"), s=(s, "W"), b=(b, "W"), a=(a, "W"))

    hide = {"display_zero_lines": {"mode": "hide"}}
    every = [
        ("grid", "home"), ("solar", "home"), ("battery", "home"), ("solar", "battery"),
        ("home", "individual0"),
    ]
    assert lines(store("1299")) == every
    assert lines(store("1299"), **hide) == [("grid", "home")]
    # all of the import charges the battery: the card keeps the grid to home line
    assert lines(store("500", b="-500"), **hide) == [("grid", "home")]
    assert lines(store("-900", s="1000", a="50"), **hide) == [
        ("solar", "home"), ("solar", "grid"), ("home", "individual0")
    ]
    # a line at 0 stays when the reading of its own source or device cannot be used
    assert lines(store("1299", s="unavailable"), **hide) == [
        ("grid", "home"), ("solar", "home"), ("solar", "battery")
    ]
    assert lines(store("0", b="unavailable"), **hide) == [("battery", "home")]
    assert lines(store("unavailable", a="50"), **hide) == [
        ("grid", "home"), ("home", "individual0")
    ]
    assert lines(store("1299", a="unavailable"), **hide) == [
        ("grid", "home"), ("home", "individual0")
    ]
    # while the split is not made, the lines of a source that gives something stay as well; a
    # source at a known 0 has none (grid and solar two lines up)
    assert lines(store("-200", s="500", b="unavailable"), **hide) == [
        ("solar", "home"), ("battery", "home"), ("solar", "battery")
    ]
    assert lines(store("unavailable", b="300"), **hide) == [("grid", "home"), ("battery", "home")]
    assert lines(store("unavailable", b="-300"), **hide) == [("grid", "home")]
    mixed = _store(g=("1299", "W"), s=("5", "Wh"), b=("0", "W"), a=("0", "W"))
    assert lines(mixed, **hide) == [("grid", "home"), ("solar", "home"), ("solar", "battery")]
    assert lines(mixed) == every
    for other in (
        {"mode": "show"}, {"mode": "transparency"}, {"mode": "grey_out"}, {"mode": "custom"},
        {"transparency": 50},
    ):
        assert lines(store("1299"), display_zero_lines=other) == every, other
    for odd in ("hide", None, ["hide"]):  # not a map: ignored here as by the importer
        fields = {"entities": entities, "display_zero_lines": odd}
        assert len(read_flow(fields, store("1299"), Registries()).flows) == len(every), odd


def test_mode_hide_keeps_the_line_of_a_generator_that_cannot_be_read() -> None:
    store = _store(g=("300", "W"), s=("0", "W"), out=("on", None), gen=("unavailable", "W"))
    outage = {"entity": "sensor.out"}
    fields = {
        "entities": {
            "grid": {"entity": "sensor.g", "power_outage": outage},
            "solar": {"entity": "sensor.s"},
        },
        "display_zero_lines": {"mode": "hide"},
    }
    assert read_flow(fields, store, Registries()).flows == ()  # the grid gives nothing
    outage["entity_generator"] = "sensor.gen"
    flows = read_flow(fields, store, Registries()).flows
    assert [(f.source, f.target) for f in flows] == [("grid", "home")]


def test_a_blank_name_is_kept_empty() -> None:
    store = _store(g=("300", "W"), s=("5", "W"))

    def names(**options: Any) -> list[str]:
        fields = {
            "grid": {"entity": "sensor.g"}, "solar": {"entity": "sensor.s", **options},
            "home": dict(options),
        }
        data = read_flow({"entities": fields}, store, Registries())
        return [n.name for n in data.nodes[1:]]

    assert names(name=" ") == names(name=" \t ") == ["", ""]
    assert names(name="") == names() == names(name=5) == ["Solar", "Home"]
    assert names(name=" Roof ") == ["Roof", "Roof"]


def test_an_outage_with_the_grid_alone_leaves_the_home_at_zero() -> None:
    store = _store(g=("unavailable", "W"), out=("on", None), gen=("unavailable", "W"))
    outage = {"entity": "sensor.out"}
    fields = {"grid": {"entity": "sensor.g", "power_outage": outage}}
    data = read_flow({"entities": fields}, store, Registries())
    assert (data.nodes[-1].value_text, data.nodes[-1].available) == ("0 W", True)
    outage["entity_generator"] = "sensor.gen"
    data = read_flow({"entities": fields}, store, Registries())
    assert (data.nodes[0].value_text, data.nodes[0].available) == ("Unavailable", False)
