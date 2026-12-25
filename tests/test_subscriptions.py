"""The entity subscription set: live refs, candidate sets, the control set and the cameras."""

import logging
from types import MappingProxyType
from typing import Any

import pytest

from hapanel.engine.config import Config
from hapanel.engine.ha import subscriptions
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.ha.subscriptions import (
    CONTROL_IDS,
    SubscriptionError,
    implicit_entity_ids,
    subscription_ids,
)
from hapanel.engine.importer.decluttering import expand_dashboard
from hapanel.engine.importer.model import Dashboard, PolicyInputs, build_model
from hapanel.engine.present.presenter import DependencyIndex

CAMERAS = ("camera.front", "camera.back")
CONFIG = Config(camera_allowlist=CAMERAS)
STATES = {
    i: EntityState(i, "on", {})
    for i in ("light.k1", "light.k2", "sensor.x", "switch.auto1", "switch.auto2")
}


class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def build(cards: list[Any]) -> Dashboard:
    config = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": cards}]}]}
    registries = Registries.from_payloads(entities=[], areas=[])
    return build_model(config, registries, STATES, PolicyInputs(_Actions()))


def popup(hash_: str, *cards: Any, **extra: Any) -> dict[str, Any]:
    return {
        "type": "custom:bubble-card", "card_type": "pop-up", "hash": hash_, "cards": list(cards),
        **extra,
    }


def nav(entity: str, target: str) -> dict[str, Any]:
    return {
        "type": "tile", "entity": entity,
        "tap_action": {"action": "navigate", "navigation_path": target},
    }


def test_model_none_is_the_control_set_plus_the_cameras() -> None:
    result = subscription_ids(None, CONFIG)
    assert set(result.ids) == {*CONTROL_IDS, *CAMERAS}
    assert len(result.ids) == len(CONTROL_IDS) + len(CAMERAS)
    assert result.notes == ()
    assert set(CONTROL_IDS) == {
        "input_select.console_state",
        "timer.console_override",
        "alarm_control_panel.elk_m1_area_1",
        "input_boolean.console_threat_test",
    }


def test_union_of_refs_actions_candidates_control_and_cameras() -> None:
    model = build([
        {"type": "tile", "entity": "light.k1"},
        {
            "type": "tile", "entity": "light.k2",
            "tap_action": {
                "action": "perform-action", "perform_action": "light.turn_on",
                "target": {"entity_id": "light.only_here"},
            },
            "hold_action": {"action": "more-info", "entity": "sensor.only_here"},
        },
        {
            "type": "custom:auto-entities", "card": {"type": "entities"},
            # State rules do not read the store here, so the members are empty but the
            # candidates are not: a later state change must find its subscription in place.
            "filter": {"include": [{"domain": "switch", "state": "off"}]},
        },
    ])
    ids = set(subscription_ids(model, CONFIG).ids)
    assert {"light.k1", "light.k2", "light.only_here", "sensor.only_here"} <= ids
    assert {"switch.auto1", "switch.auto2"} <= ids  # auto-entities candidates
    members = {r for n in model.live_nodes() for r in n.entity_refs}
    assert "switch.auto1" not in members
    assert {*CONTROL_IDS, *CAMERAS} <= ids
    assert subscription_ids(model, CONFIG).ids == subscription_ids(model, CONFIG).ids


def test_for_each_candidates_are_subscribed() -> None:
    config = {
        "decluttering_templates": {
            "tile": {"card": {"type": "tile", "entity": "[[entity]]"}}
        },
        "views": [{"path": "home", "type": "sections", "sections": [{"cards": [
            {"type": "custom:decluttering-card", "template": "tile",
             "for_each": {"domain": "light"}},
        ]}]}],
    }
    registries = Registries.from_payloads(
        entities=[{"entity_id": "light.k1"}, {"entity_id": "light.k2"}], areas=[]
    )
    model = build_model(
        expand_dashboard(config).config, registries, STATES, PolicyInputs(_Actions())
    )
    ids = set(subscription_ids(model, CONFIG).ids)
    assert {"light.k1", "light.k2"} <= ids


def build_sections(sections: list[dict[str, Any]]) -> Dashboard:
    config = {"views": [{"path": "home", "type": "sections", "sections": sections}]}
    registries = Registries.from_payloads(entities=[], areas=[])
    return build_model(config, registries, STATES, PolicyInputs(_Actions()))


def guest(entity: str, **extra: Any) -> dict[str, Any]:
    visibility = [{"condition": "state", "entity": entity, "state": "on"}]
    return {"visibility": visibility, "cards": [{"type": "tile", "entity": "light.k1"}], **extra}


def test_section_visibility_is_off_by_default_and_opt_in_adds_the_ids() -> None:
    model = build_sections([guest("input_boolean.guest")])
    assert model.views[0].sections[0].entity_refs == ("input_boolean.guest",)
    default = subscription_ids(model, CONFIG)
    assert "input_boolean.guest" not in default.ids
    assert default == subscription_ids(model, CONFIG, section_visibility=False)
    opted = subscription_ids(model, CONFIG, section_visibility=True)
    assert set(opted.ids) == {*default.ids, "input_boolean.guest"}
    assert opted.ids[: len(default.ids)] == default.ids  # appended, existing order kept


def test_a_disabled_section_adds_no_visibility_ids() -> None:
    model = build_sections([
        guest("input_boolean.off_section", disabled=True), guest("input_boolean.on_section"),
    ])
    ids = set(subscription_ids(model, CONFIG, section_visibility=True).ids)
    assert "input_boolean.on_section" in ids
    assert "input_boolean.off_section" not in ids


def test_dropped_popup_header_and_content_add_nothing() -> None:
    model = build([
        popup(
            "#unused", {"type": "tile", "entity": "sensor.popup_only"},
            entity="switch.header_only", button_type="switch",
        ),
        popup("#used", {"type": "tile", "entity": "sensor.used_only"}),
        nav("light.k1", "#used"),
    ])
    by_hash = {p.hash: p.card_class.value for p in model.popups}
    assert by_hash == {"#unused": "dropped", "#used": "native"}
    ids = set(subscription_ids(model, CONFIG).ids)
    assert "switch.header_only" not in ids and "sensor.popup_only" not in ids
    assert {"sensor.used_only", "light.k1"} <= ids


def test_bad_id_is_dropped_with_a_note_naming_the_path_not_the_value(
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = Config(camera_allowlist=("camera.ok", "Bad Id With Spaces"))
    with caplog.at_level(logging.WARNING):
        result = subscription_ids(None, config)
    assert "camera.ok" in result.ids
    assert "Bad Id With Spaces" not in result.ids
    assert result.notes == ("dropped an invalid entity id at cameras.allowlist[1]",)
    assert "Bad Id" not in caplog.text and "cameras.allowlist[1]" in caplog.text


def test_empty_set_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subscriptions, "CONTROL_IDS", ())
    with pytest.raises(SubscriptionError):
        subscription_ids(None, Config())


def test_ids_are_lowercased_and_deduplicated() -> None:
    config = Config(camera_allowlist=("CAMERA.Front", "camera.front"))
    ids = subscription_ids(None, config).ids
    assert ids.count("camera.front") == 1


HORIZON = {"type": "custom:horizon-card"}


def test_sun_is_off_by_default_and_a_live_horizon_card_adds_it_on_request() -> None:
    model = build([{"type": "tile", "entity": "light.k1"}, HORIZON])
    assert all("sun.sun" not in node.entity_refs for node in model.live_nodes())
    default = subscription_ids(model, CONFIG)
    assert "sun.sun" not in default.ids
    assert default == subscription_ids(model, CONFIG, implicit_entities=False)
    opted = subscription_ids(model, CONFIG, implicit_entities=True)
    assert set(opted.ids) == {*default.ids, "sun.sun"}
    assert opted.ids[: len(default.ids)] == default.ids


def test_a_horizon_card_in_a_stack_or_a_conditional_adds_sun() -> None:
    gate = {"condition": "state", "entity": "input_boolean.gate", "state": "on"}
    for card in (
        {"type": "vertical-stack", "cards": [HORIZON]},
        {"type": "conditional", "conditions": [gate], "card": HORIZON},
    ):
        model = build([card])
        assert "sun.sun" in subscription_ids(model, CONFIG, implicit_entities=True).ids


def test_sun_is_absent_without_a_live_horizon_card() -> None:
    assert "sun.sun" not in subscription_ids(
        build([{"type": "tile", "entity": "light.k1"}]), CONFIG, implicit_entities=True
    ).ids
    placeholder = build([{"type": "custom:horizon-card", "moon": "yes"}])
    node = next(n for n in placeholder.live_nodes() if n.type == "custom:horizon-card")
    assert node.card_class.value == "placeholder"
    assert "sun.sun" not in subscription_ids(placeholder, CONFIG, implicit_entities=True).ids
    dropped = build([
        popup("#unused", HORIZON), {"type": "tile", "entity": "light.k1"},
    ])
    assert {p.card_class.value for p in dropped.popups} == {"dropped"}
    assert "sun.sun" not in subscription_ids(dropped, CONFIG, implicit_entities=True).ids


def test_the_weatherwise_entity_key_is_ignored_and_the_forecast_card_entity_is_implicit() -> None:
    model = build([
        {"type": "custom:weatherwise-card", "entity": "weather.ignored"},
        {"type": "weather-forecast", "entity": "weather.home"},
        {"type": "weather-forecast", "entity": "weather.second"},
    ])
    ids = subscription_ids(model, CONFIG, implicit_entities=True).ids
    assert "weather.ignored" not in ids
    assert "weather.home" in ids  # from the weather-forecast card's own refs as well
    radar = next(n for n in model.live_nodes() if n.type == "custom:weatherwise-card")
    assert "weather.ignored" not in radar.entity_refs
    assert implicit_entity_ids(radar, "weather.home") == ("weather.home",)
    assert implicit_entity_ids(radar) == ()


def test_subscription_ids_passes_the_first_forecast_entity_to_the_implicit_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model = build([
        {"type": "custom:weatherwise-card"},
        {"type": "weather-forecast", "entity": "weather.home"},
        {"type": "weather-forecast", "entity": "weather.second"},
    ])
    seen: list[tuple[str, str | None]] = []
    real = subscriptions.implicit_entity_ids

    def spy(node: Any, forecast: str | None = None) -> tuple[str, ...]:
        seen.append((node.type, forecast))
        return real(node, forecast)

    monkeypatch.setattr(subscriptions, "implicit_entity_ids", spy)
    subscription_ids(model, CONFIG, implicit_entities=True)
    assert seen and all(forecast == "weather.home" for _, forecast in seen)
    seen.clear()
    subscription_ids(model, CONFIG)
    assert seen == []


def test_the_implicit_forecast_entity_needs_a_radar_card_with_a_strip() -> None:
    weather = {"type": "weather-forecast", "entity": "weather.home"}
    for radar in (
        {"type": "custom:weatherwise-card", "view": "state"},
        {"type": "custom:weatherwise-card", "show_hourly": False},
        {"type": "custom:weatherwise-card", "view": 5},
    ):
        model = build([radar, weather])
        node = next(n for n in model.live_nodes() if n.type == "custom:weatherwise-card")
        assert implicit_entity_ids(node, "weather.home") == ()
    for radar in ({"type": "custom:weatherwise-card"}, {"type": "custom:weatherwise-card",
                                                         "view": "metro"}):
        model = build([radar, weather])
        node = next(n for n in model.live_nodes() if n.type == "custom:weatherwise-card")
        assert implicit_entity_ids(node, "weather.home") == ("weather.home",)


def test_the_default_set_is_the_same_with_and_without_the_radar_card() -> None:
    weather = {"type": "weather-forecast", "entity": "weather.home"}
    plain = build([weather])
    with_radar = build([{"type": "custom:weatherwise-card"}, weather])
    assert subscription_ids(plain, CONFIG).ids == subscription_ids(with_radar, CONFIG).ids
    assert subscription_ids(plain, CONFIG, section_visibility=True).ids == subscription_ids(
        with_radar, CONFIG, section_visibility=True
    ).ids


def test_the_dependency_index_maps_the_weather_entity_to_the_radar_path() -> None:
    model = build([
        {"type": "custom:weatherwise-card"},
        {"type": "weather-forecast", "entity": "weather.home"},
    ])
    radar = next(n for n in model.live_nodes() if n.type == "custom:weatherwise-card")
    weather = next(n for n in model.live_nodes() if n.type == "weather-forecast")
    assert DependencyIndex.build(model).paths_for("weather.home") == frozenset(
        {radar.path, weather.path}
    )
    bare = build([{"type": "custom:weatherwise-card"}])
    assert DependencyIndex.build(bare).paths_for("weather.home") == frozenset()
    two = build([
        {"type": "weather-forecast", "entity": "weather.home"},
        {"type": "weather-forecast", "entity": "weather.second"},
        {"type": "custom:weatherwise-card"},
    ])
    radar2 = next(n for n in two.live_nodes() if n.type == "custom:weatherwise-card")
    index = DependencyIndex.build(two)
    assert radar2.path in index.paths_for("weather.home")
    assert radar2.path not in index.paths_for("weather.second")


def test_a_configured_forecast_entity_is_subscribed_although_no_card_names_it() -> None:
    station = {"type": "weather-forecast", "entity": "weather.station"}
    config = Config(forecast_entity="weather.hourly")
    model = build([{"type": "custom:weatherwise-card"}, station])
    ids = subscription_ids(model, config, implicit_entities=True).ids
    assert "weather.hourly" in ids
    assert "weather.station" in ids  # from the weather-forecast card's own refs
    assert "weather.hourly" not in subscription_ids(model, config).ids  # the shadow's set
    without_strip = build([{"type": "custom:weatherwise-card", "view": "state"}, station])
    assert "weather.hourly" not in subscription_ids(
        without_strip, config, implicit_entities=True
    ).ids


def test_the_dependency_index_maps_the_configured_entity_to_the_radar_path() -> None:
    model = build([
        {"type": "custom:weatherwise-card"},
        {"type": "weather-forecast", "entity": "weather.station"},
    ])
    radar = next(n for n in model.live_nodes() if n.type == "custom:weatherwise-card")
    weather = next(n for n in model.live_nodes() if n.type == "weather-forecast")
    index = DependencyIndex.build(model, "weather.hourly")
    assert index.paths_for("weather.hourly") == frozenset({radar.path})
    assert index.paths_for("weather.station") == frozenset({weather.path})


def test_the_registry_is_walked_once_for_all_room_links_and_home_areas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    walks: list[None] = []

    class Walked(dict[str, Any]):
        def values(self) -> Any:
            walks.append(None)
            return super().values()

    parsed = Registries.from_payloads(
        entities=[
            {"entity_id": "light.k", "area_id": "kitchen"},
            {"entity_id": "light.h", "area_id": "hall"},
            {"entity_id": "switch.d", "area_id": "den"},
            {"entity_id": "light.a", "area_id": "attic"},
        ],
        areas=[{"area_id": a} for a in ("kitchen", "hall", "den", "attic")],
    )
    registries = Registries(entities=MappingProxyType(Walked(parsed.entities)), areas=parsed.areas)
    config = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [
        nav("light.x", "/homescape?room=kitchen"), nav("light.y", "/homescape?room=hall"),
    ]}]}]}
    model = build_model(config, registries, STATES, PolicyInputs(_Actions()))
    hall = list(model.live_nodes())[1].path

    def ids() -> subscriptions.SubscriptionSet:
        walks.clear()
        found = subscription_ids(
            model, Config(), implicit_entities=True, registries=registries,
            home_areas=("den", "kitchen"),
        )
        assert len(walks) == 1
        return found

    assert ids() == subscriptions.SubscriptionSet(
        (*CONTROL_IDS, "light.x", "light.k", "light.y", "light.h", "switch.d"),
    )
    validate = subscriptions.validate_entity_ids

    def refuse(entity_ids: list[str]) -> list[str]:
        if entity_ids[0] in ("light.h", "switch.d"):
            raise ValueError
        return validate(entity_ids)

    monkeypatch.setattr(subscriptions, "validate_entity_ids", refuse)
    assert ids() == subscriptions.SubscriptionSet(
        (*CONTROL_IDS, "light.x", "light.k", "light.y"),
        (f"dropped an invalid entity id at {hall}.room[0]",
         "dropped an invalid entity id at home[0]"),
    )
