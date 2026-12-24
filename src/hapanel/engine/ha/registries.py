"""Registry models and parsers (PLAN.md 3.2; ha-protocol.md registries).

Parses the payloads of config/entity_registry/list, config/device_registry/list,
config/area_registry/list, config/floor_registry/list and config/label_registry/list into frozen
entries, keeping only the fields the panel resolves names and areas with (core helpers/*_registry.py
as_partial_dict, dict_repr and list handlers).

Everything in a payload is untrusted. An entry with a missing or non-string id, or a field of the
wrong type, is logged by id only (never a value) and skipped; the rest of the list is still
parsed. An entity entry with a usable id but another malformed field is kept as a minimal entry
carrying its platform (or "<malformed>"), so the action policy fails closed. A missing optional
field is None, or an empty tuple for labels. A payload that is not a list yields no entries.
"""

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from hapanel.engine.ha.logtext import escape_log_text

log = logging.getLogger(__name__)

_MAX_ID_LEN = 255
MALFORMED_PLATFORM = "<malformed>"


class _Malformed(Exception):
    """An untrusted value had the wrong shape; the message is a fixed reason, never a value."""


@dataclass(frozen=True, slots=True)
class EntityEntry:
    entity_id: str
    area_id: str | None = None
    device_id: str | None = None
    labels: tuple[str, ...] = ()
    name: str | None = None
    original_name: str | None = None
    platform: str | None = None
    display_precision: int | None = None  # sensor display or suggested precision
    icon: str | None = None  # the registry icon, e.g. mdi:door
    translation_key: str | None = None  # the platform's key into the entity translations
    shown: bool = True  # False when hidden, disabled or given an entity category


@dataclass(frozen=True, slots=True)
class DeviceEntry:
    id: str
    area_id: str | None = None
    labels: tuple[str, ...] = ()
    name: str | None = None
    name_by_user: str | None = None


@dataclass(frozen=True, slots=True)
class AreaEntry:
    area_id: str
    floor_id: str | None = None
    labels: tuple[str, ...] = ()
    name: str | None = None
    temperature_entity_id: str | None = None
    humidity_entity_id: str | None = None


@dataclass(frozen=True, slots=True)
class FloorEntry:
    floor_id: str
    name: str | None = None


@dataclass(frozen=True, slots=True)
class LabelEntry:
    label_id: str
    name: str | None = None


def _key(raw: Any, id_key: str) -> str:
    """The id of an entry for a log line; never a value of any other field."""
    if isinstance(raw, Mapping):
        value = raw.get(id_key)
        if isinstance(value, str) and value:
            return escape_log_text(value)
    return "<no id>"


def _req_id(raw: Mapping[str, Any], key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value or len(value) > _MAX_ID_LEN:
        raise _Malformed(f"{key} is not a usable string")
    return value


def _opt_str(raw: Mapping[str, Any], key: str) -> str | None:
    value = raw.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise _Malformed(f"{key} is not a string")
    return value


def _labels(raw: Mapping[str, Any]) -> tuple[str, ...]:
    value = raw.get("labels")
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise _Malformed("labels is not a list of strings")
    return tuple(value)


def _precision_value(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 9:
        return None
    return value


def _display_precision(raw: Mapping[str, Any], entity_id: str) -> int | None:
    """Sensors only: options.sensor.display_precision, else suggested_display_precision.

    Each is validated on its own; any other shape is ignored (cosmetic, never fatal).
    """
    if entity_id.partition(".")[0] != "sensor":
        return None
    options = raw.get("options")
    sensor = options.get("sensor") if isinstance(options, Mapping) else None
    if not isinstance(sensor, Mapping):
        return None
    value = _precision_value(sensor.get("display_precision"))
    if value is None:
        value = _precision_value(sensor.get("suggested_display_precision"))
    return value


def _cosmetic_str(raw: Mapping[str, Any], key: str) -> str | None:
    """A cosmetic string field: a wrong shape is None, never fatal."""
    value = raw.get(key)
    if not isinstance(value, str) or not value or len(value) > _MAX_ID_LEN:
        return None
    return value


def _entity(raw: Mapping[str, Any]) -> EntityEntry:
    entity_id = _req_id(raw, "entity_id")
    return EntityEntry(
        entity_id=entity_id,
        area_id=_opt_str(raw, "area_id"),
        device_id=_opt_str(raw, "device_id"),
        labels=_labels(raw),
        name=_opt_str(raw, "name"),
        original_name=_opt_str(raw, "original_name"),
        platform=_opt_str(raw, "platform"),
        display_precision=_display_precision(raw, entity_id),
        icon=_cosmetic_str(raw, "icon"),
        translation_key=_cosmetic_str(raw, "translation_key"),
        shown=all(
            raw.get(key) is None for key in ("hidden_by", "disabled_by", "entity_category")
        ),
    )


def _device(raw: Mapping[str, Any]) -> DeviceEntry:
    return DeviceEntry(
        id=_req_id(raw, "id"),
        area_id=_opt_str(raw, "area_id"),
        labels=_labels(raw),
        name=_opt_str(raw, "name"),
        name_by_user=_opt_str(raw, "name_by_user"),
    )


def _area(raw: Mapping[str, Any]) -> AreaEntry:
    return AreaEntry(
        area_id=_req_id(raw, "area_id"),
        floor_id=_opt_str(raw, "floor_id"),
        labels=_labels(raw),
        name=_opt_str(raw, "name"),
        temperature_entity_id=_cosmetic_str(raw, "temperature_entity_id"),
        humidity_entity_id=_cosmetic_str(raw, "humidity_entity_id"),
    )


def _floor(raw: Mapping[str, Any]) -> FloorEntry:
    return FloorEntry(floor_id=_req_id(raw, "floor_id"), name=_opt_str(raw, "name"))


def _label(raw: Mapping[str, Any]) -> LabelEntry:
    return LabelEntry(label_id=_req_id(raw, "label_id"), name=_opt_str(raw, "name"))


def _entity_minimal(raw: Any) -> EntityEntry | None:
    """A malformed entity entry reduced to its id and platform, so deny rules that key on the
    platform fail closed. None when the id itself is unusable."""
    if not isinstance(raw, Mapping):
        return None
    try:
        entity_id = _req_id(raw, "entity_id")
    except _Malformed:
        return None
    platform = raw.get("platform")
    return EntityEntry(
        entity_id, platform=platform if isinstance(platform, str) else MALFORMED_PLATFORM
    )


def _parse_list(
    payload: Any, build: Any, id_key: str, what: str, fallback_build: Any = None
) -> list[Any]:
    if not isinstance(payload, list):
        log.warning("%s registry payload is not a list; ignored", what)
        return []
    out = []
    for raw in payload:
        try:
            if not isinstance(raw, Mapping):
                raise _Malformed("entry is not an object")
            out.append(build(raw))
        except _Malformed as exc:
            fallback = fallback_build(raw) if fallback_build is not None else None
            if fallback is None:
                log.warning("%s registry entry %s skipped: %s", what, _key(raw, id_key), exc)
                continue
            log.warning("%s registry entry %s reduced: %s", what, _key(raw, id_key), exc)
            out.append(fallback)
    return out


def parse_entities(payload: Any) -> list[EntityEntry]:
    """Parse a config/entity_registry/list result."""
    return _parse_list(payload, _entity, "entity_id", "entity", _entity_minimal)


def parse_devices(payload: Any) -> list[DeviceEntry]:
    """Parse a config/device_registry/list result."""
    return _parse_list(payload, _device, "id", "device")


def parse_areas(payload: Any) -> list[AreaEntry]:
    """Parse a config/area_registry/list result."""
    return _parse_list(payload, _area, "area_id", "area")


def parse_floors(payload: Any) -> list[FloorEntry]:
    """Parse a config/floor_registry/list result."""
    return _parse_list(payload, _floor, "floor_id", "floor")


def parse_labels(payload: Any) -> list[LabelEntry]:
    """Parse a config/label_registry/list result."""
    return _parse_list(payload, _label, "label_id", "label")


def _index(entries: Iterable[Any], id_attr: str, what: str) -> Mapping[str, Any]:
    out: dict[str, Any] = {}
    for entry in entries:
        entry_id = getattr(entry, id_attr)
        if entry_id in out:
            log.warning(
                "%s registry entry %s duplicated; the later one is kept",
                what,
                escape_log_text(entry_id),
            )
        out[entry_id] = entry
    return MappingProxyType(out)


@dataclass(frozen=True, slots=True)
class Registries:
    """The five registries of one connection, with lookups by id. Replaced whole on reconnect."""

    entities: Mapping[str, EntityEntry] = field(default_factory=dict)
    devices: Mapping[str, DeviceEntry] = field(default_factory=dict)
    areas: Mapping[str, AreaEntry] = field(default_factory=dict)
    floors: Mapping[str, FloorEntry] = field(default_factory=dict)
    labels: Mapping[str, LabelEntry] = field(default_factory=dict)

    def __post_init__(self) -> None:
        # Read-only whichever constructor built the bundle.
        for name in ("entities", "devices", "areas", "floors", "labels"):
            value = getattr(self, name)
            if not isinstance(value, MappingProxyType):
                object.__setattr__(self, name, MappingProxyType(dict(value)))

    @classmethod
    def from_payloads(
        cls,
        entities: Any = None,
        devices: Any = None,
        areas: Any = None,
        floors: Any = None,
        labels: Any = None,
    ) -> "Registries":
        """Build a bundle from the raw list results; a None payload is an empty registry."""
        return cls(
            entities=_index(
                parse_entities([] if entities is None else entities), "entity_id", "entity"
            ),
            devices=_index(parse_devices([] if devices is None else devices), "id", "device"),
            areas=_index(parse_areas([] if areas is None else areas), "area_id", "area"),
            floors=_index(parse_floors([] if floors is None else floors), "floor_id", "floor"),
            labels=_index(parse_labels([] if labels is None else labels), "label_id", "label"),
        )

    def entity(self, entity_id: str) -> EntityEntry | None:
        return self.entities.get(entity_id)

    def device(self, device_id: str) -> DeviceEntry | None:
        return self.devices.get(device_id)

    def entity_area(self, entity_id: str) -> str | None:
        """The id of an entity's area: its own, else its device's."""
        entity = self.entities.get(entity_id)
        if entity is None:
            return None
        if entity.area_id is not None or not entity.device_id:
            return entity.area_id
        device = self.devices.get(entity.device_id)
        return device.area_id if device is not None else None

    def area(self, area_id: str) -> AreaEntry | None:
        return self.areas.get(area_id)

    def floor(self, floor_id: str) -> FloorEntry | None:
        return self.floors.get(floor_id)

    def label(self, label_id: str) -> LabelEntry | None:
        return self.labels.get(label_id)
