"""Schemas of the logic-port and custom card types (PLAN.md 5.4)."""

import copy
from collections.abc import Mapping
from typing import Any

import pytest

from hapanel.engine.importer.cards import (
    BADGE_SCHEMA,
    BUBBLE_SCHEMAS,
    COMMON_SCHEMA,
    SCHEMAS,
    CardClass,
    FieldSpec,
    classify_card,
    validate_card,
)

P = CardClass.PLACEHOLDER

SUB_BUTTONS = [
    {"entity": "light.a", "name": "A", "icon": "mdi:lightbulb", "show_state": True,
     "visibility": [{"condition": "state", "entity": "light.a", "state": "on"}],
     "tap_action": {"action": "toggle"}, "hold_action": {"action": "more-info"},
     "double_tap_action": {"action": "none"}},
    {"entity": "fan.b", "show_icon": False, "tap_action": {"action": "navigate"}},
]
BUTTON_ACTION = {"tap_action": {"action": "navigate", "navigation_path": "#kitchen"},
                 "hold_action": {"action": "toggle"}}

# type -> (valid config, key whose value gets the wrong type, the wrong value)
CASES: dict[str, tuple[dict[str, Any], str, Any]] = {
    "statistics-graph": (
        {"type": "statistics-graph", "entities": ["sensor.a"], "days_to_show": 7,
         "stat_types": ["mean"], "chart_type": "line"}, "days_to_show", "week"),
    "energy-usage-graph": (
        {"type": "energy-usage-graph", "title": "Energy", "collection_key": "e"},
        "show_legend", "yes"),
    "calendar": (
        {"type": "calendar", "entities": ["calendar.a"], "initial_view": "listWeek"},
        "entities", "calendar.a"),
    "alarm-panel": (
        {"type": "alarm-panel", "entity": "alarm_control_panel.a", "states": ["arm_home"]},
        "states", "arm_home"),
    "thermostat": (
        {"type": "thermostat", "entity": "climate.a", "features": []}, "features", "x"),
    "humidifier": (
        {"type": "humidifier", "entity": "humidifier.a", "name": "Dry"}, "entity", 5),
    "custom:bubble-card/button": (
        {"type": "custom:bubble-card", "card_type": "button", "entity": "light.a",
         "button_type": "state", "button_action": BUTTON_ACTION, "tap_to_slide": True,
         "use_accent_color": True, "icon_color": "red", "sub_button": SUB_BUTTONS},
        "tap_to_slide", "yes"),
    "custom:bubble-card/slider": (
        {"type": "custom:bubble-card", "card_type": "slider", "entity": "input_number.a",
         "button_type": "slider", "button_action": BUTTON_ACTION, "tap_to_slide": False},
        "entity", ["input_number.a"]),
    "custom:bubble-card/pop-up": (
        {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#ev",
         "name": "EV", "entity": "switch.a", "icon": "mdi:ev-station", "button_type": "switch",
         "button_action": BUTTON_ACTION, "show_attribute": True, "show_last_changed": True,
         "sub_button": SUB_BUTTONS}, "show_last_changed", "yes"),
    "custom:bubble-card/media-player": (
        {"type": "custom:bubble-card", "card_type": "media-player", "entity": "media_player.a",
         "card_layout": "large", "min_volume": 5, "max_volume": 60,
         "hide": {"power_button": True, "volume_button": False}},
        "card_layout", 3),
    "custom:vertical-stack-in-card": (
        {"type": "custom:vertical-stack-in-card", "title": "T", "horizontal": False,
         "cards": [{"type": "tile", "entity": "light.a"}]}, "horizontal", "no"),
    "custom:auto-entities": (
        {"type": "custom:auto-entities", "card": {"type": "entities"}, "card_param": "entities",
         "show_empty": False, "unique": True, "sort": {"method": "name"},
         "filter": {"include": [{"domain": "light"}], "exclude": [{"entity_id": "light.x"}]}},
        "show_empty", "never"),
    "custom:power-flow-card-plus": (
        {"type": "custom:power-flow-card-plus", "entities": {"grid": {"entity": "sensor.g"}},
         "clickable_entities": True, "disable_dots": False, "kilo_threshold": 1000,
         "mega_threshold": 1000000, "base_decimals": 0, "kilo_decimals": 1, "mega_decimals": 2,
         "min_flow_rate": 0.75, "max_flow_rate": 6, "min_expected_power": 0.01,
         "max_expected_power": 10000, "display_zero_lines": {"mode": "hide"}},
        "disable_dots", "no"),
    "custom:weatherwise-card": (
        {"type": "custom:weatherwise-card", "title": "Radar", "latitude": 40.5,
         "longitude": -74.2, "view": "metro", "show_hourly": True, "hourly_count": 12},
        "hourly_count", "twelve"),
    "custom:windrose-card": (
        {"type": "custom:windrose-card", "title": "Wind", "refresh_interval": 900,
         "data_period": {"period_back": "-24h"},
         "wind_direction_entity": {"entity": "sensor.dir"},
         "windspeed_entities": [{"entity": "sensor.speed"}]}, "refresh_interval", "fast"),
    "custom:horizon-card": (
        {"type": "custom:horizon-card", "moon": True, "refresh_period": 1500, "elevation": 520},
        "refresh_period", "slow"),
    "custom:mini-media-player": (
        {"type": "custom:mini-media-player", "entity": "media_player.a", "name": "A",
         "volume_step": 2, "max_volume": 60, "group": True, "toggle_power": True,
         "hide": {"power": True}, "tap_action": {"action": "more-info"}}, "group", "yes"),
    "custom:alarmo-card": (
        {"type": "custom:alarmo-card", "entity": "alarm_control_panel.a",
         "states": {"armed_night": {"hide": True}}, "button_scale_keypad": 1.5},
        "button_scale_keypad", "big"),
    "custom:html-template-card": (
        {"type": "custom:html-template-card", "content": "<b>{{ 1 }}</b>",
         "entities": ["media_player.a"]}, "entities", "media_player.a"),
    "custom:universal-remote-card": (
        {"type": "custom:universal-remote-card", "platform": "Android TV",
         "remote_id": "remote.a", "rows": [["power"]], "custom_actions": [{"name": "x"}]},
        "remote_id", 7),
    "custom:hapanel-home": (
        {"type": "custom:hapanel-home", "note": "",
         "boxes": [{"x": 1.5, "y": -0.06, "z": 2, "sx": 3, "sy": 0.12, "sz": 4,
                    "color": "#ecdcc4"}],
         "rooms": [{"id": "r1", "area": "kitchen", "x": 0, "z": 0, "w": 3, "d": 4}]},
        "note", 7),
}


@pytest.mark.parametrize("case", sorted(CASES))
def test_valid_config_has_no_errors_or_unknown_keys(case: str) -> None:
    config = CASES[case][0]
    result = validate_card(config)
    assert result.errors == ()
    assert result.unknown_key_paths == ()
    assert result.fields["type"] == config["type"]


@pytest.mark.parametrize("case", sorted(CASES))
def test_unknown_key_is_recorded_as_a_path_never_a_value(case: str) -> None:
    config = copy.deepcopy(CASES[case][0])
    config["brand_new_option"] = "SENTINEL-VALUE-1c7e"
    result = validate_card(config)
    assert result.unknown_key_paths == ("brand_new_option",)
    assert result.errors == ()
    assert "SENTINEL-VALUE-1c7e" not in repr(result)


@pytest.mark.parametrize("case", sorted(CASES))
def test_wrong_type_is_placeholder_naming_the_key(case: str) -> None:
    valid, key, wrong = CASES[case]
    config = copy.deepcopy(valid)
    config[key] = wrong
    result = classify_card(config)
    assert result.card_class is P
    assert result.reason.startswith(f"invalid config: {key}: expected ")


def test_bubble_pop_up_without_hash_is_an_error() -> None:
    config = copy.deepcopy(CASES["custom:bubble-card/pop-up"][0])
    del config["hash"]
    result = classify_card(config)
    assert result.validation.errors == ("hash: required",)
    assert result.card_class is P
    assert result.reason == "invalid config: hash: required"


def test_bubble_hash_is_unknown_on_a_button() -> None:
    config = copy.deepcopy(CASES["custom:bubble-card/button"][0])
    config["hash"] = "#x"
    assert validate_card(config).unknown_key_paths == ("hash",)


def test_bubble_media_player_hide_is_validated() -> None:
    config = copy.deepcopy(CASES["custom:bubble-card/media-player"][0])
    config["hide"] = {"power_button": True, "mystery_button": True, "volume_button": "yes"}
    result = validate_card(config)
    assert result.unknown_key_paths == ("hide.mystery_button",)
    assert result.errors == ("hide.volume_button: expected boolean",)


def test_sub_buttons_are_validated_one_by_one() -> None:
    config = copy.deepcopy(CASES["custom:bubble-card/button"][0])
    config["sub_button"] = [
        {"entity": "light.a", "show_state": True},
        {"entity": 5, "bogus": 1, "tap_action": []},
        "not a map",
        {"entity": "fan.b", "visibility": [], "hold_action": {"action": "toggle"}},
    ]
    result = validate_card(config)
    assert result.unknown_key_paths == ("sub_button[1].bogus",)
    assert result.errors == (
        "sub_button[1].entity: expected string",
        "sub_button[1].tap_action: expected map",
        "sub_button[2]: expected map",
    )
    assert classify_card(config).card_class is P


def test_sub_button_list_must_be_a_list() -> None:
    config = copy.deepcopy(CASES["custom:bubble-card/button"][0])
    config["sub_button"] = "main"
    assert validate_card(config).errors == ("sub_button: expected list or map",)


def test_sectioned_sub_buttons_are_validated_one_by_one() -> None:
    config = copy.deepcopy(CASES["custom:bubble-card/button"][0])
    config["sub_button"] = {
        "main": [{"entity": "light.a"}, {"entity": 5}],
        "bottom": [{"bogus": 1}],
        "main_layout": "inline",
        "other": 1,
    }
    result = validate_card(config)
    assert result.errors == ("sub_button.main[1].entity: expected string",)
    assert result.unknown_key_paths == ("sub_button.bottom[0].bogus", "sub_button.other")


def test_bubble_top_level_actions_are_known_icon_actions() -> None:
    for case in ("button", "slider", "pop-up"):
        config = copy.deepcopy(CASES[f"custom:bubble-card/{case}"][0])
        config["tap_action"] = {"action": "none"}
        config["hold_action"] = {"action": "toggle"}
        result = validate_card(config)
        assert result.unknown_key_paths == ()
        assert result.fields["tap_action"] == {"action": "none"}


def test_pop_up_cards_is_a_list() -> None:
    config = copy.deepcopy(CASES["custom:bubble-card/pop-up"][0])
    config["cards"] = [{"type": "tile", "entity": "light.a"}]
    assert validate_card(config).unknown_key_paths == ()


def test_valid_sub_buttons_keep_only_known_fields() -> None:
    config = copy.deepcopy(CASES["custom:bubble-card/button"][0])
    fields = validate_card(config).fields
    assert [sorted(b) for b in fields["sub_button"]][1] == [
        "entity", "show_icon", "tap_action"]


def test_button_action_unknown_key_has_a_path() -> None:
    config = copy.deepcopy(CASES["custom:bubble-card/pop-up"][0])
    config["button_action"] = {"tap_action": {"action": "none"}, "swipe_action": {}}
    assert validate_card(config).unknown_key_paths == ("button_action.swipe_action",)


def test_bubble_card_classes_are_unchanged() -> None:
    for case, klass in [
        ("button", CardClass.NATIVE), ("slider", CardClass.NATIVE),
        ("pop-up", CardClass.NATIVE), ("media-player", CardClass.DEGRADED),
    ]:
        assert classify_card(CASES[f"custom:bubble-card/{case}"][0]).card_class is klass


def test_unsupported_bubble_card_type_is_placeholder() -> None:
    result = classify_card({"type": "custom:bubble-card", "card_type": "cover", "entity": "x.y"})
    assert result.card_class is P
    assert result.reason == "unsupported bubble-card card_type"


def test_required_fields_of_custom_cards() -> None:
    for card_type, key in [
        ("custom:html-template-card", "content"),
        ("custom:windrose-card", "wind_direction_entity"),
        ("custom:power-flow-card-plus", "entities"),
        ("custom:mini-media-player", "entity"),
        ("custom:alarmo-card", "entity"),
    ]:
        config = copy.deepcopy(CASES[card_type][0])
        del config[key]
        assert validate_card(config).errors == (f"{key}: required",)


def test_flow_card_zero_line_options_of_unbuilt_modes_are_unknown() -> None:
    config = copy.deepcopy(CASES["custom:power-flow-card-plus"][0])
    config["display_zero_lines"].update(transparency="50", grey_color=[189, 189, 189])
    result = validate_card(config)
    assert result.errors == ()
    assert result.unknown_key_paths == (
        "display_zero_lines.transparency", "display_zero_lines.grey_color",
    )
    assert result.fields["display_zero_lines"] == {"mode": "hide"}


@pytest.mark.parametrize(("key", "value"), [
    ("kilo_threshold", "1000"), ("max_expected_power", float("nan")), ("base_decimals", True),
    ("min_flow_rate", [1]), ("display_zero_lines", False), ("display_zero_lines", "hide"),
])
def test_flow_card_option_of_a_wrong_type_is_left_out(key: str, value: Any) -> None:
    """The real card draws with these, so none of them may turn the card into a placeholder."""
    config = {**CASES["custom:power-flow-card-plus"][0], key: value}
    result = validate_card(config)
    assert (result.errors, result.unknown_key_paths) == ((), (key,))
    assert key not in result.fields
    assert classify_card(config).card_class is CardClass.DEGRADED


def test_flow_card_zero_line_mode_of_a_wrong_type_is_left_out() -> None:
    config = {**CASES["custom:power-flow-card-plus"][0], "display_zero_lines": {"mode": 5}}
    result = validate_card(config)
    assert (result.errors, result.unknown_key_paths) == ((), ("display_zero_lines.mode",))
    assert result.fields["display_zero_lines"] == {}


@pytest.mark.parametrize("value", [5000, "5000"])
def test_flow_card_older_unit_names_are_unknown(value: Any) -> None:
    """The card's v0.6.2 runtime does not read them; only its editor renames them."""
    older = dict.fromkeys(("watt_threshold", "w_decimals", "kw_decimals"), value)
    result = validate_card({**CASES["custom:power-flow-card-plus"][0], **older})
    assert (result.errors, result.unknown_key_paths) == ((), tuple(older))
    assert not older.keys() & result.fields.keys()


def _lenient(schema: Mapping[str, FieldSpec], prefix: str) -> set[str]:
    found: set[str] = set()
    for name, spec in schema.items():
        if spec.lenient:
            found.add(prefix + name)
        for nested in (spec.sub, spec.item):
            if nested is not None:
                found |= _lenient(nested, f"{prefix}{name}.")
    return found


def test_only_the_flow_card_options_are_lenient() -> None:
    tables = [("common", COMMON_SCHEMA), ("badge", BADGE_SCHEMA), *SCHEMAS.items()]
    tables += [(f"bubble {key}", schema) for key, schema in BUBBLE_SCHEMAS.items()]
    found = {path for key, schema in tables for path in _lenient(schema, f"{key}/")}
    assert found == {f"custom:power-flow-card-plus/{name}" for name in (
        "kilo_threshold", "mega_threshold", "base_decimals", "kilo_decimals", "mega_decimals",
        "min_flow_rate", "max_flow_rate", "min_expected_power", "max_expected_power",
        "display_zero_lines", "display_zero_lines.mode",
    )}


@pytest.mark.parametrize(("key", "value"), [
    ("title", 5), ("entities", "sensor.g"), ("clickable_entities", "yes"), ("disable_dots", 1),
])
def test_flow_card_title_entities_and_switches_stay_strict(key: str, value: Any) -> None:
    config = {**CASES["custom:power-flow-card-plus"][0], key: value}
    result = validate_card(config)
    assert len(result.errors) == 1 and result.errors[0].startswith(f"{key}: expected ")
    assert key not in result.fields
    assert classify_card(config).card_class is P


def test_vertical_stack_in_card_styles_is_unknown() -> None:
    result = validate_card({"type": "custom:vertical-stack-in-card", "cards": [],
                            "styles": {"ha-card": {"x": 1}}})
    assert result.unknown_key_paths == ("styles",)
