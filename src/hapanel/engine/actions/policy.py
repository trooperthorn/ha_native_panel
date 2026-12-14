"""Action policy: call normalisation, deny rules and confirmation classes (PLAN.md 7.2, 7.3).

Pure functions: no I/O, and nothing here logs data. The gate slice calls these and enforces the
allowlist on top.

`normalise_call` reads a service call the way Home Assistant does, so a deny rule cannot be
slipped past by spelling: domain and service are lowercased (core.py async_call), the target keys
are collected from both `target` and `service_data` because HA merges them (core.py
`service_data.update(target)`), a comma string is split, entity ids are stripped and lowercased
(config_validation.py `entity_ids`), and everything that selects entities without naming them
(device_id, area_id, floor_id, label_id, exclude, "all", "none") is refused
(config_validation.py ENTITY_SERVICE_FIELDS and `comp_entity_ids`). A refusal carries a fixed
reason, never a value.

`is_denied` applies the PLAN.md 7.2 deny list to the service and to every target. It does not
check the allowlist; the gate does, after this.

`classify` gives the confirmation class of a call (PLAN.md 7.3). The floor rules cannot be
lowered by the config lists; the lists only add. Unknown state fails closed.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from hapanel.engine.ha.registries import MALFORMED_PLATFORM, Registries
from hapanel.engine.ha.store import EntityState

_ENTITY_ID = re.compile(r"^(?!.+__)(?!_)[\da-z_]+(?<!_)\.(?!_)[\da-z_]+(?<!_)$")

_SELECTOR_KEYS = ("device_id", "area_id", "floor_id", "label_id", "exclude")

_DENIED_DOMAINS = frozenset({"automation", "update", "browser_mod"})
_CONSOLE_STATE = "input_select.console_state"
_BROWSER_MOD_PLATFORM = "browser_mod"
# These services take their entities from service data maps the deny list never sees.
_DENIED_SERVICES = frozenset({
    ("scene", "apply"),
    ("scene", "create"),
    ("scene", "delete"),
    ("group", "set"),
    ("group", "remove"),
})
_HA_DISPATCH = frozenset({"turn_on", "turn_off", "toggle"})

_COVER_GUARDED = frozenset({"open_cover", "close_cover", "set_cover_position", "toggle"})
_VALVE_GUARDED = frozenset({"open_valve", "close_valve", "set_valve_position", "toggle"})
_LOCK_SERVICES = frozenset({"lock", "unlock", "open"})
# Core skips cover and valve (homeassistant/services.py:107-109); classed as open/close only to
# fail closed.
_HA_ALIAS = {
    ("cover", "turn_on"): "open_cover",
    ("cover", "turn_off"): "close_cover",
    ("valve", "turn_on"): "open_valve",
    ("valve", "turn_off"): "close_valve",
}


@dataclass(frozen=True, slots=True)
class NormalisedCall:
    domain: str
    service: str
    entity_ids: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Refusal:
    """A call that cannot be gated. `reason` is fixed text, never a value from the call."""

    reason: str


@dataclass(frozen=True, slots=True)
class GateClass:
    confirm: bool = False
    pin_required: bool = False
    code_required: bool = False


class _StatesLike(Protocol):
    def get(self, entity_id: str, /) -> EntityState | None: ...


class _ActionsConfig(Protocol):
    @property
    def confirm_entities(self) -> tuple[str, ...]: ...

    @property
    def pin_entities(self) -> tuple[str, ...]: ...


def _collect(value: Any, out: list[str]) -> str | None:
    """Add the entity ids in one `entity_id` value to `out`; return a refusal reason or None."""
    if value is None:
        return None
    if isinstance(value, str):
        parts: list[Any] = value.split(",")
    elif isinstance(value, (list, tuple)):
        parts = []
        for item in value:
            if not isinstance(item, str):
                return "entity_id is not a string"
            parts.extend(item.split(","))
    else:
        return "entity_id is not a string or list"
    for part in parts:
        entity_id = part.strip().lower()
        if entity_id in ("all", "none"):
            return "entity_id selects all or none"
        if not _ENTITY_ID.match(entity_id):
            return "entity_id is not valid"
        if entity_id not in out:
            out.append(entity_id)
    return None


def normalise_call(
    domain: Any, service: Any, target: Any, service_data: Any
) -> NormalisedCall | Refusal:
    if not isinstance(domain, str) or not isinstance(service, str) or not domain or not service:
        return Refusal("domain or service is not a string")
    if target is None:
        target = {}
    if service_data is None:
        service_data = {}
    if not isinstance(target, Mapping) or not isinstance(service_data, Mapping):
        return Refusal("target or service_data is not a map")
    entity_ids: list[str] = []
    for source in (target, service_data):
        for key in _SELECTOR_KEYS:
            if source.get(key) is not None:
                return Refusal(f"{key} is not supported")
        reason = _collect(source.get("entity_id"), entity_ids)
        if reason is not None:
            return Refusal(reason)
    return NormalisedCall(domain.lower(), service.lower(), tuple(entity_ids))


def _split(entity_id: str) -> str:
    return entity_id.partition(".")[0]


def is_denied(call: NormalisedCall, registries: Registries) -> bool:
    """True when PLAN.md 7.2 forbids the call, whatever the YAML says."""
    domain, service = call.domain, call.service
    if domain in _DENIED_DOMAINS or (domain, service) in _DENIED_SERVICES:
        return True
    if domain == "script" and service.startswith("console_"):
        return True
    for entity_id in call.entity_ids:
        target_domain = _split(entity_id)
        if target_domain in _DENIED_DOMAINS:
            return True
        if entity_id.startswith("script.console_") or entity_id == _CONSOLE_STATE:
            return True
        entry = registries.entities.get(entity_id)
        if entry is not None and entry.platform in (_BROWSER_MOD_PLATFORM, MALFORMED_PLATFORM):
            return True
    if domain == "homeassistant":
        if service not in _HA_DISPATCH:
            return True
        for entity_id in call.entity_ids:
            target_domain = _split(entity_id)
            if target_domain == "homeassistant":
                return True
            if is_denied(NormalisedCall(target_domain, service, (entity_id,)), registries):
                return True
    return False


def _lower_all(values: Iterable[str]) -> frozenset[str]:
    return frozenset(v.strip().lower() for v in values)


def _guarded_device_class(
    states: _StatesLike, entity_id: str, device_class: str
) -> bool:
    """True when the entity is of `device_class`, or its state is unknown (fail closed)."""
    state = states.get(entity_id)
    if state is None:
        return True
    return state.attributes.get("device_class") == device_class


def classify(
    call: NormalisedCall,
    states: _StatesLike,
    actions_config: _ActionsConfig,
    pin_enabled: bool,
) -> GateClass:
    """The confirmation class of a call (PLAN.md 7.3); the config lists only add to the floor."""
    confirm = False
    pin = False
    code = False

    # (domain, service, entity) for what the call really reaches.
    reached: list[tuple[str, str, str]] = []
    if call.domain == "homeassistant" and call.service in _HA_DISPATCH:
        for entity_id in call.entity_ids:
            target_domain = _split(entity_id)
            service = _HA_ALIAS.get((target_domain, call.service), call.service)
            reached.append((target_domain, service, entity_id))
    else:
        reached = [(call.domain, call.service, e) for e in call.entity_ids]

    if call.domain == "alarm_control_panel":
        if call.service.startswith("alarm_arm_"):
            confirm = True
            pin = True
        elif call.service == "alarm_disarm":
            code = True
    if call.domain == "lock" and call.service in _LOCK_SERVICES:
        pin = True

    for domain, service, entity_id in reached:
        if domain == "cover" and service in _COVER_GUARDED:
            if _guarded_device_class(states, entity_id, "garage"):
                confirm = True
                pin = True
        elif domain == "valve" and service in _VALVE_GUARDED:
            if _guarded_device_class(states, entity_id, "water"):
                confirm = True
                pin = True
        elif domain == "lock" and call.domain == "homeassistant":
            pin = True

    listed_confirm = _lower_all(actions_config.confirm_entities)
    listed_pin = _lower_all(actions_config.pin_entities)
    for entity_id in call.entity_ids:
        if entity_id in listed_confirm:
            confirm = True
        if entity_id in listed_pin:
            pin = True

    return GateClass(confirm=confirm, pin_required=pin and pin_enabled, code_required=code)
