"""Heading and glance card views (M3.4 part 2, pure engine)."""

import dataclasses
import logging
from dataclasses import dataclass
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import CardNode, PolicyInputs, build_model
from hapanel.engine.layout import GLANCE_MAX_ENTITIES
from hapanel.engine.present import views
from hapanel.engine.present.items import MAX_ITEMS
from hapanel.engine.present.views import (
    NO_RECT,
    GlanceView,
    HeadingView,
    diff_fields,
    glance_view,
    heading_view,
)
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.visibility import EvalContext

TOKENS = ThemeTokens()
CTX = EvalContext(viewport_width=800)
GLYPHS = {"lightbulb": 0xF0335, "home": 0xF02DC}  # synthetic


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def make_store(**overrides: str) -> EntityStore:
    store = EntityStore()
    states = {
        "light.lamp": "on",
        "light.off": "off",
        "sensor.temp": "21",
        "sensor.a": "1",
        "sensor.b": "2",
        "sensor.c": "3",
        "sensor.d": "4",
        "sensor.e": "5",
        "sensor.f": "6",
        "sensor.g": "7",
    }
    states.update(overrides)
    for entity_id, state in states.items():
        name = entity_id.split(".")[1].title()
        store._set(EntityState(entity_id, state, {"friendly_name": name}))
    return store


def node(card: dict[str, Any]) -> CardNode:
    config = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [card]}]}]}
    model = build_model(config, Registries.from_payloads(), {}, PolicyInputs(_Actions()))
    return model.views[0].sections[0].cards[0]


def heading(card: dict[str, Any], store: EntityStore | None = None) -> HeadingView:
    return heading_view(
        node({"type": "heading", **card}), NO_RECT, True, store or make_store(),
        Registries.from_payloads(), TOKENS, CTX, None, GLYPHS,
    )


def glance(card: dict[str, Any], store: EntityStore | None = None) -> GlanceView:
    return glance_view(
        node({"type": "glance", **card}), NO_RECT, True, store or make_store(),
        Registries.from_payloads(), TOKENS, None, GLYPHS,
    )


@pytest.fixture(autouse=True)
def _reset_log_once() -> None:
    views._logged.clear()


def test_heading_title_default_and_transparent_background() -> None:
    view = heading({"heading": "Living room"})
    assert (view.type, view.heading, view.heading_style) == ("heading", "Living room", "title")
    assert view.style.background == "transparent"
    assert view.style.name_color == TOKENS.primary_text
    assert view.interactive is False
    assert view.items == ()


def test_heading_subtitle() -> None:
    view = heading({"heading": "Sub", "heading_style": "subtitle"})
    assert view.heading_style == "subtitle"
    assert view.style.name_color == TOKENS.secondary_text


@pytest.mark.parametrize("style", ["other", "", 3, None])
def test_heading_unknown_style_is_title(style: object) -> None:
    assert heading({"heading": "x", "heading_style": style}).heading_style == "title"


def test_heading_without_text() -> None:
    view = heading({})
    assert view.heading == "" and view.icon == "" and view.icon_glyph == ""


def test_heading_text_is_cleaned_and_capped() -> None:
    assert heading({"heading": "a\x00b"}).heading == "a b"
    assert heading({"heading": "x" * 200}).heading == "x" * 61 + "..."


def test_heading_icon_with_and_without_glyph() -> None:
    known = heading({"heading": "x", "icon": "mdi:home"})
    assert (known.icon, known.icon_glyph) == ("mdi:home", chr(0xF02DC))
    unknown = heading({"heading": "x", "icon": "mdi:not-in-table"})
    assert (unknown.icon, unknown.icon_glyph) == ("mdi:not-in-table", "")


def test_heading_badges_draw_state_and_icon_without_name() -> None:
    view = heading({"badges": [{"type": "entity", "entity": "light.lamp"}, "sensor.temp"]})
    assert [i.state_text for i in view.items] == ["On", "21"]
    assert all(i.name == "" for i in view.items)
    assert view.items[0].icon_glyph == chr(0xF0335)


def test_heading_badge_show_flags() -> None:
    view = heading({"badges": [{"entity": "light.lamp", "show_state": False, "show_icon": False}]})
    (item,) = view.items
    assert item.state_text == "" and item.icon == "" and item.icon_glyph == ""


def test_heading_legacy_entities_follow_badges() -> None:
    view = heading({"badges": ["sensor.a"], "entities": ["sensor.b", {"entity": "sensor.c"}]})
    assert [i.state_text for i in view.items] == ["1", "2", "3"]


def test_heading_badge_visibility_state_and_state_not() -> None:
    card = {
        "badges": [
            {"entity": "light.lamp",
             "visibility": [{"condition": "state", "entity": "light.lamp", "state": "on"}]},
            {"entity": "sensor.temp",
             "visibility": [{"condition": "state", "entity": "light.off", "state_not": "off"}]},
        ]
    }
    shown = heading(card, make_store())
    assert [i.state_text for i in shown.items] == ["On"]
    flipped = heading(card, make_store(**{"light.lamp": "off", "light.off": "on"}))
    assert [i.state_text for i in flipped.items] == ["21"]


def test_heading_non_entity_badge_is_skipped_with_one_fixed_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    card = {"badges": [{"type": "custom:thing", "entity": "light.lamp"}, "sensor.a",
                       {"type": "other"}]}
    with caplog.at_level(logging.WARNING):
        view = heading(card)
        heading(card)
    assert [i.state_text for i in view.items] == ["1"]
    lines = [r.getMessage() for r in caplog.records if r.name == views.__name__]
    assert lines == ["views: heading badge of a type other than entity is not drawn; skipped"]
    assert "custom" not in caplog.text and "light.lamp" not in caplog.text


def test_heading_missing_entity_reads_unavailable() -> None:
    (item,) = heading({"badges": ["sensor.nope"]}).items
    assert item.state_text == "Unavailable"


def test_glance_default_columns() -> None:
    names = ["sensor.a", "sensor.b", "sensor.c", "sensor.d", "sensor.e", "sensor.f", "sensor.g"]
    got = [glance({"entities": names[:n]}).columns for n in (1, 4, 5, 7)]
    assert got == [1, 4, 5, 5]


def test_glance_huge_columns_are_capped() -> None:
    view = glance({"entities": ["sensor.a", "sensor.b"], "columns": 10**9})
    assert view.columns == 200


def test_glance_configured_columns() -> None:
    assert glance({"entities": ["sensor.a", "sensor.b"], "columns": 3}).columns == 3


@pytest.mark.parametrize("columns", [0, -2, True, None, "3", 2.5])
def test_glance_unusable_columns_fall_back(columns: object) -> None:
    view = glance({"entities": ["sensor.a", "sensor.b"], "columns": columns})
    assert view.columns == 2


def test_glance_no_entities_has_one_column() -> None:
    assert glance({"entities": []}).columns == 1


def test_glance_items_title_and_defaults() -> None:
    view = glance({"title": " Doors ", "entities": ["light.lamp", {"entity": "sensor.temp"}]})
    assert view.title == "Doors"
    assert [(i.name, i.state_text) for i in view.items] == [("Lamp", "On"), ("Temp", "21")]
    assert view.items[0].icon != ""


def test_glance_show_flags_off() -> None:
    view = glance({"show_name": False, "show_state": False, "show_icon": False,
                   "entities": ["light.lamp"]})
    (item,) = view.items
    assert (item.name, item.state_text, item.icon, item.icon_glyph) == ("", "", "", "")


def test_glance_no_icons() -> None:
    (item,) = glance({"show_icon": False, "entities": ["light.lamp"]}).items
    assert item.icon == "" and item.name == "Lamp" and item.state_text == "On"


def test_glance_per_entity_show_state() -> None:
    view = glance({"entities": [{"entity": "light.lamp", "show_state": False}, "sensor.temp"]})
    assert [i.state_text for i in view.items] == ["", "21"]
    off = glance({"show_state": False, "entities": [{"entity": "light.lamp", "show_state": True}]})
    assert off.items[0].state_text == ""


def test_glance_missing_entity_reads_unavailable() -> None:
    (item,) = glance({"entities": ["sensor.nope"]}).items
    assert item.state_text == "Unavailable"
    assert item.name_color == TOKENS.disabled_text


def test_glance_malformed_elements_are_skipped() -> None:
    view = glance({"entities": [3, None, ["x"], {"name": "x"}, {"entity": 4}, "sensor.a",
                                {"entity": "sensor.b"}]})
    assert [i.state_text for i in view.items] == ["1", "2"]
    assert view.columns == 2


def test_glance_entities_not_a_list() -> None:
    assert glance({"entities": "sensor.a"}).items == ()


def test_glance_entity_count_is_bounded() -> None:
    assert GLANCE_MAX_ENTITIES == MAX_ITEMS
    view = glance({"entities": ["sensor.a"] * (MAX_ITEMS + 50)})
    assert len(view.items) == MAX_ITEMS


def test_views_are_frozen_and_hashable() -> None:
    h = heading({"heading": "x", "badges": ["sensor.a"]})
    g = glance({"entities": ["sensor.a"]})
    assert hash(h) == hash(heading({"heading": "x", "badges": ["sensor.a"]}))
    assert hash(g) == hash(glance({"entities": ["sensor.a"]}))
    for view in (h, g):
        with pytest.raises(dataclasses.FrozenInstanceError):
            view.visible = False  # type: ignore[misc]


def test_one_badge_state_change_diffs_only_items() -> None:
    card = {"heading": "x", "badges": ["sensor.a", "light.lamp"]}
    before = heading(card, make_store())
    after = heading(card, make_store(**{"light.lamp": "off"}))
    assert [name for name, _ in diff_fields(before, after)] == ["items"]
    assert diff_fields(before, before) == ()


def test_glance_state_change_diffs_only_items() -> None:
    card = {"entities": ["sensor.a"]}
    changes = diff_fields(glance(card), glance(card, make_store(**{"sensor.a": "9"})))
    assert [name for name, _ in changes] == ["items"]
