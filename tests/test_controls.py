"""Control-driven service calls: features, rows and panel cards (PLAN.md 7.1 last row)."""

from typing import Any

import pytest

from hapanel.engine.importer.actions import VARIABLE_KINDS, ActionSpec, control_actions


def specs(card_type: str, fields: dict[str, Any], entity: str | None = None) -> dict[str, Any]:
    out = control_actions(card_type, fields, entity or fields.get("entity"))
    return {s.services[0] if s.services else s.reason: s for s in out}


def check(spec: ActionSpec, entity: str, variable: str | None, kind: str | None) -> None:
    assert spec.kind == "perform_action"
    assert spec.entity_id == entity and spec.target_entity_ids == frozenset({entity})
    assert (spec.variable, spec.variable_kind) == (variable, kind)
    if kind is not None:
        assert kind in VARIABLE_KINDS


def test_tile_feature_on_the_wrong_domain_refused():
    found = control_actions("tile", {"features": [
        {"type": "light-brightness"}, {"type": "fan-speed"},
        {"type": "cover-open-close"}, {"type": "lock-commands"},
        {"type": "numeric-input"},
    ]}, "light.l")
    # Every feature is aimed at the one host entity, so the wrong-domain ones are refused.
    assert [s.kind for s in found] == ["perform_action"] + ["refused"] * 4


@pytest.mark.parametrize(
    ("feature", "entity", "expected"),
    [
        ("light-brightness", "light.l", [("light.turn_on", "brightness_pct", "brightness")]),
        ("fan-speed", "fan.f", [("fan.set_percentage", "percentage", "percentage")]),
        ("cover-open-close", "cover.c", [
            ("cover.open_cover", None, None), ("cover.close_cover", None, None),
            ("cover.stop_cover", None, None)]),
        ("cover-position", "cover.c", [("cover.set_cover_position", "position", "position")]),
        ("lock-commands", "lock.door", [
            ("lock.lock", "code", "code"), ("lock.unlock", "code", "code")]),
        ("numeric-input", "input_number.n", [("input_number.set_value", "value", "value")]),
        ("numeric-input", "number.n", [("number.set_value", "value", "value")]),
    ],
)
def test_tile_feature_services(feature, entity, expected):
    found = control_actions("tile", {"entity": entity, "features": [{"type": feature}]}, entity)
    assert [(s.services, s.variable, s.variable_kind) for s in found] == [
        ((svc,), var, kind) for svc, var, kind in expected
    ]
    for spec, (_svc, var, kind) in zip(found, expected, strict=True):
        check(spec, entity, var, kind)


def test_unrecognised_feature_refused():
    (spec,) = control_actions("tile", {"features": [{"type": "no-such-feature"}]}, "light.l")
    assert spec.kind == "refused" and spec.reason == "unverified control"
    (spec,) = control_actions("tile", {"features": ["light-brightness"]}, "light.l")
    assert spec.kind == "refused" and spec.reason == "unverified control"


def test_display_feature_adds_nothing_and_no_entity_refuses():
    assert control_actions("tile", {"features": [{"type": "trend-graph"}]}, "sensor.s") == ()
    (spec,) = control_actions("tile", {"features": [{"type": "fan-speed"}]}, None)
    assert spec.reason == "control without entity"


def test_entities_button_and_call_service_rows():
    card = {"entities": [
        "button.calibrate",
        {"entity": "input_button.b", "confirmation": True},
        {"type": "call-service", "name": "Movies", "action": "Script.Time_For_Movies",
         "confirmation": {"text": "Run?"}},
        {"type": "perform-action", "name": "Rate", "service": "number.set_value",
         "service_data": {"entity_id": "number.rate", "value": 3}},
        {"type": "button", "entity": "switch.leak", "name": "Leak"},
        {"type": "button", "name": "Go", "tap_action": {
            "action": "perform-action", "perform_action": "script.go"}},
        {"type": "conditional", "conditions": [], "row": "button.inner"},
        "sensor.plain",
        {"type": "divider"},
    ]}
    found = control_actions("entities", card, None)
    got = [(s.kind, s.services, s.entity_id, s.confirmation) for s in found]
    assert got == [
        ("perform_action", ("button.press",), "button.calibrate", False),
        ("perform_action", ("input_button.press",), "input_button.b", True),
        ("perform_action", ("script.time_for_movies",), None, True),
        ("perform_action", ("number.set_value",), None, False),
        ("toggle", ("switch.turn_on", "switch.turn_off"), "switch.leak", False),
        ("perform_action", ("script.go",), None, False),
        ("perform_action", ("button.press",), "button.inner", False),
    ]
    assert found[0].target_entity_ids == frozenset({"button.calibrate"})
    assert found[3].target_entity_ids == frozenset({"number.rate"})
    assert found[3].data == {"entity_id": "number.rate", "value": 3}


def test_call_service_row_without_service_refused():
    (spec,) = control_actions("entities", {"entities": [{"type": "call-service"}]}, None)
    assert spec.kind == "refused"


def test_alarm_panel_arm_and_disarm():
    found = specs("alarm-panel", {"entity": "alarm_control_panel.elk", "states": ["arm_away"]})
    assert list(found) == [
        "alarm_control_panel.alarm_arm_away", "alarm_control_panel.alarm_disarm",
    ]
    for spec in found.values():
        check(spec, "alarm_control_panel.elk", "code", "code")
    default = specs("alarm-panel", {"entity": "alarm_control_panel.elk"})
    assert list(default) == [
        "alarm_control_panel.alarm_arm_home", "alarm_control_panel.alarm_arm_away",
        "alarm_control_panel.alarm_disarm",
    ]
    bad = control_actions("alarm-panel", {"entity": "alarm_control_panel.a", "states": ["x"]},
                          "alarm_control_panel.a")
    assert [s.reason for s in bad if s.kind == "refused"] == ["unverified control"]


def test_alarmo_card_hides_modes():
    found = specs("custom:alarmo-card", {
        "entity": "alarm_control_panel.alarmo", "states": {"armed_night": {"hide": True}},
    })
    assert "alarm_control_panel.alarm_arm_night" not in found
    assert "alarm_control_panel.alarm_arm_home" in found
    check(found["alarm_control_panel.alarm_disarm"], "alarm_control_panel.alarmo", "code", "code")


def test_thermostat_and_humidifier_set_points():
    first = control_actions("thermostat", {"entity": "climate.hall"}, "climate.hall")[0]
    check(first, "climate.hall", "temperature", "temperature")
    found = specs("humidifier", {"entity": "humidifier.dehu"})
    check(found["humidifier.set_humidity"], "humidifier.dehu", "humidity", "humidity")
    (spec,) = control_actions("thermostat", {"entity": "sensor.s"}, "sensor.s")
    assert spec.reason == "control on the wrong domain"


def test_thermostat_mode_features():
    found = specs("thermostat", {"entity": "climate.hall", "features": [
        {"type": "climate-hvac-modes"}, {"type": "climate-fan-modes"}]})
    check(found["climate.set_hvac_mode"], "climate.hall", "hvac_mode", "option")
    check(found["climate.set_fan_mode"], "climate.hall", "fan_mode", "option")


def test_bubble_slider_on_a_light():
    found = specs("custom:bubble-card", {"card_type": "slider", "entity": "light.kitchen"})
    check(found["light.turn_on"], "light.kitchen", "brightness", "brightness")
    (spec,) = control_actions(
        "custom:bubble-card", {"card_type": "slider", "entity": "light.k",
                               "light_slider_type": "hue"}, "light.k")
    assert spec.kind == "refused"


@pytest.mark.parametrize(
    ("entity", "services"),
    [
        ("input_number.set_charging_rate", {"input_number.set_value": ("value", "value")}),
        ("fan.f", {"fan.set_percentage": ("percentage", "percentage")}),
        ("media_player.m", {"media_player.volume_set": ("volume_level", "volume_level")}),
        ("cover.c", {"cover.set_cover_position": ("position", "position")}),
        ("climate.c", {"climate.turn_on": (None, None),
                       "climate.set_temperature": ("temperature", "temperature")}),
    ],
)
def test_bubble_slider_domains(entity, services):
    found = specs("custom:bubble-card", {"card_type": "button", "button_type": "slider",
                                         "entity": entity})
    assert set(found) == set(services)
    for service, (var, kind) in services.items():
        check(found[service], entity, var, kind)
    (spec,) = control_actions(
        "custom:bubble-card", {"card_type": "slider", "entity": "sensor.s"}, "sensor.s")
    assert spec.reason == "unverified control"


def test_popup_header_switch_toggles_its_entity():
    host = "switch.garage_ev_charger"
    (spec,) = control_actions("custom:bubble-card", {
        "card_type": "pop-up", "hash": "#ev", "entity": host,
        "button_type": "switch"}, host)
    assert spec.kind == "toggle" and spec.entity_id == host
    assert spec.target_entity_ids == frozenset({host})
    assert spec.services == ("switch.turn_on", "switch.turn_off")
    # A state header adds no control spec.
    assert control_actions("custom:bubble-card", {
        "card_type": "pop-up", "hash": "#s", "entity": "switch.s", "button_type": "state"},
        "switch.s") == ()


def test_popup_header_switch_follows_button_action_not_icon_tap():
    base = {"card_type": "pop-up", "hash": "#s", "entity": "switch.s", "button_type": "switch"}
    # The top-level tap_action is the icon's; the background still toggles.
    (spec,) = control_actions(
        "custom:bubble-card", {**base, "tap_action": {"action": "none"}}, "switch.s")
    assert spec.kind == "toggle"
    # Only button_action.tap_action replaces the background toggle.
    assert control_actions("custom:bubble-card", {
        **base, "button_action": {"tap_action": {"action": "none"}}}, "switch.s") == ()


def test_target_temperature_range_and_confirmed_lock_open():
    found = control_actions("thermostat", {"entity": "climate.h"}, "climate.h")
    assert [s.variable for s in found] == [
        "temperature", "target_temp_low", "target_temp_high"]
    found = control_actions("tile", {"features": [{"type": "target-temperature"}]}, "climate.h")
    assert [s.variable for s in found] == [
        "temperature", "target_temp_low", "target_temp_high"]
    (spec,) = control_actions("tile", {"features": [{"type": "lock-open-door"}]}, "lock.d")
    assert spec.services == ("lock.open",) and spec.confirmation is True


def test_alarmo_unknown_states_and_wrong_domains_refused():
    host = "alarm_control_panel.a"
    assert control_actions("custom:alarmo-card", {"states": ["armed_home"]}, host)[-1].reason == (
        "unverified control")
    found = control_actions("custom:alarmo-card", {"states": {"bogus": {}}}, host)
    assert [s.reason for s in found if s.kind == "refused"] == ["unverified control"]
    for card, entity in (
        ("alarm-panel", "switch.x"), ("custom:alarmo-card", "switch.x"),
        ("custom:mini-media-player", "switch.x"), ("humidifier", "switch.x"),
    ):
        (spec,) = control_actions(card, {}, entity)
        assert spec.reason == "control on the wrong domain", card
    (spec,) = control_actions("custom:bubble-card", {"card_type": "media-player"}, "switch.x")
    assert spec.reason == "control on the wrong domain"


def test_call_service_row_with_own_tap_action_and_deep_conditional():
    found = control_actions("entities", {"entities": [{
        "type": "call-service", "action": "script.a",
        "tap_action": {"action": "perform-action", "perform_action": "script.b"},
        "hold_action": {"action": "perform-action", "perform_action": "script.c"},
    }]}, None)
    assert [s.services for s in found] == [("script.b",), ("script.c",)]
    row: dict[str, Any] = {"type": "conditional", "conditions": []}
    row["row"] = row  # what a YAML anchor and alias build
    (spec,) = control_actions("entities", {"entities": [row]}, None)
    assert spec.reason == "row nesting too deep"


def test_mini_media_player_volume_and_source():
    found = specs("custom:mini-media-player", {"entity": "media_player.kitchen"})
    assert list(found) == [
        "media_player.media_play", "media_player.media_pause",
        "media_player.volume_set", "media_player.select_source",
    ]
    check(found["media_player.volume_set"], "media_player.kitchen", "volume_level",
          "volume_level")
    check(found["media_player.select_source"], "media_player.kitchen", "source", "option")
    check(found["media_player.media_play"], "media_player.kitchen", None, None)


def test_bubble_media_player_and_unknown_cards():
    found = specs("custom:bubble-card", {"card_type": "media-player", "entity": "media_player.m"})
    assert "media_player.volume_set" in found
    assert control_actions("markdown", {"content": "x"}, None) == ()
    assert control_actions("tile", {"entity": "light.l"}, "light.l") == ()


def test_call_service_row_empty_data_map():
    (spec,) = control_actions("entities", {"entities": [{
        "type": "call-service", "name": "n", "action": "light.turn_on",
        "data": {}, "service_data": {"entity_id": "light.x"},
    }]}, None)
    assert spec.kind == "perform_action"
    assert spec.target_entity_ids == frozenset()
    assert spec.data == {}


def test_thermostat_without_entity_refused():
    (spec,) = control_actions("thermostat", {}, None)
    assert spec.kind == "refused" and spec.reason == "control without entity"
    (spec,) = control_actions("humidifier", {}, None)
    assert spec.kind == "refused" and spec.reason == "control without entity"
