"""The action gate: the single choke point for service calls (PLAN.md 7.2, 7.3).

`Allowlist.from_model(model)` collects every (domain.service, target entity ids) pair the model
can produce from `Dashboard.live_nodes()`: explicit actions, implicit defaults, both services of a
toggle and the control specs. A DROPPED pop-up is not live, so it adds none. Two fixed panel-native
pairs are added (PLAN.md 7.2). Nothing pushed at run time can add a pair: the allowlist is frozen.

`Gate.check(call, console_state)` validates one call, in this order:

1. HAPANEL_READONLY refuses everything (D30).
2. `policy.normalise_call`, then `policy.is_denied`.
3. The allowlist: the exact (service, target set) must be a pair. For every service, a group.*
   target is first expanded to its members from the group's `entity_id` attribute in the store
   (core expands old-style groups for every entity service, helpers/service.py:727-730 and
   helpers/target.py:292-295; an unknown, empty, cyclic or oversized group is refused), and a
   lock group is expanded the same way (core expands any GenericGroup, helpers/group.py:190-206,
   components/group/lock.py:116). Every member gets `is_denied`, the end-override rule, the bounds
   and classification. For `homeassistant.turn_on`, `turn_off` and `toggle` each member also needs
   the matching `<domain>.<service>` pair, verbatim (protocol P9: core calls that service per
   member domain and skips a domain
   without it, homeassistant/services.py:77-121, so cover and valve have no alias).
4. Data keys (D35): every top-level `service_data` key must be one the pair's node can produce
   (the YAML action data keys and the control spec `variable`s, unioned over the nodes that make
   the pair), a bounds-table or option-table key of the service, or `code` for
   `alarm_control_panel.alarm_disarm`, `alarm_arm_*` and `lock.*`. `entity_id` is the target
   rules' business. Any other key is NOT_ALLOWED; values are checked only by step 5.
5. Bounds: variable fields are typed and clamped to the entity's own attributes (A5). A missing
   or non-finite bound refuses the call. `code` is sent as a string.
6. HAPANEL_ACTIONS off: the service and entity ids are logged, never the data (C7, A6), and
   nothing is sent.

`Gate.submit` runs `check`, then the rate limits (5 per second per card, 20 per second in total, a
contact held over 30 s is ignored) and the in-flight limit (2: call_service is always blocking,
commands.py:356-367, and HAConnection allows 8 outstanding commands, conn.py:26), then awaits the
injected sender under a 10 s timeout (a timeout is SEND_FAILED and frees the slot). A call whose
class needs Confirm or PIN is refused (NEEDS_CONFIRM, NEEDS_PIN) unless the caller acknowledges
that step. The sender gets only
`{"type": "call_service", "domain", "service", "target": {"entity_id": [...]}, "service_data"}`:
no return_response, and never execute_script, which is admin-only (commands.py:1354-1363). A
script runs as domain `script` with the object id as the service.

The console state is passed in by the caller (it reads the store); this module does not import the
layer resolver. Reasons are a fixed enum; no value from a call ever reaches a log line or a reason.

Attribute names used for bounds, from core tag 2026.12.0 (repos/ha-core-reference):
- climate `min_temp`, `max_temp`: components/climate/entity.py:162-167; `target_temp_step`
  (present only when the entity sets one): entity.py:170-172.
- number and input_number `min`, `max`, `step`: components/number/entity.py:158-160 (input_number
  is a RestoreNumber, input_number/entity.py:29).
- fan `percentage_step` (present with SET_SPEED): components/fan/entity.py:259.
- fan percentage 0-100, an int: components/fan/services.py:20-22 (turn_on), :71-74 (set_percentage)
- humidifier `min_humidity`, `max_humidity` (humidity, an int) and `available_modes`.
- option fields must be a string in the entity's own list: climate `hvac_modes` and `fan_modes`
  (components/climate/const.py:129, :119), humidifier `available_modes`, media_player
  `source_list` (components/media_player/entity.py:182).
- light `brightness` 0-255 and `brightness_pct` 0-100: components/light/const.py:153-154.
- media_player `volume_level` 0-1: components/media_player/services.py:171-175 (cv.small_float).
- cover `position` 0-100, an int: components/cover/services.py:38-40.
"""

from __future__ import annotations

import asyncio
import enum
import logging
import math
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from hapanel.engine.actions.policy import (
    _ENTITY_ID,
    GateClass,
    NormalisedCall,
    classify,
    is_denied,
    normalise_call,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import CardNode, Dashboard, iter_nodes

log = logging.getLogger(__name__)

END_OVERRIDE_ENTITY = "input_boolean.console_end_override"
END_OVERRIDE_STATE = "owner_override"
_FIXED_PAIRS: tuple[tuple[str, frozenset[str]], ...] = (
    ("input_boolean.turn_on", frozenset({END_OVERRIDE_ENTITY})),
    ("alarm_control_panel.alarm_disarm", frozenset({"alarm_control_panel.elk_m1_area_1"})),
)

PER_CARD_LIMIT = 5
TOTAL_LIMIT = 20
RATE_WINDOW_SECONDS = 1.0
MAX_CONTACT_SECONDS = 30.0
MAX_IN_FLIGHT = 2
SEND_TIMEOUT = 10.0
# Step names a caller passes in `acknowledged` after the user finished that step.
ACK_CONFIRM = "confirm"
ACK_PIN = "pin"

_HA_DISPATCH = frozenset({"turn_on", "turn_off", "toggle"})
# Core calls <member domain>.<service> verbatim and skips a domain without that service
# (homeassistant/services.py:107-109), so cover and valve have no alias: no pair, no call.
_MAX_GROUP_DEPTH = 4
_MAX_GROUP_MEMBERS = 200


class Reason(enum.Enum):
    OK = "ok"
    READONLY = "readonly"
    ACTIONS_OFF = "actions_off"
    MALFORMED = "malformed"
    DENIED = "denied"
    NOT_ALLOWED = "not_allowed"
    BOUNDS = "bounds"
    CONTACT_TOO_LONG = "contact_too_long"
    RATE_CARD = "rate_card"
    RATE_TOTAL = "rate_total"
    BUSY = "busy"
    SEND_FAILED = "send_failed"
    NEEDS_CONFIRM = "needs_confirm"
    NEEDS_PIN = "needs_pin"
    NEEDS_CODE = "needs_code"


@dataclass(frozen=True, slots=True)
class CallRequest:
    """One service call as the UI asks for it. `card` is the model path of the card (the rate key);
    `contact_seconds` is how long the touch contact has been held."""

    domain: Any
    service: Any
    target: Any = None
    service_data: Any = field(default=None, repr=False)
    card: str = ""
    contact_seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class GateResult:
    allowed: bool
    reason: Reason
    gate_class: GateClass | None = None
    # The exact message the sender gets (set only when the call is allowed).
    message: Mapping[str, Any] | None = field(default=None, repr=False)


Sender = Callable[[dict[str, Any]], Awaitable[Any]]


class _StatesLike(Protocol):
    def get(self, entity_id: str, /) -> EntityState | None: ...


class _ActionsConfig(Protocol):
    @property
    def confirm_entities(self) -> tuple[str, ...]: ...

    @property
    def pin_entities(self) -> tuple[str, ...]: ...


class _SwitchesLike(Protocol):
    @property
    def readonly(self) -> bool: ...

    @property
    def actions_off(self) -> bool: ...


def _control_nodes(model: Dashboard) -> Iterator[CardNode]:
    """Live nodes minus every placeholder node and its subtree: the panel renders no controls
    there, so they allowlist nothing."""
    skipped: set[int] = set()
    for node in model.live_nodes():
        if id(node) in skipped:
            continue
        if node.card_class is CardClass.PLACEHOLDER:
            skipped.update(id(n) for n in iter_nodes(node))
            continue
        yield node


class Allowlist:
    """The (domain.service, target entity ids) pairs the gate may send. Immutable."""

    __slots__ = ("_data_keys", "_index", "_pairs")

    def __init__(
        self,
        pairs: Iterable[tuple[str, frozenset[str]]],
        data_keys: Mapping[tuple[str, frozenset[str]], frozenset[str]] | None = None,
    ) -> None:
        # The two fixed panel-native pairs are always present. `data_keys` maps a pair to the
        # top-level data keys it may carry (D35); a pair with no entry carries none.
        self._pairs: frozenset[tuple[str, frozenset[str]]] = (
            frozenset(pairs) | frozenset(_FIXED_PAIRS)
        )
        self._data_keys: dict[tuple[str, frozenset[str]], frozenset[str]] = {
            pair: frozenset(keys) for pair, keys in (data_keys or {}).items()
        }
        index: dict[str, set[str]] = {}
        for service, targets in self._pairs:
            index.setdefault(service, set()).update(targets)
        self._index = {k: frozenset(v) for k, v in index.items()}

    @property
    def pairs(self) -> frozenset[tuple[str, frozenset[str]]]:
        return self._pairs

    @classmethod
    def from_model(cls, model: Dashboard) -> Allowlist:
        pairs: set[tuple[str, frozenset[str]]] = set()
        keys: dict[tuple[str, frozenset[str]], set[str]] = {}
        for node in _control_nodes(model):
            for entry in node.actions:
                spec = entry.spec
                if spec.kind == "toggle" and spec.entity_id is not None:
                    targets = frozenset({spec.entity_id})
                elif spec.kind == "perform_action":
                    targets = spec.target_entity_ids
                else:
                    continue
                produced = {k for k in (spec.data or {}) if isinstance(k, str)}
                if spec.variable is not None:
                    produced.add(spec.variable)
                for service in spec.services:
                    pairs.add((service, targets))
                    keys.setdefault((service, targets), set()).update(produced)
        return cls(pairs, {pair: frozenset(v) for pair, v in keys.items()})

    def data_keys(self, service: str, entity_ids: tuple[str, ...]) -> frozenset[str]:
        """The top-level data keys the (service, exact target set) pair may carry."""
        return self._data_keys.get((service, frozenset(entity_ids)), frozenset())

    def has_pair(self, service: str, entity_id: str) -> bool:
        return entity_id in self._index.get(service, ())

    def allows(self, service: str, entity_ids: tuple[str, ...], console_state: str) -> bool:
        """True when (service, the exact set of targets) is one pair of the allowlist; a call
        with no target needs a pair with no target. The end-override entity is reachable only in
        `owner_override`."""
        if END_OVERRIDE_ENTITY in entity_ids and console_state != END_OVERRIDE_STATE:
            return False
        return (service, frozenset(entity_ids)) in self._pairs

    def allows_member(self, service: str, entity_id: str, console_state: str) -> bool:
        """The per-entity P9 test: some pair of the service names the entity (the fan-out of a
        homeassistant.* call is not itself a YAML pair)."""
        if entity_id == END_OVERRIDE_ENTITY and console_state != END_OVERRIDE_STATE:
            return False
        return self.has_pair(service, entity_id)


# --- bounds ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Field:
    low: float | str  # a constant, or the name of the entity attribute that holds it
    high: float | str
    step: str | None = None  # entity attribute naming the step
    step_required: bool = False
    integer: bool = False
    options: str | None = None  # entity attribute holding the allowed strings; low and high unused


_TEMPERATURE = _Field("min_temp", "max_temp", "target_temp_step")
_BOUNDS: dict[tuple[str, str], dict[str, _Field]] = {
    ("climate", "set_temperature"): {
        "temperature": _TEMPERATURE,
        "target_temp_low": _TEMPERATURE,
        "target_temp_high": _TEMPERATURE,
    },
    ("number", "set_value"): {"value": _Field("min", "max", "step", step_required=True)},
    ("input_number", "set_value"): {"value": _Field("min", "max", "step", step_required=True)},
    ("light", "turn_on"): {
        "brightness_pct": _Field(0.0, 100.0),
        "brightness": _Field(0.0, 255.0, integer=True),
    },
    ("media_player", "volume_set"): {"volume_level": _Field(0.0, 1.0)},
    ("fan", "set_percentage"): {
        "percentage": _Field(0.0, 100.0, "percentage_step", integer=True)
    },
    ("fan", "turn_on"): {
        "percentage": _Field(0.0, 100.0, "percentage_step", integer=True)
    },
    ("cover", "set_cover_position"): {"position": _Field(0.0, 100.0, integer=True)},
    ("cover", "set_cover_tilt_position"): {
        "tilt_position": _Field(0.0, 100.0, integer=True)
    },
    ("humidifier", "set_humidity"): {
        "humidity": _Field("min_humidity", "max_humidity", integer=True)
    },
    ("climate", "set_hvac_mode"): {"hvac_mode": _Field(0.0, 0.0, options="hvac_modes")},
    ("climate", "set_fan_mode"): {"fan_mode": _Field(0.0, 0.0, options="fan_modes")},
    ("humidifier", "set_mode"): {"mode": _Field(0.0, 0.0, options="available_modes")},
    ("media_player", "select_source"): {"source": _Field(0.0, 0.0, options="source_list")},
}


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _bound(which: float | str, state: EntityState | None) -> float | None:
    if isinstance(which, float):
        return which
    if state is None:
        return None
    return _finite(state.attributes.get(which))


def _field_of(service: str, variable: str) -> _Field | None:
    domain, _, name = service.partition(".")
    return _BOUNDS.get((domain, name), {}).get(variable)


def field_range(
    service: str, variable: str, state: EntityState
) -> tuple[float, float, float] | None:
    """The low, high and step (0 when it has none) this gate clamps the variable to on this
    entity; None when it would refuse every value."""
    spec = _field_of(service, variable)
    if spec is None or spec.options is not None:
        return None
    low, high = _bound(spec.low, state), _bound(spec.high, state)
    if low is None or high is None or low >= high:
        return None
    step = None if spec.step is None else _finite(state.attributes.get(spec.step))
    if step is None or step <= 0:
        return None if spec.step_required else (low, high, 0.0)
    return low, high, step


def field_options(service: str, variable: str, state: EntityState) -> tuple[str, ...]:
    """The strings this gate accepts for an option variable on this entity."""
    spec = _field_of(service, variable)
    allowed = None if spec is None or spec.options is None else state.attributes.get(spec.options)
    if not isinstance(allowed, (list, tuple)):
        return ()
    return tuple(option for option in allowed if isinstance(option, str))


def _clamp_field(field_spec: _Field, value: Any, state: EntityState | None) -> Any:
    """The value typed, clamped and snapped to the step; None when it must be refused. An option
    field passes only as a string that is a member of the entity's own list."""
    if field_spec.options is not None:
        allowed = None if state is None else state.attributes.get(field_spec.options)
        if not isinstance(allowed, (list, tuple)) or not isinstance(value, str):
            return None
        return value if value in allowed else None
    number = _finite(value)
    if number is None:
        return None
    low = _bound(field_spec.low, state)
    high = _bound(field_spec.high, state)
    if low is None or high is None or low > high or not math.isfinite(high - low):
        return None
    step: float | None = None
    if field_spec.step is not None:
        raw = None if state is None else state.attributes.get(field_spec.step)
        if raw is None:
            if field_spec.step_required:
                return None
        else:
            step = _finite(raw)
            if step is None or step <= 0:
                return None
    number = min(max(number, low), high)
    if step is not None:
        quotient = (number - low) / step
        if not math.isfinite(quotient) or abs(quotient) > 1e9:
            return None
        number = low + round(quotient) * step
        number = min(max(number, low), high)
    number = round(number, 10)
    return int(round(number)) if field_spec.integer else number


def _effective_key(call: NormalisedCall, entity_id: str | None) -> tuple[str, str]:
    if call.domain == "homeassistant" and entity_id is not None:
        return entity_id.partition(".")[0], call.service
    return call.domain, call.service


def _apply_bounds(
    call: NormalisedCall, data: dict[str, Any], states: _StatesLike
) -> bool:
    """Clamp the variable fields of `data` in place; False refuses the call."""
    targets: tuple[str | None, ...] = call.entity_ids or (None,)
    for entity_id in targets:
        fields = _BOUNDS.get(_effective_key(call, entity_id))
        if fields is None:
            continue
        state = None if entity_id is None else states.get(entity_id)
        for name, field_spec in fields.items():
            if name not in data:
                continue
            clamped = _clamp_field(field_spec, data[name], state)
            if clamped is None:
                return False
            data[name] = clamped
    return True


def _bounds_keys(call: NormalisedCall, members: tuple[str, ...]) -> set[str]:
    """Every bounds-table or option-table key of the service, for each entity it reaches."""
    out: set[str] = set()
    targets: tuple[str | None, ...] = members or (None,)
    for entity_id in targets:
        out.update(_BOUNDS.get(_effective_key(call, entity_id), ()))
    out.update(_BOUNDS.get((call.domain, call.service), ()))
    return out


def _takes_code(call: NormalisedCall) -> bool:
    if call.domain == "lock":
        return True
    return call.domain == "alarm_control_panel" and (
        call.service == "alarm_disarm" or call.service.startswith("alarm_arm_")
    )


def _plain(value: Any) -> Any:
    """A deep copy as plain JSON containers: mappings to dict, tuples and lists to list."""
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


class Gate:
    def __init__(
        self,
        *,
        allowlist: Allowlist,
        registries: Registries,
        states: _StatesLike,
        actions_config: _ActionsConfig,
        switches: _SwitchesLike,
        sender: Sender,
        clock: Callable[[], float],
        pin_enabled: bool = False,
    ) -> None:
        self._allowlist = allowlist
        self._registries = registries
        self._states = states
        self._actions_config = actions_config
        self._switches = switches
        self._sender = sender
        self._clock = clock
        self._pin_enabled = pin_enabled
        self._total: deque[float] = deque()
        self._per_card: dict[str, deque[float]] = {}
        self._in_flight = 0

    def adopt(self, allowlist: Allowlist, registries: Registries) -> None:
        """Take a new model's allowlist; the rate and in-flight counts carry on."""
        self._allowlist = allowlist
        self._registries = registries

    def check(self, call: CallRequest, console_state: str) -> GateResult:
        """Validate one call. No rate or in-flight accounting happens here."""
        if self._switches.readonly:
            return GateResult(False, Reason.READONLY)
        normalised = normalise_call(call.domain, call.service, call.target, call.service_data)
        if not isinstance(normalised, NormalisedCall):
            return GateResult(False, Reason.MALFORMED)
        if is_denied(normalised, self._registries):
            return GateResult(False, Reason.DENIED)
        # What the call really reaches: homeassistant.* expands a group to its members (core
        # helpers/target.py:292-295), so the members get every check the targets get.
        members = self._members(normalised)
        if members is None:
            return GateResult(False, Reason.NOT_ALLOWED)
        effective = normalised
        if members != normalised.entity_ids:
            effective = NormalisedCall(normalised.domain, normalised.service, members)
            if is_denied(effective, self._registries):
                return GateResult(False, Reason.DENIED)
        if not self._allowed(normalised, members, console_state):
            return GateResult(False, Reason.NOT_ALLOWED)
        data = self._data(call.service_data)
        if data is not None and not self._keys_allowed(normalised, members, data):
            return GateResult(False, Reason.NOT_ALLOWED)
        if data is None or not _apply_bounds(effective, data, self._states):
            return GateResult(False, Reason.BOUNDS)
        if "code" in data and not isinstance(data["code"], str):
            return GateResult(False, Reason.BOUNDS)
        gate_class = classify(
            NormalisedCall(
                normalised.domain,
                normalised.service,
                tuple(dict.fromkeys(normalised.entity_ids + members)),
            ),
            self._states, self._actions_config, self._pin_enabled,
        )
        if END_OVERRIDE_ENTITY in members:  # whichever card asks, not only the override bar
            gate_class = replace(gate_class, confirm=True)
        message: dict[str, Any] = {
            "type": "call_service",
            "domain": normalised.domain,
            "service": normalised.service,
            "target": {"entity_id": list(normalised.entity_ids)} if normalised.entity_ids else {},
            "service_data": data,
        }
        if self._switches.actions_off:
            # Ids only: the data dict can hold an alarm code (C7, A6).
            log.info(
                "actions off, call not sent: %s.%s on %s",
                normalised.domain, normalised.service, ",".join(normalised.entity_ids) or "-",
            )
            return GateResult(False, Reason.ACTIONS_OFF, gate_class)
        return GateResult(True, Reason.OK, gate_class, message)

    async def submit(
        self, call: CallRequest, console_state: str, *, acknowledged: frozenset[str] = frozenset(),
    ) -> GateResult:
        """`check`, then the confirm and PIN steps, the contact, rate and in-flight limits, then
        the sender. `acknowledged` names the steps (ACK_CONFIRM, ACK_PIN) the user finished; a
        call whose class needs a step that is not named is refused. PIN verification itself
        belongs to the PIN slice (D15). The sender runs under SEND_TIMEOUT."""
        result = self.check(call, console_state)
        if not result.allowed:
            return result
        gate_class = result.gate_class
        if gate_class is not None:
            if gate_class.code_required and not (call.service_data or {}).get("code"):
                return GateResult(False, Reason.NEEDS_CODE, gate_class)
            if gate_class.pin_required and ACK_PIN not in acknowledged:
                return GateResult(False, Reason.NEEDS_PIN, gate_class)
            if gate_class.confirm and ACK_CONFIRM not in acknowledged:
                return GateResult(False, Reason.NEEDS_CONFIRM, gate_class)
        if not (0 <= call.contact_seconds <= MAX_CONTACT_SECONDS):
            return GateResult(False, Reason.CONTACT_TOO_LONG, result.gate_class)
        now = self._clock()
        card_window = self._per_card.setdefault(call.card, deque())
        _expire(self._total, now)
        _expire(card_window, now)
        if len(card_window) >= PER_CARD_LIMIT:
            return GateResult(False, Reason.RATE_CARD, result.gate_class)
        if len(self._total) >= TOTAL_LIMIT:
            return GateResult(False, Reason.RATE_TOTAL, result.gate_class)
        if self._in_flight >= MAX_IN_FLIGHT:
            return GateResult(False, Reason.BUSY, result.gate_class)
        card_window.append(now)
        self._total.append(now)
        self._in_flight += 1
        try:
            await asyncio.wait_for(self._sender(dict(result.message or {})), SEND_TIMEOUT)
        except TimeoutError:
            log.warning("service call timed out")
            return GateResult(False, Reason.SEND_FAILED, result.gate_class)
        except Exception as exc:
            log.warning("service call failed: %s", type(exc).__name__)
            return GateResult(False, Reason.SEND_FAILED, result.gate_class)
        finally:
            self._in_flight -= 1
        return result

    def _members(self, call: NormalisedCall) -> tuple[str, ...] | None:
        """The entities the call reaches. Every service expands a group.* target from its
        `entity_id` attribute in the store, and a lock, cover or valve group too: its own device
        class says nothing of a garage door in it. None when a group is unknown, empty, cyclic or
        too large (fail closed)."""
        out: dict[str, None] = {}
        for entity_id in call.entity_ids:
            if not self._expand(entity_id, out, 0):
                return None
        return tuple(out)

    def _expand(self, entity_id: str, out: dict[str, None], depth: int) -> bool:
        is_group = entity_id.startswith("group.")
        if not is_group and not entity_id.startswith(("lock.", "cover.", "valve.")):
            out[entity_id] = None
            return len(out) <= _MAX_GROUP_MEMBERS
        if depth >= _MAX_GROUP_DEPTH:
            return False
        state = self._states.get(entity_id)
        raw = None if state is None else state.attributes.get("entity_id")
        if not isinstance(raw, (list, tuple)) or not raw:
            if is_group:
                return False
            # A plain lock, cover or valve has no members.
            out[entity_id] = None
            return len(out) <= _MAX_GROUP_MEMBERS
        if not is_group:
            out[entity_id] = None  # such a group stays a target of its own service
        for member in raw:
            if not isinstance(member, str) or not _ENTITY_ID.match(member.strip().lower()):
                return False
            if not self._expand(member.strip().lower(), out, depth + 1):
                return False
        return True

    def _allowed(
        self, call: NormalisedCall, members: tuple[str, ...], console_state: str
    ) -> bool:
        service = f"{call.domain}.{call.service}"
        if not self._allowlist.allows(service, call.entity_ids, console_state):
            return False
        if END_OVERRIDE_ENTITY in members and console_state != END_OVERRIDE_STATE:
            return False
        if call.domain == "homeassistant" and call.service in _HA_DISPATCH:
            for entity_id in members:
                domain = entity_id.partition(".")[0]
                if not self._allowlist.allows_member(
                    f"{domain}.{call.service}", entity_id, console_state
                ):
                    return False
        return True

    def _keys_allowed(
        self, call: NormalisedCall, members: tuple[str, ...], data: dict[str, Any]
    ) -> bool:
        """D35: every top-level key is pinned by the pair, a bounds or option table, or `code`."""
        allowed = set(
            self._allowlist.data_keys(f"{call.domain}.{call.service}", call.entity_ids)
        )
        allowed |= _bounds_keys(call, members)
        if _takes_code(call):
            allowed.add("code")
        return all(key in allowed for key in data)

    @staticmethod
    def _data(service_data: Any) -> dict[str, Any] | None:
        if service_data is None:
            return {}
        if not isinstance(service_data, Mapping):
            return None
        data: dict[str, Any] = _plain(service_data)
        data.pop("entity_id", None)
        return data


def _expire(window: deque[float], now: float) -> None:
    while window and now - window[0] >= RATE_WINDOW_SECONDS:
        window.popleft()
