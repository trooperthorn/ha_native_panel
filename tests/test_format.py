"""state_text goldens (GUI-DESIGN.md E13)."""

from typing import Any

import pytest

from hapanel.engine.format import MAX_TEXT, state_text
from hapanel.engine.ha.registries import EntityEntry
from hapanel.engine.ha.store import EntityState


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
