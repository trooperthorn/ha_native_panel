"""The shared entity item view, state_content text and item visibility (M3.4 part 2)."""

import dataclasses
import logging
from types import MappingProxyType
from typing import Any

import pytest

from hapanel.engine.ha.registries import EntityEntry, Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.present import items
from hapanel.engine.present.items import (
    SEPARATOR,
    ItemView,
    entity_item,
    entity_name,
    state_active,
    state_content_text,
    visible_items,
)
from hapanel.engine.present.views import Rect, tile_view
from hapanel.engine.theme import ThemeTokens, named_colour
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext
from test_presenter import _import

TOKENS = ThemeTokens()
CTX = EvalContext(viewport_width=800)
GLYPHS = {"lightbulb": 0xF0335, "thermometer": 0xF050F}  # synthetic
REGISTRIES = Registries(
    entities={
        "sensor.temp": EntityEntry("sensor.temp", display_precision=1),
        "light.named": EntityEntry("light.named", icon="mdi:lightbulb"),
    }
)
TRANSLATIONS = Translations({"component.binary_sensor.entity_component._.state.on": "Open"})


def make_store() -> EntityStore:
    store = EntityStore()
    for state in (
        EntityState("light.lamp", "on", {"friendly_name": "Lamp", "brightness": 200}),
        EntityState("light.off", "off", {"friendly_name": "Off lamp"}),
        EntityState("light.gone", "unavailable", {}),
        EntityState("light.named", "on", {"friendly_name": "Named"}),
        EntityState("sensor.temp", "21.456", {"unit_of_measurement": "C"}),
        EntityState("binary_sensor.door", "on", {"friendly_name": "Door"}),
        EntityState(
            "sensor.rich",
            "5",
            {
                "friendly_name": "Rich",
                "mode": "eco",
                "ratio": 0.5,
                "flag": True,
                "none": None,
                "blank": " ",
                "tags": ["a"],
                "map": {"a": 1},
                "last_changed": "2026-01-01",
            },
        ),
    ):
        store._set(state)
    return store


STORE = make_store()


@pytest.fixture(autouse=True)
def _reset_log_once() -> None:
    items._logged.clear()


def item(config: object, **flags: bool) -> ItemView:
    return entity_item(config, STORE, REGISTRIES, TOKENS, TRANSLATIONS, GLYPHS, **flags)


def test_string_and_map_input_agree() -> None:
    expected = item("light.lamp")
    assert expected.kind == "entity"
    assert item({"entity": "light.lamp"}) == expected
    assert item(MappingProxyType({"entity": "light.lamp"})) == expected
    assert expected.name == "Lamp"
    assert expected.state_text == "On"
    assert expected.active is True
    assert expected.icon_color == TOKENS.primary_color
    assert expected.name_color == TOKENS.primary_text
    assert expected.state_color == TOKENS.secondary_text


@pytest.mark.parametrize(
    ("config", "name"),
    [
        ({"entity": "light.lamp", "name": "  Mine "}, "Mine"),
        ({"entity": "light.lamp"}, "Lamp"),
        ({"entity": "light.lamp", "name": "   "}, "Lamp"),
        ({"entity": "light.lamp", "name": 5}, "Lamp"),
        ({"entity": "light.lamp", "name": ["x"]}, "x"),
        ({"entity": "light.lamp", "name": [{"type": "device"}]}, "Lamp"),
        ({"entity": "sensor.temp"}, "sensor.temp"),
        ({"entity": "sensor.temp", "name": None}, "sensor.temp"),
        ({"entity": "light.lamp", "name": "a\x00b\nc"}, "a b c"),
        ({"entity": "light.lamp", "name": "x" * 200}, "x" * 61 + "..."),
    ],
)
def test_name_rule(config: dict[str, Any], name: str) -> None:
    assert item(config).name == name


def test_entity_name_is_the_tile_rule() -> None:
    assert entity_name("Cfg", None, "light.x") == "Cfg"
    assert entity_name(None, None, "light.x") == "light.x"
    assert entity_name(3, STORE.get("light.lamp"), "light.lamp") == "Lamp"


def test_unit_precision_and_translation() -> None:
    assert item("sensor.temp").state_text == "21.5 C"
    assert item("binary_sensor.door").state_text == "Open"
    assert item("light.off").state_text == "Off"


def test_missing_entity_reads_unavailable() -> None:
    for config in ("light.nope", {"entity": "light.nope"}, {}, 7, None, {"entity": 4}):
        view = item(config)
        assert view.state_text == "Unavailable"
        assert view.active is False
        assert view.name_color == TOKENS.disabled_text
        assert view.state_color == TOKENS.disabled_text
        assert view.icon_color == TOKENS.state_icon


def test_off_and_unavailable_are_not_red() -> None:
    for entity in ("light.off", "light.gone"):
        view = item(entity)
        assert view.active is False
        assert view.name_color == TOKENS.disabled_text
        assert view.icon_color == TOKENS.state_icon
    assert item("light.gone").state_text == "Unavailable"


@pytest.mark.parametrize(
    ("flags", "name", "state", "icon"),
    [
        ({}, True, True, True),
        ({"show_name": False}, False, True, True),
        ({"show_state": False}, True, False, True),
        ({"show_icon": False}, True, True, False),
        ({"show_name": False, "show_state": False, "show_icon": False}, False, False, False),
    ],
)
def test_show_flags(flags: dict[str, bool], name: bool, state: bool, icon: bool) -> None:
    view = item("light.named", **flags)
    assert bool(view.name) is name
    assert bool(view.state_text) is state
    assert bool(view.icon) is icon
    assert bool(view.icon_glyph) is icon
    assert view.name_color == TOKENS.primary_text  # colours are not blanked


def test_glyph_present_and_absent() -> None:
    present = item("light.named")
    assert present.icon == "mdi:lightbulb"
    assert present.icon_glyph == chr(0xF0335)
    absent = entity_item("light.named", STORE, REGISTRIES, TOKENS, None, None)
    assert absent.icon == "mdi:lightbulb"
    assert absent.icon_glyph == ""
    assert item({"entity": "light.named", "icon": "mdi:bad name"}).icon == "mdi:lightbulb"
    assert item({"entity": "light.lamp", "icon": "mdi:unmapped"}).icon_glyph == ""
    assert item({"entity": "light.lamp", "icon": 5}).icon.startswith("mdi:")


def test_long_and_control_text_is_cleaned() -> None:
    store = EntityStore()
    store._set(EntityState("sensor.x", "a\x01" + "b" * 200, {"friendly_name": "n\x07" + "m" * 100}))
    view = entity_item("sensor.x", store, Registries(), TOKENS, None, None)
    assert "\x01" not in view.state_text and len(view.state_text) <= 64
    assert "\x07" not in view.name and len(view.name) <= 64


SR = "sensor.rich"
SEP = SEPARATOR


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("state", "5"),
        ("name", "Rich"),
        ("mode", "eco"),
        ("ratio", "0.5"),
        ("flag", "On"),
        (["state", "mode"], "5" + SEP + "eco"),
        (["name", "state", "ratio"], "Rich" + SEP + "5" + SEP + "0.5"),
        (["mode", "none", "blank", "absent"], "eco"),
        (["state", "last_changed", "tags", "map"], "5"),
        ("last_changed", "5"),
        (["last_updated", "last_changed"], "5"),
        (["tags", "map"], "5"),
        ([], "5"),
        (5, "5"),
        ([3, "mode"], "eco"),
    ],
)
def test_state_content_table(content: object, expected: str) -> None:
    assert state_content_text(STORE.get(SR), content, REGISTRIES, None) == expected  # type: ignore[arg-type]


def test_state_content_via_item_and_configured_name() -> None:
    view = item({"entity": SR, "name": "Mine", "state_content": ["name", "mode"]})
    assert view.state_text == "Mine" + SEP + "eco"
    assert item({"entity": SR, "state_content": "mode"}).state_text == "eco"


def test_unsupported_key_is_logged_once_without_values(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    for _ in range(3):
        state_content_text(STORE.get(SR), ["last_changed", "tags", "map"], REGISTRIES)  # type: ignore[arg-type]
    messages = [r.getMessage() for r in caplog.records]
    assert sorted(messages) == sorted(
        f"items: state_content key kind {k} is not formatted; skipped"
        for k in ("structure",)
    )
    assert "2026" not in " ".join(messages)


def test_item_is_frozen_and_hashable() -> None:
    view = item("light.lamp")
    with pytest.raises(dataclasses.FrozenInstanceError):
        view.name = "x"  # type: ignore[misc]
    assert hash(view) == hash(item("light.lamp"))
    assert {view, item("light.lamp")} == {view}


def test_item_is_a_state_free_value() -> None:
    assert isinstance(item("light.lamp").active, bool)
    assert all(isinstance(getattr(item("light.lamp"), f.name), str | bool | int | tuple)
               for f in dataclasses.fields(ItemView))


STATE_ON = {"condition": "state", "state": "on"}


@pytest.mark.parametrize(
    ("config", "kept"),
    [
        ({"entity": "light.lamp", "visibility": [STATE_ON]}, True),
        ({"entity": "light.off", "visibility": [STATE_ON]}, False),
        ({"entity": "light.off", "visibility": [{**STATE_ON, "entity": "light.lamp"}]}, True),
        ({"entity": "light.lamp", "visibility": [{**STATE_ON, "entity": "light.off"}]}, False),
        ({"entity": "light.off", "visibility": [{"condition": "time", "after": "01:00"}]}, True),
        ({"entity": "light.off", "visibility": [{"condition": "weird"}]}, True),
        ({"entity": "light.off", "visibility": []}, True),
        ({"entity": "light.off"}, True),
        ("light.off", True),
        ({"visibility": [STATE_ON]}, False),
    ],
)
def test_visibility_table(config: object, kept: bool) -> None:
    assert (visible_items([config], STORE, CTX) == (config,)) is kept


def test_visible_items_keeps_order_and_is_bounded() -> None:
    a = {"entity": "light.lamp"}
    b = {"entity": "light.off", "visibility": [STATE_ON]}
    c = "light.off"
    assert visible_items([a, b, c], STORE, CTX) == (a, c)
    many = visible_items(["light.lamp"] * (items.MAX_ITEMS + 50), STORE, CTX)
    assert len(many) == items.MAX_ITEMS


@pytest.mark.parametrize(("entity_id", "state", "active"), [
    ("light.a", "on", True), ("light.a", "off", False), ("light.a", "unknown", False),
    ("cover.a", "closed", False), ("cover.a", "open", True), ("lock.a", "locked", False),
    ("person.a", "not_home", False), ("person.a", "Work", True), ("sensor.a", "12", True),
    ("scene.a", "unknown", True), ("scene.a", "unavailable", False),
])
def test_the_active_states_follow_the_frontend(entity_id: str, state: str, active: bool) -> None:
    assert state_active(EntityState(entity_id, state, {})) is active


@pytest.mark.parametrize(("state", "color", "icon"), [
    ("open", "red", named_colour("red", TOKENS)), ("closed", "red", TOKENS.state_icon),
    ("open", "state", TOKENS.state_icon),
])
def test_a_tiles_own_colour_wins_while_it_is_active(
    state: str, color: str, icon: str | None
) -> None:
    raw = {"views": [{"type": "sections", "sections": [{"cards": [
        {"type": "tile", "entity": "cover.a", "color": color},
    ]}]}]}
    model, _digest = _import(raw, Registries(), {})
    node = model.views[0].sections[0].cards[0]
    view = tile_view(
        node, Rect(0, 0, 100, 56), True, EntityState("cover.a", state, {}),
        Registries.from_payloads(), TOKENS,
    )
    assert view.style.icon_color == icon


@pytest.mark.parametrize(("entity_id", "attributes", "key", "text"), [
    ("light.a", {"color_temp_kelvin": 3000}, "color_temp_kelvin", "3,000 K"),
    ("sun.sun", {"elevation": 12.5}, "elevation", "12.5\u00b0"),
    ("weather.a", {"wind_speed": 10, "wind_speed_unit": "mph"}, "wind_speed", "10 mph"),
    ("weather.a", {"humidity": 45}, "humidity", "45%"),
    ("media_player.a", {"media_duration": 3723}, "media_duration", "1:02:03"),
    ("media_player.a", {"volume_level": 0.35}, "volume_level", "35%"),
    ("media_player.a", {"volume_level": 1e307}, "volume_level", "Playing"),
    ("media_player.a", {"volume_level": float("nan")}, "volume_level", "Playing"),
])
def test_attributes_have_the_units_of_the_frontend(
    entity_id: str, attributes: dict[str, Any], key: str, text: str
) -> None:
    state = EntityState(entity_id, "Playing", attributes)
    assert state_content_text(state, key, REGISTRIES) == text


def test_an_acknowledged_alert_is_active_and_an_idle_one_is_not() -> None:
    assert state_active(EntityState("alert.a", "off", {}))
    assert not state_active(EntityState("alert.a", "idle", {}))


def test_a_time_named_as_an_attribute_ages() -> None:
    assert items.shows_age({"show_attribute": True, "attribute": "last_triggered"})
