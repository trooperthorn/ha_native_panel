"""Action extractor: PLAN.md 7.1 rows, frontend defaults, toggle pairs and target rules."""

from typing import Any

import pytest

from hapanel.engine.importer.actions import ActionSpec, extract_actions


def one(card_type: str, config: dict[str, Any], path: str = "tap_action") -> ActionSpec:
    found = {e.path: e.spec for e in extract_actions(card_type, config)}
    return found[path]


def tap(action: dict[str, Any], **card: Any) -> ActionSpec:
    return one("button", {"tap_action": action, **card})


# --- more-info entity order --------------------------------------------------------------


def test_more_info_invalid_entity_refused():
    spec = tap({"action": "more-info", "entity": "{{ x }}"}, entity="light.a")
    assert spec.kind == "refused" and spec.reason == "more-info without entity"



def test_more_info_entity_order():
    card = {"entity": "light.cfg", "camera_image": "camera.c", "image_entity": "image.i"}
    assert tap({"action": "more-info", "entity": "Light.Act"}, **card).entity_id == "light.act"
    assert tap({"action": "more-info"}, **card).entity_id == "light.cfg"
    card.pop("entity")
    assert tap({"action": "more-info"}, **card).entity_id == "camera.c"
    card.pop("camera_image")
    assert tap({"action": "more-info"}, **card).entity_id == "image.i"
    spec = tap({"action": "more-info"})
    assert spec.kind == "refused" and spec.reason == "more-info without entity"


# --- toggle ------------------------------------------------------------------------------


def test_toggle_without_entity_refused():
    spec = tap({"action": "toggle"})
    assert spec.kind == "refused" and spec.reason == "toggle without entity"


@pytest.mark.parametrize(
    ("entity", "services"),
    [
        ("lock.door", ("lock.unlock", "lock.lock")),
        ("cover.garage", ("cover.open_cover", "cover.close_cover")),
        ("valve.water", ("valve.open_valve", "valve.close_valve")),
        ("button.b", ("button.press",)),
        ("input_button.b", ("input_button.press",)),
        ("scene.s", ("scene.turn_on",)),
        ("group.g", ("homeassistant.turn_on", "homeassistant.turn_off")),
        ("light.l", ("light.turn_on", "light.turn_off")),
        ("fan.f", ("fan.turn_on", "fan.turn_off")),
    ],
)
def test_toggle_service_pairs(entity, services):
    spec = tap({"action": "toggle"}, entity=entity)
    assert spec.kind == "toggle" and spec.entity_id == entity
    assert spec.services == services and spec.gate_classes == ()


# --- perform-action ------------------------------------------------------------------------


def test_call_service_alias_and_data_precedence():
    spec = tap({"action": "call-service", "service": "light.turn_on", "service_data": {"a": 1}})
    assert spec.kind == "perform_action" and spec.services == ("light.turn_on",)
    assert spec.data == {"a": 1}
    spec = tap({
        "action": "perform-action", "perform_action": "light.turn_on",
        "data": {"b": 2}, "service_data": {"a": 1},
    })
    assert spec.data == {"b": 2}
    spec = tap({
        "action": "call-service", "service": "x.y", "perform_action": "light.turn_on",
    })
    assert spec.services == ("light.turn_on",)


def test_perform_action_without_service_refused():
    assert tap({"action": "perform-action"}).kind == "refused"
    assert tap({"action": "perform-action", "perform_action": "nodot"}).kind == "refused"


# --- targets -----------------------------------------------------------------------------


def test_targets_lifted_from_target_and_data():
    spec = tap({
        "action": "perform-action", "perform_action": "light.turn_on",
        "target": {"entity_id": " Light.A , light.b"},
        "data": {"entity_id": ["light.C", "light.a"]},
    })
    assert spec.target_entity_ids == frozenset({"light.a", "light.b", "light.c"})
    spec = tap({
        "action": "perform-action", "perform_action": "light.turn_on",
        "target": {"entity_id": "light.a"},
    })
    assert spec.target_entity_ids == frozenset({"light.a"})


@pytest.mark.parametrize("key", ["area_id", "device_id", "label_id", "floor_id", "exclude"])
@pytest.mark.parametrize("where", ["target", "data"])
def test_non_entity_keys_refused(key, where):
    spec = tap({
        "action": "perform-action", "perform_action": "light.turn_on", where: {key: "x"},
    })
    assert spec.kind == "refused" and spec.reason == "non-entity target"


@pytest.mark.parametrize("value", ["all", "none", "ALL", ["light.a", "none"]])
@pytest.mark.parametrize("where", ["target", "data"])
def test_all_and_none_refused(value, where):
    spec = tap({
        "action": "perform-action", "perform_action": "light.turn_on",
        where: {"entity_id": value},
    })
    assert spec.kind == "refused" and spec.reason == "non-entity target"


# --- refused kinds, navigate, none -------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "fragment"),
    [
        ({"action": "url", "url_path": "http://x"}, "url"),
        ({"action": "fire-dom-event"}, "fire-dom-event"),
        ({"action": "assist"}, "assist"),
        ({"action": "frobnicate"}, "unknown"),
        ({}, "no action"),
    ],
)
def test_unsupported_actions_refused(action, fragment):
    spec = tap(action)
    assert spec.kind == "refused" and fragment in spec.reason


def test_navigate_and_none():
    spec = tap({"action": "navigate", "navigation_path": "#great_room"})
    assert spec.kind == "navigate" and spec.navigation_path == "#great_room"
    assert tap({"action": "navigate"}).kind == "refused"
    assert tap({"action": "none"}).kind == "none"


def test_confirmation_flag():
    base = {"action": "toggle"}
    assert tap({**base, "confirmation": True}, entity="light.a").confirmation is True
    spec = tap({**base, "confirmation": {"text": "Sure?", "exemptions": [{"user": "u"}]}},
               entity="light.a")
    assert spec.confirmation is True
    assert tap({**base, "confirmation": {}}, entity="light.a").confirmation is True
    assert tap({**base, "confirmation": False}, entity="light.a").confirmation is False
    assert tap(base, entity="light.a").confirmation is False


# --- implicit defaults ---------------------------------------------------------------------


def test_tile_defaults():
    light = {e.path: e.spec for e in extract_actions("tile", {"entity": "light.k"})}
    assert light["tap_action"].kind == "more_info"
    assert light["icon_tap_action"].kind == "toggle"
    assert light["icon_tap_action"].services == ("light.turn_on", "light.turn_off")
    assert "hold_action" not in light
    sensor = {e.path: e.spec for e in extract_actions("tile", {"entity": "sensor.t"})}
    assert sensor["tap_action"].kind == "more_info"
    assert sensor["icon_tap_action"].kind == "none"
    # Explicit keys beat the defaults.
    explicit = {e.path: e.spec for e in extract_actions(
        "tile", {"entity": "light.k", "tap_action": {"action": "none"},
                 "icon_tap_action": {"action": "more-info"}})}
    assert explicit["tap_action"].kind == "none"
    assert explicit["icon_tap_action"].kind == "more_info"


def test_heading_tap_none_and_badges():
    assert one("heading", {"heading": "x"}).kind == "none"
    got = {e.path: e.spec for e in extract_actions(
        "heading", {"badges": [{"entity": "sensor.a"}, {"entity": "light.b",
                                                         "tap_action": {"action": "toggle"}}]})}
    for slot in ("tap_action", "hold_action", "double_tap_action"):
        assert got[f"badges[0].{slot}"].kind == "none"
    assert got["badges[1].tap_action"].kind == "toggle"
    assert got["badges[1].hold_action"].kind == "none"


def test_other_card_defaults_to_more_info_on_entity():
    spec = one("button", {"entity": "switch.a"})
    assert spec.kind == "more_info" and spec.entity_id == "switch.a"
    assert extract_actions("button", {"name": "x"}) == ()


def test_bubble_button_action_and_sub_buttons():
    card = {
        "entity": "light.a",
        "button_action": {"hold_action": {"action": "toggle"}},
        "sub_button": [{"entity": "lock.d", "tap_action": {"action": "toggle"}}],
    }
    got = {e.path: e.spec for e in extract_actions("custom:bubble-card", card)}
    assert got["button_action.hold_action"].entity_id == "light.a"
    assert got["sub_button[0].tap_action"].entity_id == "lock.d"
    assert got["sub_button[0].tap_action"].services == ("lock.unlock", "lock.lock")
    sectioned = {e.path for e in extract_actions(
        "custom:bubble-card", {"sub_button": {"main": [{"tap_action": {"action": "none"}}]}})}
    assert "sub_button.main[0].tap_action" in sectioned


def test_all_six_keys_read():
    keys = ["tap_action", "hold_action", "double_tap_action", "icon_tap_action",
            "icon_hold_action", "icon_double_tap_action"]
    card = {"entity": "light.a", **{k: {"action": "more-info"} for k in keys}}
    assert {e.path for e in extract_actions("tile", card)} == set(keys)


def test_malformed_never_raises():
    assert tap("toggle").kind == "refused"  # type: ignore[arg-type]
    assert extract_actions("tile", {"entity": 5, "tap_action": 3})[0].spec.kind == "refused"
