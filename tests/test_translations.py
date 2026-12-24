"""Translations table: key shapes, lookup order, hostile payloads, caps (E9)."""

from typing import Any

import pytest

from hapanel.engine import translations as tmod
from hapanel.engine.ha.registries import EntityEntry
from hapanel.engine.translations import Translations

EC = "component.binary_sensor.entity_component"


def table() -> Translations:
    return Translations.from_resources(
        entity={
            "component.zha.entity.binary_sensor.gate.state.on": "key-on",
            "component.zha.entity.binary_sensor.gate.state.off": "key-off",
        },
        entity_component={
            f"{EC}.door.state.on": "class-on",
            f"{EC}._.state.on": "default-on",
            f"{EC}._.state.off": "default-off",
        },
    )


GATE = EntityEntry("binary_sensor.g", platform="zha", translation_key="gate")
OTHER_PLATFORM = EntityEntry("binary_sensor.g", platform="mqtt", translation_key="gate")
NO_KEY = EntityEntry("binary_sensor.g", platform="zha")
NO_PLATFORM = EntityEntry("binary_sensor.g", translation_key="gate")

LOOKUPS = [
    ("translation key beats class", GATE, "door", "on", "key-on"),
    ("key lacks the state, class has it", GATE, "door", "tripped", None),
    ("platform mismatch uses class", OTHER_PLATFORM, "door", "on", "class-on"),
    ("no key uses class", NO_KEY, "door", "on", "class-on"),
    ("no platform uses class", NO_PLATFORM, "door", "on", "class-on"),
    ("no entry uses class", None, "door", "on", "class-on"),
    ("class without state falls to default", None, "door", "off", "default-off"),
    ("unknown class falls to default", None, "motion", "on", "default-on"),
    ("no class uses default", None, None, "on", "default-on"),
    ("nothing found", None, None, "tripped", None),
]


@pytest.mark.parametrize(("why", "entry", "device_class", "state", "expected"), LOOKUPS)
def test_lookup_order(
    why: str, entry: EntityEntry | None, device_class: str | None, state: str, expected: str | None
) -> None:
    assert table().state("binary_sensor.g", entry, device_class, state) == expected, why


def test_other_domain_not_found() -> None:
    assert table().state("light.k", None, "door", "on") is None
    assert table().state("light.k", GATE, None, "on") is None


def test_key_state_missing_falls_through_to_class() -> None:
    assert table().state("binary_sensor.g", GATE, "door", "tripped") is None
    tr = Translations.from_resources(
        entity={"component.zha.entity.binary_sensor.gate.state.on": "k"},
        entity_component={f"{EC}.door.state.off": "c"},
    )
    assert tr.state("binary_sensor.g", GATE, "door", "off") == "c"


def test_only_the_known_key_shapes_are_kept() -> None:
    tr = Translations.from_resources(
        entity={
            "component.zha.entity.binary_sensor.gate.state.on": "ok",
            "component.zha.entity.binary_sensor.gate.name": "no",
            "component.zha.entity.binary_sensor.gate.state_attributes.x.state.on": "ok",
            "component.zha.entity.binary_sensor.gate.other.x.state.on": "no",
            f"{EC}.door.state.on": "wrong category shape",
            "component.zha.entity.binary_sensor..state.on": "no",
            "other.zha.entity.binary_sensor.gate.state.on": "no",
        },
        entity_component={
            f"{EC}.door.state.on": "ok",
            f"{EC}.door.name": "no",
            "component.zha.entity.binary_sensor.gate.state.on": "wrong category shape",
        },
    )
    assert len(tr.table) == 3
    assert tr.ignored == 7


@pytest.mark.parametrize("bad", [None, 5, "text", ["a"], True])
def test_non_map_resources_give_an_empty_table(bad: Any) -> None:
    tr = Translations.from_resources(entity=bad, entity_component=bad)
    assert len(tr.table) == 0


def test_non_string_keys_and_values_are_ignored_and_counted() -> None:
    tr = Translations.from_resources(
        entity_component={
            f"{EC}.door.state.on": 5,
            f"{EC}.door.state.off": None,
            f"{EC}.door.state.open": {"a": "b"},
            f"{EC}.door.state.closed": ["x"],
            7: "x",
            f"{EC}.door.state.ok": "fine",
            f"{EC}.door.state.blank": "   ",
        }
    )
    assert dict(tr.table) == {f"{EC}.door.state.ok": "fine"}
    assert tr.ignored == 6


def test_over_long_text_and_key_are_ignored() -> None:
    long_key = f"{EC}.{'d' * 300}.state.on"
    tr = Translations.from_resources(
        entity_component={
            f"{EC}.door.state.on": "x" * (tmod.MAX_VALUE_LEN + 1),
            f"{EC}.door.state.off": "x" * tmod.MAX_VALUE_LEN,
            long_key: "x",
        }
    )
    assert list(tr.table) == [f"{EC}.door.state.off"]
    assert tr.ignored == 2


def test_control_characters_are_stored_as_is_for_the_formatter_to_clean() -> None:
    tr = Translations.from_resources(entity_component={f"{EC}.door.state.on": "a\x00\nb"})
    assert tr.state("binary_sensor.d", None, "door", "on") == "a\x00\nb"


def test_entry_count_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tmod, "MAX_ENTRIES", 3)
    res = {f"{EC}.c{i}.state.on": "v" for i in range(10)}
    tr = Translations.from_resources(entity_component=res)
    assert len(tr.table) == 3
    assert tr.ignored == 7
    # A repeated key replaces its value and is not counted against the cap.
    again = Translations.from_resources(entity_component=res, entity={})
    assert len(again.table) == 3


def test_table_is_read_only_and_object_frozen() -> None:
    tr = table()
    with pytest.raises(TypeError):
        tr.table["x"] = "y"  # type: ignore[index]
    with pytest.raises(AttributeError):
        tr.ignored = 1  # type: ignore[misc]


def test_hostile_state_and_class_names_find_nothing() -> None:
    assert table().state("binary_sensor.g", None, "door.state", "on") == "default-on"
    assert table().state("binary_sensor.g", None, "door.state", "tripped") is None
    assert table().state("binary_sensor.g", None, None, "on.x") is None
    assert table().state("nodomain", None, None, "on") is None


def test_the_ignored_count_does_not_make_two_tables_differ() -> None:
    assert Translations({"a": "b"}, 1) == Translations({"a": "b"}, 2)
    assert Translations({"a": "b"}) != Translations({"a": "c"})


def test_an_attribute_value_has_its_own_words() -> None:
    base = "component.climate.entity_component._"
    tr = Translations.from_resources(entity_component={
        f"{base}.state.heat": "Heat",
        f"{base}.state_attributes.hvac_action.state.heating": "Heating",
    })
    assert tr.attribute("climate.a", None, None, "hvac_action", "heating") == "Heating"
    assert tr.attribute("climate.a", None, None, "hvac_action", "heat") is None
    assert tr.state("climate.a", None, None, "heating") is None
