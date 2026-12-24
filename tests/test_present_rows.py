"""Entities card rows and heights (M3.4 part 2, pure engine)."""

import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import CardNode, PolicyInputs, build_model
from hapanel.engine.layout import (
    ENTITIES_DIVIDER_HEIGHT,
    ENTITIES_PAD_BOTTOM,
    ENTITIES_PAD_TOP,
    ENTITIES_ROW_HEIGHT,
    ENTITIES_SECTION_HEIGHT,
    ENTITIES_TITLE_HEIGHT,
    FALLBACK_HEIGHT,
    content_height,
    rows_height,
)
from hapanel.engine.present import rows as rows_module
from hapanel.engine.present.items import ItemView, shows_age
from hapanel.engine.present.rows import (
    MAX_DEPTH,
    TOGGLE_DOMAINS,
    UNSUPPORTED_TEXT,
    build_rows,
)
from hapanel.engine.present.views import ENTITIES_TYPE, NO_RECT, EntitiesView, entities_view
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.visibility import EvalContext

TOKENS = ThemeTokens()
CTX = EvalContext(viewport_width=800)
GLYPHS = {"lightbulb": 0xF0335, "home": 0xF02DC}  # synthetic


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def make_store() -> EntityStore:
    store = EntityStore()
    states = {
        "light.lamp": ("on", {"friendly_name": "Lamp", "brightness": 200, "mode": "warm"}),
        "light.off": ("off", {"friendly_name": "Off lamp"}),
        "switch.gone": ("unavailable", {"friendly_name": "Gone"}),
        "sensor.temp": ("21.5", {"friendly_name": "Temp", "unit_of_measurement": "C"}),
        "sensor.plain": ("7", {"friendly_name": "Plain", "detail": "Solar -0.0 kW"}),
        "light.u": ("unknown", {"friendly_name": "U"}),
        "group.g": ("home", {"friendly_name": "G"}),
        "group.on": ("on", {"friendly_name": "G on"}),
        "group.lights": ("on", {"friendly_name": "Lights", "entity_id": ["light.lamp"]}),
        "group.nested": ("off", {"friendly_name": "Nested", "entity_id": ["group.lights"]}),
        "group.sensors": ("on", {"entity_id": ["sensor.temp", 5]}),
        "group.loop": ("on", {"entity_id": ["group.loop"]}),
        "fan.f": ("on", {"supported_features": 49}),
        "fan.off": ("off", {"supported_features": 48}),
        "fan.slider": ("on", {"supported_features": 1}),
        "fan.odd": ("on", {"supported_features": True}),
        "fan.nostate": ("auto", {"supported_features": 48}),
        "valve.v": ("open", {}),
        "valve.c": ("closed", {}),
        "valve.moving": ("opening", {}),
        "vacuum.v": ("docked", {}),
    }
    for entity_id, (state, attributes) in states.items():
        store._set(EntityState(entity_id, state, attributes))
    return store


def rows(entities: Any, store: EntityStore | None = None) -> tuple[ItemView, ...]:
    return build_rows(
        entities, store or make_store(), Registries.from_payloads(), TOKENS, CTX, None, GLYPHS
    )


def one(entity: Any) -> ItemView:
    (row,) = rows([entity])
    return row


def test_not_a_list_gives_no_rows() -> None:
    assert rows(None) == () and rows("light.lamp") == () and rows({"a": 1}) == ()


def test_string_row_is_a_text_row() -> None:
    row = one("sensor.plain")
    assert (row.kind, row.name, row.state_text, row.active) == ("entity", "Plain", "7", True)


def test_map_row_with_name_and_icon() -> None:
    row = one({"entity": "sensor.plain", "name": "Mine", "icon": "mdi:home"})
    assert (row.kind, row.name, row.icon, row.icon_glyph) == (
        "entity", "Mine", "mdi:home", chr(0xF02DC),
    )


def test_sensor_with_unit() -> None:
    row = one("sensor.temp")
    assert row.kind == "entity" and "21.5" in row.state_text and "C" in row.state_text


def test_toggle_on() -> None:
    row = one("light.lamp")
    assert (row.kind, row.active, row.state_text) == ("toggle", True, "On")
    assert row.name_color == TOKENS.primary_text


def test_toggle_off_uses_disabled_colours() -> None:
    row = one({"entity": "light.off"})
    assert (row.kind, row.active) == ("toggle", False)
    assert row.name_color == TOKENS.disabled_text and row.state_color == TOKENS.disabled_text
    assert TOKENS.error not in (row.icon_color, row.name_color, row.state_color)


def test_toggle_unavailable_and_missing() -> None:
    gone = one("switch.gone")
    assert (gone.kind, gone.active) == ("toggle", False)
    assert gone.name_color == TOKENS.disabled_text and gone.icon_color == TOKENS.state_icon
    missing = one("light.nothing")
    assert (missing.kind, missing.active, missing.state_text) == ("toggle", False, "Unavailable")


def test_toggle_unknown_is_not_on() -> None:
    row = one("light.u")
    assert (row.kind, row.active) == ("toggle", False)


def test_toggle_domain_with_other_state_is_text() -> None:
    assert one("vacuum.v").kind == "entity"
    assert one("fan.nostate").kind == "entity"
    assert one("valve.moving").kind == "entity"


@pytest.mark.parametrize(
    ("entity", "kind", "active"),
    [
        ("fan.f", "toggle", True),
        ("fan.off", "toggle", False),
        ("fan.slider", "entity", False),
        ("fan.odd", "entity", False),
        ("valve.v", "toggle", True),
        ("valve.c", "toggle", False),
        ("group.lights", "toggle", True),
        ("group.nested", "toggle", False),
        ("group.g", "entity", False),
        ("group.on", "entity", False),
        ("group.sensors", "entity", False),
        ("group.loop", "entity", False),
    ],
)
def test_fan_valve_group_rows(entity: str, kind: str, active: bool) -> None:
    row = one(entity)
    assert row.kind == kind
    if kind == "toggle":
        assert row.active is active


@pytest.mark.parametrize("domain", sorted(TOGGLE_DOMAINS))
def test_toggle_domains(domain: str) -> None:
    store = EntityStore()
    store._set(EntityState(f"{domain}.x", "on", {}))
    row = rows([f"{domain}.x"], store)[0]
    assert (row.kind, row.active) == ("toggle", True)


def test_toggle_domain_set_follows_the_row_map() -> None:
    assert TOGGLE_DOMAINS == {
        "alert", "automation", "input_boolean", "light", "remote", "siren", "switch", "vacuum"
    }


def test_non_toggle_domain_is_text_only() -> None:
    assert one("sensor.temp").kind == "entity"
    assert one({"entity": "binary_sensor.door"}).kind == "entity"


def test_map_without_entity_is_unsupported() -> None:
    assert one({"name": "x"}).kind == "unsupported"
    assert one({"type": "entity"}).kind == "unsupported"


@pytest.mark.parametrize(
    ("config", "text"),
    [
        ({"type": "attribute", "entity": "light.lamp", "attribute": "brightness"}, "78%"),
        ({"type": "attribute", "entity": "light.lamp", "attribute": "mode"}, "warm"),
        ({"type": "attribute", "entity": "sensor.plain", "attribute": "detail"}, "Solar 0.0 kW"),
        (
            {"type": "attribute", "entity": "light.lamp", "attribute": "brightness",
             "prefix": "B=", "suffix": "lm"},
            "B= 78 lm",
        ),
        ({"type": "attribute", "entity": "light.lamp", "attribute": "nope"}, "-"),
        (
            {"type": "attribute", "entity": "light.lamp", "attribute": "nope", "prefix": "B=",
             "suffix": "!"},
            "B= - !",
        ),
        ({"type": "attribute", "entity": "light.lamp"}, "-"),
        ({"type": "attribute", "entity": "light.nothing", "attribute": "x"}, "-"),
    ],
)
def test_attribute_rows(config: dict[str, Any], text: str) -> None:
    row = one(config)
    assert (row.kind, row.state_text) == ("attribute", text)


def test_attribute_row_name_and_icon() -> None:
    row = one({"type": "attribute", "entity": "light.lamp", "attribute": "mode", "name": "Mode",
               "icon": "mdi:home"})
    assert (row.name, row.icon_glyph) == ("Mode", chr(0xF02DC))
    assert one({"type": "attribute", "entity": "light.lamp", "attribute": "mode"}).name == "Lamp"


def test_attribute_row_without_entity_is_unsupported() -> None:
    assert one({"type": "attribute", "attribute": "x"}).kind == "unsupported"


def test_divider() -> None:
    row = one({"type": "divider"})
    assert (row.kind, row.name, row.state_text, row.icon) == ("divider", "", "", "")
    assert row.active is False


def test_section_with_and_without_label() -> None:
    assert (one({"type": "section", "label": "Lights"}).kind,
            one({"type": "section", "label": "Lights"}).name) == ("section", "Lights")
    bare = one({"type": "section"})
    assert (bare.kind, bare.name) == ("section", "")
    assert one({"type": "section", "label": 3}).name == ""


def cond(conditions: Any, row: Any) -> dict[str, Any]:
    return {"type": "conditional", "conditions": conditions, "row": row}


STATE_ON = [{"condition": "state", "entity": "light.lamp", "state": "on"}]
STATE_OFF = [{"condition": "state", "entity": "light.lamp", "state": "off"}]


def test_conditional_true_builds_inner_row() -> None:
    row = one(cond(STATE_ON, "sensor.plain"))
    assert (row.kind, row.name) == ("entity", "Plain")


def test_conditional_false_gives_no_row() -> None:
    assert rows([cond(STATE_OFF, "sensor.plain"), "sensor.temp"])[0].name == "Temp"
    assert len(rows([cond(STATE_OFF, "sensor.plain")])) == 0


def test_conditional_nested() -> None:
    inner = cond(STATE_ON, {"type": "divider"})
    assert one(cond(STATE_ON, inner)).kind == "divider"
    assert rows([cond(STATE_ON, cond(STATE_OFF, "sensor.plain"))]) == ()


def test_hostless_state_condition_reads_unknown() -> None:
    # No host: a state condition without an entity compares against unknown.
    assert rows([cond([{"condition": "state", "state": "unknown"}], "sensor.plain")])
    assert not rows([cond([{"condition": "state", "state": "on"}], "sensor.plain")])


def test_conditional_missing_row_is_unsupported() -> None:
    assert one({"type": "conditional", "conditions": STATE_ON}).kind == "unsupported"
    assert one(cond(STATE_ON, 5)).kind == "unsupported"


def test_conditional_condition_that_cannot_be_evaluated_keeps_row() -> None:
    assert one(cond([{"condition": "no-such-kind"}], "sensor.plain")).kind == "entity"


def test_conditional_depth_bound() -> None:
    row: Any = "sensor.plain"
    for _ in range(MAX_DEPTH):
        row = cond(STATE_ON, row)
    assert one(row).kind == "entity"
    assert one(cond(STATE_ON, row)).kind == "unsupported"


@pytest.mark.parametrize(
    "kind",
    ["buttons", "button", "call-service", "perform-action", "weblink", "cast", "text",
     "custom:fancy-row", "no-such-type", ""],
)
def test_unsupported_types_carry_no_config(kind: str) -> None:
    secret = "SECRET-VALUE-123"
    row = one({"type": kind, "entity": "light.lamp", "name": secret, "url": secret,
               "service": secret, "action_name": secret})
    assert row.kind == "unsupported"
    assert row.name == UNSUPPORTED_TEXT and row.state_text == "" and row.icon == ""
    assert row.active is False
    assert secret not in repr(row) and "light.lamp" not in repr(row)


@pytest.mark.parametrize("element", ["", "nodot", ".", "light.", "Light.X"])
def test_invalid_id_string_is_unsupported(element: str) -> None:
    assert one(element).kind == "unsupported"


@pytest.mark.parametrize(
    "element",
    [None, 5, 1.5, True, [], ["light.lamp"], {}, {"type": 3}],
)
def test_malformed_element_is_unsupported_and_never_raises(element: Any) -> None:
    assert one(element).kind == "unsupported"


def test_unsupported_row_is_disabled_colour() -> None:
    row = one({"type": "button", "entity": "light.lamp"})
    assert row.name_color == TOKENS.disabled_text


def test_malformed_string_carries_no_config_value() -> None:
    row = one("secret-value")
    assert row.name == UNSUPPORTED_TEXT and "secret" not in row.name + row.state_text


def test_rows_over_the_bound_are_logged_without_values(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    rows_module._logged.clear()
    rows(["sensor.plain"] * 500)
    assert [r.getMessage() for r in caplog.records if "bound" in r.getMessage()]
    assert "sensor" not in caplog.text
    caplog.clear()
    rows_module._logged.clear()
    rows(["sensor.plain"] * 200)
    assert not caplog.records


def test_rows_keep_order_and_are_bounded() -> None:
    result = rows(["sensor.plain", {"type": "divider"}, "sensor.temp"])
    assert [r.kind for r in result] == ["entity", "divider", "entity"]
    assert len(rows(["sensor.plain"] * 500)) == 200


def node(card: dict[str, Any]) -> CardNode:
    config = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [card]}]}]}
    model = build_model(config, Registries.from_payloads(), {}, PolicyInputs(_Actions()))
    return model.views[0].sections[0].cards[0]


def test_entities_view() -> None:
    card = {"type": "entities", "title": "Room", "icon": "mdi:home",
            "entities": ["light.lamp", {"type": "divider"}, {"type": "weblink", "url": "x"}]}
    view = entities_view(
        node(card), NO_RECT, True, make_store(), Registries.from_payloads(), TOKENS, CTX, None,
        GLYPHS,
    )
    assert isinstance(view, EntitiesView) and view.type == ENTITIES_TYPE == "entities"
    assert (view.title, view.icon, view.icon_glyph) == ("Room", "mdi:home", chr(0xF02DC))
    assert [i.kind for i in view.items] == ["toggle", "divider", "unsupported"]
    assert view.interactive is False and view.style.background == TOKENS.card_background
    hash(view)


def test_entities_view_without_title_or_icon() -> None:
    view = entities_view(
        node({"type": "entities", "entities": []}), NO_RECT, True, make_store(),
        Registries.from_payloads(), TOKENS, CTX,
    )
    assert (view.title, view.icon, view.icon_glyph, view.items) == ("", "", "", ())


# --- heights (every constant is UNVERIFIED) ---------------------------------------------------

def test_rows_height_empty_and_title_only() -> None:
    assert rows_height("", []) == ENTITIES_PAD_TOP + ENTITIES_PAD_BOTTOM
    assert rows_height(None, ()) == ENTITIES_PAD_TOP + ENTITIES_PAD_BOTTOM
    assert rows_height("  ", ()) == ENTITIES_PAD_TOP + ENTITIES_PAD_BOTTOM
    assert rows_height("Room", []) == ENTITIES_TITLE_HEIGHT + ENTITIES_PAD_BOTTOM


def test_rows_height_mixed_kinds() -> None:
    kinds = ["entity", "toggle", "attribute", "unsupported", "divider", "section"]
    expected = (
        ENTITIES_TITLE_HEIGHT + 4 * ENTITIES_ROW_HEIGHT + ENTITIES_DIVIDER_HEIGHT
        + ENTITIES_SECTION_HEIGHT + ENTITIES_PAD_BOTTOM
    )
    assert rows_height("T", kinds) == pytest.approx(expected)
    assert rows_height("T", ["weird"]) == ENTITIES_TITLE_HEIGHT + ENTITIES_ROW_HEIGHT + 16.0


def entities_node(**fields: Any) -> CardNode:
    return node({"type": "entities", "entities": ["sensor.plain"], **fields})


def test_measured_height_wins() -> None:
    assert content_height(entities_node(), 400.0, 321.5) == 321.5
    assert content_height(entities_node(), 400.0, 0.0) == 0.0


def test_unmeasured_entities_card_falls_back() -> None:
    assert content_height(entities_node(), 400.0) == FALLBACK_HEIGHT


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, -1.0])
def test_non_finite_measurement_is_ignored(bad: float) -> None:
    assert content_height(entities_node(), 400.0, bad) == FALLBACK_HEIGHT


@pytest.mark.parametrize("entity", ["SECRET bad id", "", "nodot", "light."])
@pytest.mark.parametrize("kind", [None, "entity", "attribute"])
def test_a_map_with_an_invalid_id_is_unsupported(kind: str | None, entity: str) -> None:
    config = {"entity": entity, "attribute": "x"} | ({"type": kind} if kind else {})
    row = one(config)
    assert (row.kind, row.name, row.state_text) == ("unsupported", UNSUPPORTED_TEXT, "")


def test_groups_that_name_each_other_are_each_read_once(monkeypatch: pytest.MonkeyPatch) -> None:
    ids = [f"group.g{i}" for i in range(8)]
    store = EntityStore()
    for group in ids:
        store._set(EntityState(group, "on", {"entity_id": ids}))
    reads: list[str] = []
    real = EntityStore.get

    def counted(self: EntityStore, entity_id: str) -> EntityState | None:
        reads.append(entity_id)
        return real(self, entity_id)

    monkeypatch.setattr(EntityStore, "get", counted)
    assert rows([ids[0]], store)[0].kind == "entity"
    assert len(reads) < 30


def test_the_bound_warning_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    rows_module._logged.clear()
    rows(["sensor.plain"] * 500)
    rows(["sensor.plain"] * 500)
    assert len(caplog.records) == 1


def test_a_conditional_row_whose_conditions_are_not_a_list_stays_visible() -> None:
    # The importer cannot index it, so nothing would show the row again once it was hidden.
    assert one(cond(STATE_OFF[0], "sensor.plain")).kind == "entity"


NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def _second(info: object) -> str:
    store = make_store()
    attributes = {"brightness": 200, "effect": "None", "detail": "-0.0"}
    store._set(EntityState("light.lamp", "on", attributes, last_changed=NOW.timestamp() - 7200))
    config = {"entity": "light.lamp", "name": "Mine", "secondary_info": info}
    (row,) = build_rows([config], store, Registries.from_payloads(), TOKENS, CTX, now=NOW)
    return row.secondary


@pytest.mark.parametrize(("info", "text"), [
    ("last-changed", "2 hours ago"), ("last_changed", "2 hours ago"), ("entity-id", "light.lamp"),
    ("brightness", "78%"), (["name", "last-changed"], "Mine \u00b7 2 hours ago"), ("detail", "0.0"),
    ("not_there", "On"), ([], "On"), ("none", ""), ("", ""), (5, ""), (None, ""),
    ({"entity": "light.x"}, ""),
])
def test_secondary_info_is_a_second_line(info: object, text: str) -> None:
    assert _second(info) == text


USED = (NOW - timedelta(hours=3)).isoformat()


@pytest.mark.parametrize(("entity_id", "state", "attributes", "info", "text"), [
    ("automation.a", "on", {"last_triggered": USED}, "last-triggered", "3 hours ago"),
    ("automation.a", "on", {"last_triggered": USED}, "last_triggered", "3 hours ago"),
    ("automation.a", "on", {"last_triggered": None}, "last_triggered", "On"),
    ("scene.s", USED, {}, "state", "3 hours ago"),
    ("scene.s", "unknown", {}, "state", "Unknown"),
    ("cover.c", "open", {"current_position": 40}, "position", "40%"),
    ("cover.c", "open", {"current_tilt_position": 30}, "tilt-position", "30%"),
    ("light.off", "off", {}, "brightness", "Off"),
    ("light.off", "off", {}, "area", "Den"),
])
def test_the_older_words_and_times_of_a_second_line(
    entity_id: str, state: str, attributes: dict[str, Any], info: str, text: str
) -> None:
    store = EntityStore()
    store._set(EntityState(entity_id, state, attributes))
    registries = Registries.from_payloads(
        entities=[{"entity_id": entity_id, "platform": "x", "area_id": "den"}],
        areas=[{"area_id": "den", "name": "Den"}],
    )
    config = {"entity": entity_id, "secondary_info": info}
    (row,) = build_rows([config], store, registries, TOKENS, CTX, now=NOW)
    assert row.secondary == text


def test_an_attribute_row_has_a_second_line_too() -> None:
    store = EntityStore()
    store._set(EntityState("sensor.x", "1", {"q": 5}, last_changed=NOW.timestamp() - 7200))
    config = {
        "type": "attribute", "entity": "sensor.x", "attribute": "q",
        "secondary_info": "last-changed",
    }
    (row,) = build_rows([config], store, Registries.from_payloads(), TOKENS, CTX, now=NOW)
    assert (row.state_text, row.secondary) == ("5", "2 hours ago")


def test_a_scene_row_without_a_key_shows_when_it_was_used() -> None:
    store = EntityStore()
    store._set(EntityState("scene.s", USED, {}))
    (row,) = build_rows(["scene.s"], store, Registries.from_payloads(), TOKENS, CTX, now=NOW)
    assert row.state_text == "3 hours ago"
    assert shows_age({"entities": ["scene.s"]}) and shows_age({"entity": "scene.s"})
    assert not shows_age({"entities": ["light.s"], "title": "Scenes. Button."})


def test_an_age_in_the_second_line_follows_the_clock() -> None:
    assert shows_age({"entities": [{"entity": "light.a", "secondary_info": "last-changed"}]})
    assert not shows_age({"entities": [{"entity": "light.a", "secondary_info": "entity-id"}]})


@pytest.mark.parametrize("entity_id", ["button.b", "input_button.b", "scene.b"])
@pytest.mark.parametrize("state", ["unknown", "2026-12-23T10:11:12.123456+00:00"])
def test_a_button_row_has_its_key_and_no_raw_time(entity_id: str, state: str) -> None:
    card = {"type": "entities", "entities": [entity_id]}
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [card]}]}]}
    model = build_model(raw, Registries.from_payloads(), {}, PolicyInputs(_Actions()))
    node = model.views[0].sections[0].cards[0]
    store = make_store()

    def row() -> ItemView:
        view = entities_view(node, NO_RECT, True, store, Registries(), TOKENS, CTX)
        return view.items[0]

    store._set(EntityState(entity_id, state, {}))
    assert row().state_text == ""
    (key,) = row().controls
    assert key.label == ("Activate" if entity_id.startswith("scene") else "Press")
    store._set(EntityState(entity_id, "unavailable", {}))
    assert row().state_text and row().controls == ()


@pytest.mark.parametrize(("extra", "text"), [({}, "78%"), ({"suffix": "of all"}, "78 of all")])
def test_an_attribute_row_has_the_unit_unless_it_has_a_suffix(
    extra: dict[str, str], text: str
) -> None:
    store = EntityStore()
    store._set(EntityState("light.a", "on", {"brightness": 200}))
    config = {"type": "attribute", "entity": "light.a", "attribute": "brightness", **extra}
    (row,) = build_rows([config], store, Registries.from_payloads(), TOKENS, CTX, now=NOW)
    assert row.state_text == text
