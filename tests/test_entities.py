"""Entity extractor and visibility conditions on synthetic configs (PLAN.md 4.2 step 8, 5.4)."""

from typing import Any

import pytest

from hapanel.engine.importer.cards import validate_card
from hapanel.engine.importer.entities import (
    extract_entities,
    extract_view_badges,
    extract_visibility,
)


def refs(config: dict[str, Any]):
    validation = validate_card(config)
    assert validation.errors == ()
    return extract_entities(config["type"], validation.fields)


def test_tile_entity_lowercased():
    out = refs({"type": "tile", "entity": "Light.Kitchen", "name": "x"})
    assert out.ids == ("light.kitchen",)
    assert out.unsupported == () and out.placeholder_reason == ""


def test_entities_card_mixed_rows_and_conditional_row():
    out = refs({
        "type": "entities",
        "entities": [
            "sensor.a",
            {"entity": "sensor.b", "name": "B"},
            {"type": "section", "label": "x"},
            {
                "type": "conditional",
                "conditions": [{"condition": "state", "state": "on", "state_not": "sensor.c"}],
                "row": {"entity": "switch.d"},
            },
            {"type": "buttons", "entities": ["button.e", {"entity": "button.f"}]},
            "sensor.a",
        ],
    })
    assert out.ids == ("sensor.a", "sensor.b", "sensor.c", "switch.d", "button.e", "button.f")
    assert out.unsupported == ("entities[3].conditions[0].entity",)


def test_conditional_row_has_no_host():
    out = extract_entities("entities", {"entities": [{
        "type": "conditional",
        "conditions": [{"condition": "state", "state": "on"}],
        "row": {"entity": "light.a"},
    }]})
    assert out.ids == ("light.a",)
    assert "entities[0].conditions[0].entity" in out.unsupported


def test_malformed_shapes_reported():
    assert "entities[0]" in extract_entities("entities", {"entities": [{"name": "x"}]}).unsupported
    out = extract_entities("custom:bubble-card", {"sub_button": ["x"]})
    assert "sub_button[0]" in out.unsupported
    assert "features" in extract_entities("tile", {"features": "x"}).unsupported


def test_glance_and_picture_glance():
    out = refs({"type": "glance", "entities": ["sensor.a", {"entity": "sensor.b"}]})
    assert out.ids == ("sensor.a", "sensor.b")
    out = refs({
        "type": "picture-glance", "entities": ["light.a"], "entity": "camera.front",
        "camera_image": "camera.front", "image_entity": "image.snap",
    })
    assert out.ids == ("camera.front", "light.a", "image.snap")


def test_picture_entity_camera_image():
    out = refs({"type": "picture-entity", "entity": "light.a", "camera_image": "camera.b"})
    assert out.ids == ("light.a", "camera.b")


def test_heading_badges_and_legacy_entities_key():
    out = refs({
        "type": "heading", "heading": "H",
        "badges": [
            {"type": "entity", "entity": "sensor.a",
             "visibility": [{"condition": "state", "state": "on"}]},
            "sensor.b",
        ],
        "entities": ["sensor.c", {"entity": "sensor.d"}],
    })
    assert out.ids == ("sensor.c", "sensor.d", "sensor.a", "sensor.b")


def test_view_badges_strings_and_maps():
    out = extract_view_badges([
        "person.a",
        {"type": "entity", "entity": "sensor.b",
         "visibility": [{"condition": "state", "entity": "input_boolean.c", "state": "on"}]},
        {"type": "other"},
    ])
    assert out.ids == ("person.a", "sensor.b", "input_boolean.c")
    assert out.unsupported == ()


def test_bubble_sub_buttons_and_popup_header():
    out = refs({
        "type": "custom:bubble-card", "card_type": "pop-up", "hash": "#room",
        "entity": "light.header",
        "sub_button": [
            {"entity": "switch.a"},
            {"name": "x", "visibility": [{"condition": "state", "state": "on"}]},
        ],
    })
    assert out.ids == ("light.header", "switch.a")
    sectioned = refs({
        "type": "custom:bubble-card", "card_type": "button", "entity": "light.x",
        "sub_button": {"main": [{"entity": "switch.m"}], "bottom": [{"entity": "switch.b"}]},
    })
    assert sectioned.ids == ("light.x", "switch.m", "switch.b")


def test_custom_card_entity_keys():
    out = refs({"type": "custom:mini-media-player", "entity": "media_player.a"})
    assert out.ids == ("media_player.a",)
    out = refs({"type": "custom:alarmo-card", "entity": "alarm_control_panel.a"})
    assert out.ids == ("alarm_control_panel.a",)
    out = refs({
        "type": "custom:universal-remote-card", "media_player_id": "media_player.tv",
        "remote_id": "remote.tv", "keyboard_id": "media_player.kb",
    })
    assert out.ids == ("media_player.tv", "remote.tv", "media_player.kb")
    out = refs({
        "type": "custom:windrose-card", "wind_direction_entity": {"entity": "sensor.dir"},
        "windspeed_entities": [{"entity": "sensor.s1"}, {"entity": "sensor.s2"}],
    })
    assert out.ids == ("sensor.dir", "sensor.s1", "sensor.s2")
    out = refs({
        "type": "custom:power-flow-card-plus",
        "entities": {
            "grid": {"entity": {"consumption": "sensor.in", "production": "sensor.out"}},
            "solar": {"entity": "sensor.pv", "secondary_info": {"entity": "sensor.sec"}},
            "individual": [{"entity": "sensor.i1"}],
        },
    })
    assert out.ids == ("sensor.in", "sensor.out", "sensor.pv", "sensor.sec", "sensor.i1")
    out = refs({"type": "custom:html-template-card", "content": "x", "entities": ["sensor.h"]})
    assert out.ids == ("sensor.h",)


def test_tile_features_add_nothing_but_area_controls_adds_ids():
    out = refs({
        "type": "tile", "entity": "light.a",
        "features": [
            {"type": "light-brightness"},
            {"type": "cover-position", "entity_id": "cover.no"},
            {"type": "area-controls", "controls": [
                {"entity_id": "light.b"}, {"entity_id": ["fan.c", "Fan.D"]}, "light",
            ]},
        ],
    })
    assert out.ids == ("light.a", "light.b", "fan.c", "fan.d")


def test_actions_are_not_read():
    out = refs({
        "type": "tile", "entity": "light.a",
        "tap_action": {"action": "perform-action", "target": {"entity_id": "switch.x"},
                       "perform_action": "switch.toggle"},
        "hold_action": {"action": "more-info", "entity": "sensor.y"},
    })
    assert out.ids == ("light.a",)


def test_auto_entities_returns_descriptor_not_ids():
    flt = {"include": [{"domain": "light", "entity_id": "light.*"}]}
    out = refs({"type": "custom:auto-entities", "card": {"type": "entities"}, "filter": flt})
    assert out.ids == ()
    (candidate,) = out.candidate_sets
    assert candidate.source == "auto-entities"
    assert candidate.selector == {"filter": flt}


def test_decluttering_for_each_returns_descriptor():
    spec = {"area": ["kitchen"], "domain": "light"}
    out = extract_entities("custom:decluttering-card", {
        "type": "custom:decluttering-card", "template": "t", "for_each": spec,
    })
    assert out.ids == ()
    assert out.candidate_sets[0].source == "for_each"
    assert out.candidate_sets[0].selector == spec


@pytest.mark.parametrize("cond,expected", [
    ({"condition": "state", "entity": "sensor.a", "state": "on"}, ("sensor.a",)),
    ({"condition": "state", "entity_id": "sensor.a", "state_not": ["off", "sensor.b"]},
     ("sensor.a", "sensor.b")),
    ({"condition": "state", "state": "sensor.v"}, ("light.host", "sensor.v")),
    ({"condition": "numeric_state", "entity": "sensor.a", "above": "sensor.lo", "below": 5},
     ("sensor.a", "sensor.lo")),
    ({"condition": "numeric_state", "above": "1.5", "below": 9}, ("light.host",)),
    ({"condition": "state", "entity": "sensor.a", "attribute": "x", "state": "on"}, ("sensor.a",)),
    ({"entity": "sensor.legacy", "state": "on"}, ("sensor.legacy",)),
    ({"entity": "sensor.legacy", "state_not": "sensor.o"}, ("sensor.legacy", "sensor.o")),
    ({"condition": "screen", "media_query": "(min-width: 1px)"}, ()),
    ({"condition": "user", "users": ["abc"]}, ()),
    ({"condition": "time", "after": "08:00", "before": "20:00"}, ()),
    ({"condition": "view_columns", "min": 2}, ()),
    ({"condition": "and", "conditions": [
        {"condition": "state", "entity": "sensor.a", "state": "on"},
        {"condition": "or", "conditions": [
            {"condition": "state", "entity": "sensor.b", "state": "on"},
            {"condition": "not", "conditions": {"condition": "state", "entity": "sensor.c",
                                                 "state": "on"}},
        ]},
    ]}, ("sensor.a", "sensor.b", "sensor.c")),
    ({"condition": "or", "conditions": {"condition": "state", "entity": "sensor.s",
                                         "state": "on"}}, ("sensor.s",)),
])
def test_visibility_shapes(cond, expected):
    out = extract_visibility([cond], host_entity="light.host")
    assert out.ids == expected, cond
    assert out.unsupported == ()
    assert out.placeholder_reason == ""


def test_visibility_on_a_card_uses_the_card_entity_as_host():
    out = refs({
        "type": "tile", "entity": "light.a",
        "visibility": [{"condition": "state", "state": "on"}],
    })
    assert out.ids == ("light.a",)
    assert out.unsupported == ()


def test_section_visibility_without_host_records_missing_entity():
    out = extract_visibility([{"condition": "state", "state": "on"}])
    assert out.unsupported == ("visibility[0].entity",)


@pytest.mark.parametrize("kind", ["template", "sun", "zone", "device", "location"])
def test_unsupported_condition_kind_is_a_placeholder(kind):
    out = refs({
        "type": "tile", "entity": "light.a",
        "visibility": [{"condition": kind, "value_template": "{{ secret_value }}"}],
    })
    assert out.placeholder_reason == f"unsupported condition kind: {kind}"
    assert "secret_value" not in out.placeholder_reason


def test_unknown_condition_kind_names_path_not_value():
    out = extract_visibility([{"condition": "SENTINEL_KIND"}])
    assert out.placeholder_reason == "unknown condition kind at visibility[0].condition"
    assert "SENTINEL" not in out.placeholder_reason


def test_conditional_card_conditions():
    out = refs({
        "type": "conditional",
        "conditions": [{"condition": "state", "entity": "input_boolean.a", "state": "on"},
                       {"condition": "location", "locations": ["home"]}],
        "card": {"type": "tile", "entity": "light.child"},
    })
    assert out.ids == ("input_boolean.a",)
    assert out.placeholder_reason == "unsupported condition kind: location"


def test_bad_ids_are_recorded_by_path_and_never_raise():
    out = extract_entities("entities", {
        "entity": "NOT AN ID SENTINEL",
        "entities": ["ok.one", "bad id", {"entity": 5}, 7, {"entity": "x.y__z"}],
        "camera_image": "nodot",
        "visibility": [{"condition": "state", "entity": "bad", "state": "on"}, "junk"],
    })
    assert out.ids == ("ok.one",)
    assert out.unsupported == (
        "entity", "entities[1]", "entities[2].entity", "entities[3]", "entities[4].entity",
        "camera_image", "visibility[0].entity", "visibility[1]",
    )
    assert all("SENTINEL" not in path and "bad id" not in path for path in out.unsupported)


def test_deep_nesting_does_not_raise():
    cond: dict[str, Any] = {"condition": "state", "entity": "sensor.a", "state": "on"}
    for _ in range(100):
        cond = {"condition": "not", "conditions": cond}
    out = extract_visibility([cond])
    assert out.unsupported
