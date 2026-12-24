"""state_text goldens (GUI-DESIGN.md E13)."""

from typing import Any

import pytest

from hapanel.engine.format import MAX_TEXT, measure_text, state_text
from hapanel.engine.ha.registries import EntityEntry
from hapanel.engine.ha.store import EntityState
from hapanel.engine.translations import Translations


def make(state: str, unit: str | None = None, **extra: Any) -> EntityState:
    attrs = dict(extra)
    if unit is not None:
        attrs["unit_of_measurement"] = unit
    return EntityState("sensor.x", state, attrs)


def entry(precision: int | None) -> EntityEntry:
    return EntityEntry("sensor.x", display_precision=precision)


GOLDEN = [
    (make("21"), None, "21"),
    (make("21"), entry(None), "21"),
    (make("21.456"), entry(0), "21"),
    (make("21.456"), entry(1), "21.5"),
    (make("21.456"), entry(2), "21.46"),
    (make("21"), entry(2), "21.00"),
    (make("21.456", "\u00b0C"), entry(1), "21.5 \u00b0C"),
    (make("50", "%"), None, "50%"),
    (make("1.5", "kWh"), None, "1.5 kWh"),
    (make("-3.14159"), entry(2), "-3.14"),
    (make("-0.001"), entry(1), "0.0"),
    (make("-7", "W"), None, "-7 W"),
    (make("12", ""), None, "12"),
    (make("12", "  "), None, "12"),
    (make("on"), None, "On"),
    (make("off"), None, "Off"),
    (make("unavailable"), entry(1), "Unavailable"),
    (make("unknown", "W"), None, "Unknown"),
    (make("nan"), entry(1), "nan"),
    (make("inf", "W"), None, "inf"),
    (make("-inf"), None, "-inf"),
    (make("1e999"), entry(1), "1e999"),
    (make("1_000"), None, "1_000"),
    (make("heat"), None, "heat"),
    (make("heat", "W"), entry(1), "heat"),
    (make("a\nb\x00c"), None, "a b c"),
    (make("5", "x" * 40), None, "5 " + "x" * 13 + "..."),
]


@pytest.mark.parametrize(("state", "reg", "expected"), GOLDEN)
def test_golden(state: EntityState, reg: EntityEntry | None, expected: str) -> None:
    assert state_text(state, reg) == expected


def test_over_long_state_is_capped() -> None:
    out = state_text(make("z" * 5000))
    assert len(out) == MAX_TEXT
    assert out.endswith("...")


def test_over_long_number_is_text_and_capped() -> None:
    out = state_text(make("1" * 400), entry(1))
    assert len(out) == MAX_TEXT


def test_non_string_unit_ignored() -> None:
    assert state_text(EntityState("sensor.x", "4", {"unit_of_measurement": 5})) == "4"


def test_precision_out_of_registry_range_is_dropped() -> None:
    from hapanel.engine.ha.registries import parse_entities

    for bad in (-1, 10, True, "1", 1.5):
        payload = [{"entity_id": "sensor.a", "options": {"sensor": {"display_precision": bad}}}]
        assert parse_entities(payload)[0].display_precision is None
    good = [{"entity_id": "sensor.a", "options": {"sensor": {"display_precision": 2}}}]
    assert parse_entities(good)[0].display_precision == 2


def test_huge_number_capped() -> None:
    assert len(state_text(make("1e300"), entry(9))) <= MAX_TEXT


def test_huge_number_with_unit_capped() -> None:
    out = state_text(make("1e300", "u" * 16), entry(9))
    assert len(out) <= MAX_TEXT


def _tr() -> Translations:
    return Translations.from_resources(
        entity={"component.zha.entity.binary_sensor.gate.state.on": "Gate open"},
        entity_component={
            "component.binary_sensor.entity_component.door.state.on": "Open",
            "component.binary_sensor.entity_component.door.state.off": "Closed",
            "component.light.entity_component._.state.on": "Lit",
            "component.climate.entity_component._.state.heat": "Heating",
        },
    )


def _state(entity_id: str, state: str, **attrs: Any) -> EntityState:
    return EntityState(entity_id, state, attrs)


def test_translations_none_changes_nothing() -> None:
    door = _state("binary_sensor.d", "on", device_class="door")
    assert state_text(door) == "On"
    assert state_text(door, None, None) == "On"


def test_door_on_off_translated() -> None:
    on = _state("binary_sensor.d", "on", device_class="door")
    off = _state("binary_sensor.d", "off", device_class="door")
    assert state_text(on, None, _tr()) == "Open"
    assert state_text(off, None, _tr()) == "Closed"


def test_light_uses_default_class_entry() -> None:
    assert state_text(_state("light.k", "on"), None, _tr()) == "Lit"
    assert state_text(_state("light.k", "off"), None, _tr()) == "Off"  # no translation: words


def test_translation_key_state_wins_over_device_class() -> None:
    reg = EntityEntry("binary_sensor.g", platform="zha", translation_key="gate")
    st = _state("binary_sensor.g", "on", device_class="door")
    assert state_text(st, reg, _tr()) == "Gate open"
    assert state_text(st, None, _tr()) == "Open"


def test_missing_translation_falls_back() -> None:
    assert state_text(_state("climate.c", "cool"), None, _tr()) == "cool"
    assert state_text(_state("climate.c", "heat"), None, _tr()) == "Heating"
    assert state_text(_state("switch.s", "on"), None, _tr()) == "On"


def test_fixed_words_and_numbers_beat_translations() -> None:
    tr = Translations.from_resources(
        entity_component={
            "component.sensor.entity_component._.state.unavailable": "Gone",
            "component.sensor.entity_component._.state.unknown": "Huh",
            "component.sensor.entity_component._.state.21": "twenty one",
        }
    )
    assert state_text(_state("sensor.x", "unavailable"), None, tr) == "Unavailable"
    assert state_text(_state("sensor.x", "unknown"), None, tr) == "Unknown"
    assert state_text(_state("sensor.x", "21"), None, tr) == "21"


def test_hostile_translation_text_cleaned_and_capped() -> None:
    tr = Translations.from_resources(
        entity_component={
            "component.light.entity_component._.state.on": "a\nb\x00c",
            "component.light.entity_component._.state.off": "z" * 120,
        }
    )
    assert state_text(_state("light.k", "on"), None, tr) == "a b c"
    out = state_text(_state("light.k", "off"), None, tr)
    assert len(out) == MAX_TEXT
    assert out.endswith("...")


def test_non_string_device_class_ignored() -> None:
    st = _state("binary_sensor.d", "on", device_class=["door"])
    assert state_text(st, None, _tr()) == "On"


@pytest.mark.parametrize(("state", "unit", "text"), [
    ("13889.4", "W", "13.9 kW"), ("-12643.7", "W", "-12.6 kW"), ("1000", "W", "1.0 kW"),
    ("999.4", "W", "999.4 W"), ("-14.0", "W", "-14.0 W"), ("0", "W", "0 W"),
    ("13889", "Wh", "13,889 Wh"), ("1500", "W/m\u00b2", "1,500 W/m\u00b2"), ("2.5", "kW", "2.5 kW"),
])
def test_a_thousand_watts_and_more_are_shown_in_kilowatts(state: str, unit: str, text: str) -> None:
    held = EntityState("sensor.power", state, {"unit_of_measurement": unit})
    assert state_text(held) == text
    assert measure_text(state, unit) == text


@pytest.mark.parametrize(("raw", "attributes", "text"), [
    ("Solar -0.0 kW", {}, "Solar 0.0 kW"), ("-0", {}, "0"), ("-0.00", {}, "0.00"),
    ("-0.0", {"unit_of_measurement": "W"}, "0.0 W"), ("Solar -0.05 kW", {}, "Solar -0.05 kW"),
    ("UTC -00:30", {}, "UTC -00:30"), ("unit-0", {}, "unit-0"),
    ("Low -0, high 3", {}, "Low 0, high 3"),
])
def test_a_zero_has_no_minus_sign(raw: str, attributes: dict[str, Any], text: str) -> None:
    assert state_text(EntityState("sensor.power", raw, attributes)) == text
