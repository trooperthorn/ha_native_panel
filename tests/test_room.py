"""Room links: the import rule, the entities of a room and the pop-up's cards. Invented names."""

from typing import Any

import pytest

from hapanel.engine.config import Config
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.subscriptions import subscription_ids
from hapanel.engine.importer import room as room_module
from hapanel.engine.importer.model import (
    REASON_NAVIGATE_UNKNOWN,
    REASON_ROOM_UNKNOWN,
    Dashboard,
    PolicyInputs,
    build_model,
)
from hapanel.engine.importer.room import (
    ROOM_EMPTY,
    ROOM_MAX_ENTITIES,
    Room,
    area_rooms,
    home_link,
    room_config,
    room_entities,
    room_link,
)


class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


INPUTS = PolicyInputs(_Actions())
ENTITIES: list[dict[str, Any]] = [
    {"entity_id": "light.kitchen", "area_id": "kitchen"},
    {"entity_id": "switch.kettle", "device_id": "d1"},  # the area of its device
    {"entity_id": "light.hall", "area_id": "hall", "device_id": "d1"},  # its own area wins
    {"entity_id": "binary_sensor.kitchen_door", "area_id": "kitchen"},
    {"entity_id": "climate.kitchen", "area_id": "kitchen"},
    {"entity_id": "sensor.kitchen_power", "area_id": "kitchen"},  # not a domain of the list
    {"entity_id": "sensor.kitchen_temperature", "area_id": "kitchen"},
    {"entity_id": "light.kitchen_hidden", "area_id": "kitchen", "hidden_by": "user"},
    {"entity_id": "light.kitchen_disabled", "area_id": "kitchen", "disabled_by": "user"},
    {"entity_id": "switch.kitchen_led", "area_id": "kitchen", "entity_category": "config"},
    {"entity_id": "light.nowhere"},
    {"entity_id": "binary_sensor.den_motion", "area_id": "den"},
    {"entity_id": "binary_sensor.den_door", "area_id": "den"},
]
AREAS: list[dict[str, Any]] = [
    {
        "area_id": "kitchen", "name": "Kitchen", "floor_id": "ground",
        "temperature_entity_id": "sensor.kitchen_temperature",
        "humidity_entity_id": "sensor.kitchen_humidity",
    },
    {"area_id": "hall", "name": "Hall"},
    {"area_id": "attic", "name": "Attic"},
    {"area_id": "den", "name": "Den"},
]
REGS = Registries.from_payloads(
    entities=ENTITIES, devices=[{"id": "d1", "area_id": "kitchen"}], areas=AREAS,
    floors=[{"floor_id": "ground", "name": "Ground floor"}],
)
KITCHEN = ("light.kitchen", "switch.kettle", "climate.kitchen", "binary_sensor.kitchen_door")
CLIMATE = ("sensor.kitchen_temperature", "sensor.kitchen_humidity")


def build(path: str, registries: Registries = REGS) -> Dashboard:
    config = {"views": [
        {"path": "home", "type": "sections", "sections": [{"cards": [{
            "type": "tile", "entity": "light.a",
            "tap_action": {"action": "navigate", "navigation_path": path},
        }]}]},
        {"path": "media", "sections": []},
    ]}
    return build_model(config, registries, {}, INPUTS)


def spec(path: str) -> Any:
    return build(path).views[0].sections[0].cards[0].actions[0].spec


@pytest.mark.parametrize(("path", "area"), [
    ("/homescape?room=kitchen", "kitchen"),
    ("/homescape/?room=kitchen", "kitchen"),
    ("/homescape#room=kitchen", "kitchen"),
    ("/homescape?floor=1&room=kitchen", "kitchen"),
    ("/hassio/ingress/a0d7b954_homescape?room=living_room_2", "living_room_2"),
    ("/homescape?room=Kitchen", ""),
    ("/homescape?room=kitchen.x", ""),
    ("/homescape?room=", ""),
    ("/homescape?room=a&room=b", ""),
    ("/homescape?room=" + "a" * 256, ""),
    ("/homescape", None),
    ("/homescape?area=kitchen", None),
    ("/homescape/plan?room=kitchen", None),  # not the last segment
    ("homescape?room=kitchen", None),  # not an absolute path
    ("//example.org/homescape?room=kitchen", None),
    ("https://example.org/homescape?room=kitchen", None),
    ("/lovelace/media?room=kitchen", None),
    ("#room=kitchen", None),
    ("//[x/homescape?room=kitchen", None),
    ("/\t/[homescape?room=kitchen", None),  # urlsplit drops the tab and would raise
    ("/\thomescape?room=kitchen", None),
    ("/homescape?room=kit\nchen", None),
    ("/homescape?room=kit chen", None),
])
def test_a_room_link_is_read_from_the_query_or_the_hash(path: str, area: str | None) -> None:
    assert room_link(path) == area


def test_a_room_link_to_a_known_area_is_kept_and_any_other_is_refused() -> None:
    for kept in ("/homescape?room=kitchen", "/x_homescape#room=attic"):
        found = spec(kept)
        assert (found.kind, found.navigation_path, found.reason) == ("navigate", kept, "")
    for refused in ("/homescape?room=cellar", "/homescape?room=Kitchen", "/homescape?room="):
        found = spec(refused)
        assert (found.kind, found.reason) == ("refused", REASON_ROOM_UNKNOWN)
    assert spec("/homescape?room=kitchen").gate_classes == ()  # no call: nothing for the gate


@pytest.mark.parametrize(("path", "home"), [
    ("/homescape", True),
    ("/homescape/", True),
    ("/hassio/ingress/a0d7b954_homescape", True),
    ("/homescape?area=kitchen", True),
    ("/homescape?room=x", False),
    ("/homescape#room=x", False),
    ("/homescape?room=", False),
    ("/homescape/plan", False),  # not the last segment
    ("//x", False),
    ("//example.org/homescape", False),
    ("homescape", False),  # not an absolute path
    ("/lovelace/media", False),
    ("/home scape", False),
    ("/homescape?x=a b", False),
])
def test_the_home_link_is_a_homescape_path_without_a_room(path: str, home: bool) -> None:
    assert home_link(path) is home


def test_the_home_link_is_kept() -> None:
    for kept in ("/homescape", "/x_homescape/"):
        found = spec(kept)
        assert (found.kind, found.navigation_path, found.reason) == ("navigate", kept, "")
        assert found.gate_classes == ()


def test_every_other_navigate_is_judged_as_before() -> None:
    for kept in ("media", "/lovelace/media"):
        assert spec(kept).kind == "navigate"
    for refused in (
        "/media", "/other/media", "/homescape/plan?room=kitchen", "/\t/[x",
    ):
        found = spec(refused)
        assert (found.kind, found.reason) == ("refused", REASON_NAVIGATE_UNKNOWN)
    assert spec("#room=kitchen").reason == "unknown pop-up"


def test_the_entities_of_a_room_follow_the_registries() -> None:
    room = room_entities("kitchen", REGS)
    assert (room.climate, room.entities, room.cut) == (CLIMATE, KITCHEN, 0)
    assert room_entities("hall", REGS).entities == ("light.hall",)
    assert room_entities("attic", REGS) == room_entities("cellar", REGS)
    assert room_entities("attic", REGS).entities == ()


def test_the_list_is_cut_at_the_bound_and_the_rest_is_counted() -> None:
    lights = [{"entity_id": f"light.l{i:02}", "area_id": "kitchen"} for i in range(30)]
    registries = Registries.from_payloads(entities=lights, areas=AREAS)
    room = room_entities("kitchen", registries)
    assert room.entities == tuple(f"light.l{i:02}" for i in range(ROOM_MAX_ENTITIES))
    assert room.cut == 30 - ROOM_MAX_ENTITIES
    assert len(room_config("kitchen", registries)["views"][0]["sections"][0]["cards"]) == (
        ROOM_MAX_ENTITIES + 2  # the two climate tiles
    )


def test_the_rooms_of_several_areas_are_those_of_each_area() -> None:
    lights = [{"entity_id": f"light.l{i:02}", "area_id": "den"} for i in range(30)]
    registries = Registries.from_payloads(
        entities=[*ENTITIES, *lights], devices=[{"id": "d1", "area_id": "kitchen"}], areas=AREAS,
    )
    wanted = ("kitchen", "cellar", "den", "hall", "attic", "kitchen")
    rooms = area_rooms(wanted, registries)
    assert rooms == {area_id: room_entities(area_id, registries) for area_id in wanted}
    assert (rooms["kitchen"], rooms["hall"]) == (Room(CLIMATE, KITCHEN), Room((), ("light.hall",)))
    assert rooms["cellar"] == rooms["attic"] == Room((), ())  # unknown, and known with nothing
    assert rooms["den"].entities[:2] == ("light.l00", "light.l01")
    assert (len(rooms["den"].entities), rooms["den"].cut) == (ROOM_MAX_ENTITIES, 8)


def test_a_bad_a_hidden_and_another_area_s_entity_are_left_out_and_case_is_folded() -> None:
    entities = [
        {"entity_id": "light.bad__id", "area_id": "kitchen"},  # doubled underscore: invalid
        {"entity_id": "Light.Kitchen_Upper", "area_id": "kitchen"},
        {"entity_id": "light.kitchen_hidden", "area_id": "kitchen", "hidden_by": "user"},
        {"entity_id": "light.hall", "area_id": "hall"},
        {"entity_id": "switch.kitchen", "area_id": "kitchen"},
    ]
    registries = Registries.from_payloads(entities=entities, areas=AREAS)
    room = room_entities("kitchen", registries)
    assert (room.climate, room.cut) == (CLIMATE, 0)
    assert room.entities == ("light.kitchen_upper", "switch.kitchen")


def test_only_the_entities_of_the_area_are_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def spy(entity_ids: list[str]) -> list[str]:
        seen.extend(entity_ids)
        return list(entity_ids)

    monkeypatch.setattr(room_module, "validate_entity_ids", spy)
    assert room_entities("hall", REGS).entities == ("light.hall",)
    assert seen == ["light.hall"]


def test_a_bad_climate_entity_is_left_out() -> None:
    areas = [{"area_id": "a", "temperature_entity_id": "Not An Id", "humidity_entity_id": 5}]
    registries = Registries.from_payloads(areas=areas)
    assert room_entities("a", registries).climate == ()


def test_the_pop_up_config_is_the_floor_the_climate_and_the_tiles() -> None:
    (view,) = room_config("kitchen", REGS)["views"]
    (section,) = view["sections"]
    assert section["cards"] == [
        {"type": "heading", "heading": "Ground floor", "heading_style": "subtitle"},
        *({"type": "tile", "entity": entity} for entity in (*CLIMATE, *KITCHEN[:3])),
        {"type": "tile", "entity": KITCHEN[3], "visibility": [
            {"condition": "state", "entity": KITCHEN[3], "state": "on"},
        ]},
    ]
    model = build_model(room_config("kitchen", REGS), REGS, {}, INPUTS)
    assert [n.type for n in model.live_nodes()] == ["heading", *["tile"] * 6]
    assert not [n for n in model.live_nodes() if n.reason] and model.side_table == ()


def test_a_room_with_nothing_to_show_says_so() -> None:
    (view,) = room_config("attic", REGS)["views"]
    assert view["sections"][0]["cards"] == [
        {"type": "heading", "heading": ROOM_EMPTY, "heading_style": "subtitle"},
    ]


def test_a_room_with_only_binary_sensors_says_so_while_all_are_off() -> None:
    sensors = ("binary_sensor.den_door", "binary_sensor.den_motion")
    (view,) = room_config("den", REGS)["views"]
    assert view["sections"][0]["cards"] == [
        *({"type": "tile", "entity": entity, "visibility": [
            {"condition": "state", "entity": entity, "state": "on"},
        ]} for entity in sensors),
        {"type": "heading", "heading": ROOM_EMPTY, "heading_style": "subtitle", "visibility": [
            {"condition": "state", "entity": entity, "state_not": "on"} for entity in sensors
        ]},
    ]
    model = build_model(room_config("den", REGS), REGS, {}, INPUTS)
    assert [n.type for n in model.live_nodes()] == ["tile", "tile", "heading"]
    assert not [n for n in model.live_nodes() if n.reason] and model.side_table == ()


def test_the_panel_subscribes_to_what_a_room_link_would_show() -> None:
    linked, plain = build("/homescape?room=kitchen"), build("media")
    extra = {*CLIMATE, *KITCHEN}
    ids = subscription_ids(linked, Config(), implicit_entities=True, registries=REGS).ids
    assert extra <= set(ids) and "light.hall" not in ids and "light.kitchen_hidden" not in ids
    assert "sensor.kitchen_power" not in ids
    for other in (
        subscription_ids(linked, Config(), registries=REGS),  # the shadow's set
        subscription_ids(linked, Config(), implicit_entities=True),
        subscription_ids(plain, Config(), implicit_entities=True, registries=REGS),
        subscription_ids(
            build("/homescape?room=cellar"), Config(), implicit_entities=True, registries=REGS
        ),
    ):
        assert not extra & set(other.ids)


def test_the_subscription_is_bounded_like_the_list() -> None:
    lights = [{"entity_id": f"light.l{i:02}", "area_id": "kitchen"} for i in range(30)]
    registries = Registries.from_payloads(entities=lights, areas=AREAS)
    model = build("/homescape?room=kitchen", registries)
    ids = subscription_ids(model, Config(), implicit_entities=True, registries=registries).ids
    assert len([i for i in ids if i.startswith("light.l")]) == ROOM_MAX_ENTITIES
