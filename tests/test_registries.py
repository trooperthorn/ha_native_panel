"""Registry parsers with synthetic payloads shaped like core's as_partial_dict and dict_repr."""

import dataclasses
import logging
from collections.abc import Callable
from typing import Any

import pytest

from hapanel.engine.ha.registries import (
    AreaEntry,
    DeviceEntry,
    EntityEntry,
    FloorEntry,
    LabelEntry,
    Registries,
    parse_areas,
    parse_devices,
    parse_entities,
    parse_floors,
    parse_labels,
)

SECRET = "SECRET-VALUE"


def test_entities_valid() -> None:
    payload = [
        {
            "entity_id": "light.kitchen",
            "area_id": "kitchen",
            "device_id": "dev1",
            "labels": ["wall"],
            "name": "Counter",
            "original_name": "Light",
            "platform": "hue",
            "unique_id": "u1",
            "created_at": 1.0,
        }
    ]
    assert parse_entities(payload) == [
        EntityEntry("light.kitchen", "kitchen", "dev1", ("wall",), "Counter", "Light", "hue")
    ]


def test_entity_platform_parsed_and_absent_is_none() -> None:
    [with_platform, without] = parse_entities(
        [{"entity_id": "sensor.a", "platform": "browser_mod"}, {"entity_id": "sensor.b"}]
    )
    assert with_platform.platform == "browser_mod"
    assert without.platform is None
    assert parse_entities([{"entity_id": "sensor.c", "platform": 5}]) == [
        EntityEntry("sensor.c", platform="<malformed>")
    ]


def test_entities_missing_optional() -> None:
    assert parse_entities([{"entity_id": "sensor.a", "labels": None}]) == [EntityEntry("sensor.a")]


def test_entities_malformed_skipped_and_logged_by_id(caplog: pytest.LogCaptureFixture) -> None:
    payload = [
        {"entity_id": "sensor.bad", "area_id": 5, "name": SECRET},
        {"entity_id": "sensor.bad2", "labels": ["a", 3]},
        {"entity_id": 7, "name": SECRET},
        {"name": SECRET},
        SECRET,
        {"entity_id": "sensor.ok"},
    ]
    with caplog.at_level(logging.WARNING):
        result = parse_entities(payload)
    assert [e.entity_id for e in result] == ["sensor.bad", "sensor.bad2", "sensor.ok"]
    assert SECRET not in caplog.text
    assert "sensor.bad" in caplog.text
    assert "sensor.bad2" in caplog.text


def test_malformed_entry_keeps_entity_id_and_platform() -> None:
    result = parse_entities([
        {"entity_id": "media_player.a", "platform": "browser_mod", "labels": 5},
        {"entity_id": "media_player.b", "platform": 7, "area_id": 3},
    ])
    assert result == [
        EntityEntry("media_player.a", platform="browser_mod"),
        EntityEntry("media_player.b", platform="<malformed>"),
    ]


def test_not_a_list_gives_nothing() -> None:
    assert parse_entities({"entity_id": "x.y"}) == []
    assert parse_devices(None) == []


def test_devices() -> None:
    payload = [
        {"id": "d1", "area_id": "a1", "labels": ["l"], "name": "Hub", "name_by_user": "Mine"},
        {"id": "d2"},
        {"id": "d3", "name": 4},
        {"id": ""},
    ]
    assert parse_devices(payload) == [
        DeviceEntry("d1", "a1", ("l",), "Hub", "Mine"),
        DeviceEntry("d2"),
    ]


def test_areas() -> None:
    payload = [
        {"area_id": "a1", "floor_id": "f1", "labels": ["l"], "name": "Kitchen", "aliases": []},
        {"area_id": "a2", "floor_id": None},
        {"area_id": "a3", "labels": "x"},
    ]
    assert parse_areas(payload) == [
        AreaEntry("a1", "f1", ("l",), "Kitchen"),
        AreaEntry("a2"),
    ]


def test_floors() -> None:
    payload = [{"floor_id": "f1", "name": "Main", "level": 0}, {"floor_id": "f2"}, {"name": "x"}]
    assert parse_floors(payload) == [FloorEntry("f1", "Main"), FloorEntry("f2")]


def test_labels() -> None:
    payload = [
        {"label_id": "l1", "name": "Wall", "color": None},
        {"label_id": "l2", "name": []},
        {"label_id": "l3"},
    ]
    assert parse_labels(payload) == [LabelEntry("l1", "Wall"), LabelEntry("l3", None)]


@pytest.mark.parametrize(
    ("parse", "id_key"),
    [
        (parse_entities, "entity_id"),
        (parse_devices, "id"),
        (parse_areas, "area_id"),
        (parse_floors, "floor_id"),
        (parse_labels, "label_id"),
    ],
)
def test_every_parser_logs_a_malformed_entry_by_id_only(
    parse: Callable[[Any], list[Any]], id_key: str, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING, logger="hapanel.engine.ha.registries"):
        parse([{id_key: "x1", "name": ["SECRET"]}])
    assert "x1" in caplog.text
    assert "SECRET" not in caplog.text


def test_logged_id_cannot_forge_a_log_line(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="hapanel.engine.ha.registries"):
        parse_entities([{"entity_id": "a\nFAKE LINE\x1b[31m", "name": 5}])
    (record,) = caplog.records
    message = record.getMessage()
    assert "\n" not in message and "\x1b" not in message
    assert "a\\nFAKE LINE\\x1b[31m" in message


def test_entries_are_frozen() -> None:
    entry = parse_floors([{"floor_id": "f1"}])[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        entry.name = "x"  # type: ignore[misc]


def test_bundle_lookups() -> None:
    regs = Registries.from_payloads(
        entities=[{"entity_id": "light.a", "device_id": "d1"}],
        devices=[{"id": "d1", "area_id": "a1"}],
        areas=[{"area_id": "a1", "floor_id": "f1", "name": "Kitchen"}],
        floors=[{"floor_id": "f1", "name": "Main"}],
        labels=[{"label_id": "l1", "name": "Wall"}],
    )
    entity = regs.entity("light.a")
    assert entity is not None and entity.device_id == "d1"
    device = regs.device("d1")
    assert device is not None and device.area_id == "a1"
    area = regs.area("a1")
    assert area is not None and area.floor_id == "f1"
    floor = regs.floor("f1")
    assert floor is not None and floor.name == "Main"
    label = regs.label("l1")
    assert label is not None and label.name == "Wall"
    assert regs.entity("light.none") is None
    assert regs.device("x") is None and regs.area("x") is None
    assert regs.floor("x") is None and regs.label("x") is None


def test_bundle_empty_and_immutable() -> None:
    regs = Registries.from_payloads()
    assert regs.entity("light.a") is None
    with pytest.raises(TypeError):
        regs.entities["x"] = EntityEntry("x")  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        regs.entities = {}  # type: ignore[misc]


def test_direct_constructor_is_immutable_too() -> None:
    with pytest.raises(TypeError):
        Registries().entities["x"] = EntityEntry("x")  # type: ignore[index]
    source = {"a": EntityEntry("a")}
    regs = Registries(entities=source)
    with pytest.raises(TypeError):
        regs.entities["b"] = EntityEntry("b")  # type: ignore[index]
    source["c"] = EntityEntry("c")
    assert list(regs.entities) == ["a"]
    for name in ("devices", "areas", "floors", "labels"):
        with pytest.raises(TypeError):
            getattr(regs, name)["x"] = None


def test_duplicate_id_keeps_the_later_entry_and_warns(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="hapanel.engine.ha.registries"):
        regs = Registries.from_payloads(
            entities=[
                {"entity_id": "light.a", "name": "First"},
                {"entity_id": "light.a", "name": "Second"},
            ]
        )
    entity = regs.entity("light.a")
    assert entity is not None and entity.name == "Second"
    (record,) = caplog.records
    assert "entity registry entry light.a duplicated" in record.getMessage()
    assert "First" not in caplog.text and "Second" not in caplog.text


@pytest.mark.parametrize("falsy", [{}, "", 0, False])
def test_falsy_non_list_payload_is_logged(falsy: object, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="hapanel.engine.ha.registries"):
        regs = Registries.from_payloads(entities=falsy)
    assert dict(regs.entities) == {}
    assert "entity registry payload is not a list" in caplog.text


def test_none_payload_is_empty_without_a_warning(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="hapanel.engine.ha.registries"):
        Registries.from_payloads()
    assert caplog.records == []


def test_bundle_skips_malformed_and_keeps_rest() -> None:
    regs = Registries.from_payloads(entities=[{"entity_id": 1}, {"entity_id": "a.b"}])
    assert list(regs.entities) == ["a.b"]


@pytest.mark.parametrize(
    ("entity_id", "sensor", "expected"),
    [
        ("sensor.a", {"suggested_display_precision": 1}, 1),
        ("sensor.a", {"display_precision": 0, "suggested_display_precision": 2}, 0),
        ("light.a", {"suggested_display_precision": 1}, None),
        ("light.a", {"display_precision": 1}, None),
        ("sensor.a", {"suggested_display_precision": True}, None),
        ("sensor.a", {"suggested_display_precision": 10}, None),
        ("sensor.a", {"display_precision": 10, "suggested_display_precision": 3}, 3),
    ],
)
def test_display_precision_fallback(
    entity_id: str, sensor: dict[str, Any], expected: int | None
) -> None:
    payload = [{"entity_id": entity_id, "options": {"sensor": sensor}}]
    assert parse_entities(payload)[0].display_precision == expected


def test_icon_and_translation_key_parsed() -> None:
    [entry] = parse_entities(
        [
            {
                "entity_id": "binary_sensor.door",
                "platform": "zha",
                "icon": "mdi:door",
                "translation_key": "front_door",
            }
        ]
    )
    assert entry.icon == "mdi:door"
    assert entry.translation_key == "front_door"
    [plain] = parse_entities([{"entity_id": "sensor.a", "icon": None}])
    assert plain.icon is None
    assert plain.translation_key is None


@pytest.mark.parametrize("bad", [5, True, ["mdi:x"], {"a": 1}, "", "x" * 300])
def test_malformed_icon_and_translation_key_are_cosmetic(bad: object) -> None:
    [entry] = parse_entities(
        [
            {
                "entity_id": "light.a",
                "platform": "hue",
                "area_id": "kitchen",
                "icon": bad,
                "translation_key": bad,
            }
        ]
    )
    assert entry.icon is None
    assert entry.translation_key is None
    assert entry.platform == "hue"  # not reduced to the minimal form
    assert entry.area_id == "kitchen"
