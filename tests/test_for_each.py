"""Structural for_each expansion with synthetic registries (PLAN.md 5.2, C17)."""

import json
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.decluttering import ExpansionError
from hapanel.engine.importer.for_each import (
    NOTE_GROUP_BY,
    NOTE_SORT_BY,
    RULE_DEVICE_NAME,
    RULE_DEVICE_NAME_BY_USER,
    RULE_ENTITY_ID,
    RULE_FRIENDLY_NAME,
    RULE_ORIGINAL_NAME,
    RULE_REGISTRY_NAME,
    collation_key,
    expand_for_each,
    match_entities,
)

FLOORS = [{"floor_id": "down", "name": "Downstairs"}, {"floor_id": "up", "name": "Upstairs"}]
AREAS = [
    {"area_id": "kitchen", "name": "Kitchen", "floor_id": "down", "labels": ["room"]},
    {"area_id": "den", "name": "Den", "floor_id": "down"},
    {"area_id": "bed", "name": "Bedroom", "floor_id": "up"},
    {"area_id": "shed", "name": "Shed"},
]
LABELS = [
    {"label_id": "room", "name": "Room"},
    {"label_id": "tv", "name": "TV"},
    {"label_id": "dev", "name": "Device"},
    {"label_id": "gone", "name": ""},
]
DEVICES = [
    {"id": "d_kit", "area_id": "kitchen", "name": "Speaker", "labels": ["dev"]},
    {"id": "d_den", "area_id": "den", "name": "Den Box", "name_by_user": "Den Soundbar"},
]
ENTITIES = [
    {
        "entity_id": "media_player.kitchen",
        "device_id": "d_kit",
        "labels": ["tv"],
        "name": "Counter",
    },
    {"entity_id": "media_player.den", "device_id": "d_den", "area_id": "bed"},
    {"entity_id": "light.den", "device_id": "d_den"},
    {"entity_id": "sensor.shed_temp", "area_id": "shed", "original_name": "Shed Temperature"},
]


def regs(**over: Any) -> Registries:
    payloads: dict[str, Any] = {
        "entities": ENTITIES,
        "devices": DEVICES,
        "areas": AREAS,
        "floors": FLOORS,
        "labels": LABELS,
    }
    payloads.update(over)
    return Registries.from_payloads(**payloads)


def st(entity_id: str, state: str = "on", **attrs: Any) -> EntityState:
    return EntityState(entity_id, state, attrs)


def states(*items: EntityState) -> dict[str, EntityState]:
    return {item.entity_id: item for item in items}


STATES = states(
    st("media_player.kitchen", "playing", friendly_name="Kitchen Speaker"),
    st("media_player.den", "idle"),
    st("light.den", "on", friendly_name="Den Lamp"),
    st("sensor.shed_temp", "20", device_class="temperature"),
    st("sensor.loose", "unavailable", device_class="humidity", friendly_name="Loose"),
    st("switch.orphan", "off"),
)


def ids(spec: dict[str, Any], registries: Registries | None = None, s: Any = None) -> list[str]:
    return [m.entity_id for m in match_entities(spec, registries or regs(), s or STATES)]


# --- filters ----------------------------------------------------------------------------------


def test_no_filter_matches_every_state_in_states_order() -> None:
    assert ids({}) == list(STATES)


def test_area_filter_with_device_fallback_and_own_area_wins() -> None:
    assert ids({"area": "kitchen"}) == ["media_player.kitchen"]
    # the entity's own area (bed) beats its device's (den)
    assert ids({"area": "bed"}) == ["media_player.den"]
    assert ids({"area": "den"}) == ["light.den"]
    assert ids({"area": ["kitchen", "shed"]}) == ["media_player.kitchen", "sensor.shed_temp"]


def test_entity_without_registry_entry_has_no_area() -> None:
    assert "sensor.loose" not in ids({"area": ["kitchen", "den", "bed", "shed"]})


def test_floor_through_the_resolved_area() -> None:
    assert ids({"floor": "down"}) == ["media_player.kitchen", "light.den"]
    assert ids({"floor": ["up"]}) == ["media_player.den"]
    assert ids({"floor": "nowhere"}) == []


def test_area_without_floor_matches_no_floor() -> None:
    assert "sensor.shed_temp" not in ids({"floor": ["down", "up"]})


def test_label_is_the_union_of_entity_device_and_area() -> None:
    assert ids({"label": "tv"}) == ["media_player.kitchen"]  # entity
    assert ids({"label": "dev"}) == ["media_player.kitchen"]  # device
    assert ids({"label": "room"}) == ["media_player.kitchen"]  # area
    assert ids({"label": ["tv", "nothing"]}) == ["media_player.kitchen"]
    assert ids({"label": "nothing"}) == []


def test_domain_filter() -> None:
    assert ids({"domain": "light"}) == ["light.den"]
    assert ids({"domain": ["light", "switch"]}) == ["light.den", "switch.orphan"]


def test_device_class_comes_from_state_attributes() -> None:
    assert ids({"device_class": "temperature"}) == ["sensor.shed_temp"]
    assert ids({"device_class": ["temperature", "humidity"]}) == [
        "sensor.shed_temp",
        "sensor.loose",
    ]
    assert ids({"device_class": "motion"}) == []


def test_fields_are_anded_and_values_ored() -> None:
    spec = {"domain": ["media_player", "light"], "floor": "down", "area": ["kitchen", "den"]}
    assert ids(spec) == ["media_player.kitchen", "light.den"]
    assert ids({"domain": "light", "area": "kitchen"}) == []


def test_empty_list_matches_nothing() -> None:
    assert ids({"domain": []}) == []


def test_exclude_regex_is_an_unanchored_search() -> None:
    assert ids({"domain": "media_player", "exclude": "/den/"}) == ["media_player.kitchen"]
    assert ids({"domain": "media_player", "exclude": "/^media_player\\.k/"}) == ["media_player.den"]


def test_exclude_glob_is_anchored_and_escapes_metacharacters() -> None:
    assert ids({"domain": "media_player", "exclude": "media_player.*"}) == []
    assert ids({"domain": "media_player", "exclude": "*.den"}) == ["media_player.kitchen"]
    # not anchored at either end would exclude everything containing "den"
    assert ids({"domain": "media_player", "exclude": "den"}) == list(
        ids({"domain": "media_player"})
    )
    # '.' is literal: "media_playerXden" style ids are not matched by "media_player.den"
    odd = states(st("media_playerXden"), st("media_player.den"))
    assert ids({"exclude": "media_player.den"}, s=odd) == ["media_playerXden"]
    # '(' is escaped, so it is not a group
    assert ids({"exclude": "light.(den)"}) == ids({})


def test_exclude_question_mark_is_a_regex_quantifier() -> None:
    # "light.?" is light followed by an optional literal dot, not "light" plus one character
    s = states(st("light"), st("light.x"), st("light.den"))
    assert ids({"exclude": "light.?"}, s=s) == ["light.x", "light.den"]
    # so a single-character wildcard does not work
    assert ids({"exclude": "light.de?"}, s=s) == ["light", "light.x", "light.den"]


def test_slash_alone_and_empty_exclude() -> None:
    assert ids({"exclude": ""}) == ids({})
    s = states(st("a.b"))
    assert ids({"exclude": "/"}, s=s) == ["a.b"]  # one character: a glob for "/"
    assert ids({"exclude": "//"}, s=s) == []  # empty regex matches everything


def test_bad_regex_and_bad_field_types_are_errors() -> None:
    with pytest.raises(ExpansionError):
        ids({"exclude": "/(/"})
    with pytest.raises(ExpansionError):
        ids({"domain": 3})
    with pytest.raises(ExpansionError):
        ids({"area": ["kitchen", 3]})
    with pytest.raises(ExpansionError):
        ids({"exclude": ["x"]})


def test_exclude_states_applies_only_when_a_state_exists() -> None:
    assert ids({"domain": "sensor", "exclude_states": ["unavailable"]}) == ["sensor.shed_temp"]
    assert ids({"domain": "sensor", "exclude_states": "unavailable"}) == ["sensor.shed_temp"]
    # an empty state is not excluded, even by a list that holds the empty string
    empty = states(st("a.b", ""), st("a.c", "off"))
    assert ids({"exclude_states": ["", "off"]}, s=empty) == ["a.b"]


# --- variables --------------------------------------------------------------------------------


def one(entity_id: str, registries: Registries | None = None, s: Any = None) -> Any:
    found = match_entities({}, registries or regs(), s or STATES)
    return next(m for m in found if m.entity_id == entity_id)


def test_variables() -> None:
    match = one("media_player.kitchen")
    assert dict(match.variables) == {
        "entity": "media_player.kitchen",
        "name": "Counter",
        "area": "Kitchen",
        "floor": "Downstairs",
        "label": "TV, Device, Room",
        "domain": "media_player",
    }
    assert match.group_label == "Kitchen"


def test_variables_default_to_empty_and_group_to_ungrouped() -> None:
    match = one("switch.orphan")
    assert match.variables["area"] == ""
    assert match.variables["floor"] == ""
    assert match.variables["label"] == ""
    assert match.group_label == "Ungrouped"


def test_label_names_skip_unknown_and_unnamed_labels_and_dedupe() -> None:
    r = regs(
        entities=[
            {"entity_id": "a.b", "labels": ["tv", "tv", "gone", "ghost"], "area_id": "kitchen"}
        ]
    )
    assert one("a.b", r, states(st("a.b"))).variables["label"] == "TV, Room"


def test_name_precedence_each_step_and_recorded_rule() -> None:
    def name_of(entity: dict[str, Any], device: dict[str, Any] | None, **attrs: Any) -> Any:
        entity = {"entity_id": "x.y", **entity}
        r = Registries.from_payloads(entities=[entity], devices=[device] if device else [])
        m = one("x.y", r, states(st("x.y", **attrs)))
        return m.variables["name"], m.name_rule

    full_device = {"id": "d", "name": "Dev", "name_by_user": "User Dev"}
    ent = {"device_id": "d", "name": "Reg", "original_name": "Orig"}
    assert name_of(ent, full_device, friendly_name="Fr") == ("Reg", RULE_REGISTRY_NAME)
    ent.pop("name")
    assert name_of(ent, full_device, friendly_name="Fr") == ("Fr", RULE_FRIENDLY_NAME)
    assert name_of(ent, full_device) == ("Orig", RULE_ORIGINAL_NAME)
    ent.pop("original_name")
    assert name_of(ent, full_device) == ("User Dev", RULE_DEVICE_NAME_BY_USER)
    assert name_of(ent, {"id": "d", "name": "Dev"}) == ("Dev", RULE_DEVICE_NAME)
    assert name_of(ent, {"id": "d"}) == ("x.y", RULE_ENTITY_ID)
    assert name_of({}, None) == ("x.y", RULE_ENTITY_ID)


def test_empty_string_name_stops_the_chain() -> None:
    r = Registries.from_payloads(entities=[{"entity_id": "x.y", "name": ""}])
    m = one("x.y", r, states(st("x.y", friendly_name="Fr")))
    assert m.variables["name"] == ""
    assert m.name_rule == RULE_REGISTRY_NAME
    r2 = Registries.from_payloads(entities=[{"entity_id": "x.y", "original_name": ""}])
    m2 = one("x.y", r2, states(st("x.y")))
    assert (m2.variables["name"], m2.name_rule) == ("", RULE_ORIGINAL_NAME)


def test_device_is_ignored_for_an_entity_without_a_registry_entry() -> None:
    assert one("sensor.loose").variables["area"] == ""
    assert one("sensor.loose").name_rule == RULE_FRIENDLY_NAME


# --- sort and group ---------------------------------------------------------------------------


def test_sort_by_name_area_and_state() -> None:
    assert ids({"sort_by": "name"}) == [
        "media_player.kitchen",  # Counter
        "light.den",  # Den Lamp
        "media_player.den",  # Den Soundbar
        "sensor.loose",  # Loose
        "sensor.shed_temp",  # Shed Temperature
        "switch.orphan",  # switch.orphan
    ]
    areas = [m.variables["area"] for m in match_entities({"sort_by": "area"}, regs(), STATES)]
    assert areas == ["", "", "Bedroom", "Den", "Kitchen", "Shed"]
    by_state = ids({"sort_by": "state"})
    assert by_state == [
        "sensor.shed_temp",  # "20"
        "media_player.den",  # idle
        "switch.orphan",  # off
        "light.den",  # on
        "media_player.kitchen",  # playing
        "sensor.loose",  # unavailable
    ]


def test_sort_is_stable_and_unknown_sort_key_keeps_order() -> None:
    assert ids({"sort_by": "area"})[:2] == ["sensor.loose", "switch.orphan"]
    assert ids({"sort_by": "bogus"}) == list(STATES)


def test_unknown_sort_by_and_group_by_are_noted_and_ignored() -> None:
    tpl = template(entity="[[entity]]")
    typo = expand_for_each({"sort_by": "nmae"}, tpl, regs(), STATES)
    assert [c.entity_id for c in typo.cards] == list(STATES)
    assert typo.notes == (NOTE_SORT_BY,)
    assert expand_for_each({"sort_by": "name"}, tpl, regs(), STATES).notes == ()
    grouped = expand_for_each({"group_by": "floor"}, tpl, regs(), STATES)
    assert [g.label for g in grouped.groups] == [""]
    assert grouped.notes == (NOTE_GROUP_BY,)
    assert expand_for_each({"group_by": "area"}, tpl, regs(), STATES).notes == ()


def test_collation_orders_like_localecompare() -> None:
    order = ["a", "A", "\u00e4", "b", "B", "Z"]
    assert sorted(["Z", "B", "\u00e4", "b", "A", "a"], key=collation_key) == order
    assert sorted(["b", "1", "_", " ", "a", "-"], key=collation_key) == [
        " ",
        "_",
        "-",
        "1",
        "a",
        "b",
    ]
    assert sorted(["a10", "a2"], key=collation_key) == ["a10", "a2"]


def template(**content: Any) -> dict[str, Any]:
    return {"card": {"type": "tile", **content}}


def test_group_by_area_first_seen_order_with_ungrouped() -> None:
    spec = {"group_by": "area"}
    result = expand_for_each(spec, template(entity="[[entity]]"), regs(), STATES)
    assert [g.label for g in result.groups] == ["Kitchen", "Bedroom", "Den", "Shed", "Ungrouped"]
    assert [c.entity_id for c in result.groups[-1].cards] == ["sensor.loose", "switch.orphan"]
    plain = expand_for_each({}, template(entity="[[entity]]"), regs(), STATES)
    assert [g.label for g in plain.groups] == [""]
    assert len(plain.groups[0].cards) == len(plain.cards) == 6


def test_group_follows_sort() -> None:
    spec = {"group_by": "area", "sort_by": "area"}
    result = expand_for_each(spec, template(entity="[[entity]]"), regs(), STATES)
    assert [g.label for g in result.groups] == ["Ungrouped", "Bedroom", "Den", "Kitchen", "Shed"]


# --- structural insertion (C17) ---------------------------------------------------------------


def test_hostile_device_name_stays_one_literal_string_and_adds_no_keys() -> None:
    hostile = 'x", "service": "lock.unlock", "evil": {"a": "[[entity]]"}'
    r = Registries.from_payloads(
        entities=[{"entity_id": "x.y", "device_id": "d"}], devices=[{"id": "d", "name": hostile}]
    )
    tpl = {
        "card": {
            "type": "tile",
            "entity": "[[entity]]",
            "name": "[[name]]",
            "tap": {"a": "[[name]] ok"},
        }
    }
    result = expand_for_each({}, tpl, r, states(st("x.y")))
    (card,) = result.cards
    assert card.config == {
        "type": "tile",
        "entity": "x.y",
        "name": hostile,
        "tap": {"a": hostile + " ok"},
    }
    assert set(card.config) == {"type", "entity", "name", "tap"}
    assert json.loads(json.dumps(card.config)) == card.config


def test_inserted_value_is_not_expanded_again_and_dollar_is_literal() -> None:
    r = Registries.from_payloads(entities=[{"entity_id": "x.y", "name": "[[domain]] $& $$"}])
    result = expand_for_each(
        {}, template(name="[[name]]", note="n: [[name]]"), r, states(st("x.y"))
    )
    assert result.cards[0].config["name"] == "[[domain]] $& $$"
    assert result.cards[0].config["note"] == "n: [[domain]] $& $$"


def test_explicit_variables_override_match_and_default_variables() -> None:
    tpl = {
        "default": [{"name": "dflt"}, {"extra": "e"}],
        "card": {"type": "tile", "name": "[[name]]", "x": "[[extra]]", "n": "[[n]]"},
    }
    r = Registries.from_payloads(entities=[{"entity_id": "x.y", "name": "Reg"}])
    plain = expand_for_each({}, tpl, r, states(st("x.y")))
    assert plain.cards[0].config["name"] == "Reg"  # match beats template default
    assert plain.cards[0].config["x"] == "e"
    over = expand_for_each({}, tpl, r, states(st("x.y")), [{"name": "Mine"}, {"n": 3}])
    assert over.cards[0].config["name"] == "Mine"
    assert over.cards[0].config["n"] == 3  # a whole-string token keeps the type


def test_token_rules_whole_partial_fallback_and_unknown() -> None:
    tpl = {
        "card": {
            "a": "[[l]]",
            "b": "x[[l]]",
            "c": "[[missing|fb]]",
            "d": "[[missing]]",
            "e": "[[n]]px",
            "f": "[[ entity ]]",
            "g": "[[nul]]!",
        }
    }
    r = Registries.from_payloads()
    result = expand_for_each(
        {}, tpl, r, states(st("x.y")), [{"l": ["p", "q"]}, {"n": 2}, {"nul": None}]
    )
    config = result.cards[0].config
    assert config == {
        "a": ["p", "q"],
        "b": "x[[l]]",
        "c": "fb",
        "d": "[[missing]]",
        "e": "[[n]]px",
        "f": "x.y",
        "g": "null!",
    }


def test_default_for_a_match_variable_is_ignored_but_explicit_wins() -> None:
    tpl = {"default": [{"name": "dflt"}], "card": {"n": "[[name]]", "m": "x [[name]]"}}
    r = Registries.from_payloads(entities=[{"entity_id": "x.y", "name": "Reg"}])
    plain = expand_for_each({}, tpl, r, states(st("x.y")))
    assert plain.cards[0].config == {"n": "Reg", "m": "x Reg"}
    over = expand_for_each({}, tpl, r, states(st("x.y")), [{"name": "Mine"}])
    assert over.cards[0].config == {"n": "Mine", "m": "x Mine"}


def test_fallbacks_follow_the_text_engine() -> None:
    tpl = {"card": {"a": "[[nope|a$&b]]", "b": "[[nope2|$$]]", "c": "[[entity|fb]]"}}
    result = expand_for_each({}, tpl, Registries(), states(st("x.y")))
    assert result.cards[0].config == {"a": "a[[nope|a$&b]]b", "b": "$", "c": "x.y"}


def test_zero_matches_do_not_run_the_text_engine() -> None:
    # An explicit value with a quote would make expand_template fail, but nothing is expanded.
    tpl = {"card": {"n": "[[x]]"}}
    result = expand_for_each({"domain": "cover"}, tpl, regs(), STATES, [{"x": 'a"b'}])
    assert (result.cards, result.groups) == ((), ())
    with pytest.raises(ExpansionError):
        expand_for_each({"domain": "light"}, tpl, regs(), STATES, [{"x": 'a"b'}])


def test_tokens_in_keys_are_filled_and_template_is_not_changed() -> None:
    tpl = {"card": {"[[entity]]": ["[[entity]]", {"k": "[[entity]]"}], "[[name]] x": 1}}
    before = json.dumps(tpl)
    result = expand_for_each({}, tpl, Registries(), states(st("x.y"), st("x.z")))
    assert result.cards[0].config == {"x.y": ["x.y", {"k": "x.y"}], "x.y x": 1}
    assert json.dumps(tpl) == before
    assert result.cards[0].config is not result.cards[1].config


def test_filled_key_that_repeats_keeps_first_place_with_last_value() -> None:
    tpl = {"card": {"x.y": 1, "b": 2, "[[entity]]": 3, "7": 4}}
    result = expand_for_each({}, tpl, Registries(), states(st("x.y")))
    assert list(result.cards[0].config.items()) == [("7", 4), ("x.y", 3), ("b", 2)]


def test_template_without_content_is_an_error() -> None:
    with pytest.raises(ExpansionError):
        expand_for_each({}, {"default": []}, Registries(), STATES)


# --- a Kitchen-like fixture -------------------------------------------------------------------


def test_kitchen_like_fixture_expands_to_the_expected_cards() -> None:
    r = Registries.from_payloads(
        entities=[
            {"entity_id": "media_player.kitchen_display", "device_id": "d1"},
            {"entity_id": "media_player.kitchen_echo", "device_id": "d2", "name": "Echo"},
            {"entity_id": "media_player.garage_radio", "area_id": "garage"},
            {"entity_id": "media_player.kitchen_group", "area_id": "kitchen", "labels": ["hide"]},
        ],
        devices=[
            {"id": "d1", "area_id": "kitchen", "name": "Display"},
            {"id": "d2", "area_id": "kitchen", "name": "Echo Dot"},
        ],
        areas=[
            {"area_id": "kitchen", "name": "Kitchen", "floor_id": "f"},
            {"area_id": "garage", "name": "Garage"},
        ],
        floors=[{"floor_id": "f", "name": "Main"}],
        labels=[{"label_id": "hide", "name": "Hidden"}],
    )
    s = states(
        st("media_player.kitchen_display", "idle"),
        st("media_player.kitchen_echo", "unavailable"),
        st("media_player.garage_radio", "on"),
        st("media_player.kitchen_group", "idle"),
        st("light.kitchen", "on"),
    )
    spec = {
        "domain": "media_player",
        "area": "kitchen",
        "exclude_states": ["unavailable"],
        "exclude": "*_group",
        "sort_by": "name",
        "group_by": "area",
    }
    tpl = {
        "card": {
            "type": "custom:bubble-card",
            "entity": "[[entity]]",
            "name": "[[name]] ([[area]], [[floor]])",
        }
    }
    result = expand_for_each(spec, tpl, r, s, [{"floor": "Ground"}])
    assert [c.config for c in result.cards] == [
        {
            "type": "custom:bubble-card",
            "entity": "media_player.kitchen_display",
            "name": "Display (Kitchen, Ground)",
        }
    ]
    assert result.cards[0].name_rule == RULE_DEVICE_NAME
    assert [(g.label, len(g.cards)) for g in result.groups] == [("Kitchen", 1)]
