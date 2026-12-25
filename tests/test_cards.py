"""Card registry, classes and schema mechanism (PLAN.md 5.3, 5.4)."""

from typing import Any

import pytest

from hapanel.engine.importer.cards import (
    REGISTRY,
    CardClass,
    classify_card,
    validate_card,
)

N, D, P, X = CardClass.NATIVE, CardClass.DEGRADED, CardClass.PLACEHOLDER, CardClass.DROPPED

EXPECTED = {
    "tile": N, "heading": N, "clock": N, "conditional": N, "glance": N, "weather-forecast": N,
    "horizontal-stack": N, "vertical-stack": N, "grid": N, "gauge": N, "picture-glance": N,
    "entities": N, "markdown": N, "picture-entity": N, "statistics-graph": N, "map": D,
    "energy-usage-graph": N, "calendar": D, "alarm-panel": N, "thermostat": D, "humidifier": D,
    "custom:decluttering-card": P, "custom:bubble-card": N, "custom:vertical-stack-in-card": N,
    "custom:auto-entities": N, "custom:power-flow-card-plus": D, "custom:weatherwise-card": P,
    "custom:windrose-card": D, "custom:horizon-card": D, "custom:mini-media-player": D,
    "custom:universal-remote-card": P, "custom:html-template-card": X, "custom:alarmo-card": D,
    "custom:decluttering-template": X, "custom:hapanel-home": D,
}

MINIMAL: dict[str, dict[str, Any]] = {
    "tile": {"entity": "light.a"},
    "alarm-panel": {"entity": "alarm_control_panel.a"},
    "custom:vertical-stack-in-card": {"cards": []},
}


def test_registry_has_exactly_the_expected_keys_and_classes() -> None:
    assert len(EXPECTED) == 35
    assert set(REGISTRY) == set(EXPECTED)
    for key, expected in EXPECTED.items():
        entry = REGISTRY[key]
        assert entry.type == key
        if key in ("custom:bubble-card", "custom:auto-entities", "custom:universal-remote-card"):
            assert entry.classify is not None
        else:
            assert entry.card_class is expected, key


@pytest.mark.parametrize("key", ["tile", "calendar", "custom:horizon-card", "custom:alarmo-card"])
def test_classify_card_matches_table(key: str) -> None:
    config = {"type": key, **MINIMAL.get(key, {"entity": "x.y", "entities": []})}
    assert classify_card(config).card_class is EXPECTED[key]


def test_degraded_has_gap_text() -> None:
    result = classify_card({"type": "calendar", "entities": ["calendar.a"]})
    assert result.card_class is D
    assert result.reason


def test_card_mod_is_not_a_key() -> None:
    assert "card-mod" not in REGISTRY
    assert "custom:card-mod" not in REGISTRY


@pytest.mark.parametrize("card_type", ["custom:nope-card", "nope", "Tile", "tile "])
def test_unknown_type_is_placeholder(card_type: str) -> None:
    result = classify_card({"type": card_type})
    assert result.card_class is P
    assert result.reason == "unsupported type"


def test_missing_type_is_placeholder() -> None:
    assert classify_card({}).card_class is P
    assert classify_card({"type": 3}).card_class is P


@pytest.mark.parametrize(
    ("card_type", "klass"),
    [("button", N), ("slider", N), ("pop-up", N), ("media-player", D), ("separator", P),
     (None, P), (5, P)],
)
def test_bubble_card_dispatch(card_type: object, klass: CardClass) -> None:
    config: dict[str, Any] = {"type": "custom:bubble-card"}
    if card_type is not None:
        config["card_type"] = card_type
    if card_type == "pop-up":
        config["hash"] = "#room"
    result = classify_card(config)
    assert result.card_class is klass
    if klass is P:
        assert result.reason


def test_universal_remote_is_placeholder() -> None:
    result = classify_card({"type": "custom:universal-remote-card"})
    assert result.card_class is P
    assert result.reason


def test_decluttering_card_left_in_place_uses_expansion_reason() -> None:
    config = {"type": "custom:decluttering-card", "template": "t"}
    result = classify_card(config, "no such template")
    assert (result.card_class, result.reason) == (P, "no such template")
    assert classify_card(config).card_class is P


SUPPORTED_AUTO = {
    "type": "custom:auto-entities",
    "card": {"type": "grid", "columns": 2},
    "card_param": "cards",
    "show_empty": False,
    "unique": True,
    "sort": {"method": "state", "numeric": True},
    "filter": {
        "include": [
            {"domain": "sensor", "attributes": {"device_class": "battery"}, "state": "< 40",
             "options": {"type": "tile", "name": [{"type": "device"}]}},
            {"integration": "phyn", "entity_id": "/leak/", "not": {"state": "off"}},
        ],
        "exclude": [{"entity_id": "sensor.x"}],
    },
}


def test_auto_entities_supported_filters_are_native() -> None:
    result = classify_card(SUPPORTED_AUTO)
    assert (result.card_class, result.reason) == (N, "")


@pytest.mark.parametrize(
    ("mutate", "key"),
    [
        (lambda c: c["filter"]["include"].append({"area": "kitchen"}), "filter.include[2].area"),
        (lambda c: c["filter"]["include"][0].update(group="g"), "filter.include[0].group"),
        (lambda c: c["filter"]["include"][0]["attributes"].update(foo=1),
         "filter.include[0].attributes.foo"),
        (lambda c: c["filter"].update(template="x"), "filter.template"),
        (lambda c: c.update(card_param="rows"), "card_param"),
        (lambda c: c["sort"].update(method="last_changed"), "sort.method"),
    ],
)
def test_auto_entities_unsupported_key_names_it(mutate: Any, key: str) -> None:
    import copy

    config = copy.deepcopy(SUPPORTED_AUTO)
    mutate(config)
    result = classify_card(config)
    assert result.card_class is P
    assert key in result.reason


def test_unknown_keys_are_paths_never_values() -> None:
    sentinel = "SENTINEL-VALUE-9f3a"
    config = {
        "type": "tile",
        "entity": "light.a",
        "new_option": sentinel,
        "grid_options": {"columns": 6, "future": {"x": sentinel}},
    }
    result = validate_card(config)
    assert set(result.unknown_key_paths) == {"new_option", "grid_options.future"}
    assert sentinel not in repr(result)
    assert sentinel not in str(result.fields)
    assert result.errors == ()
    assert result.fields["entity"] == "light.a"
    assert "new_option" not in result.fields


def test_bad_type_error_names_key_not_value() -> None:
    sentinel = "SENTINEL-VALUE-9f3a"
    result = classify_card({"type": "tile", "entity": "light.a", "vertical": sentinel})
    assert result.card_class is P
    assert "vertical" in result.reason
    assert sentinel not in repr(result)
    assert "vertical" not in result.validation.fields


@pytest.mark.parametrize(
    "config",
    [
        {"type": "tile"},
        {"type": "tile", "entity": 5},
        {"type": "gauge", "entity": "sensor.a", "min": True},
        {"type": "grid", "cards": "x"},
        {"type": "tile", "entity": "a.b", "grid_options": {"columns": "wide"}},
        {"type": "tile", "entity": "a.b", "grid_options": []},
        {"type": "tile", "entity": "a.b", "disabled": "yes"},
    ],
)
def test_bad_known_key_is_placeholder_with_reason(config: dict[str, Any]) -> None:
    result = classify_card(config)
    assert result.card_class is P
    assert result.reason.startswith("invalid config")


def test_grid_options_and_layout_options() -> None:
    config = {
        "type": "tile",
        "entity": "light.a",
        "grid_options": {"columns": "full", "rows": "auto", "min_columns": 3, "max_rows": 2.5},
        "layout_options": {"grid_columns": 2, "grid_rows": 1},
        "visibility": [{"condition": "state"}],
        "disabled": False,
    }
    result = classify_card(config)
    assert result.card_class is N
    assert result.validation.unknown_key_paths == ()
    assert result.validation.fields["layout_options"] == {"grid_columns": 2, "grid_rows": 1}
    assert result.validation.fields["grid_options"]["columns"] == "full"


def test_card_mod_is_dropped_and_recorded() -> None:
    result = validate_card({"type": "tile", "entity": "a.b", "card_mod": {"style": "x"}})
    assert result.dropped_keys == ("card_mod",)
    assert "card_mod" not in result.fields
    assert result.unknown_key_paths == ()


def test_schema_less_type_validates_common_keys_only() -> None:
    card = {"type": "custom:decluttering-template", "whatever": 1, "disabled": True}
    result = validate_card(card)
    assert result.fields == {"type": "custom:decluttering-template", "disabled": True}
    assert result.unknown_key_paths == ()


def test_markdown_and_picture_entity_fields() -> None:
    md = validate_card({"type": "markdown", "content": "hi", "text_only": True, "title": "t",
                        "entity_ids": ["a.b"]})
    assert md.errors == () and md.unknown_key_paths == ()
    assert validate_card({"type": "markdown"}).errors
    pe = validate_card({"type": "picture-entity", "entity": "camera.a", "camera_view": "auto"})
    assert pe.errors == () and pe.unknown_key_paths == ()
