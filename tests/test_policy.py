"""Tests for the action policy: normalisation, deny rules and confirmation classes."""

from __future__ import annotations

from typing import Any

import pytest

from hapanel.engine.actions.policy import (
    GateClass,
    NormalisedCall,
    Refusal,
    classify,
    is_denied,
    normalise_call,
)
from hapanel.engine.config import Config
from hapanel.engine.ha.registries import EntityEntry, Registries
from hapanel.engine.ha.store import EntityState

EMPTY = Registries()


def call(domain: str, service: str, *entities: str) -> NormalisedCall:
    return NormalisedCall(domain, service, tuple(entities))


def norm(domain: str, service: str, target: Any = None, data: Any = None) -> Any:
    return normalise_call(domain, service, target, data)


def test_normalise_lowercases_domain_and_service() -> None:
    assert norm("Light", "Turn_On", {"entity_id": "light.a"}) == call("light", "turn_on", "light.a")


def test_normalise_splits_comma_string_and_strips() -> None:
    result = norm("light", "turn_on", {"entity_id": " Light.A , light.b "})
    assert result == call("light", "turn_on", "light.a", "light.b")


def test_normalise_reads_entity_id_in_service_data_and_merges_both() -> None:
    result = norm("light", "turn_on", {"entity_id": ["light.a"]}, {"entity_id": "light.b"})
    assert result == call("light", "turn_on", "light.a", "light.b")
    assert norm("light", "turn_on", None, {"entity_id": "light.b"}) == call(
        "light", "turn_on", "light.b"
    )


def test_normalise_no_target_is_allowed() -> None:
    assert norm("scene", "reload") == call("scene", "reload")


@pytest.mark.parametrize("key", ["device_id", "area_id", "floor_id", "label_id", "exclude"])
@pytest.mark.parametrize("where", ["target", "data"])
def test_normalise_refuses_selectors(key: str, where: str) -> None:
    body = {key: "x"}
    target, data = (body, None) if where == "target" else (None, body)
    result = norm("light", "turn_on", target, data)
    assert isinstance(result, Refusal)
    assert result.reason == f"{key} is not supported"


@pytest.mark.parametrize("value", ["all", "ALL", "none", "light.a, all", ["light.a", "none"]])
def test_normalise_refuses_all_and_none(value: Any) -> None:
    assert isinstance(norm("light", "turn_on", {"entity_id": value}), Refusal)


@pytest.mark.parametrize("value", ["", "light.a,,light.b", "nodot", 5, ["light.a", 3], {"a": 1}])
def test_normalise_refuses_bad_entity_ids(value: Any) -> None:
    assert isinstance(norm("light", "turn_on", {"entity_id": value}), Refusal)


@pytest.mark.parametrize("args", [(None, "x"), ("x", None), ("", "x"), (3, "x")])
def test_normalise_refuses_bad_domain_or_service(args: Any) -> None:
    assert isinstance(normalise_call(args[0], args[1], None, None), Refusal)


def test_normalise_refuses_non_map_target() -> None:
    assert isinstance(norm("light", "turn_on", ["light.a"]), Refusal)


@pytest.mark.parametrize(
    "c",
    [
        call("homeassistant", "turn_off", "automation.x"),
        call("automation", "trigger"),
        call("light", "turn_on", "automation.x"),
        call("script", "console_force_override"),
        call("script", "turn_on", "script.console_force_override"),
        call("script", "toggle", "script.console_x"),
        call("light", "turn_on", "input_select.console_state"),
        call("homeassistant", "turn_on", "input_select.console_state"),
        call("update", "install"),
        call("light", "turn_on", "update.core"),
        call("browser_mod", "popup"),
        call("browser_mod", "javascript", "light.a"),
        call("light", "turn_on", "browser_mod.x"),
        call("homeassistant", "restart"),
        call("homeassistant", "update_entity", "light.a"),
        call("homeassistant", "turn_on", "homeassistant.x"),
    ],
)
def test_denied(c: NormalisedCall) -> None:
    assert is_denied(c, EMPTY)


@pytest.mark.parametrize(
    "service",
    [
        "select_option",
        "select_next",
        "select_previous",
        "select_first",
        "select_last",
        "set_options",
    ],
)
def test_every_input_select_service_on_console_state_is_denied(service: str) -> None:
    assert is_denied(call("input_select", service, "input_select.console_state"), EMPTY)


def test_other_input_select_is_not_denied() -> None:
    assert not is_denied(call("input_select", "select_option", "input_select.mode"), EMPTY)


def test_browser_mod_platform_entity_is_denied() -> None:
    regs = Registries(entities={"sensor.bm": EntityEntry("sensor.bm", platform="browser_mod")})
    assert is_denied(call("light", "turn_on", "sensor.bm"), regs)
    assert not is_denied(call("light", "turn_on", "sensor.bm"), EMPTY)


def test_homeassistant_dispatch_follows_target_denial() -> None:
    for service in ("turn_on", "turn_off", "toggle"):
        plain = is_denied(call("light", service, "light.x"), EMPTY)
        assert is_denied(call("homeassistant", service, "light.x"), EMPTY) == plain
        assert not plain
        assert is_denied(call("homeassistant", service, "light.x", "automation.y"), EMPTY)
        assert is_denied(call("homeassistant", service, "script.console_a"), EMPTY)


def test_ordinary_calls_are_not_denied() -> None:
    assert not is_denied(call("light", "turn_on", "light.a"), EMPTY)
    assert not is_denied(call("script", "turn_on", "script.movie"), EMPTY)


def state(entity_id: str, device_class: str | None = None) -> EntityState:
    attrs = {} if device_class is None else {"device_class": device_class}
    return EntityState(entity_id, "closed", attrs)


STATES = {
    "cover.garage": state("cover.garage", "garage"),
    "cover.shade": state("cover.shade", "shade"),
    "valve.main": state("valve.main", "water"),
    "valve.gas": state("valve.gas", "gas"),
    "lock.front": state("lock.front"),
    "light.a": state("light.a"),
    "switch.ev": state("switch.ev"),
    "switch.phyn": state("switch.phyn"),
    "switch.both": state("switch.both"),
}
LISTS = Config(confirm_entities=("switch.ev",), pin_entities=("switch.phyn", "Switch.Both"))


def cls(c: NormalisedCall, pin: bool) -> tuple[bool, bool, bool]:
    g = classify(c, STATES, LISTS, pin)
    assert isinstance(g, GateClass)
    return (g.confirm, g.pin_required, g.code_required)


CASES = [
    (call("lock", "unlock", "lock.front"), (False, False, False), (False, True, False)),
    (call("lock", "lock", "lock.front"), (False, False, False), (False, True, False)),
    (call("lock", "open", "lock.front"), (False, False, False), (False, True, False)),
    (call("cover", "open_cover", "cover.garage"), (True, False, False), (True, True, False)),
    (call("cover", "toggle", "cover.garage"), (True, False, False), (True, True, False)),
    (
        call("cover", "set_cover_position", "cover.garage"),
        (True, False, False),
        (True, True, False),
    ),
    (call("cover", "open_cover", "cover.shade"), (False, False, False), (False, False, False)),
    (call("cover", "open_cover", "cover.gone"), (True, False, False), (True, True, False)),
    (call("valve", "close_valve", "valve.main"), (True, False, False), (True, True, False)),
    (call("valve", "close_valve", "valve.gas"), (False, False, False), (False, False, False)),
    (call("valve", "close_valve", "valve.gone"), (True, False, False), (True, True, False)),
    (
        call("alarm_control_panel", "alarm_arm_away", "alarm_control_panel.a"),
        (True, False, False),
        (True, True, False),
    ),
    (
        call("alarm_control_panel", "alarm_arm_custom_bypass"),
        (True, False, False),
        (True, True, False),
    ),
    (
        call("alarm_control_panel", "alarm_disarm", "alarm_control_panel.a"),
        (False, False, True),
        (False, False, True),
    ),
    (call("switch", "turn_on", "switch.ev"), (True, False, False), (True, False, False)),
    (call("switch", "turn_on", "switch.both"), (False, False, False), (False, True, False)),
    (call("switch", "turn_on", "switch.phyn"), (False, False, False), (False, True, False)),
    (call("light", "turn_on", "light.a"), (False, False, False), (False, False, False)),
    # homeassistant.* reaches the same services
    (call("homeassistant", "turn_on", "cover.garage"), (True, False, False), (True, True, False)),
    (call("homeassistant", "toggle", "cover.shade"), (False, False, False), (False, False, False)),
    (call("homeassistant", "turn_off", "valve.main"), (True, False, False), (True, True, False)),
    (call("homeassistant", "turn_on", "light.a"), (False, False, False), (False, False, False)),
]


@pytest.mark.parametrize(("c", "pin_off", "pin_on"), CASES)
def test_classes(c: NormalisedCall, pin_off: tuple[bool, ...], pin_on: tuple[bool, ...]) -> None:
    assert cls(c, False) == pin_off
    assert cls(c, True) == pin_on


def test_lists_cannot_lower_a_class() -> None:
    quiet = Config()
    g = classify(call("cover", "open_cover", "cover.garage"), STATES, quiet, False)
    assert (g.confirm, g.pin_required, g.code_required) == (True, False, False)
    listed = Config(confirm_entities=(), pin_entities=("cover.garage",))
    g = classify(call("cover", "open_cover", "cover.garage"), STATES, listed, True)
    assert g.confirm and g.pin_required


def test_unlisted_lock_is_ordinary_without_pin() -> None:
    g = classify(call("lock", "unlock", "lock.front"), STATES, Config(), False)
    assert g == GateClass()


def test_scene_apply_denied() -> None:
    assert is_denied(call("scene", "apply"), EMPTY)


def test_group_set_denied() -> None:
    assert is_denied(call("group", "set"), EMPTY)


def test_browser_mod_malformed_labels_denied() -> None:
    regs = Registries.from_payloads(
        entities=[{"entity_id": "media_player.tab", "platform": "browser_mod", "labels": 5}]
    )
    assert is_denied(call("media_player", "media_play", "media_player.tab"), regs)


def test_malformed_platform_denied() -> None:
    regs = Registries.from_payloads(
        entities=[{"entity_id": "media_player.tab", "platform": 7}]
    )
    assert is_denied(call("media_player", "media_play", "media_player.tab"), regs)


def test_homeassistant_turn_on_lock_is_pin() -> None:
    result = classify(
        call("homeassistant", "turn_on", "lock.front"),
        {},
        Config(),
        pin_enabled=True,
    )
    assert result.pin_required is True
    assert result.confirm is False
