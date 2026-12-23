"""A `for_each` card is drawn as the stack or grid of the cards it generated."""

from typing import Any

import pytest

from hapanel.engine.ha.registries import AreaEntry, EntityEntry, Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.present.foreach import drawable
from hapanel.engine.present.views import CardView, ContainerView, HeadingView, TileView
from test_presenter import _import
from test_presenter_geometry import Rig

REGISTRIES = Registries(
    entities={
        "light.a": EntityEntry("light.a", area_id="k", name="A"),
        "light.b": EntityEntry("light.b", area_id="k", name="B"),
        "light.c": EntityEntry("light.c", area_id="o", name="C"),
    },
    areas={"k": AreaEntry("k", name="Kitchen"), "o": AreaEntry("o", name="Office")},
)
ROOT = "views[0].sections[0].cards[0]"


def rig(spec: dict[str, Any], wrap: str | None = None) -> Rig:
    card: dict[str, Any] = {
        "type": "custom:decluttering-card", "template": "one", "for_each": spec}
    if wrap:
        card = {"type": wrap, "cards": [
            {"type": "heading", "heading": "Lights"}, card]}
    raw = {
        "decluttering_templates": {"one": {"card": {"type": "tile", "entity": "[[entity]]"}}},
        "views": [{"type": "sections", "max_columns": 1, "sections": [
            {"type": "grid", "cards": [card]}]}],
    }
    store = EntityStore()
    states = {i: EntityState(i, "on", {"friendly_name": i}) for i in REGISTRIES.entities}
    for state in states.values():
        store._set(state)
    model, digest = _import(raw, REGISTRIES, states)
    return Rig(model, digest, 500.0, REGISTRIES, store)


def tiles(views: tuple[CardView, ...]) -> list[TileView]:
    return [v for v in views if isinstance(v, TileView)]


@pytest.mark.parametrize("wrap", [None, "vertical-stack", "custom:vertical-stack-in-card"])
def test_every_match_is_a_tile_under_the_other(wrap: str | None) -> None:
    shown = rig({"area": "k", "domain": "light"}, wrap)
    drawn = tiles(shown.full.views)
    assert [t.state_text for t in drawn] == ["On", "On"]
    assert all(t.visible and t.rect.height == 56.0 for t in drawn)
    assert drawn[1].rect.y == drawn[0].rect.y + 56.0 + 8.0
    assert drawn[0].rect.width == drawn[1].rect.width > 300
    assert not [v for v in shown.full.views if v.type == "placeholder"]
    outer = shown.full.views[0]
    assert isinstance(outer, ContainerView)
    assert outer.rect.y + outer.rect.height >= drawn[1].rect.y + 56.0


def test_a_grid_layout_puts_them_side_by_side() -> None:
    drawn = tiles(rig({"domain": "light", "layout": "grid", "columns": 2}).full.views)
    assert drawn[0].rect.y == drawn[1].rect.y < drawn[2].rect.y
    assert drawn[1].rect.x > drawn[0].rect.x + drawn[0].rect.width


def test_groups_have_a_heading_each() -> None:
    views = rig({"domain": "light", "group_by": "area"}).full.views
    heads = [v for v in views if isinstance(v, HeadingView)]
    assert [h.heading for h in heads] == ["Kitchen", "Office"]
    drawn = tiles(views)
    assert len(drawn) == 3
    assert heads[0].rect.y < drawn[0].rect.y < drawn[1].rect.y < heads[1].rect.y < drawn[2].rect.y


def test_no_match_shows_the_message_or_nothing() -> None:
    views = rig({"area": "nowhere", "empty_message": "No lights"}).full.views
    assert [v.heading for v in views if isinstance(v, HeadingView)] == ["No lights"]
    (only,) = rig({"area": "nowhere"}).full.views
    assert isinstance(only, ContainerView) and only.child_paths == ()


def test_a_state_change_reaches_the_generated_tile() -> None:
    shown = rig({"area": "k"}, "vertical-stack")
    change = shown.store._set(EntityState("light.a", "off", {"friendly_name": "light.a"}))
    assert change is None or change
    shown.presenter.refresh_templates()
    paths = shown.presenter.index.paths_for("light.a")
    assert f"{ROOT}.cards[1].cards[0]" in paths


def test_a_model_without_for_each_keeps_its_cards() -> None:
    raw = {"views": [{"type": "sections", "sections": [
        {"type": "grid", "cards": [{"type": "tile", "entity": "light.a"}]}]}]}
    model, _digest = _import(raw, REGISTRIES, {})
    same = drawable(model)
    assert same.views[0].sections[0].cards[0] is model.views[0].sections[0].cards[0]
    assert drawable(same) == same


def test_a_heading_grows_with_its_wrapped_badges() -> None:
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": "vertical-stack", "cards": [
            {"type": "heading", "heading": "H"}, {"type": "tile", "entity": "light.a"}]}]}]}]}
    model, digest = _import(raw, REGISTRIES, {})
    shown = Rig(model, digest, 500.0, REGISTRIES, EntityStore())
    path, width = f"{ROOT}.cards[0]", shown.full.views[1].rect.width
    shown.presenter.report_height(path, width, 32.0)
    assert not shown.presenter.relayout()
    shown.presenter.report_height(path, width, 96.0)
    assert shown.presenter.relayout()
    assert shown.presenter._rects[path].height == 96.0
    shown.presenter.report_height(path, width, 32.0)
    assert shown.presenter.relayout()
    assert shown.presenter._rects[path].height == 32.0


@pytest.mark.parametrize("nested", [False, True])
def test_a_badge_with_a_cut_short_visibility_stays_in_a_nested_heading(nested: bool) -> None:
    heading: dict[str, Any] = {"type": "heading", "heading": "H", "badges": [
        {"type": "entity", "entity": "light.a", "visibility": [
            {"condition": "state", "entity": "light.c", "state": "off", "bogus": 1}]}]}
    card = {"type": "vertical-stack", "cards": [heading]} if nested else heading
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [card]}]}]}
    store = EntityStore()
    for entity_id in ("light.a", "light.c"):
        store._set(EntityState(entity_id, "on", {}))
    model, digest = _import(raw, REGISTRIES, {})
    views = Rig(model, digest, 500.0, REGISTRIES, store).full.views
    (shown,) = [v for v in views if isinstance(v, HeadingView)]
    assert len(shown.items) == 1
