"""The Homescape plan parser: what it keeps, what it refuses and what it never stores.
Invented names and values."""

import copy
import logging
import math
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import hapanel.engine.ha.plan as plan_module
from hapanel.engine.config import Config
from hapanel.engine.ha.plan import (
    MAX_DOORS,
    MAX_ITEM_ENTITIES,
    MAX_ITEMS_SCANNED,
    MAX_LEVELS,
    MAX_LINKED,
    MAX_PARTS,
    MAX_RECTS,
    MAX_ROOMS,
    FakePlan,
    Plan,
    PlanDoor,
    PlanItem,
    PlanRect,
    needs_home,
    parse_plan,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.importer.model import PolicyInputs, build_model

ROOMS: list[dict[str, Any]] = [
    {"id": "rm-mj1abd-1", "name": "Living room", "floor": "wood", "areaId": "living_room",
     "x": 0, "z": 0, "w": 5, "d": 4,
     "parts": [{"x": 5, "z": 2, "w": 2, "d": 2}], "open": ["rm-mj1abe-2"]},
    {"id": "rm-mj1abe-2", "name": "Kitchen", "floor": "tile", "areaId": "kitchen",
     "x": 0, "z": 4, "w": 5, "d": 3},
    {"id": "rm-mj1abf-3", "name": "Patio", "floor": "paving", "type": "terrace", "areaId": None,
     "x": 5, "z": 4, "w": 2, "d": 3, "open": ["front"]},
]
ITEMS: list[dict[str, Any]] = [
    {"id": "it-mj1abg-4", "kind": "door", "x": 2.5, "z": 0.21, "rot": 0,
     "entityId": "binary_sensor.front_door"},
    {"id": "it-mj1abh-5", "kind": "window", "x": 0.21, "z": 2, "rot": 1.5707963, "len": 1.6,
     "entityId": None},
    {"id": "it-mj1abi-6", "kind": "door", "variant": "sliding", "len": 1.8, "x": 4.79, "z": 5.5,
     "rot": -1.5707963},
    {"id": "it-mj1abj-7", "kind": "ceilingLight", "x": 2.5, "z": 2, "rot": 0,
     "entityId": "light.living_room", "extras": ["sensor.living_room_power"],
     "name": "Main light"},
]
EXAMPLE: dict[str, Any] = {
    "v": 1, "schema": 8, "updatedAt": "2026-12-24T17:29:00.000Z",
    "device": "device-k3x9a1b2", "homeId": "home-main",
    "homes": [{"id": "home-main", "name": "My home", "layout": {
        "version": 1,
        "levels": [{"id": "lvl-mj1abc-0", "name": "", "elevation": 0,
                    "rooms": ROOMS, "items": ITEMS}],
        "dashboard": {"hidden": [], "leftOut": []},
    }}],
}


class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


@pytest.fixture(autouse=True)
def fresh(caplog: pytest.LogCaptureFixture) -> None:
    plan_module._LOGGED.clear()
    caplog.set_level(logging.DEBUG)


def changed(**keys: Any) -> dict[str, Any]:
    """The example with keys of the envelope replaced."""
    return {**copy.deepcopy(EXAMPLE), **keys}


def with_level(**keys: Any) -> dict[str, Any]:
    """The example with keys of its one level replaced."""
    value = copy.deepcopy(EXAMPLE)
    value["homes"][0]["layout"]["levels"][0].update(keys)
    return value


def with_room(**keys: Any) -> dict[str, Any]:
    """The example with keys of its first room replaced."""
    value = copy.deepcopy(EXAMPLE)
    value["homes"][0]["layout"]["levels"][0]["rooms"][0].update(keys)
    return value


def with_layout(layout: Any) -> dict[str, Any]:
    return changed(homes=[{"id": "home-main", "name": "My home", "layout": layout}])


def small(index: int) -> dict[str, Any]:
    return {"id": f"r{index}", "floor": "wood", "x": index * 2, "z": 0, "w": 1, "d": 1}


def test_example_parses() -> None:
    plan = parse_plan(EXAMPLE)
    assert plan is not None
    (level,) = plan.levels
    living, kitchen, patio = level.rooms
    assert level.elevation == 0
    assert (living.id, living.area_id, living.kind, living.floor) == (
        "rm-mj1abd-1", "living_room", "room", "wood",
    )
    assert living.rects == (PlanRect(0.0, 0.0, 5.0, 4.0), PlanRect(5.0, 2.0, 2.0, 2.0))
    assert living.open == ("rm-mj1abe-2",)
    assert (kitchen.area_id, kitchen.rects, kitchen.open) == (
        "kitchen", (PlanRect(0.0, 4.0, 5.0, 3.0),), (),
    )
    assert (patio.area_id, patio.kind, patio.floor, patio.open) == (
        None, "terrace", "paving", ("front",),
    )
    assert level.doors == (
        PlanDoor(2.5, 0.21, 0.0, 0.5), PlanDoor(4.79, 5.5, -1.5707963, 0.9),
    )
    # The window and the second door are linked to no entity.
    assert level.items == (
        PlanItem("door", 2.5, 0.0, 0.21, 0.0, None, False, ("binary_sensor.front_door",)),
        PlanItem("ceilingLight", 2.5, 0.0, 2.0, 0.0, None, False,
                 ("light.living_room", "sensor.living_room_power")),
    )


LAMP: dict[str, Any] = {
    "kind": "pendant", "x": 1, "z": 2, "rot": 0, "entityId": "light.a", "y": 0.5, "len": 2,
}


@pytest.mark.parametrize(("keys", "entities"), [
    ({}, ("light.a",)),
    ({"extras": ["switch.b", "light.a", 7, "No Id", None, "switch.c"]},
     ("light.a", "switch.b", "switch.c")),
    ({"entityId": None, "extras": ["switch.b"]}, ("switch.b",)),
    ({"entityId": "Light.A", "extras": "switch.b"}, None),
    ({"extras": [f"switch.s{n}" for n in range(20)]},
     ("light.a", *(f"switch.s{n}" for n in range(MAX_ITEM_ENTITIES - 1)))),
    ({"x": None}, None), ({"z": math.nan}, None), ({"y": "high"}, None), ({"len": 1e9}, None),
    ({"y": None, "rot": None}, ("light.a",)), ({"kind": "a b"}, None), ({"kind": None}, None),
    ({"kind": "k" * 33}, None),
])
def test_a_linked_item_is_read_or_left_out_alone(
    keys: dict[str, Any], entities: tuple[str, ...] | None
) -> None:
    """An item that cannot be read never takes the house or another item away."""
    plan = parse_plan(with_level(items=[{**LAMP, **keys}, LAMP]))
    assert plan is not None
    found = [i.entities for i in plan.levels[0].items]
    assert found == ([] if entities is None else [entities]) + [("light.a",)]


def test_the_linked_items_are_bounded(caplog: pytest.LogCaptureFixture) -> None:
    plan = parse_plan(with_level(items=[LAMP] * (MAX_LINKED + 1)))
    assert plan is not None and len(plan.levels[0].items) == MAX_LINKED
    (record,) = caplog.records
    assert "light" not in record.getMessage() and "not shown" in record.getMessage()


@pytest.mark.parametrize(("item", "half"), [
    ({"kind": "door"}, 0.5),
    ({"kind": "door", "len": 0.8}, 0.4),
    ({"kind": "door", "len": 0.2}, 0.3),  # a hinged door is 0.6 to 1.2 m wide
    ({"kind": "door", "len": 3}, 0.6),
    ({"kind": "door", "variant": "sliding"}, 0.9),
    ({"kind": "door", "variant": "sliding", "len": 3}, 1.5),
    ({"kind": "door", "variant": "opening"}, 0.6),
    ({"kind": "door", "variant": "opening", "len": 2}, 1.0),
    ({"kind": "garageDoor"}, 1.2),
    ({"kind": "garageDoor", "len": 5}, 2.5),
])
def test_door_half_widths_follow_the_fork(item: dict[str, Any], half: float) -> None:
    plan = parse_plan(with_level(items=[{"x": 1, "z": 2, "rot": 0, **item}]))
    assert plan is not None
    assert plan.levels[0].doors == (PlanDoor(1.0, 2.0, 0.0, half),)


@pytest.mark.parametrize("value", [
    changed(v=2),
    changed(v=True),
    changed(schema=9),
    changed(schema="8"),
    changed(schema=None),
    with_layout({"version": 2, "levels": []}),
    with_layout({"version": 1, "levels": {}}),
    with_layout({"version": 1}),
    with_layout(None),
    changed(homes=[]),
    changed(homes=None),
    changed(homes=["home"]),
    with_room(x=math.nan),
    with_room(z=math.inf),
    with_room(x=True),
    with_room(x="1"),
    with_room(x=1e9),
    with_room(x=300, w=300),  # each inside the bound, the far edge not
    with_room(parts=[{"x": 0, "z": 400, "w": 1, "d": 101}]),
    with_room(x=10**400),
    with_room(w=0),
    with_room(d=-1),
    with_room(id=7),
    with_room(id="r" * 65),
    with_room(parts=[{"x": 0, "z": 0, "w": 1}]),
    with_room(parts=[{"x": 0, "z": 0, "w": 1, "d": 1}] * (MAX_PARTS + 1)),
    with_room(parts="none"),
    with_room(open=["x"] * (MAX_ROOMS + 1)),
    with_level(rooms=[small(i) for i in range(MAX_ROOMS + 1)]),
    with_level(rooms=[
        {**small(i), "parts": [{"x": 0, "z": 0, "w": 1, "d": 1}] * 2}
        for i in range(MAX_RECTS // 3 + 1)
    ]),
    with_level(rooms=None),
    with_level(rooms=["room"]),
    with_level(elevation=0.5),
    with_level(elevation=True),
    with_level(items=None),
    with_level(items=[{"kind": "lamp"}] * (MAX_ITEMS_SCANNED + 1)),
    with_level(items=[{"kind": "door", "x": 0, "z": 0, "rot": 0}] * (MAX_DOORS + 1)),
    with_level(items=[{"kind": "door", "x": 0, "z": 0, "rot": math.nan}]),
    with_level(items=[{"kind": "door", "x": 0, "z": 0}]),
    with_level(items=[{"kind": "door", "x": 0, "z": 0, "rot": 0, "len": "wide"}]),
    with_layout({"version": 1, "levels": [
        {"rooms": [], "items": []} for _ in range(MAX_LEVELS + 1)
    ]}),
    "plan",
    [EXAMPLE],
    7,
])
def test_refusals(value: Any, caplog: pytest.LogCaptureFixture) -> None:
    assert parse_plan(value) is None
    (record,) = caplog.records
    assert record.getMessage().startswith("plan: ")
    for word in ("Living", "rm-mj1abd-1", "living_room", "binary_sensor"):
        assert word not in caplog.text


def test_the_bounds_themselves_are_read() -> None:
    plan = parse_plan(with_level(
        rooms=[small(i) for i in range(MAX_ROOMS)],
        items=[{"kind": "lamp"}] * (MAX_ITEMS_SCANNED - MAX_DOORS)
        + [{"kind": "door", "x": 0, "z": 0, "rot": 0}] * MAX_DOORS,
    ))
    assert plan is not None
    assert (len(plan.levels[0].rooms), len(plan.levels[0].doors)) == (MAX_ROOMS, MAX_DOORS)


def test_no_plan_saved_is_none_without_a_word(caplog: pytest.LogCaptureFixture) -> None:
    assert parse_plan(None) is None
    assert caplog.records == []


def test_a_refusal_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    for _ in range(3):
        assert parse_plan(changed(v=2)) is None
    assert len(caplog.records) == 1


def test_a_missing_schema_counts_as_five_and_a_float_one_is_the_envelope_version() -> None:
    value = changed(v=1.0)
    del value["schema"]
    assert parse_plan(value) == parse_plan(EXAMPLE)


def test_home_id_fallback() -> None:
    other = {"id": "home-other", "name": "Other", "layout": {"version": 1, "levels": []}}
    homes = [EXAMPLE["homes"][0], other]
    assert parse_plan(changed(homes=homes, homeId="home-other")) == Plan(())
    assert parse_plan(changed(homes=homes, homeId="home-gone")) == parse_plan(EXAMPLE)
    assert parse_plan(changed(homes=homes, homeId=None)) == parse_plan(EXAMPLE)


@pytest.mark.parametrize("area", ["living room", "Living", "a.b", "", 7, None, "a" * 256])
def test_bad_area_is_unlinked(area: Any) -> None:
    plan = parse_plan(with_room(areaId=area))
    assert plan is not None
    assert plan.levels[0].rooms[0].area_id is None
    assert len(plan.levels[0].rooms) == 3


def test_unknown_words_get_the_defaults() -> None:
    plan = parse_plan(with_room(type="cellar", floor="marble", open="front", elevation=3))
    assert plan is not None
    room = plan.levels[0].rooms[0]
    assert (room.kind, room.floor, room.open) == ("room", "concrete", ())
    plan = parse_plan(with_room(open=["front", 7, None, "rm-mj1abe-2", "x" * 65]))
    assert plan is not None
    assert plan.levels[0].rooms[0].open == ("front", "rm-mj1abe-2")


def test_nothing_private_survives() -> None:
    text = repr(parse_plan(EXAMPLE))
    for word in (
        "Living room", "Kitchen", "Patio", "My home", "Main light", "device-k3x9a1b2",
        "home-main", "it-mj1ab", "lvl-", "2026",
    ):
        assert word not in text


_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=8),
    lambda inner: st.lists(inner, max_size=4)
    | st.dictionaries(
        st.sampled_from([
            "v", "schema", "homeId", "homes", "id", "layout", "version", "levels", "elevation",
            "rooms", "items", "x", "z", "w", "d", "parts", "open", "type", "floor", "areaId",
            "kind", "variant", "len", "rot", "y", "entityId", "extras",
        ]),
        inner, max_size=8,
    ),
    max_leaves=40,
)


@given(_JSON)
@settings(max_examples=300, deadline=None)
def test_never_raises(value: Any) -> None:
    parse_plan(value)
    parse_plan({"v": 1, "homes": [{"layout": {"version": 1, "levels": [value]}}]})
    parse_plan(with_level(rooms=[value], items=[value]))


def model(path: str, view: str = "home") -> Any:
    config = {"views": [{"path": view, "type": "sections", "sections": [{"cards": [{
        "type": "tile", "entity": "light.a",
        "tap_action": {"action": "navigate", "navigation_path": path},
    }]}]}]}
    registries = Registries.from_payloads(areas=[{"area_id": "kitchen", "name": "Kitchen"}])
    return build_model(config, registries, {}, PolicyInputs(_Actions()))


def test_the_plan_is_needed_only_with_a_kept_home_or_room_link() -> None:
    assert needs_home(model("/homescape"))
    assert needs_home(model("/x_homescape/"))
    assert needs_home(model("/homescape?room=kitchen"))
    assert needs_home(model("/x_homescape_fork#room=kitchen"))
    assert not needs_home(model("/homescape?room=attic"))  # refused: no such area
    assert not needs_home(model("/homescape?room=Not%20A%20Slug"))
    assert not needs_home(model("home"))
    assert not needs_home(model("/other"))


def test_a_view_of_this_dashboard_named_homescape_stays_a_view() -> None:
    """A path that is a view of this dashboard opens that view, as it did before there was a
    home view; the same words under another dashboard are the home link."""
    own = model("/lovelace/homescape", view="homescape")
    (node,) = list(own.live_nodes())
    assert ("navigate", "") in [(e.spec.kind, e.spec.reason) for e in node.actions]
    assert not needs_home(own)
    assert needs_home(model("/other/homescape", view="homescape"))
    assert needs_home(model("/lovelace/homescape"))
    assert Config() is not None  # the default config links to nothing


def test_the_fake_plan_reads_the_stored_value() -> None:
    class Sink:
        plans: list[Plan | None] = []

        def on_plan(self, plan: Plan | None) -> None:
            self.plans.append(plan)

    sink = Sink()
    FakePlan(EXAMPLE, sink).fetch()
    FakePlan(None, sink).fetch()
    assert sink.plans == [parse_plan(EXAMPLE), None]
