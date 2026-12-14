"""Registry parsers with synthetic payloads shaped like core's as_partial_dict and dict_repr."""

import dataclasses
import logging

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
        EntityEntry("light.kitchen", "kitchen", "dev1", ("wall",), "Counter", "Light")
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
    assert [e.entity_id for e in result] == ["sensor.ok"]
    assert SECRET not in caplog.text
    assert "sensor.bad" in caplog.text
    assert "sensor.bad2" in caplog.text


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
    payload = [{"label_id": "l1", "name": "Wall", "color": None}, {"label_id": "l2", "name": []}]
    assert parse_labels(payload) == [LabelEntry("l1", "Wall")]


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


def test_bundle_skips_malformed_and_keeps_rest() -> None:
    regs = Registries.from_payloads(entities=[{"entity_id": 1}, {"entity_id": "a.b"}])
    assert list(regs.entities) == ["a.b"]
