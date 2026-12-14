"""The action gate: allowlist, bounds, rates, switches and sender (PLAN.md 7.2)."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from typing import Any

import pytest

from hapanel.engine.actions.gate import (
    END_OVERRIDE_ENTITY,
    Allowlist,
    CallRequest,
    Gate,
    Reason,
)
from hapanel.engine.actions.policy import GateClass
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.decluttering import expand_dashboard
from hapanel.engine.importer.model import PolicyInputs, build_model

ELK = "alarm_control_panel.elk_m1_area_1"


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


@dataclass
class _Switches:
    readonly: bool = False
    actions_off: bool = False


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class _Sender:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.gate: asyncio.Event | None = None

    async def __call__(self, message: dict[str, Any]) -> None:
        self.sent.append(message)
        if self.gate is not None:
            await self.gate.wait()


def state(entity_id: str, **attrs: Any) -> EntityState:
    return EntityState(entity_id, "on", attrs)


def pairs(*items: tuple[str, str]) -> Allowlist:
    return Allowlist((service, frozenset({entity})) for service, entity in items)


def make(
    allowlist: Allowlist,
    states: dict[str, EntityState] | None = None,
    switches: _Switches | None = None,
    registries: Registries | None = None,
) -> tuple[Gate, _Sender, _Clock]:
    sender, clock = _Sender(), _Clock()
    store = states or {}
    gate = Gate(
        allowlist=allowlist, registries=registries or Registries(), states=store,
        actions_config=_Actions(), switches=switches or _Switches(), sender=sender, clock=clock,
    )
    return gate, sender, clock


def req(domain: str, service: str, entity: str | None = None, **data: Any) -> CallRequest:
    target = {"entity_id": entity} if entity else None
    return CallRequest(domain, service, target, data or None)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# --- switches and the sender --------------------------------------------------------------


def test_readonly_blocks_every_call() -> None:
    gate, sender, _ = make(pairs(("light.turn_on", "light.x")), switches=_Switches(readonly=True))
    result = run(gate.submit(req("light", "turn_on", "light.x"), "normal"))
    assert (result.allowed, result.reason) == (False, Reason.READONLY)
    # Even a malformed or denied call reports readonly: it is the first check.
    assert gate.check(req("automation", "turn_off", "automation.a"), "normal").reason is (
        Reason.READONLY
    )
    assert gate.check(CallRequest(1, 2), "normal").reason is Reason.READONLY
    assert sender.sent == []


def test_actions_off_logs_ids_and_never_calls_the_sender(
    caplog: pytest.LogCaptureFixture,
) -> None:
    allow = Allowlist(
        [("light.turn_on", frozenset({"light.x"}))],
        {("light.turn_on", frozenset({"light.x"})): frozenset({"effect"})},
    )
    gate, sender, _ = make(
        allow, switches=_Switches(actions_off=True), states={"light.x": state("light.x")},
    )
    caplog.set_level(logging.DEBUG)
    result = run(gate.submit(req("light", "turn_on", "light.x", effect="SECRET-EFFECT"), "normal"))
    assert (result.allowed, result.reason) == (False, Reason.ACTIONS_OFF)
    assert sender.sent == []
    assert "light.turn_on on light.x" in caplog.text
    assert "SECRET-EFFECT" not in caplog.text


def test_both_on_sends_the_exact_message_shape() -> None:
    gate, sender, _ = make(
        pairs(("light.turn_on", "light.x")), states={"light.x": state("light.x")}
    )
    result = run(gate.submit(
        CallRequest("Light", "Turn_On", {"entity_id": "Light.X"}, {"brightness_pct": 40}, "c"),
        "normal",
    ))
    assert result.allowed and result.reason is Reason.OK
    assert result.gate_class == GateClass()
    assert sender.sent == [{
        "type": "call_service", "domain": "light", "service": "turn_on",
        "target": {"entity_id": ["light.x"]}, "service_data": {"brightness_pct": 40.0},
    }]
    assert "return_response" not in sender.sent[0]


def test_sender_failure_is_a_reason_and_frees_the_slot() -> None:
    gate, sender, _ = make(pairs(("light.turn_on", "light.x")))

    async def boom(message: dict[str, Any]) -> None:
        raise RuntimeError("SECRET")

    gate._sender = boom  # noqa: SLF001 - swap the injected sender
    result = run(gate.submit(req("light", "turn_on", "light.x"), "normal"))
    assert result.reason is Reason.SEND_FAILED
    assert gate._in_flight == 0  # noqa: SLF001
    assert sender.sent == []


def test_script_runs_as_script_domain() -> None:
    gate, sender, _ = make(Allowlist([("script.movie_night", frozenset())]))
    result = run(gate.submit(CallRequest("script", "movie_night"), "normal"))
    assert result.allowed
    assert sender.sent[0]["domain"] == "script" and sender.sent[0]["target"] == {}


# --- deny list, allowlist ------------------------------------------------------------------


def test_denied_pair_loses_even_when_allowlisted() -> None:
    gate, sender, _ = make(
        pairs(("automation.turn_off", "automation.a"), ("light.turn_on", "light.x"))
    )
    result = run(gate.submit(req("automation", "turn_off", "automation.a"), "normal"))
    assert (result.allowed, result.reason) == (False, Reason.DENIED)
    browser_mod = Registries.from_payloads(
        entities=[{"entity_id": "light.x", "platform": "browser_mod"}]
    )
    gate2, _, _ = make(pairs(("light.turn_on", "light.x")), registries=browser_mod)
    assert gate2.check(req("light", "turn_on", "light.x"), "normal").reason is Reason.DENIED
    assert sender.sent == []


def test_non_allowlisted_pair_is_refused() -> None:
    gate, sender, _ = make(pairs(("light.turn_on", "light.x")))
    for call in (
        req("light", "turn_off", "light.x"),
        req("light", "turn_on", "light.y"),
        req("light", "turn_on", "light.x,light.y"),
        req("light", "turn_on"),
    ):
        assert gate.check(call, "normal").reason is Reason.NOT_ALLOWED
    assert gate.check(CallRequest("light", "turn_on", {"area_id": "k"}), "normal").reason is (
        Reason.MALFORMED
    )
    assert sender.sent == []


def test_homeassistant_dispatch_needs_the_domain_pair_too() -> None:
    only_ha = pairs(("homeassistant.turn_on", "light.x"))
    gate, _, _ = make(only_ha)
    assert gate.check(req("homeassistant", "turn_on", "light.x"), "normal").reason is (
        Reason.NOT_ALLOWED
    )
    both = pairs(("homeassistant.turn_on", "light.x"), ("light.turn_on", "light.x"))
    gate2, _, _ = make(both)
    assert gate2.check(req("homeassistant", "turn_on", "light.x"), "normal").allowed
    only_domain = pairs(("light.turn_on", "light.x"))
    gate3, _, _ = make(only_domain)
    assert gate3.check(req("homeassistant", "turn_on", "light.x"), "normal").reason is (
        Reason.NOT_ALLOWED
    )


def test_homeassistant_cover_turn_on_has_no_alias() -> None:
    # Core calls cover.turn_on, which does not exist; open_cover is not what it reaches.
    gate, _, _ = make(pairs(
        ("homeassistant.turn_on", "cover.g"), ("cover.open_cover", "cover.g"),
    ))
    assert gate.check(req("homeassistant", "turn_on", "cover.g"), "normal").reason is (
        Reason.NOT_ALLOWED
    )


def group_states(**groups: list[str]) -> dict[str, EntityState]:
    return {
        name: EntityState(name, "on", {"entity_id": members}) for name, members in groups.items()
    }


def test_group_target_checks_every_member_pair() -> None:
    states = group_states(**{"group.lamps": ["light.a", "light.b"]})
    only_group = pairs(("homeassistant.turn_on", "group.lamps"))
    gate, _, _ = make(only_group, states)
    assert gate.check(req("homeassistant", "turn_on", "group.lamps"), "n").reason is (
        Reason.NOT_ALLOWED
    )
    partial = pairs(("homeassistant.turn_on", "group.lamps"), ("light.turn_on", "light.a"))
    gate, _, _ = make(partial, states)
    assert not gate.check(req("homeassistant", "turn_on", "group.lamps"), "n").allowed
    full = pairs(
        ("homeassistant.turn_on", "group.lamps"),
        ("light.turn_on", "light.a"), ("light.turn_on", "light.b"),
    )
    gate, sender, _ = make(full, states)
    result = run(gate.submit(req("homeassistant", "turn_on", "group.lamps"), "n"))
    assert result.allowed
    assert sender.sent[0]["target"] == {"entity_id": ["group.lamps"]}


def test_unknown_or_empty_group_is_refused() -> None:
    allow = pairs(("homeassistant.turn_on", "group.lamps"))
    for states in ({}, group_states(**{"group.lamps": []}), {"group.lamps": state("group.lamps")}):
        gate, _, _ = make(allow, states)
        assert gate.check(req("homeassistant", "turn_on", "group.lamps"), "n").reason is (
            Reason.NOT_ALLOWED
        )


def test_group_with_denied_members_is_denied() -> None:
    for member in (
        "automation.a", "script.console_x", "input_select.console_state",
    ):
        states = group_states(**{"group.g": ["light.a", member]})
        allow = pairs(("homeassistant.turn_off", "group.g"), ("light.turn_off", "light.a"))
        gate, _, _ = make(allow, states)
        assert gate.check(req("homeassistant", "turn_off", "group.g"), "n").reason is (
            Reason.DENIED
        ), member


def test_group_with_end_override_member_needs_owner_override() -> None:
    states = group_states(**{"group.g": [END_OVERRIDE_ENTITY]})
    allow = pairs(("homeassistant.turn_on", "group.g"))
    gate, _, _ = make(allow, states)
    call = req("homeassistant", "turn_on", "group.g")
    assert gate.check(call, "normal").reason is Reason.NOT_ALLOWED
    assert gate.check(call, "owner_override").allowed


def test_nested_group_is_expanded_and_a_cycle_is_refused() -> None:
    states = group_states(**{
        "group.outer": ["group.inner"], "group.inner": ["light.a"],
        "group.x": ["group.y"], "group.y": ["group.x"],
    })
    allow = pairs(
        ("homeassistant.turn_on", "group.outer"), ("homeassistant.turn_on", "group.x"),
        ("light.turn_on", "light.a"),
    )
    gate, _, _ = make(allow, states)
    assert gate.check(req("homeassistant", "turn_on", "group.outer"), "n").allowed
    assert not gate.check(req("homeassistant", "turn_on", "group.x"), "n").allowed


def test_group_member_garage_cover_is_classified() -> None:
    states = group_states(**{"group.g": ["cover.door"]})
    states["cover.door"] = state("cover.door", device_class="garage")
    allow = pairs(("homeassistant.toggle", "group.g"), ("cover.toggle", "cover.door"))
    gate, _, _ = make(allow, states)
    result = gate.check(req("homeassistant", "toggle", "group.g"), "n")
    assert result.allowed and result.gate_class is not None and result.gate_class.confirm


def test_group_target_on_any_service_checks_the_members() -> None:
    for service, member in (
        ("input_select.select_option", "input_select.console_state"),
        ("script.turn_on", "script.console_x"),
        ("light.turn_on", "automation.a"),
    ):
        domain, name = service.split(".")
        states = group_states(**{"group.g": [member]})
        gate, _, _ = make(pairs((service, "group.g")), states)
        assert gate.check(req(domain, name, "group.g"), "n").reason is Reason.DENIED, service
    states = group_states(**{"group.g": [END_OVERRIDE_ENTITY]})
    gate, _, _ = make(pairs(("input_boolean.turn_on", "group.g")), states)
    call = req("input_boolean", "turn_on", "group.g")
    assert gate.check(call, "normal").reason is Reason.NOT_ALLOWED
    assert gate.check(call, "owner_override").allowed
    states = group_states(**{"group.g": ["cover.door"]})
    states["cover.door"] = state("cover.door", device_class="garage")
    gate, _, _ = make(pairs(("cover.open_cover", "group.g")), states)
    result = gate.check(req("cover", "open_cover", "group.g"), "n")
    assert result.allowed and result.gate_class is not None and result.gate_class.confirm
    gate, _, _ = make(pairs(("light.turn_on", "group.g")), {})
    assert not gate.check(req("light", "turn_on", "group.g"), "n").allowed
    states = group_states(**{"group.g": ["Not An Id"]})
    gate, _, _ = make(pairs(("light.turn_on", "group.g")), states)
    assert not gate.check(req("light", "turn_on", "group.g"), "n").allowed


def test_lock_group_members_get_the_deny_check() -> None:
    states = group_states(**{"lock.all": ["lock.a", "automation.x"]})
    gate, _, _ = make(pairs(("lock.lock", "lock.all")), states)
    assert gate.check(req("lock", "lock", "lock.all"), "n").reason is Reason.DENIED
    plain = {"lock.front": state("lock.front")}
    gate, _, _ = make(pairs(("lock.lock", "lock.front")), plain)
    assert gate.check(req("lock", "lock", "lock.front"), "n").allowed


def test_fan_percentage_is_sent_as_an_int() -> None:
    states = {"fan.f": state("fan.f", percentage_step=25.0)}
    gate, _, _ = make(pairs(("fan.set_percentage", "fan.f")), states)
    result = gate.check(req("fan", "set_percentage", "fan.f", percentage=49), "n")
    assert result.message is not None
    sent = result.message["service_data"]["percentage"]
    assert sent == 50 and isinstance(sent, int)


def test_allowlist_pairs_match_the_exact_target_set() -> None:
    multi = Allowlist([("light.turn_on", frozenset({"light.a", "light.b"}))])
    gate, _, _ = make(multi, {"light.a": state("light.a"), "light.b": state("light.b")})
    both = CallRequest("light", "turn_on", {"entity_id": ["light.a", "light.b"]})
    assert gate.check(both, "n").allowed
    assert gate.check(req("light", "turn_on", "light.a"), "n").reason is Reason.NOT_ALLOWED
    singles = pairs(("light.turn_on", "light.a"), ("light.turn_on", "light.b"))
    gate, _, _ = make(singles)
    assert gate.check(both, "n").reason is Reason.NOT_ALLOWED


def test_allowlist_is_immutable() -> None:
    allowlist = Allowlist([])
    assert isinstance(allowlist.pairs, frozenset)
    with pytest.raises(AttributeError):
        allowlist.pairs.add(("light.turn_on", frozenset({"light.x"})))  # type: ignore[attr-defined]
    with pytest.raises(AttributeError):
        allowlist.pairs = frozenset()  # type: ignore[misc]
    with pytest.raises(AttributeError):
        allowlist.extra = 1  # type: ignore[attr-defined]


def test_repr_of_request_and_result_hides_the_code() -> None:
    call = req("alarm_control_panel", "alarm_disarm", ELK, code="98765")
    assert "98765" not in repr(call)
    gate, _, _ = make(Allowlist([]), switches=_Switches(actions_off=True))
    result = gate.check(call, "normal")
    assert result.reason is Reason.ACTIONS_OFF and result.message is None
    assert "98765" not in repr(result)


def test_fixed_pairs_present_and_end_override_needs_owner_override() -> None:
    allowlist = Allowlist([])
    assert ("input_boolean.turn_on", frozenset({END_OVERRIDE_ENTITY})) in allowlist.pairs
    assert ("alarm_control_panel.alarm_disarm", frozenset({ELK})) in allowlist.pairs
    gate, _, _ = make(allowlist)
    call = req("input_boolean", "turn_on", END_OVERRIDE_ENTITY)
    assert gate.check(call, "owner_override").allowed
    assert gate.check(call, "normal").reason is Reason.NOT_ALLOWED
    assert gate.check(call, "away_locked").reason is Reason.NOT_ALLOWED
    disarm = req("alarm_control_panel", "alarm_disarm", ELK, code="1234")
    assert gate.check(disarm, "normal").allowed


# --- the model -----------------------------------------------------------------------------


def model_for(cards: list[Any]) -> Any:
    config = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": cards}]}]}
    states = {
        i: EntityState(i, "off", {})
        for i in ("light.a", "light.b", "light.c", "switch.hdr", "sensor.x", "fan.f")
    }
    return build_model(
        expand_dashboard(config).config, Registries(), states, PolicyInputs(_Actions())
    )


def popup(hash_: str, *cards: Any, **extra: Any) -> dict[str, Any]:
    return {
        "type": "custom:bubble-card", "card_type": "pop-up", "hash": hash_, "cards": list(cards),
        **extra,
    }


def test_from_model_collects_explicit_implicit_toggle_and_control_pairs() -> None:
    model = model_for([
        {"type": "tile", "entity": "light.a"},
        {"type": "tile", "entity": "sensor.x", "tap_action": {
            "action": "perform-action", "perform_action": "light.turn_on",
            "target": {"entity_id": "light.b"}, "data": {"brightness_pct": 10}}},
        {"type": "tile", "entity": "fan.f", "features": [{"type": "fan-speed"}]},
    ])
    allow = Allowlist.from_model(model)
    assert ("light.turn_on", frozenset({"light.a"})) in allow.pairs
    assert ("light.turn_off", frozenset({"light.a"})) in allow.pairs
    assert ("light.turn_on", frozenset({"light.b"})) in allow.pairs
    assert ("fan.set_percentage", frozenset({"fan.f"})) in allow.pairs
    assert not any("light.c" in t for _, t in allow.pairs)


def test_dropped_popup_header_and_cards_add_no_pairs() -> None:
    model = model_for([
        {"type": "tile", "entity": "sensor.x"},
        popup(
            "#hidden", {"type": "tile", "entity": "light.c"},
            entity="switch.hdr", button_type="switch",
        ),
    ])
    (pop,) = model.popups
    assert pop.card_class is CardClass.DROPPED
    allow = Allowlist.from_model(model)
    entities = {e for _, targets in allow.pairs for e in targets}
    assert "light.c" not in entities and "switch.hdr" not in entities


def test_reachable_popup_adds_its_pairs() -> None:
    model = model_for([
        {"type": "tile", "entity": "sensor.x", "tap_action": {
            "action": "navigate", "navigation_path": "#open"}},
        popup(
            "#open", {"type": "tile", "entity": "light.c"},
            entity="switch.hdr", button_type="switch",
        ),
    ])
    entities = {e for _, t in Allowlist.from_model(model).pairs for e in t}
    assert {"light.c", "switch.hdr"} <= entities


# --- bounds --------------------------------------------------------------------------------


def bounded(service: tuple[str, str], entity: str, attrs: dict[str, Any], **data: Any) -> Any:
    gate, sender, _ = make(
        pairs((f"{service[0]}.{service[1]}", entity)), states={entity: state(entity, **attrs)}
    )
    result = run(gate.submit(req(service[0], service[1], entity, **data), "normal"))
    return result, sender


@pytest.mark.parametrize(
    ("service", "entity", "attrs", "data", "expected"),
    [
        (("climate", "set_temperature"), "climate.t",
         {"min_temp": 16, "max_temp": 30, "target_temp_step": 0.5}, {"temperature": 99}, 30.0),
        (("climate", "set_temperature"), "climate.t",
         {"min_temp": 16, "max_temp": 30, "target_temp_step": 0.5}, {"target_temp_low": 20.3},
         20.5),
        (("climate", "set_temperature"), "climate.t",
         {"min_temp": 16, "max_temp": 30}, {"temperature": 1}, 16.0),
        (("number", "set_value"), "number.n", {"min": 0, "max": 10, "step": 2},
         {"value": 7}, 8.0),
        (("input_number", "set_value"), "input_number.n", {"min": 5, "max": 10, "step": 1},
         {"value": -4}, 5.0),
        (("light", "turn_on"), "light.x", {}, {"brightness_pct": 140}, 100.0),
        (("light", "turn_on"), "light.x", {}, {"brightness": 300}, 255),
        (("light", "turn_on"), "light.x", {}, {"brightness": -3}, 0),
        (("media_player", "volume_set"), "media_player.m", {}, {"volume_level": 1.7}, 1.0),
        (("fan", "set_percentage"), "fan.f", {"percentage_step": 25.0}, {"percentage": 60}, 50.0),
        (("fan", "set_percentage"), "fan.f", {}, {"percentage": 160}, 100.0),
        (("cover", "set_cover_position"), "cover.c", {}, {"position": 120}, 100),
    ],
)
def test_values_are_clamped(
    service: tuple[str, str], entity: str, attrs: dict[str, Any], data: dict[str, Any],
    expected: float,
) -> None:
    result, sender = bounded(service, entity, attrs, **data)
    assert result.allowed
    (name,) = data
    assert sender.sent[0]["service_data"][name] == expected


@pytest.mark.parametrize(
    ("service", "entity", "attrs", "data"),
    [
        (("climate", "set_temperature"), "climate.t", {"max_temp": 30}, {"temperature": 20}),
        (("climate", "set_temperature"), "climate.t",
         {"min_temp": float("nan"), "max_temp": 30}, {"temperature": 20}),
        (("climate", "set_temperature"), "climate.t",
         {"min_temp": 10, "max_temp": float("inf")}, {"temperature": 20}),
        (("climate", "set_temperature"), "climate.t",
         {"min_temp": 10, "max_temp": 30, "target_temp_step": 0}, {"temperature": 20}),
        (("number", "set_value"), "number.n", {"min": 0, "max": 10}, {"value": 5}),
        (("number", "set_value"), "number.n",
         {"min": 0, "max": float("nan"), "step": 1}, {"value": 5}),
        (("number", "set_value"), "number.n", {"min": 0, "max": 10, "step": 1},
         {"value": float("nan")}),
        (("number", "set_value"), "number.n", {"min": 0, "max": 10, "step": 1},
         {"value": "5"}),
        (("number", "set_value"), "number.n", {"min": 0, "max": 10, "step": 1},
         {"value": True}),
        (("light", "turn_on"), "light.x", {}, {"brightness_pct": float("inf")}),
        (("media_player", "volume_set"), "media_player.m", {}, {"volume_level": float("nan")}),
    ],
)
def test_missing_or_non_finite_bounds_refuse(
    service: tuple[str, str], entity: str, attrs: dict[str, Any], data: dict[str, Any]
) -> None:
    result, sender = bounded(service, entity, attrs, **data)
    assert (result.allowed, result.reason) == (False, Reason.BOUNDS)
    assert sender.sent == []


def test_entity_missing_from_the_store_refuses_a_bounded_call() -> None:
    gate, sender, _ = make(pairs(("number.set_value", "number.n")))
    result = run(gate.submit(req("number", "set_value", "number.n", value=1), "normal"))
    assert result.reason is Reason.BOUNDS and sender.sent == []


def test_homeassistant_turn_on_clamps_by_the_target_domain() -> None:
    gate, sender, _ = make(
        pairs(("homeassistant.turn_on", "light.x"), ("light.turn_on", "light.x"))
    )
    result = run(gate.submit(req("homeassistant", "turn_on", "light.x", brightness_pct=500), "n"))
    assert result.allowed and sender.sent[0]["service_data"]["brightness_pct"] == 100.0


def test_hvac_mode_in_list_passes() -> None:
    result, sender = bounded(
        ("climate", "set_hvac_mode"), "climate.t", {"hvac_modes": ["off", "heat"]},
        hvac_mode="heat",
    )
    assert result.allowed
    assert sender.sent[0]["service_data"] == {"hvac_mode": "heat"}


@pytest.mark.parametrize(
    ("attrs", "value"),
    [
        ({"hvac_modes": ["off", "heat"]}, "cool"),
        ({"hvac_modes": ["off", "heat"]}, 5),
        ({}, "heat"),
        ({"hvac_modes": "heat"}, "heat"),
    ],
)
def test_hvac_mode_refused(attrs: dict[str, Any], value: Any) -> None:
    result, sender = bounded(("climate", "set_hvac_mode"), "climate.t", attrs, hvac_mode=value)
    assert (result.allowed, result.reason) == (False, Reason.BOUNDS)
    assert sender.sent == []


@pytest.mark.parametrize(
    ("service", "entity", "attr", "field"),
    [
        (("climate", "set_fan_mode"), "climate.t", "fan_modes", "fan_mode"),
        (("humidifier", "set_mode"), "humidifier.h", "available_modes", "mode"),
        (("media_player", "select_source"), "media_player.m", "source_list", "source"),
    ],
)
def test_other_option_fields_check_the_entity_list(
    service: tuple[str, str], entity: str, attr: str, field: str
) -> None:
    result, _ = bounded(service, entity, {attr: ["a", "b"]}, **{field: "a"})
    assert result.allowed
    result, sender = bounded(service, entity, {attr: ["a", "b"]}, **{field: "c"})
    assert (result.allowed, result.reason) == (False, Reason.BOUNDS)
    assert sender.sent == []


def test_humidity_bounds() -> None:
    attrs = {"min_humidity": 30, "max_humidity": 70}
    result, sender = bounded(("humidifier", "set_humidity"), "humidifier.h", attrs, humidity=90)
    assert result.allowed and sender.sent[0]["service_data"]["humidity"] == 70
    result, sender = bounded(("humidifier", "set_humidity"), "humidifier.h", attrs, humidity=10)
    assert result.allowed and sender.sent[0]["service_data"]["humidity"] == 30
    result, _ = bounded(("humidifier", "set_humidity"), "humidifier.h", {}, humidity=50)
    assert result.reason is Reason.BOUNDS


def test_tiny_step_no_overflow() -> None:
    result, sender = bounded(
        ("number", "set_value"), "number.x", {"min": 0, "max": 100, "step": 5e-324}, value=50
    )
    assert (result.allowed, result.reason) == (False, Reason.BOUNDS)
    assert sender.sent == []


def test_huge_span_no_overflow() -> None:
    result, sender = bounded(
        ("number", "set_value"), "number.x", {"min": -1e308, "max": 1e308, "step": 1}, value=5
    )
    assert (result.allowed, result.reason) == (False, Reason.BOUNDS)
    assert sender.sent == []


def test_code_is_sent_as_a_string_and_a_non_string_is_refused() -> None:
    gate, sender, _ = make(Allowlist([]))
    run(gate.submit(req("alarm_control_panel", "alarm_disarm", ELK, code="0123"), "normal"))
    assert sender.sent[0]["service_data"] == {"code": "0123"}
    as_int = gate.check(req("alarm_control_panel", "alarm_disarm", ELK, code=123), "normal")
    assert as_int.reason is Reason.BOUNDS
    bad = gate.check(req("alarm_control_panel", "alarm_disarm", ELK, code=["1"]), "normal")
    assert bad.reason is Reason.BOUNDS


def test_alarm_code_never_appears_in_caplog(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    code = "98765"
    for off in (False, True):
        gate, _, _ = make(Allowlist([]), switches=_Switches(actions_off=off))
        run(gate.submit(req("alarm_control_panel", "alarm_disarm", ELK, code=code), "normal"))
    gate2, _, _ = make(Allowlist([]), switches=_Switches(readonly=True))
    run(gate2.submit(req("alarm_control_panel", "alarm_disarm", ELK, code=code), "normal"))
    assert code not in caplog.text


# --- rates, contact, in-flight -------------------------------------------------------------


def test_sixth_call_per_card_is_refused_and_recovers() -> None:
    gate, sender, clock = make(pairs(("light.turn_on", "light.x")))
    call = CallRequest("light", "turn_on", {"entity_id": "light.x"}, card="views[0].c")
    results = [run(gate.submit(call, "normal")) for _ in range(6)]
    assert [r.allowed for r in results] == [True] * 5 + [False]
    assert results[5].reason is Reason.RATE_CARD
    clock.now += 0.5
    assert run(gate.submit(call, "normal")).reason is Reason.RATE_CARD
    clock.now += 0.5
    assert run(gate.submit(call, "normal")).allowed
    assert len(sender.sent) == 6


def test_twenty_first_call_overall_is_refused_and_recovers() -> None:
    gate, sender, clock = make(pairs(("light.turn_on", "light.x")))

    def call(index: int) -> CallRequest:
        return CallRequest("light", "turn_on", {"entity_id": "light.x"}, card=f"card{index}")

    results = [run(gate.submit(call(i // 5), "normal")) for i in range(21)]
    assert all(r.allowed for r in results[:20])
    assert results[20].reason is Reason.RATE_TOTAL
    clock.now += 1.0
    assert run(gate.submit(call(9), "normal")).allowed


def test_refused_calls_do_not_consume_the_rate() -> None:
    gate, _, _ = make(pairs(("light.turn_on", "light.x")))
    for _ in range(10):
        gate.check(req("light", "turn_off", "light.x"), "normal")
        run(gate.submit(CallRequest("light", "turn_off", {"entity_id": "light.x"}, card="c"), "n"))
    again = CallRequest("light", "turn_on", {"entity_id": "light.x"}, card="c")
    assert run(gate.submit(again, "n")).allowed


def test_third_in_flight_call_is_busy() -> None:
    gate, sender, _ = make(pairs(("light.turn_on", "light.x")))
    sender.gate = asyncio.Event()

    async def scenario() -> list[Any]:
        calls = [
            CallRequest("light", "turn_on", {"entity_id": "light.x"}, card=f"c{i}")
            for i in range(3)
        ]
        first = asyncio.ensure_future(gate.submit(calls[0], "normal"))
        second = asyncio.ensure_future(gate.submit(calls[1], "normal"))
        await asyncio.sleep(0)
        third = await gate.submit(calls[2], "normal")
        assert sender.gate is not None
        sender.gate.set()
        return [await first, await second, third]

    results = run(scenario())
    assert [r.allowed for r in results] == [True, True, False]
    assert results[2].reason is Reason.BUSY
    assert len(sender.sent) == 2
    # Both slots are free again.
    later = CallRequest("light", "turn_on", {"entity_id": "light.x"}, card="z")
    assert run(gate.submit(later, "n")).allowed


def test_contact_over_thirty_seconds_is_ignored() -> None:
    gate, sender, _ = make(pairs(("light.turn_on", "light.x")))

    def held(seconds: float) -> CallRequest:
        return CallRequest(
            "light", "turn_on", {"entity_id": "light.x"}, card="c", contact_seconds=seconds
        )

    assert run(gate.submit(held(31.0), "normal")).reason is Reason.CONTACT_TOO_LONG
    assert sender.sent == []
    assert run(gate.submit(held(30.0), "normal")).allowed


def test_duplicate_popup_header_adds_no_pair() -> None:
    model = model_for([
        popup("#a", {"type": "tile", "entity": "sensor.x"}),
        popup("#a", entity="light.x", button_type="switch"),
        {"type": "tile", "entity": "sensor.x", "tap_action": {
            "action": "navigate", "navigation_path": "#a"}},
    ])
    assert [p.hash for p in model.popups] == ["#a"]
    allow = Allowlist.from_model(model)
    assert ("light.turn_on", frozenset({"light.x"})) not in allow.pairs
    assert not any("light.x" in targets for _, targets in allow.pairs)


def test_placeholder_conditional_children_add_no_pairs() -> None:
    model = model_for([{
        "type": "conditional",
        "conditions": [{"condition": "template", "value_template": "{{ true }}"}],
        "card": {"type": "tile", "entity": "switch.y"},
    }])
    (cond,) = model.views[0].sections[0].cards
    assert cond.card_class is CardClass.PLACEHOLDER
    allow = Allowlist.from_model(model)
    assert not any("switch.y" in targets for _, targets in allow.pairs)


# --- confirm and PIN steps, sender timeout ---------------------------------------------------


def _step_gate(actions: _Actions, pin_enabled: bool = True) -> tuple[Gate, _Sender]:
    sender = _Sender()
    gate = Gate(
        allowlist=pairs(("light.turn_on", "light.x")), registries=Registries(), states={},
        actions_config=actions, switches=_Switches(), sender=sender, clock=_Clock(),
        pin_enabled=pin_enabled,
    )
    return gate, sender


def test_submit_pin_member_without_ack_refused() -> None:
    gate, sender = _step_gate(_Actions(pin_entities=("light.x",)))
    result = run(gate.submit(req("light", "turn_on", "light.x"), "normal"))
    assert result.reason is Reason.NEEDS_PIN
    assert not result.allowed
    assert sender.sent == []
    acked = run(gate.submit(
        req("light", "turn_on", "light.x"), "normal", acknowledged=frozenset({"pin"}),
    ))
    assert acked.allowed
    assert len(sender.sent) == 1


def test_submit_confirm_without_ack_refused() -> None:
    gate, sender = _step_gate(_Actions(confirm_entities=("light.x",)))
    result = run(gate.submit(req("light", "turn_on", "light.x"), "normal"))
    assert result.reason is Reason.NEEDS_CONFIRM
    assert sender.sent == []
    acked = run(gate.submit(
        req("light", "turn_on", "light.x"), "normal", acknowledged=frozenset({"confirm"}),
    ))
    assert acked.allowed


def test_submit_sender_timeout_frees_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("hapanel.engine.actions.gate.SEND_TIMEOUT", 0.01)
    gate, sender = _step_gate(_Actions())

    async def scenario() -> tuple[Any, Any]:
        sender.gate = asyncio.Event()  # never set: the sender waits forever
        first = await gate.submit(req("light", "turn_on", "light.x"), "normal")
        sender.gate = None
        second = await gate.submit(req("light", "turn_on", "light.x"), "normal")
        return first, second

    first, second = run(scenario())
    assert first.reason is Reason.SEND_FAILED
    assert second.allowed
    assert len(sender.sent) == 2
    assert gate._in_flight == 0


# --- data keys (D35) -------------------------------------------------------------------------


def _model_allowlist(card: dict[str, Any]) -> tuple[Allowlist, Any]:
    model = model_for([card])
    return Allowlist.from_model(model), model


def test_toggle_tile_pins_no_data_keys() -> None:
    allow, _ = _model_allowlist({"type": "tile", "entity": "light.a"})
    gate, sender, _ = make(allow, states={"light.a": state("light.a")})
    assert gate.check(req("light", "turn_on", "light.a"), "normal").allowed
    # brightness_pct is a bounds-table key of light.turn_on, so use a key no table names.
    refused = gate.check(req("light", "turn_on", "light.a", effect="rainbow"), "normal")
    assert refused.reason is Reason.NOT_ALLOWED
    assert sender.sent == []


def test_bounds_key_alone_does_not_need_a_yaml_key() -> None:
    allow, _ = _model_allowlist({"type": "tile", "entity": "light.a"})
    gate, _, _ = make(allow, states={"light.a": state("light.a")})
    assert gate.check(req("light", "turn_on", "light.a", brightness_pct=50), "normal").allowed


def test_yaml_data_key_is_pinned_and_other_keys_refused() -> None:
    allow, _ = _model_allowlist({
        "type": "tile", "entity": "sensor.x",
        "tap_action": {
            "action": "perform-action", "perform_action": "fan.set_preset_mode",
            "target": {"entity_id": "fan.f"}, "data": {"preset_mode": "x"},
        },
    })
    gate, _, _ = make(allow, states={"fan.f": state("fan.f")})
    assert gate.check(req("fan", "set_preset_mode", "fan.f", preset_mode="x"), "normal").allowed
    other = gate.check(
        req("fan", "set_preset_mode", "fan.f", preset_mode="x", oscillating=True), "normal"
    )
    assert other.reason is Reason.NOT_ALLOWED


def test_control_spec_variable_and_bounds_keys_pass() -> None:
    allow, _ = _model_allowlist({"type": "thermostat", "entity": "climate.c"})
    gate, _, _ = make(
        allow, states={"climate.c": state("climate.c", min_temp=10, max_temp=30)}
    )
    assert gate.check(
        req("climate", "set_temperature", "climate.c", temperature=21), "normal"
    ).allowed
    assert gate.check(
        req("climate", "set_temperature", "climate.c", temperature=21, hvac_mode="heat"),
        "normal",
    ).reason is Reason.NOT_ALLOWED


def test_code_key_only_for_alarm_and_lock_services() -> None:
    allow = Allowlist([
        ("light.turn_on", frozenset({"light.x"})),
        ("lock.unlock", frozenset({"lock.door"})),
        ("alarm_control_panel.alarm_arm_away", frozenset({ELK})),
    ])
    gate, _, _ = make(allow, states={"light.x": state("light.x")})
    assert gate.check(
        req("alarm_control_panel", "alarm_disarm", ELK, code="1234"), "normal"
    ).allowed
    assert gate.check(
        req("alarm_control_panel", "alarm_arm_away", ELK, code="1234"), "normal"
    ).allowed
    assert gate.check(req("lock", "unlock", "lock.door", code="1234"), "normal").allowed
    assert gate.check(req("light", "turn_on", "light.x", code="1234"), "normal").reason is (
        Reason.NOT_ALLOWED
    )


def test_nested_yaml_data_reaches_the_sender_as_plain_json() -> None:
    allow, model = _model_allowlist({
        "type": "tile", "entity": "sensor.x",
        "tap_action": {
            "action": "perform-action", "perform_action": "light.turn_on",
            "target": {"entity_id": "light.a"},
            "data": {"data": {"a": {"b": 1}, "c": [1, {"d": 2}]}},
        },
    })
    spec = next(
        e.spec for n in model.live_nodes() for e in n.actions
        if e.spec.kind == "perform_action"
    )
    gate, sender, _ = make(allow, states={"light.a": state("light.a")})
    result = run(gate.submit(
        CallRequest("light", "turn_on", {"entity_id": "light.a"}, spec.data, "c"), "normal"
    ))
    assert result.allowed
    sent = sender.sent[0]["service_data"]
    assert sent == {"data": {"a": {"b": 1}, "c": [1, {"d": 2}]}}
    assert type(sent["data"]) is dict and type(sent["data"]["a"]) is dict
    assert type(sent["data"]["c"]) is list and type(sent["data"]["c"][1]) is dict
    assert json.loads(json.dumps(sent)) == sent
