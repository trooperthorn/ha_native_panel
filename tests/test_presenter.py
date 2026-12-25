"""Presenter, dependency index, card views and diffs (GUI-DESIGN.md 3.2, E1, E2)."""

import dataclasses
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.fake import Scenario, read_scenario
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityState, EntityStore
from hapanel.engine.importer.model import Dashboard, PolicyInputs
from hapanel.engine.importer.pipeline import import_dashboard
from hapanel.engine.present import presenter as presenter_module
from hapanel.engine.present.presenter import DependencyIndex, Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    NO_RECT,
    UNSUPPORTED_TYPE,
    BadgesView,
    CardDelta,
    CardTree,
    ContainerView,
    EntitiesView,
    GlanceView,
    HeadingView,
    PictureGlanceView,
    PlaceholderView,
    RadarView,
    TileView,
    WeatherView,
)
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations

SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
ALPHA = "views[0].sections[1].cards[1]"  # tile, light.fx_alpha
BETA = "views[0].sections[1].cards[2]"  # tile, light.fx_beta
BADGES = "views[0].badges"  # the view badges row
HEADING = "views[0].sections[0].cards[0]"  # heading "Now"
GLANCE = "views[0].sections[0].cards[3]"  # glance of the three temperature sensors
PLUGS = "views[0].sections[2].cards[2]"  # entities "Plugs": three switches, all off
AUTO = "views[0].sections[4].cards[1]"  # custom:auto-entities "Lights on", hidden when empty
LIGHTS = f"{AUTO}.card"  # its generated entities card
CONTAINERS = (  # the six native containers of the scenario, 15 nested tiles in all
    "views[0].sections[1].cards[4]",  # horizontal-stack, 2 tiles
    "views[0].sections[1].cards[7]",  # vertical-stack-in-card, 2 tiles
    "views[0].sections[2].cards[1]",  # grid, 2 columns, 4 tiles
    "views[0].sections[3].cards[2]",  # vertical-stack-in-card, 2 tiles
    "views[0].sections[3].cards[3]",  # vertical-stack, 3 tiles
    "views[0].sections[4].cards[6]",  # vertical-stack-in-card, 2 tiles
)
PICTURE_GLANCE = "views[0].sections[2].cards[3]"  # picture-glance, entity light.fx_alpha
TEMPERATURE = "views[0].sections[4].cards[7]"  # tile, sensor.fx_beta_temperature
TOKENS = ThemeTokens()
GLYPHS = {"lightbulb": 0xF0335, "lightbulb-off": 0xF0336, "thermometer": 0xF050F}  # synthetic


class _NoActions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def _import(
    raw: Any, registries: Registries, states: Any
) -> tuple[Dashboard, str]:
    result = import_dashboard(raw, registries, states, PolicyInputs(_NoActions()))
    assert result.model is not None
    return result.model, result.model_hash


class Rig:
    """The synthetic scenario's model and store behind a presenter that records its updates."""

    def __init__(self, codepoints: dict[str, int] | None = None) -> None:
        self.scenario: Scenario = read_scenario(SCENARIO)
        self.model, self.model_hash = _import(
            self.scenario.dashboard, self.scenario.registries, self.scenario.states
        )
        self.store = EntityStore()
        self.store.replace(self.scenario.snapshot())
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            self.store,
            self.scenario.registries,
            TOKENS,
            1920.0,
            self.updates.append,
            codepoints=codepoints,
        )
        self.presenter.on_model(self.model, self.model_hash)
        self.full = self.updates.pop()

    def view(self, path: str) -> Any:
        return next(v for v in self.full.views if v.path == path)

    def event(self, entity_id: str, **diff: Any) -> list[Change]:
        """Apply a `c` event for one entity and hand the changes to the presenter."""
        changes = self.store.apply({"c": {entity_id: {"+": diff}}})
        self.presenter.on_changes(changes)
        return changes

    def deltas(self) -> list[CardDelta]:
        return [d for update in self.updates for d in update.deltas]

    def deltas_for(self, path: str) -> list[CardDelta]:
        return [d for d in self.deltas() if d.path == path]


@pytest.fixture
def rig() -> Rig:
    return Rig()


# --- TileView goldens ---------------------------------------------------------------------------


def test_tile_golden_on(rig: Rig) -> None:
    view = rig.view(ALPHA)
    assert isinstance(view, TileView)
    assert view.fields() == {
        "rect": view.rect,
        "visible": True,
        "interactive": True,
        "background": TOKENS.card_on,
        "icon_color": TOKENS.primary_color,
        "name_color": TOKENS.primary_text,
        "state_color": TOKENS.secondary_text,
        "icon": "mdi:lightbulb",
        "icon_glyph": "",
        "name": "Light alpha",
        "state_text": "On",
        "controls": (),
        "vertical": False,
        "slot": -1,
        "has_still": False,
        "bar_level": -1.0,
        "bar_color": "",
        "bar_inline": False,
    }
    assert (view.path, view.type) == (ALPHA, "tile")


def test_tile_golden_off(rig: Rig) -> None:
    rig.event("light.fx_alpha", s="off", lu=5.0)
    (delta,) = rig.deltas_for(ALPHA)
    assert dict(delta.changes) == {
        "state_text": "Off",
        "background": TOKENS.card_background,  # off is grey only for a room (bubble button)
        "icon_color": TOKENS.state_icon,
        "name_color": TOKENS.disabled_text,
        "state_color": TOKENS.disabled_text,
        "icon": "mdi:lightbulb-off",
    }


def test_tile_golden_unavailable(rig: Rig) -> None:
    rig.event("light.fx_alpha", s="unavailable", lu=5.0)
    (delta,) = rig.deltas_for(ALPHA)
    assert dict(delta.changes) == {
        "state_text": "Unavailable",
        "background": TOKENS.card_unavailable,
        "icon_color": TOKENS.state_icon,
        "name_color": TOKENS.disabled_text,
        "state_color": TOKENS.disabled_text,
        "interactive": False,
    }


def test_tile_golden_numeric_with_unit(rig: Rig) -> None:
    view = rig.view(TEMPERATURE)
    assert isinstance(view, TileView)
    assert view.fields() == {
        "rect": view.rect,
        "visible": True,
        "interactive": True,
        "background": TOKENS.card_on,
        "icon_color": TOKENS.state_icon,  # the icon is the state colour only when on
        "name_color": TOKENS.primary_text,
        "state_color": TOKENS.secondary_text,
        "icon": "mdi:thermometer",
        "icon_glyph": "",
        "name": "fx_beta_temperature",
        "state_text": "21 C",
        "controls": (),
        "vertical": False,
        "slot": -1,
        "has_still": False,
        "bar_level": -1.0,
        "bar_color": "",
        "bar_inline": False,
    }
    assert view.rect == next(v.rect for v in rig.full.views if v.path == TEMPERATURE)


def test_tile_for_a_missing_entity_reads_unavailable_and_inert() -> None:
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": "tile", "entity": "light.nowhere", "name": "Gone", "icon": "mdi:lamp",
         "features": [{"type": "light-brightness"}]},
    ]}]}]}
    model, digest = _import(raw, Registries(), {})
    updates: list[PresenterUpdate] = []
    Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append).on_model(model, digest)
    (view,) = updates[0].views
    assert isinstance(view, TileView)
    assert (view.name, view.icon, view.controls) == ("Gone", "mdi:lamp", ())
    assert (view.state_text, view.interactive) == ("Unavailable", False)
    assert view.style.background == TOKENS.card_unavailable


def test_a_door_tile_reads_open_and_closed_and_the_delta_carries_state_text() -> None:
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": "tile", "entity": "binary_sensor.front_door"},
    ]}]}]}
    model, digest = _import(raw, Registries(), {})
    store = EntityStore()
    store.replace({"binary_sensor.front_door": {
        "s": "on", "a": {"device_class": "door"}, "lc": 1.0, "lu": 1.0, "c": "x"}})
    translations = Translations.from_resources(entity_component={
        "component.binary_sensor.entity_component.door.state.on": "Open",
        "component.binary_sensor.entity_component.door.state.off": "Closed",
    })
    updates: list[PresenterUpdate] = []
    presenter = Presenter(
        store, Registries(), TOKENS, 1000.0, updates.append, translations=translations
    )
    presenter.on_model(model, digest)
    (view,) = updates.pop().views
    assert isinstance(view, TileView)
    assert view.state_text == "Open"
    change = {"c": {"binary_sensor.front_door": {"+": {"s": "off", "lu": 2.0}}}}
    presenter.on_changes(store.apply(change))
    (delta,) = updates.pop().deltas
    assert dict(delta.changes)["state_text"] == "Closed"


def test_without_translations_the_door_tile_reads_on_and_off() -> None:
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": "tile", "entity": "binary_sensor.front_door"},
    ]}]}]}
    model, digest = _import(raw, Registries(), {})
    store = EntityStore()
    store.replace({"binary_sensor.front_door": {
        "s": "on", "a": {"device_class": "door"}, "lc": 1.0, "lu": 1.0, "c": "x"}})
    updates: list[PresenterUpdate] = []
    presenter = Presenter(store, Registries(), TOKENS, 1000.0, updates.append)
    presenter.on_model(model, digest)
    assert presenter.translations == Translations()
    assert updates[0].views[0].state_text == "On"


# --- diffs --------------------------------------------------------------------------------------


def test_one_light_change_gives_exactly_one_delta_of_six_fields(rig: Rig) -> None:
    rig.event("light.fx_beta", s="off", lu=5.0)
    assert len(rig.updates) == 1
    update = rig.updates[0]
    assert (update.tree, update.views) == (None, ())
    (delta,) = [d for d in update.deltas if d.path == BETA]
    assert LIGHTS in [d.path for d in update.deltas]  # the "Lights on" list lost its beta row
    assert [name for name, _ in delta.changes] == [
        "background", "icon_color", "name_color", "state_color", "icon", "state_text",
    ]  # fmt: skip
    # light.fx_beta is also read by bubble room buttons and stack children; none of them moved.
    assert rig.presenter.index.paths_for("light.fx_beta") > {BETA}


def test_on_to_off_sends_exactly_the_changed_fields(rig: Rig) -> None:
    rig.event("light.fx_alpha", s="off", lu=5.0)
    (delta,) = rig.deltas_for(ALPHA)
    assert dict(delta.changes) == {
        "state_text": "Off",
        "background": TOKENS.card_background,  # off is grey only for a room (bubble button)
        "icon_color": TOKENS.state_icon,
        "name_color": TOKENS.disabled_text,
        "state_color": TOKENS.disabled_text,
        "icon": "mdi:lightbulb-off",
    }


def test_on_to_unavailable_sends_exactly_the_changed_fields(rig: Rig) -> None:
    rig.event("light.fx_alpha", s="unavailable", lu=5.0)
    (delta,) = rig.deltas_for(ALPHA)
    assert dict(delta.changes) == {
        "state_text": "Unavailable",
        "background": TOKENS.card_unavailable,
        "icon_color": TOKENS.state_icon,
        "name_color": TOKENS.disabled_text,
        "state_color": TOKENS.disabled_text,
        "interactive": False,
    }


def test_a_change_between_two_other_states_sends_no_colour_fields(rig: Rig) -> None:
    rig.event("light.fx_alpha", s="playing", lu=5.0)
    rig.updates.clear()
    rig.event("light.fx_alpha", s="paused", lu=6.0)
    (delta,) = rig.deltas_for(ALPHA)
    assert dict(delta.changes) == {"state_text": "paused"}


def test_a_last_updated_only_change_gives_no_delta(rig: Rig) -> None:
    changes = rig.event("light.fx_beta", lu=9.0)
    assert [c.kind for c in changes] == [ChangeKind.CHANGED]
    assert rig.updates == []


def test_an_attribute_the_card_does_not_read_gives_no_delta(rig: Rig) -> None:
    changes = rig.event("light.fx_beta", a={"effect": "None"}, lu=9.0)
    assert changes and changes[0].changed_attribute_keys == {"effect"}
    assert rig.updates == []


def test_a_read_attribute_does_change_the_card(rig: Rig) -> None:
    rig.event("sensor.fx_beta_temperature", a={"unit_of_measurement": "K"}, lu=9.0)
    by_path = {d.path: dict(d.changes) for d in rig.deltas()}
    assert by_path[TEMPERATURE] == {"state_text": "21 K"}
    assert list(by_path[GLANCE]) == ["items"]  # the glance reads the same entity


def test_a_second_identical_change_is_silent(rig: Rig) -> None:
    rig.event("light.fx_beta", s="off", lu=5.0)
    first = len(rig.deltas())
    rig.event("light.fx_beta", s="off", lu=6.0)
    assert len(rig.deltas()) == first
    assert len(rig.deltas_for(BETA)) == 1


def test_an_unknown_entity_and_a_removal_are_handled(rig: Rig) -> None:
    rig.presenter.on_changes([Change("light.not_on_the_dashboard", ChangeKind.ADDED)])
    assert rig.updates == []
    changes = rig.store.apply({"r": ["light.fx_beta"]})
    rig.presenter.on_changes(changes)
    (delta,) = rig.deltas_for(BETA)
    assert dict(delta.changes)["state_text"] == "Unavailable"


def test_changes_before_a_model_are_ignored() -> None:
    updates: list[PresenterUpdate] = []
    presenter = Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append)
    presenter.on_changes([Change("light.x", ChangeKind.CHANGED)])
    assert updates == []


# --- full frames --------------------------------------------------------------------------------


def test_a_new_model_hash_gives_a_full_tree(rig: Rig) -> None:
    full = rig.full
    assert full.tree is not None
    assert len(full.views) == len(full.tree.paths) == 66
    assert full.tree.paths == tuple(v.path for v in full.views)
    assert full.tree.types == tuple(v.type for v in full.views)
    # The conditional's tile is drawn in its place and its parent is the wrapper.
    assert set(full.tree.parents) == {f"views[0].sections[{i}]" for i in range(6)} | {
        "views[0].sections[1].cards[8]",
        AUTO,  # the auto-entities wrapper; its generated list is drawn in its place
        "views[0]",  # the view badges row
        *CONTAINERS,  # the stacks, grids and vertical-stack-in-cards: their children's parent
    }
    assert full.deltas == ()
    assert full.model_hash == rig.model_hash
    rig.event("light.fx_beta", s="off", lu=5.0)
    rig.presenter.on_model(rig.model, "another-hash")
    again = rig.updates[-1]
    assert again.tree == full.tree
    assert again.model_hash == "another-hash"
    off = next(v for v in again.views if v.path == BETA)
    assert isinstance(off, TileView) and off.state_text == "Off"


def test_the_same_hash_again_sends_only_what_differs(rig: Rig) -> None:
    rig.presenter.on_model(rig.model, rig.model_hash)
    assert rig.updates == []
    rig.store.apply({"c": {"light.fx_beta": {"+": {"s": "off", "lu": 5.0}}}})
    rig.presenter.on_model(rig.model, rig.model_hash)
    (update,) = rig.updates
    assert update.tree is None
    assert {BETA, LIGHTS} <= {d.path for d in update.deltas}
    assert len(update.deltas) == len({d.path for d in update.deltas})


def test_rectangles_follow_the_grid_and_disabled_cards_take_none(rig: Rig) -> None:
    alpha, beta = rig.view(ALPHA), rig.view(BETA)
    assert alpha.rect.y == beta.rect.y
    assert beta.rect.x == pytest.approx(alpha.rect.x + alpha.rect.width + 2.0)
    assert alpha.visible and beta.visible
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": "tile", "entity": "light.a", "disabled": True},
    ]}]}]}
    model, digest = _import(raw, Registries(), {})
    updates: list[PresenterUpdate] = []
    Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append).on_model(model, digest)
    (view,) = updates[0].views
    assert view.visible is False and view.rect.width == 0.0


# --- placeholders -------------------------------------------------------------------------------


def test_an_unknown_type_is_a_placeholder_with_a_fixed_reason() -> None:
    hostile = "custom:<b>evil</b>\u0007"
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": hostile},
        {"type": "weather-forecast", "entity": "weather.home"},
        {"type": "custom:weatherwise-card"},
    ]}]}]}
    model, digest = _import(raw, Registries(), {})
    updates: list[PresenterUpdate] = []
    Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append).on_model(model, digest)
    unknown, native, gap = updates[0].views
    assert isinstance(unknown, PlaceholderView)
    assert (unknown.type, unknown.type_name, unknown.reason) == (
        "placeholder", UNSUPPORTED_TYPE, "unsupported type"
    )
    assert hostile not in repr(updates[0])
    assert isinstance(native, WeatherView)
    assert (native.type, native.state_text) == ("weather", "Unavailable")
    assert isinstance(gap, RadarView)
    assert gap.message == "Radar not available on this display"
    assert updates[0].tree is not None
    assert updates[0].tree.types == ("placeholder", "weather", "radar")
    assert not any(v.interactive for v in updates[0].views)


def test_an_invalid_tile_config_is_a_placeholder_and_its_reason_is_capped() -> None:
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": "tile", "entity": "light.a", "hide_state": "yes"},
    ]}]}]}
    model, digest = _import(raw, Registries(), {})
    updates: list[PresenterUpdate] = []
    Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append).on_model(model, digest)
    (view,) = updates[0].views
    assert isinstance(view, PlaceholderView)
    assert view.type == "placeholder"
    assert updates[0].tree is not None and updates[0].tree.types == ("placeholder",)
    assert view.reason.startswith("invalid config:")
    assert len(view.reason) <= 120


def test_a_placeholder_does_not_move_with_its_entity() -> None:
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": "custom:unsupported-card", "entity": "light.fx_beta"},
        {"type": "tile", "entity": "light.fx_beta"},
    ]}]}]}
    model, digest = _import(raw, Registries(), {})
    store = EntityStore()
    store._set(EntityState("light.fx_beta", "on", {"friendly_name": "Beta"}))
    updates: list[PresenterUpdate] = []
    presenter = Presenter(store, Registries(), TOKENS, 1000.0, updates.append)
    presenter.on_model(model, digest)
    placeholder, tile = updates.pop().views
    assert isinstance(placeholder, PlaceholderView)
    changes = store.apply({"c": {"light.fx_beta": {"+": {"s": "off"}}}})
    presenter.on_changes(changes)
    paths = [d.path for update in updates for d in update.deltas]
    assert placeholder.path not in paths
    assert tile.path in paths


def test_a_light_change_moves_the_picture_glance(rig: Rig) -> None:
    glance = rig.view(PICTURE_GLANCE)
    assert isinstance(glance, PictureGlanceView)
    assert glance.items[0].active is True
    rig.event("light.fx_alpha", s="off", lu=5.0)
    (delta,) = rig.deltas_for(PICTURE_GLANCE)
    assert [name for name, _value in delta.changes] == ["items"]
    assert dict(delta.changes)["items"][0].active is False


# --- the dependency index -----------------------------------------------------------------------


def test_the_index_maps_entities_to_card_paths(rig: Rig) -> None:
    index = rig.presenter.index
    assert BETA in index.paths_for("light.fx_beta")
    assert "views[0].sections[1].cards[9]" in index.paths_for("light.fx_beta")
    assert index.paths_for("light.nothing") == frozenset()
    assert "light.fx_beta" in index.entity_ids()


def test_the_index_covers_visibility_entities() -> None:
    gate = {"condition": "state", "entity": "binary_sensor.gate", "state": "on"}
    raw = {"views": [{"type": "sections", "sections": [
        {"type": "grid", "visibility": [
            {"condition": "state", "entity": "input_boolean.section_switch", "state": "on"}],
         "cards": [
            {"type": "tile", "entity": "light.a", "visibility": [gate]},
            {"type": "conditional", "conditions": [
                {"condition": "numeric_state", "entity": "sensor.level", "above": 3}],
             "card": {"type": "tile", "entity": "light.b"}},
            {"type": "tile", "entity": "light.c"},
        ]},
    ]}]}
    model, _digest = _import(raw, Registries(), {})
    index = DependencyIndex.build(model)
    first, second, third = (f"views[0].sections[0].cards[{i}]" for i in range(3))
    assert index.paths_for("binary_sensor.gate") == {first}
    assert index.paths_for("sensor.level") >= {second}
    assert index.paths_for("light.a") == {first}
    # The section's visibility entity reaches every card of the section.
    assert index.paths_for("input_boolean.section_switch") == {
        first, second, third, f"{second}.card"
    }
    # The wrapper's conditions move the drawn child too; the wrapper keeps its own entry.
    assert index.paths_for("sensor.level") == {second, f"{second}.card"}


def test_the_index_maps_sun_to_the_horizon_path_and_nothing_else() -> None:
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
        {"type": "tile", "entity": "light.a"},
        {"type": "vertical-stack", "cards": [{"type": "custom:horizon-card"}]},
        {"type": "custom:horizon-card", "moon": "yes"},
    ]}]}]}
    model, _digest = _import(raw, Registries(), {})
    index = DependencyIndex.build(model)
    assert index.paths_for("sun.sun") == {"views[0].sections[0].cards[1].cards[0]"}
    assert index.entity_ids() == {"light.a", "sun.sun"}
    refs = {r for n in model.live_nodes() for r in n.entity_refs}
    assert "sun.sun" not in refs


def test_one_bad_visibility_id_drops_only_itself() -> None:
    raw = {"views": [{"type": "sections", "sections": [
        {"type": "grid", "visibility": [
            {"condition": "state", "entity": "Bad Id!", "state": "on"},
            {"condition": "state", "entity": "input_boolean.ok", "state": "on"}],
         "cards": [{"type": "tile", "entity": "light.a"}]},
    ]}]}
    model, _digest = _import(raw, Registries(), {})
    index = DependencyIndex.build(model)
    assert index.paths_for("input_boolean.ok") == {"views[0].sections[0].cards[0]"}


def _undrawn(rig: Rig) -> list[str]:
    """The store entities no card depends on: no index path and in no live wrapper's set."""
    listed = frozenset().union(*rig.presenter._live.matched.values())
    ids = [e for e in rig.store if not rig.presenter.index.paths_for(e) and e not in listed]
    assert ids
    return ids


def test_a_flip_of_an_entity_nothing_depends_on_sends_nothing_and_hides_nothing(rig: Rig) -> None:
    for entity_id in _undrawn(rig):
        rig.event(entity_id, s="flipped", lu=9.0)
        assert rig.updates == []
        assert rig.presenter._hidden == rig.presenter._evaluate_hidden(rig.presenter._view_model)


def _unlisted_reads(presenter: Presenter, monkeypatch: pytest.MonkeyPatch) -> set[str]:
    """The ids `_evaluate_hidden` reads that neither the index nor a live wrapper lists."""
    read: set[str] = set()
    real_get, real_contains = EntityStore.get, EntityStore.__contains__

    def get(store: EntityStore, entity_id: str) -> EntityState | None:
        read.add(entity_id)
        return real_get(store, entity_id)

    def contains(store: EntityStore, entity_id: object) -> bool:
        read.add(str(entity_id))
        return real_contains(store, entity_id)

    def whole(store: EntityStore) -> Any:
        raise AssertionError("visibility read the whole store")

    monkeypatch.setattr(EntityStore, "get", get)
    monkeypatch.setattr(EntityStore, "__contains__", contains)
    monkeypatch.setattr(EntityStore, "__iter__", whole)
    monkeypatch.setattr(EntityStore, "states", whole)
    presenter._evaluate_hidden(presenter._view_model)
    monkeypatch.undo()
    listed = frozenset().union(*presenter._live.matched.values())
    assert read
    return {e for e in read if not presenter.index.paths_for(e) and e not in listed}


def test_visibility_reads_only_entities_the_index_or_a_live_wrapper_lists(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    # `on_changes` skips a batch on this ground, so a new kind of read must reach the index first.
    assert _unlisted_reads(rig.presenter, monkeypatch) == set()


def _on(entity_id: str) -> list[dict[str, Any]]:
    return [{"condition": "state", "entity": entity_id, "state": "on"}]


@pytest.mark.parametrize(
    "view",
    [
        {"sections": [{"type": "grid", "visibility": _on("input_boolean.x"), "cards": []}]},
        {"sections": [{"type": "grid", "visibility": _on("input_boolean.x")}]},
        {"sections": [{"type": "grid", "visibility": _on("input_boolean.x"),
                       "cards": [{"type": "tile", "entity": "light.a"}]}]},
        {"sections": [{"type": "grid", "cards": [{"type": "vertical-stack", "cards": [
            {"type": "tile", "entity": "light.a", "visibility": _on("input_boolean.x")}]}]}]},
        {"sections": [{"type": "grid", "cards": [
            {"type": "conditional", "conditions": _on("input_boolean.x"),
             "card": {"type": "tile", "entity": "light.a"}}]}]},
        {"badges": [{"type": "entity", "entity": "light.a",
                     "visibility": _on("input_boolean.x")}],
         "sections": [{"type": "grid", "cards": [{"type": "tile", "entity": "light.b"}]}]},
        {"sections": [{"type": "grid", "cards": [
            {"type": "tile", "entity": "light.a", "visibility": [
                {"condition": "numeric_state", "entity": "sensor.n",
                 "above": "input_number.x"}]}]}]},
    ],
    ids=["no-cards", "no-cards-key", "section", "nested", "conditional", "badge", "limit"],
)
def test_visibility_of_each_kind_reads_only_listed_entities(
    view: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    model, digest = _import({"views": [{"type": "sections", **view}]}, Registries(), {})
    presenter = Presenter(EntityStore(), Registries(), TOKENS, 1000.0, lambda update: None)
    presenter.on_model(model, digest)
    assert _unlisted_reads(presenter, monkeypatch) == set()


def test_a_section_with_no_cards_follows_its_visibility_entity() -> None:
    raw = {"views": [{"type": "sections", "sections": [
        {"type": "grid", "visibility": _on("input_boolean.x"), "cards": []},
        {"type": "grid", "cards": [{"type": "tile", "entity": "light.a"}]},
        {"type": "grid", "cards": [{"type": "tile", "entity": "light.b"}]},
    ]}]}
    model, digest = _import(raw, Registries(), {})
    store = EntityStore()
    store.replace({"input_boolean.x": {"s": "on", "a": {}, "lc": 1.0, "lu": 1.0, "c": "x"}})
    updates: list[PresenterUpdate] = []
    presenter = Presenter(store, Registries(), TOKENS, 1600.0, updates.append)
    presenter.on_model(model, digest)
    updates.clear()
    presenter.on_changes(store.apply({"c": {"input_boolean.x": {"+": {"s": "off", "lu": 2.0}}}}))
    assert presenter._hidden == {"views[0].sections[0]"}
    (update,) = updates
    assert {d.path: [name for name, _value in d.changes] for d in update.deltas} == {
        "views[0].sections[1].cards[0]": ["rect"],
        "views[0].sections[2].cards[0]": ["rect"],
    }


def test_a_batch_nothing_depends_on_does_not_evaluate_visibility(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[Any] = []
    real = rig.presenter._evaluate_hidden

    def counting(*args: Any, **kwargs: Any) -> frozenset[str]:
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(rig.presenter, "_evaluate_hidden", counting)
    rig.event(_undrawn(rig)[0], s="flipped", lu=9.0)
    assert calls == []
    rig.event("light.fx_beta", s="off", lu=10.0)
    assert len(calls) == 1


def test_a_batch_with_one_entity_a_card_reads_still_updates_that_card(rig: Rig) -> None:
    changes = rig.store.apply(
        {"c": {e: {"+": {"s": "off", "lu": 9.0}} for e in (_undrawn(rig)[0], "light.fx_beta")}}
    )
    rig.presenter.on_changes(changes)
    assert len(changes) == 2
    assert [d.path for d in rig.deltas_for(BETA)] == [BETA]


def test_a_snapshot_carries_the_views_as_last_sent(rig: Rig) -> None:
    rig.event("light.fx_alpha", s="off", lu=5.0)
    snapshot = rig.presenter.snapshot()
    assert snapshot is not None and snapshot.tree == rig.presenter.tree
    assert len(snapshot.views) == 66 and snapshot.deltas == ()
    alpha = next(v for v in snapshot.views if v.path == ALPHA)
    assert isinstance(alpha, TileView) and alpha.state_text == "Off"


def test_on_model_failure_leaves_presenter_consistent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from hapanel.engine.present import presenter as presenter_module

    real = presenter_module.tile_view
    calls: list[str] = []

    def failing(*args: Any, **kwargs: Any) -> Any:
        calls.append("x")
        if len(calls) == 3:
            raise RuntimeError("view fault")
        return real(*args, **kwargs)

    monkeypatch.setattr(presenter_module, "tile_view", failing)
    with pytest.raises(RuntimeError):
        rig.presenter.on_model(rig.model, rig.model_hash + "-new")
    monkeypatch.undo()
    snapshot = rig.presenter.snapshot()  # no KeyError: hash, tree and sent views are the old set
    assert snapshot is not None
    assert snapshot.model_hash == rig.model_hash
    assert snapshot.views == rig.full.views
    assert rig.updates == []
    rig.presenter.on_model(rig.model, rig.model_hash + "-new")  # a later model is a full update
    (update,) = rig.updates
    assert update.tree is not None and update.deltas == ()
    assert len(update.views) == len(rig.full.views)


# --- visibility (E12, M3.4) ----------------------------------------------------------------------

GATE = "binary_sensor.gate"
GATE_ON = {"condition": "state", "entity": GATE, "state": "on"}


class VisRig:
    """Three tiles in one section; the first shows only while the gate is on."""

    def __init__(
        self,
        conditions: list[Any] | None = None,
        user_id: str | None = None,
        gate: str = "on",
    ) -> None:
        raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [{"type": "grid",
            "cards": [
                {"type": "tile", "entity": "light.a",
                 "visibility": conditions if conditions is not None else [GATE_ON]},
                {"type": "tile", "entity": "light.b"},
                {"type": "tile", "entity": "light.c"},
            ]}]}]}
        self.model, self.model_hash = _import(raw, Registries(), {})
        self.store = EntityStore()
        self.store.replace({GATE: {"s": gate, "a": {}, "lc": 1.0, "lu": 1.0, "c": "x"}})
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            self.store, Registries(), TOKENS, 1000.0, self.updates.append, user_id=user_id
        )
        self.presenter.on_model(self.model, self.model_hash)
        self.full = self.updates.pop()
        self.a, self.b, self.c = (f"views[0].sections[0].cards[{i}]" for i in range(3))

    def view(self, path: str) -> Any:
        return next(v for v in self.full.views if v.path == path)

    def gate(self, state: str) -> list[Change]:
        changes = self.store.apply({"c": {GATE: {"+": {"s": state, "lu": 2.0}}}})
        self.presenter.on_changes(changes)
        return changes

    def deltas(self) -> dict[str, dict[str, Any]]:
        return {d.path: dict(d.changes) for u in self.updates for d in u.deltas}


def test_a_tile_hides_and_shows_on_a_state_change() -> None:
    rig = VisRig()
    old = {p: rig.view(p).rect for p in (rig.a, rig.b, rig.c)}
    assert all(rig.view(p).visible for p in (rig.a, rig.b, rig.c))
    rig.gate("off")
    assert len(rig.updates) == 1  # one update carries the affected and the moved cards
    assert rig.deltas() == {
        rig.a: {"visible": False, "rect": NO_RECT},
        rig.b: {"rect": old[rig.a]},
        rig.c: {"rect": old[rig.b]},
    }
    rig.updates.clear()
    rig.gate("on")
    assert rig.deltas() == {
        rig.a: {"visible": True, "rect": old[rig.a]},
        rig.b: {"rect": old[rig.b]},
        rig.c: {"rect": old[rig.c]},
    }


def test_a_change_that_does_not_flip_visibility_sends_no_rect_delta() -> None:
    rig = VisRig([{"condition": "state", "entity": GATE, "state_not": "off"}])
    rig.gate("open")  # still not off
    assert rig.updates == []
    rig.gate("off")
    assert rig.deltas()[rig.a]["visible"] is False
    rig.updates.clear()
    rig.gate("closed")  # flips back
    assert rig.deltas()[rig.a]["visible"] is True
    rig.updates.clear()
    rig.gate("on")
    assert rig.updates == []


def test_a_change_to_an_unrelated_entity_evaluates_nothing_new() -> None:
    rig = VisRig()
    rig.store.apply({"a": {"light.a": {"s": "on", "a": {}, "lc": 1.0, "lu": 1.0, "c": "x"}}})
    rig.presenter.on_changes([Change("light.a", ChangeKind.ADDED)])
    assert all("rect" not in changes for changes in rig.deltas().values())


def test_the_same_hash_again_picks_up_a_flip_missed_while_disconnected() -> None:
    rig = VisRig()
    old = rig.view(rig.a).rect
    rig.store.apply({"c": {GATE: {"+": {"s": "off", "lu": 2.0}}}})  # no on_changes call
    rig.presenter.on_model(rig.model, rig.model_hash)
    (update,) = rig.updates
    assert update.tree is None
    assert rig.deltas() == {
        rig.a: {"visible": False, "rect": NO_RECT},
        rig.b: {"rect": old},
        rig.c: {"rect": rig.view(rig.b).rect},
    }


def test_an_unsupported_kind_stays_visible() -> None:
    rig = VisRig([{"condition": "time", "after": "08:00"}])
    assert rig.view(rig.a).visible and rig.view(rig.a).rect != NO_RECT
    rig = VisRig([{"condition": "and", "conditions": [GATE_ON, {"condition": "time"}]}], gate="off")
    assert rig.view(rig.a).visible


def test_a_condition_cut_short_by_the_importer_stays_visible() -> None:
    deep: dict[str, Any] = {"condition": "state", "entity": GATE, "state": "on"}
    for _ in range(5):
        deep = {"condition": "and", "conditions": [deep]}
    rig = VisRig([deep], gate="off")
    assert rig.model.side_table
    assert rig.view(rig.a).visible


def test_a_user_condition_with_and_without_an_id() -> None:
    users = [{"condition": "user", "users": ["u-1", "u-2"]}]
    assert VisRig(users).view("views[0].sections[0].cards[0]").visible is False
    assert VisRig(users, user_id="u-2").view("views[0].sections[0].cards[0]").visible is True
    assert VisRig(users, user_id="u-9").view("views[0].sections[0].cards[0]").visible is False


def test_a_raise_leaves_the_state_intact(monkeypatch: pytest.MonkeyPatch) -> None:
    from hapanel.engine.present import presenter as presenter_module

    rig = VisRig()
    real = presenter_module.tile_view
    armed = [True]

    def failing(*args: Any, **kwargs: Any) -> Any:
        if armed[0]:
            armed[0] = False
            raise RuntimeError("view fault")
        return real(*args, **kwargs)

    monkeypatch.setattr(presenter_module, "tile_view", failing)
    changes = rig.store.apply({"c": {GATE: {"+": {"s": "off", "lu": 2.0}}}})
    with pytest.raises(RuntimeError):
        rig.presenter.on_changes(changes)
    assert rig.updates == []
    snapshot = rig.presenter.snapshot()
    assert snapshot is not None and snapshot.views == rig.full.views
    rig.presenter.on_changes(changes)  # the old set was restored, so the flip is found again
    assert rig.deltas()[rig.a] == {"visible": False, "rect": NO_RECT}


def test_the_tile_glyph_comes_from_the_codepoint_table_and_follows_the_icon() -> None:
    rig = Rig(GLYPHS)
    view = rig.view(ALPHA)
    assert isinstance(view, TileView)
    assert (view.icon, view.icon_glyph) == ("mdi:lightbulb", chr(0xF0335))
    rig.event("light.fx_alpha", s="off", lu=5.0)
    (delta,) = rig.deltas_for(ALPHA)
    changes = dict(delta.changes)
    assert changes["icon"] == "mdi:lightbulb-off"
    assert changes["icon_glyph"] == chr(0xF0336)


def test_an_empty_codepoint_table_gives_an_empty_glyph_and_a_name_missing_from_it_too() -> None:
    assert Rig().view(ALPHA).icon_glyph == ""
    assert Rig({"thermometer": 0xF050F}).view(ALPHA).icon_glyph == ""


# --- a conditional card draws its child (M3.4 part 2) ---------------------------------------------

DOOR = "binary_sensor.fx_alpha_door"
DOOR_WRAPPER = "views[0].sections[1].cards[8]"
DOOR_CHILD = DOOR_WRAPPER + ".card"
LEVEL = "sensor.level"
LEVEL_ABOVE_3 = {"condition": "numeric_state", "entity": LEVEL, "above": 3}


def _entity(state: str) -> dict[str, Any]:
    return {"s": state, "a": {}, "lc": 1.0, "lu": 1.0, "c": "x"}


class CondRig:
    """One section, max_columns 1: tile a, a conditional around `child`, tile c."""

    def __init__(
        self,
        conditions: list[Any] | None = None,
        child: dict[str, Any] | None = None,
        wrapper: dict[str, Any] | None = None,
        level: str = "5",
    ) -> None:
        card: dict[str, Any] = {
            "type": "conditional",
            "conditions": conditions if conditions is not None else [LEVEL_ABOVE_3],
            "card": child if child is not None else {"type": "tile", "entity": "light.b"},
            **(wrapper or {}),
        }
        raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [{"type": "grid",
            "cards": [{"type": "tile", "entity": "light.a"}, card,
                      {"type": "tile", "entity": "light.c"}]}]}]}
        self.model, self.model_hash = _import(raw, Registries(), {})
        self.store = EntityStore()
        self.store.replace({LEVEL: _entity(level)})
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(self.store, Registries(), TOKENS, 1000.0, self.updates.append)
        self.presenter.on_model(self.model, self.model_hash)
        self.full = self.updates.pop()
        self.a, self.wrapper, self.c = (f"views[0].sections[0].cards[{i}]" for i in range(3))
        self.child = self.wrapper + ".card"

    def view(self, path: str) -> Any:
        return next(v for v in self.full.views if v.path == path)

    def level(self, state: str) -> None:
        changes = self.store.apply({"c": {LEVEL: {"+": {"s": state, "lu": 2.0}}}})
        self.presenter.on_changes(changes)

    def deltas(self) -> dict[str, dict[str, Any]]:
        return {d.path: dict(d.changes) for u in self.updates for d in u.deltas}


def test_a_conditional_gives_its_tile_child_a_view_and_the_wrapper_none() -> None:
    rig = CondRig()
    assert rig.full.tree is not None
    assert rig.full.tree.paths == (rig.a, rig.child, rig.c)
    assert rig.full.tree.types == ("tile", "tile", "tile")
    assert rig.full.tree.parents[1] == rig.wrapper
    assert all(v.path != rig.wrapper for v in rig.full.views)
    child = rig.view(rig.child)
    assert isinstance(child, TileView) and child.visible and child.rect != NO_RECT
    assert rig.presenter.snapshot() is not None


def test_a_true_condition_shows_the_child_and_a_false_one_hides_it() -> None:
    assert CondRig(level="5").view(CondRig().child).visible is True
    false = CondRig(level="1")
    child = false.view(false.child)
    assert child.visible is False and child.rect == NO_RECT


def test_a_conditional_flips_on_a_state_change() -> None:
    rig = CondRig(level="1")
    rig.level("9")
    deltas = rig.deltas()
    assert deltas[rig.child]["visible"] is True and deltas[rig.child]["rect"] != NO_RECT
    assert rig.c in deltas  # the card after it moved down
    rig.updates.clear()
    rig.level("2")
    assert rig.deltas()[rig.child] == {"visible": False, "rect": NO_RECT}


def test_a_flip_missed_while_disconnected_is_found_by_the_same_hash() -> None:
    rig = CondRig(level="1")
    rig.store.apply({"c": {LEVEL: {"+": {"s": "9", "lu": 2.0}}}})  # no on_changes call
    rig.presenter.on_model(rig.model, rig.model_hash)
    (update,) = rig.updates
    assert update.tree is None
    assert rig.deltas()[rig.child]["visible"] is True


def test_a_state_condition_and_a_numeric_state_condition() -> None:
    state = [{"condition": "state", "entity": LEVEL, "state": "on"}]
    assert CondRig(state, level="on").view(CondRig().child).visible is True
    assert CondRig(state, level="off").view(CondRig().child).visible is False
    assert CondRig([LEVEL_ABOVE_3], level="3").view(CondRig().child).visible is False
    assert CondRig([{**LEVEL_ABOVE_3, "above": 2, "below": 4}], level="3").view(
        CondRig().child
    ).visible is True


def test_a_conditional_inside_a_conditional_needs_both() -> None:
    inner = {"type": "conditional",
             "conditions": [{"condition": "state", "entity": GATE, "state": "on"}],
             "card": {"type": "tile", "entity": "light.b"}}
    rig = CondRig(child=inner)
    deep = rig.child + ".card"
    assert rig.full.tree is not None and rig.full.tree.paths == (rig.a, deep, rig.c)
    assert rig.full.tree.parents[1] == rig.child
    assert rig.view(deep).visible is False  # the gate has no state: unknown, not "on"
    rig.store.apply({"a": {GATE: _entity("on")}})
    rig.presenter.on_changes([Change(GATE, ChangeKind.ADDED)])
    assert rig.deltas()[deep]["visible"] is True
    rig.updates.clear()
    rig.level("1")  # the outer condition fails
    assert rig.deltas()[deep] == {"visible": False, "rect": NO_RECT}
    assert rig.presenter.index.paths_for(GATE) >= {deep}
    assert rig.presenter.index.paths_for(LEVEL) >= {deep}


def test_the_childs_own_visibility_and_disabled_also_hide_it() -> None:
    own = {"type": "tile", "entity": "light.b",
           "visibility": [{"condition": "state", "entity": GATE, "state": "on"}]}
    rig = CondRig(child=own)
    assert rig.view(rig.child).visible is False
    rig.store.apply({"a": {GATE: _entity("on")}})
    rig.presenter.on_changes([Change(GATE, ChangeKind.ADDED)])
    assert rig.deltas()[rig.child]["visible"] is True
    off = CondRig(child={"type": "tile", "entity": "light.b", "disabled": True})
    assert off.view(off.child).visible is False and off.view(off.child).rect == NO_RECT
    closed = CondRig(level="1")  # a false condition: the same gap
    assert off.view(off.c).rect == closed.view(closed.c).rect


def test_the_wrappers_own_visibility_hides_the_child() -> None:
    gate = [{"condition": "state", "entity": GATE, "state": "on"}]
    rig = CondRig(wrapper={"visibility": gate})
    assert rig.view(rig.child).visible is False
    assert rig.presenter.index.paths_for(GATE) >= {rig.child}


def test_a_placeholder_conditional_draws_its_own_placeholder() -> None:
    rig = CondRig(conditions=[{"condition": "weird"}])  # unknown condition kind
    assert rig.full.tree is not None
    assert rig.full.tree.paths == (rig.a, rig.wrapper, rig.c)
    view = rig.view(rig.wrapper)
    assert isinstance(view, PlaceholderView) and view.visible
    assert all(v.path != rig.child for v in rig.full.views)


def test_a_condition_with_a_bad_entity_keeps_the_child_visible() -> None:
    bad = [{"condition": "state", "entity": "Bad Id!", "state": "on"}]
    rig = CondRig(conditions=bad)
    assert rig.model.side_table
    assert rig.view(rig.child).visible is True


def test_the_synthetic_conditional_resolves_to_its_tile_and_follows_the_door(rig: Rig) -> None:
    assert all(v.path != DOOR_WRAPPER for v in rig.full.views)
    child = rig.view(DOOR_CHILD)
    assert isinstance(child, TileView) and child.visible is False  # the door is off
    assert DOOR_CHILD in rig.presenter.index.paths_for(DOOR)
    assert DOOR_WRAPPER in rig.presenter.index.paths_for(DOOR)
    rig.event(DOOR, s="on", lu=5.0)
    assert rig.deltas() and dict(next(d for d in rig.deltas() if d.path == DOOR_CHILD).changes)[
        "visible"
    ] is True


def test_a_raise_while_a_conditional_flips_restores_the_hidden_set_and_rectangles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from hapanel.engine.present import presenter as presenter_module

    rig = CondRig(level="1")
    real = presenter_module.tile_view
    armed = [True]

    def failing(*args: Any, **kwargs: Any) -> Any:
        if armed[0]:
            armed[0] = False
            raise RuntimeError("view fault")
        return real(*args, **kwargs)

    monkeypatch.setattr(presenter_module, "tile_view", failing)
    hidden, rects = rig.presenter._hidden, rig.presenter._rects
    with pytest.raises(RuntimeError):
        rig.level("9")
    assert rig.updates == []
    assert rig.presenter._hidden == hidden and rig.presenter._rects == rects
    rig.level("9")  # the old set was restored, so the next batch, even an empty one, finds the flip
    assert rig.deltas()[rig.child]["visible"] is True


def test_a_childs_own_visibility_with_a_bad_entity_keeps_it_visible() -> None:
    bad = {"type": "tile", "entity": "light.b",
           "visibility": [{"condition": "state", "entity": "Bad Id!", "state": "on"}]}
    rig = CondRig(child=bad)
    assert rig.model.side_table
    assert rig.view(rig.child).visible is True


def test_a_conditional_with_no_child_stays_its_own_placeholder() -> None:
    rig = CondRig(wrapper={"card": None})
    assert rig.full.tree is not None
    assert rig.full.tree.paths == (rig.a, rig.wrapper, rig.c)
    assert isinstance(rig.view(rig.wrapper), PlaceholderView)


def _nested(depth: int) -> dict[str, Any]:
    card: dict[str, Any] = {"type": "tile", "entity": "light.b"}
    for _ in range(depth):
        card = {"type": "conditional", "conditions": [LEVEL_ABOVE_3], "card": card}
    return card


def test_a_chain_of_wrappers_is_followed_to_the_bound_and_no_further() -> None:
    from hapanel.engine.present.presenter import MAX_CONDITIONAL_DEPTH

    ok = CondRig(child=_nested(MAX_CONDITIONAL_DEPTH - 1))  # the section card plus the chain
    assert ok.full.tree is not None and ok.full.tree.types[1] == "tile"
    assert ok.full.tree.paths[1] == ok.wrapper + ".card" * MAX_CONDITIONAL_DEPTH
    deep = CondRig(child=_nested(MAX_CONDITIONAL_DEPTH))
    assert deep.full.tree is not None
    assert deep.full.tree.types[1] != "tile"
    assert deep.full.tree.paths[1] == deep.wrapper + ".card" * MAX_CONDITIONAL_DEPTH
    assert isinstance(deep.view(deep.full.tree.paths[1]), PlaceholderView)


# --- heading and glance views (M3.4 part 2) --------------------------------------------------


def test_heading_and_glance_views_in_the_synthetic_scenario(rig: Rig) -> None:
    heading, glance = rig.view(HEADING), rig.view(GLANCE)
    assert isinstance(heading, HeadingView) and isinstance(glance, GlanceView)
    assert (heading.type, heading.heading, heading.items) == ("heading", "Now", ())
    assert (glance.type, glance.columns, len(glance.items)) == ("glance", 3, 3)
    assert rig.full.tree is not None
    types = dict(zip(rig.full.tree.paths, rig.full.tree.types, strict=True))
    assert (types[HEADING], types[GLANCE]) == ("heading", "glance")
    assert heading.visible and glance.visible and glance.rect != NO_RECT


def test_a_glance_state_change_gives_exactly_one_delta_with_only_items(rig: Rig) -> None:
    rig.event("sensor.fx_alpha_temperature", s="30", lu=9.0)
    by_path = {d.path: dict(d.changes) for d in rig.deltas()}
    assert list(by_path[GLANCE]) == ["items"]
    assert len([d for d in rig.deltas() if d.path == GLANCE]) == 1
    new = by_path[GLANCE]["items"]
    assert [i.state_text for i in new][0].startswith("30")
    assert [i.state_text for i in new][1:] == [i.state_text for i in rig.view(GLANCE).items][1:]


def test_an_unread_attribute_gives_the_glance_no_delta(rig: Rig) -> None:
    rig.event("sensor.fx_alpha_temperature", a={"unread_thing": 1}, lu=9.0)
    assert [d for d in rig.deltas() if d.path == GLANCE] == []


# --- entities view (M3.4 part 2) ---------------------------------------------------------------


def test_the_plugs_card_golden(rig: Rig) -> None:
    view = rig.view(PLUGS)
    assert isinstance(view, EntitiesView)
    assert (view.path, view.type, view.title, view.icon) == (PLUGS, "entities", "Plugs", "")
    assert view.visible and not view.interactive and view.rect.height == 208.8
    assert view.style.background == TOKENS.card_background
    assert [(i.kind, i.name, i.state_text, i.active) for i in view.items] == [
        ("toggle", "fx_alpha_plug", "Off", False),
        ("toggle", "fx_beta_plug", "Off", False),
        ("toggle", "fx_gamma_plug", "Off", False),
    ]
    assert all(i.icon_color == TOKENS.state_icon for i in view.items)  # D40: off is never red
    assert rig.full.tree is not None
    types = dict(zip(rig.full.tree.paths, rig.full.tree.types, strict=True))
    assert types[PLUGS] == "entities"


def test_one_switch_change_gives_the_plugs_card_one_delta_with_only_items(rig: Rig) -> None:
    rig.event("switch.fx_beta_plug", s="on", lu=9.0)
    (delta,) = rig.deltas_for(PLUGS)
    assert [name for name, _ in delta.changes] == ["items"]
    items = dict(delta.changes)["items"]
    assert [i.active for i in items] == [False, True, False]
    assert items[1].state_text == "On"


def test_an_unread_attribute_gives_the_plugs_card_no_delta(rig: Rig) -> None:
    rig.event("switch.fx_beta_plug", a={"unread_thing": 1}, lu=9.0)
    assert rig.deltas_for(PLUGS) == []


class BadgeRig:
    """One heading with two entity badges, one of them only visible while a switch is on."""

    def __init__(self, card: dict[str, Any] | None = None) -> None:
        heading = card if card is not None else {
            "type": "heading",
            "heading": "Room",
            "badges": [
                {"type": "entity", "entity": "sensor.t"},
                {"type": "entity", "entity": "light.b", "visibility": [
                    {"condition": "state", "entity": "light.gate", "state": "on"}]},
            ],
        }
        raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
            {"type": "grid", "cards": [heading]}]}]}
        self.model, self.model_hash = _import(raw, Registries(), {})
        self.store = EntityStore()
        self.store.replace({"sensor.t": _entity("20"), "light.b": _entity("on"),
                            "light.gate": _entity("off")})
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(self.store, Registries(), TOKENS, 1000.0, self.updates.append)
        self.presenter.on_model(self.model, self.model_hash)
        self.full = self.updates.pop()
        self.path = "views[0].sections[0].cards[0]"

    def event(self, entity_id: str, **diff: Any) -> None:
        self.presenter.on_changes(self.store.apply({"c": {entity_id: {"+": diff}}}))

    def deltas(self) -> list[CardDelta]:
        return [d for u in self.updates for d in u.deltas]


def test_a_badge_state_change_gives_exactly_one_delta_with_only_items() -> None:
    rig = BadgeRig()
    assert len(rig.full.views[0].items) == 1  # the gated badge is hidden
    rig.event("sensor.t", s="25", lu=2.0)
    (delta,) = rig.deltas()
    assert [name for name, _ in delta.changes] == ["items"]
    assert delta.changes[0][1][0].state_text.startswith("25")


def test_a_badge_visibility_flip_changes_only_items() -> None:
    rig = BadgeRig()
    rig.event("light.gate", s="on", lu=2.0)
    (delta,) = rig.deltas()
    assert [name for name, _ in delta.changes] == ["items"]
    assert len(delta.changes[0][1]) == 2


def test_a_badge_condition_cut_short_by_the_importer_keeps_the_badge_visible() -> None:
    # An unknown key inside the badge's own visibility is dropped by the importer; the gate is off,
    # yet the badge stays drawn because its condition cannot be evaluated.
    rig = BadgeRig({"type": "heading", "heading": "Room", "badges": [
        {"type": "entity", "entity": "sensor.t"},
        {"type": "entity", "entity": "light.b", "visibility": [
            {"condition": "not", "conditions": [
                {"condition": "state", "entity": "light.gate", "state": "off", "bogus": 1}]}]},
    ]})
    assert rig.model.side_table
    assert len(rig.full.views[0].items) == 2


def test_an_unread_attribute_gives_a_badge_no_delta() -> None:
    rig = BadgeRig()
    rig.event("sensor.t", a={"other": 1}, lu=2.0)
    assert rig.deltas() == []


@pytest.mark.parametrize("kind", ["heading", "glance"])
def test_an_invalid_heading_or_glance_is_still_a_placeholder(kind: str) -> None:
    field = "heading" if kind == "heading" else "title"
    rig = BadgeRig({"type": kind, field: 5})
    (view,) = rig.full.views
    assert isinstance(view, PlaceholderView) and view.type == "placeholder"
    assert rig.full.tree is not None and rig.full.tree.types == ("placeholder",)


# --- view badges (M3.4 part 2) ---------------------------------------------------------------


def test_the_four_synthetic_badges_come_in_config_order_with_the_default_flags(rig: Rig) -> None:
    row = rig.view(BADGES)
    assert isinstance(row, BadgesView)
    assert (row.type, row.interactive, row.visible) == ("badges", False, True)
    assert row.style.background == "transparent"
    assert [i.name for i in row.items] == ["", "", "", ""]  # show_name defaults to false
    assert row.items[0].state_text == "20 C"  # show_state defaults to true
    assert row.items[3].state_text == "On"
    assert all(i.icon for i in row.items)  # show_icon defaults to true
    assert [i.active for i in row.items] == [True, False, True, True]
    assert rig.full.tree is not None
    types = dict(zip(rig.full.tree.paths, rig.full.tree.types, strict=True))
    parents = dict(zip(rig.full.tree.paths, rig.full.tree.parents, strict=True))
    assert rig.full.tree.paths[0] == BADGES
    assert (types[BADGES], parents[BADGES]) == ("badges", "views[0]")


def test_the_row_depends_on_every_badge_entity(rig: Rig) -> None:
    for entity in (
        "sensor.fx_alpha_temperature",
        "binary_sensor.fx_alpha_door",
        "input_select.console_state",
        "light.fx_alpha",
    ):
        assert BADGES in rig.presenter.index.paths_for(entity)


def test_one_badge_state_change_gives_one_delta_on_the_row_path(rig: Rig) -> None:
    rig.event("sensor.fx_alpha_temperature", s="30", lu=9.0)
    (delta,) = rig.deltas_for(BADGES)
    assert [name for name, _ in delta.changes] == ["items"]
    items = delta.changes[0][1]
    assert items[0].state_text.startswith("30")
    assert items[1:] == rig.view(BADGES).items[1:]


class BadgesRig:
    """A view with the given badges above one tile section, and a presenter on a 1000 px width."""

    def __init__(self, badges: list[Any], viewport: float = 1000.0) -> None:
        raw = {"views": [{"type": "sections", "max_columns": 1, "badges": badges, "sections": [
            {"type": "grid", "cards": [{"type": "tile", "entity": "light.z"}]}]}]}
        self.model, self.model_hash = _import(raw, Registries(), {})
        self.store = EntityStore()
        self.store.replace({"sensor.t": _entity("20"), "light.b": _entity("on"),
                            "light.gate": _entity("off"), "light.z": _entity("on")})
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            self.store, Registries(), TOKENS, viewport, self.updates.append
        )
        self.presenter.on_model(self.model, self.model_hash)
        self.full = self.updates.pop()
        self.row = "views[0].badges"
        self.tile = "views[0].sections[0].cards[0]"

    def view(self, path: str) -> Any:
        return next(v for v in self.full.views if v.path == path)

    def event(self, entity_id: str, **diff: Any) -> None:
        self.updates.clear()
        self.presenter.on_changes(self.store.apply({"c": {entity_id: {"+": diff}}}))

    def deltas(self) -> list[CardDelta]:
        return [d for u in self.updates for d in u.deltas]


def test_show_icon_false_and_show_name_true_are_honoured() -> None:
    rig = BadgesRig([
        {"type": "entity", "entity": "sensor.t", "show_icon": False},
        {"type": "entity", "entity": "light.b", "show_name": True, "name": "Lamp"},
        {"type": "entity", "entity": "light.z", "show_state": False},
    ])
    first, second, third = rig.view(rig.row).items
    assert (first.icon, first.icon_glyph, first.state_text) == ("", "", "20")
    assert (second.name, second.state_text, bool(second.icon)) == ("Lamp", "On", True)
    assert (third.state_text, bool(third.icon)) == ("", True)


def test_a_string_badge_is_an_entity_badge() -> None:
    rig = BadgesRig(["sensor.t"])
    assert [i.state_text for i in rig.view(rig.row).items] == ["20"]


def test_a_hidden_badge_is_not_drawn_and_a_flip_changes_only_items() -> None:
    rig = BadgesRig([
        {"type": "entity", "entity": "sensor.t"},
        {"type": "entity", "entity": "light.b", "visibility": [
            {"condition": "state", "entity": "light.gate", "state": "on"}]},
    ])
    assert len(rig.view(rig.row).items) == 1
    assert rig.presenter.index.paths_for("light.gate") >= {rig.row}
    rig.event("light.gate", s="on", lu=2.0)
    (delta,) = rig.deltas()
    assert (delta.path, [n for n, _ in delta.changes]) == (rig.row, ["items"])
    assert len(delta.changes[0][1]) == 2


def test_a_placeholder_badge_is_skipped_with_one_fixed_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from hapanel.engine.present import views

    views._logged.clear()
    caplog.set_level("WARNING", logger="hapanel.engine.present.views")
    rig = BadgesRig([
        {"type": "entity", "entity": "sensor.t"},
        {"type": "mushroom-entity", "entity": "light.b"},
        {"type": "entity", "entity": "light.z", "icon": 5},
    ])
    assert [i.state_text for i in rig.view(rig.row).items] == ["20"]
    rig.presenter.on_model(rig.model, "another-hash")
    lines = [r.getMessage() for r in caplog.records if "view badge" in r.getMessage()]
    assert lines == ["views: view badge that is not an entity badge is not drawn; skipped"]
    assert "light.b" not in caplog.text and "mushroom" not in caplog.text


def test_a_badge_condition_cut_short_by_the_importer_keeps_the_badge_visible_in_the_row() -> None:
    rig = BadgesRig([
        {"type": "entity", "entity": "light.b", "visibility": [
            {"condition": "not", "conditions": [
                {"condition": "state", "entity": "light.gate", "state": "off", "bogus": 1}]}]},
    ])
    assert rig.model.side_table
    assert len(rig.view(rig.row).items) == 1
    assert rig.view(rig.row).rect.height > 0


def test_a_view_without_badges_has_no_row() -> None:
    rig = BadgesRig([])
    assert rig.full.tree is not None
    assert rig.row not in rig.full.tree.paths


# --- auto-entities: the generated child follows the state (M3.4 part 2) -------------------------

LIGHTS_NEXT = "views[0].sections[4].cards[2]"  # the card after "Lights on", in the same column
LIGHT_IDS = ("alpha", "beta", "delta", "epsilon", "gamma")  # name order, all on at the start


def _names(rig: Rig, path: str = LIGHTS) -> list[str]:
    view = rig.presenter.snapshot()
    assert view is not None
    card = next(v for v in view.views if v.path == path)
    assert isinstance(card, EntitiesView)
    return [row.name for row in card.items]


def _no_new_tree(rig: Rig) -> None:
    assert rig.updates
    assert all(update.tree is None and update.views == () for update in rig.updates)


def test_the_lights_on_card_is_drawn_in_place_of_its_wrapper(rig: Rig) -> None:
    assert AUTO not in [v.path for v in rig.full.views]  # the wrapper has no view of its own
    view = rig.view(LIGHTS)
    assert isinstance(view, EntitiesView)
    assert view.title == "Lights on"
    assert view.visible and view.rect.height > 0
    assert [row.name for row in view.items] == [f"Light {n}" for n in LIGHT_IDS]  # sorted by name
    assert rig.full.tree is not None
    index = rig.full.tree.paths.index(LIGHTS)
    assert rig.full.tree.types[index] == "entities"
    assert rig.full.tree.parents[index] == AUTO


def test_a_light_turning_off_removes_its_row_and_on_adds_it_in_sort_order(rig: Rig) -> None:
    before = rig.view(LIGHTS).rect
    rig.event("light.fx_beta", s="off", lu=5.0)
    assert len(rig.updates) == 1  # one update for the whole change
    assert _names(rig) == [f"Light {n}" for n in LIGHT_IDS if n != "beta"]
    shrunk = next(d for d in rig.deltas_for(LIGHTS))
    assert [name for name, _ in shrunk.changes] == ["rect", "items"]
    assert dict(shrunk.changes)["rect"].height < before.height
    rig.updates.clear()
    rig.event("light.fx_beta", s="on", lu=6.0)
    assert len(rig.updates) == 1
    assert _names(rig) == [f"Light {n}" for n in LIGHT_IDS]  # back between alpha and delta
    assert dict(rig.deltas_for(LIGHTS)[0].changes)["rect"] == before
    _no_new_tree(rig)


def test_the_last_light_off_hides_the_card_and_the_next_one_brings_it_back(rig: Rig) -> None:
    shown = rig.view(LIGHTS).rect
    for index, name in enumerate(LIGHT_IDS):
        rig.event(f"light.fx_{name}", s="off", lu=5.0 + index)
    last = rig.deltas_for(LIGHTS)[-1]
    assert dict(last.changes)["visible"] is False  # the last light off
    assert dict(last.changes)["rect"] == NO_RECT
    assert _names(rig) == []
    # The gap closed: the card after it takes the cell the list had.
    nxt = [d for d in rig.deltas_for(LIGHTS_NEXT) if "rect" in dict(d.changes)][-1]
    assert dict(nxt.changes)["rect"].y == shown.y
    rig.updates.clear()
    rig.event("light.fx_gamma", s="on", lu=20.0)
    assert len(rig.updates) == 1
    back = dict(rig.deltas_for(LIGHTS)[0].changes)
    assert back["visible"] is True and back["rect"].y == shown.y
    assert _names(rig) == ["Light gamma"]
    assert dict(rig.deltas_for(LIGHTS_NEXT)[0].changes)["rect"].y > shown.y
    _no_new_tree(rig)
    assert rig.presenter.tree == rig.full.tree


def test_an_entity_outside_the_candidate_set_changes_nothing(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    real = presenter_module.live_child

    def counting(node: Any, registries: Any, store: Any) -> Any:
        calls.append(node.path)
        return real(node, registries, store)

    monkeypatch.setattr(presenter_module, "live_child", counting)
    rig.event("light.fx_zeta", s="on", lu=5.0)  # excluded by the filter, so not a candidate
    rig.event("sensor.fx_alpha_temperature", s="25", lu=6.0)
    assert calls == []
    assert rig.deltas_for(LIGHTS) == []
    assert _names(rig) == [f"Light {n}" for n in LIGHT_IDS]


def test_a_batch_builds_a_wrapper_once(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    real = presenter_module.live_child

    def counting(node: Any, registries: Registries, store: EntityStore) -> Any:
        calls.append(node.path)
        return real(node, registries, store)

    monkeypatch.setattr(presenter_module, "live_child", counting)
    changes = rig.store.apply(
        {"c": {f"light.fx_{n}": {"+": {"s": "off", "lu": 5.0}} for n in ("alpha", "beta")}}
    )
    rig.presenter.on_changes(changes)
    assert calls == [AUTO]
    assert len(rig.updates) == 1
    assert _names(rig) == ["Light delta", "Light epsilon", "Light gamma"]


def test_the_index_maps_every_candidate_to_the_child(rig: Rig) -> None:
    for name in (*LIGHT_IDS,):
        assert LIGHTS in rig.presenter.index.paths_for(f"light.fx_{name}")
    assert LIGHTS not in rig.presenter.index.paths_for("light.fx_zeta")


def test_a_raise_while_the_list_changes_restores_the_previous_child(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = rig.presenter.snapshot()

    def failing(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("boom")

    with monkeypatch.context() as patch:
        patch.setattr(presenter_module, "live_child", failing)
        with pytest.raises(RuntimeError):
            rig.event("light.fx_beta", s="off", lu=5.0)
    assert rig.updates == []
    assert rig.presenter.snapshot() == before
    assert _names(rig) == [f"Light {n}" for n in LIGHT_IDS]
    rig.event("light.fx_alpha", s="off", lu=6.0)  # the next change builds from the store again
    assert _names(rig) == ["Light delta", "Light epsilon", "Light gamma"]


def test_the_same_hash_picks_up_a_membership_change_missed_while_disconnected(rig: Rig) -> None:
    rig.store.apply({"c": {"light.fx_gamma": {"+": {"s": "off", "lu": 5.0}}}})  # no on_changes
    rig.presenter.on_model(rig.model, rig.model_hash)
    assert len(rig.updates) == 1 and rig.updates[0].tree is None
    assert "Light gamma" not in _names(rig)


class AutoRig:
    """One section with an auto-entities card over three lights and a tile after it."""

    def __init__(
        self,
        card: dict[str, Any] | None = None,
        lights: tuple[str, ...] = ("off", "off", "off"),
        extra: dict[str, Any] | None = None,
        import_lights: tuple[str, ...] | None = None,
    ) -> None:
        self.card = card if card is not None else {"type": "entities", "title": "On"}
        self.extra = extra or {}
        self.registries = Registries()
        self.model, self.model_hash = self.import_model(import_lights or lights)
        self.store = EntityStore()
        self.store.replace(self._payload(lights))
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            self.store, self.registries, TOKENS, 1000.0, self.updates.append
        )
        self.presenter.on_model(self.model, self.model_hash)
        self.full = self.updates.pop()

    @staticmethod
    def _payload(lights: tuple[str, ...]) -> dict[str, Any]:
        out: dict[str, Any] = {
            f"light.l{i}": {"s": s, "a": {"friendly_name": f"L{i}"}, "lc": 1.0, "lu": 1.0,
                            "c": None}
            for i, s in enumerate(lights)
        }
        out["sensor.n"] = {"s": "1", "a": {}, "lc": 1.0, "lu": 1.0, "c": None}
        return out

    def import_model(self, lights: tuple[str, ...], title: str | None = None) -> tuple[Any, str]:
        states = {
            eid: EntityState(eid, p["s"], p["a"]) for eid, p in self._payload(lights).items()
        }
        card = dict(self.card)
        if title is not None:
            card["title"] = title
        wrapper = {
            "type": "custom:auto-entities",
            "show_empty": False,
            "card": card,
            "filter": {"include": [{"domain": "light", "state": "on"}]},
            "sort": {"method": "name"},
            "grid_options": {"columns": "full"},
            **self.extra,
        }
        tile = {"type": "tile", "entity": "sensor.n", "grid_options": {"columns": "full"}}
        config = {"views": [{"type": "sections", "sections": [{"cards": [wrapper, tile]}]}]}
        return _import(config, self.registries, states)

    def turn(self, index: int, state: str) -> None:
        changes = self.store.apply({"c": {f"light.l{index}": {"+": {"s": state, "lu": 9.0}}}})
        self.presenter.on_changes(changes)

    def view(self, path: str) -> Any:
        snapshot = self.presenter.snapshot()
        assert snapshot is not None
        return next(v for v in snapshot.views if v.path == path)


WRAPPER = "views[0].sections[0].cards[0]"
CHILD = f"{WRAPPER}.card"
NEXT = "views[0].sections[0].cards[1]"


def test_a_list_empty_at_import_is_in_the_tree_hidden_and_filled_later() -> None:
    rig = AutoRig()
    assert rig.full.tree is not None
    assert rig.full.tree.paths == (CHILD, NEXT)  # the child is there with no member
    assert rig.full.tree.types == ("entities", "tile")
    assert rig.full.tree.parents == (WRAPPER, "views[0].sections[0]")
    hidden = rig.view(CHILD)
    assert hidden.visible is False and hidden.rect == NO_RECT and hidden.items == ()
    top = rig.view(NEXT).rect.y
    rig.turn(1, "on")
    (update,) = rig.updates
    assert update.tree is None and update.views == ()
    deltas = {d.path: dict(d.changes) for d in update.deltas}
    assert deltas[CHILD]["visible"] is True
    assert [row.name for row in deltas[CHILD]["items"]] == ["L1"]
    assert deltas[NEXT]["rect"].y > top  # the tile makes room
    assert rig.presenter.tree == rig.full.tree


def test_a_list_filled_at_import_is_empty_after_every_light_goes_off() -> None:
    rig = AutoRig(lights=("on", "on", "off"))
    assert [r.name for r in rig.view(CHILD).items] == ["L0", "L1"]
    gap = rig.view(CHILD).rect
    rig.turn(0, "off")
    rig.turn(1, "off")
    assert rig.view(CHILD).visible is False
    assert rig.view(NEXT).rect.y == gap.y


def test_a_light_that_was_off_at_import_is_a_candidate_and_joins_when_it_turns_on() -> None:
    rig = AutoRig(lights=("on", "off", "off"), import_lights=("off", "off", "off"))
    assert [r.name for r in rig.view(CHILD).items] == ["L0"]  # state read from the store now


def test_a_placeholder_wrapper_stays_a_placeholder_and_is_never_rebuilt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = AutoRig(extra={"sort": {"method": "name", "bogus": True}})
    assert rig.full.tree is not None
    assert rig.full.tree.paths == (WRAPPER, NEXT)  # no `.card`: the wrapper is the placeholder
    assert rig.full.tree.types == ("placeholder", "tile")
    monkeypatch.setattr(presenter_module, "live_child", lambda *a: pytest.fail("rebuilt"))
    rig.turn(0, "on")
    assert rig.view(WRAPPER).type == "placeholder"
    assert [d.path for u in rig.updates for d in u.deltas] == []


def test_a_grid_template_is_a_placeholder_only_while_it_has_members() -> None:
    rig = AutoRig(card={"type": "grid", "columns": 2})
    assert rig.full.tree is not None
    assert rig.full.tree.paths == (CHILD, NEXT)
    assert rig.full.tree.types == ("placeholder", "tile")
    assert rig.view(CHILD).visible is False  # no member: hidden, takes no cell
    assert rig.view(CHILD).type_name == "grid"
    rig.turn(2, "on")
    assert rig.view(CHILD).visible is True and rig.view(CHILD).rect.height > 0
    assert rig.view(CHILD).reason  # the fixed "not drawn yet" reason
    rig.turn(2, "off")
    assert rig.view(CHILD).visible is False
    assert rig.presenter.tree == rig.full.tree


def test_show_empty_true_keeps_an_empty_list_visible() -> None:
    rig = AutoRig(extra={"show_empty": True})
    view = rig.view(CHILD)
    assert view.visible is True and view.items == ()


def test_the_same_hash_adopts_the_new_template_and_finds_a_missed_change() -> None:
    rig = AutoRig()
    model, model_hash = rig.import_model(("off", "off", "off"), title="Second")
    assert model_hash == rig.model_hash  # the template is outside the hash
    assert model is not rig.model
    rig.store.apply({"c": {"light.l0": {"+": {"s": "on", "lu": 9.0}}}})  # missed: no on_changes
    rig.presenter.on_model(model, model_hash)
    (update,) = rig.updates
    assert update.tree is None
    deltas = {d.path: dict(d.changes) for d in update.deltas}
    assert deltas[CHILD]["title"] == "Second"
    assert deltas[CHILD]["visible"] is True
    # The new template drives the next change too.
    rig.updates.clear()
    rig.turn(1, "on")
    assert rig.view(CHILD).title == "Second"
    assert [row.name for row in rig.view(CHILD).items] == ["L0", "L1"]


def test_the_same_hash_with_a_tree_that_differs_is_presented_in_full() -> None:
    rig = AutoRig()
    view = rig.model.views[0]
    section = view.sections[0]
    bare = dataclasses.replace(section.cards[0], auto_template=None, children=())
    stripped = dataclasses.replace(
        rig.model,
        views=(dataclasses.replace(
            view, sections=(dataclasses.replace(section, cards=(bare, section.cards[1])),)
        ),),
    )
    presenter = Presenter(rig.store, rig.registries, TOKENS, 1000.0, rig.updates.append)
    rig.updates.clear()
    presenter.on_model(stripped, rig.model_hash)  # as loaded from model.json: no template
    assert rig.updates[-1].tree is not None
    assert rig.updates[-1].tree.paths == (WRAPPER, NEXT)  # the wrapper itself, a placeholder
    presenter.on_model(rig.model, rig.model_hash)  # same hash, now with its template
    assert rig.updates[-1].tree is not None
    assert rig.updates[-1].tree.paths == (CHILD, NEXT)


def test_a_child_that_changes_kind_is_presented_in_full(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = AutoRig(lights=("on", "off", "off"))
    assert rig.full.tree is not None and rig.full.tree.types[0] == "entities"
    real = presenter_module.live_child

    def bad(node: Any, registries: Registries, store: EntityStore) -> Any:
        child = real(node, registries, store)
        return dataclasses.replace(child, card_class=presenter_module.CardClass.PLACEHOLDER)

    monkeypatch.setattr(presenter_module, "live_child", bad)
    rig.turn(1, "on")
    (update,) = rig.updates
    assert update.tree is not None and update.tree.types[0] == "placeholder"
    assert rig.presenter.tree == update.tree
    assert rig.view(CHILD).type == "placeholder"


# --- containers: nested cards (M3.5 part 2) ----------------------------------------------------

LOCK_STACK = "views[0].sections[3].cards[2]"  # vertical-stack-in-card: garage cover and front lock
LOCK = f"{LOCK_STACK}.cards[1]"  # tile, lock.fx_front; no other card reads that lock


def test_a_container_is_drawn_with_its_children_as_nested_cards(rig: Rig) -> None:
    box = rig.view(LOCK_STACK)
    assert isinstance(box, ContainerView)
    assert (box.type, box.interactive, box.style.background) == ("container", False, "transparent")
    assert box.child_paths == (f"{LOCK_STACK}.cards[0]", LOCK)
    assert isinstance(rig.view(LOCK), TileView)
    assert rig.full.tree is not None
    index = rig.full.tree.paths.index(LOCK)
    assert rig.full.tree.parents[index] == LOCK_STACK
    first = f"{LOCK_STACK}.cards[0]"
    assert rig.full.tree.paths[index - 2 : index + 1] == (LOCK_STACK, first, LOCK)
    assert box.rect.x <= rig.view(LOCK).rect.x < box.rect.x + box.rect.width
    assert box.rect.y <= rig.view(LOCK).rect.y < box.rect.y + box.rect.height


def test_a_nested_tile_change_gives_one_delta_for_that_path_only(rig: Rig) -> None:
    assert rig.presenter.index.paths_for("lock.fx_front") == {LOCK}
    rig.event("lock.fx_front", s="unlocked", lu=5.0)
    assert len(rig.updates) == 1
    assert rig.updates[0].tree is None and rig.updates[0].subtrees == ()
    (delta,) = rig.deltas()
    assert delta.path == LOCK
    assert dict(delta.changes)["state_text"] == "unlocked"
    # The container and the cards around it did not move and were not rebuilt.
    assert rig.deltas_for(LOCK_STACK) == []


def test_every_nested_card_of_the_scenario_is_a_view_with_a_rectangle(rig: Rig) -> None:
    for container in CONTAINERS:
        box = rig.view(container)
        assert isinstance(box, ContainerView) and box.visible
        for path in box.child_paths:
            child = rig.view(path)
            assert isinstance(child, TileView) and child.visible
            assert child.rect.width > 0 and child.rect.height > 0


# --- auto-entities whose template is a stack (D42) -------------------------------------------

STACK_FILTER = {"include": [{"domain": "light", "state": "on", "options": {"type": "tile"}}]}


def _stack_rig(lights: tuple[str, ...] = ("on", "off", "on")) -> "AutoRig":
    return AutoRig(
        card={"type": "vertical-stack"},
        lights=lights,
        extra={"card_param": "cards", "filter": STACK_FILTER},
    )


def _cell(index: int) -> str:
    return f"{CHILD}.cards[{index}]"


def test_a_stack_template_is_drawn_as_a_container_with_a_tile_per_member() -> None:
    rig = _stack_rig()
    assert rig.full.tree is not None
    assert rig.full.tree.paths == (CHILD, _cell(0), _cell(1), NEXT)
    assert rig.full.tree.types == ("container", "tile", "tile", "tile")
    assert rig.full.tree.parents == (WRAPPER, CHILD, CHILD, "views[0].sections[0]")
    box = rig.view(CHILD)
    assert isinstance(box, ContainerView) and box.child_paths == (_cell(0), _cell(1))
    assert [rig.view(_cell(i)).name for i in range(2)] == ["L0", "L2"]


def test_a_member_that_joins_later_follows_the_visibility_in_its_options() -> None:
    rig = AutoRig(
        card={"type": "vertical-stack"},
        extra={"card_param": "cards", "filter": {"include": [{
            "domain": "light", "state": "on",
            "options": {"type": "tile", "visibility": _on("input_boolean.x")},
        }]}},
    )
    rig.store.apply({"a": {"input_boolean.x": {"s": "on", "a": {}, "lc": 1.0, "lu": 1.0}}})
    rig.turn(0, "on")
    assert rig.view(_cell(0)).visible is True
    rig.updates.clear()
    rig.presenter.on_changes(
        rig.store.apply({"c": {"input_boolean.x": {"+": {"s": "off", "lu": 9.0}}}})
    )
    assert rig.view(_cell(0)).visible is False


HEADER = 68.8  # the card header of a titled stack or grid template


def _titled_rig(
    kind: str,
    lights: tuple[str, ...],
    title: str | None = "Batteries",
    import_lights: tuple[str, ...] | None = None,
) -> "AutoRig":
    card = {"type": kind} if title is None else {"type": kind, "title": title}
    extra = {"card_param": "cards", "filter": STACK_FILTER}
    return AutoRig(card=card, lights=lights, extra=extra, import_lights=import_lights)


@pytest.mark.parametrize("kind", ["vertical-stack", "grid"])
def test_a_titled_template_takes_no_room_while_empty_and_one_header_with_members(
    kind: str,
) -> None:
    rig = _titled_rig(kind, ("off", "off", "off"))
    plain = _titled_rig(kind, ("off", "off", "off"), title=None)
    assert rig.view(CHILD).visible is False and rig.view(CHILD).rect == NO_RECT
    assert rig.view(NEXT).rect == plain.view(NEXT).rect  # no cell for the header
    rig.turn(1, "on")
    plain.turn(1, "on")
    box, bare = rig.view(CHILD), plain.view(CHILD)
    assert box.visible and box.title == "Batteries"
    assert box.rect.height == pytest.approx(bare.rect.height + HEADER, abs=0.01)
    assert rig.view(_cell(0)).rect.y == pytest.approx(box.rect.y + HEADER, abs=0.01)
    assert rig.view(NEXT).rect.y == pytest.approx(plain.view(NEXT).rect.y + HEADER, abs=0.01)


def test_the_same_hash_with_a_new_container_title_sends_it_and_places_again() -> None:
    off = ("off", "off", "off")  # empty at import, so only the template carries the title
    rig = _titled_rig("vertical-stack", ("on", "off", "off"), title=None, import_lights=off)
    box, cell = rig.view(CHILD).rect, rig.view(_cell(0)).rect
    model, model_hash = rig.import_model(off, title="Batteries")
    assert model_hash == rig.model_hash  # the template is outside the hash
    rig.presenter.on_model(model, model_hash)
    (update,) = rig.updates
    assert update.tree is None and update.subtrees == ()
    deltas = {d.path: dict(d.changes) for d in update.deltas}
    assert deltas[CHILD]["title"] == "Batteries"
    assert deltas[CHILD]["rect"].height == pytest.approx(box.height + HEADER, abs=0.01)
    assert deltas[_cell(0)]["rect"].y == pytest.approx(cell.y + HEADER, abs=0.01)


def test_a_member_joining_sends_one_subtree_update_and_no_new_tree() -> None:
    rig = _stack_rig()
    shown = rig.view(NEXT).rect
    rig.turn(1, "on")
    (update,) = rig.updates  # one update for the whole change
    assert update.tree is None and update.views == ()
    (sub,) = update.subtrees
    assert sub.root == CHILD and sub.removed == ()
    assert sub.tree == CardTree((_cell(2),), ("tile",), (CHILD,))
    assert [v.path for v in sub.views] == [_cell(2)]
    assert sub.views[0].name == "L2" and sub.views[0].visible
    deltas = {d.path: dict(d.changes) for d in update.deltas}
    assert _cell(2) not in deltas  # the new view is in the subtree, not in a delta
    assert deltas[CHILD]["child_paths"] == (_cell(0), _cell(1), _cell(2))
    assert deltas[CHILD]["rect"].height > rig.full.views[0].rect.height
    assert deltas[_cell(1)] == {"name": "L1"}  # sorted by name: L1 takes the second place
    assert deltas[NEXT]["rect"].y > shown.y  # the tile after the stack makes room
    # The presenter's tree and the views it would send to a new GUI agree with what was sent.
    snapshot = rig.presenter.snapshot()
    assert snapshot is not None and snapshot.tree == rig.presenter.tree
    assert snapshot.tree is not None and snapshot.tree.paths[-3:] == (_cell(1), _cell(2), NEXT)
    assert next(v for v in snapshot.views if v.path == _cell(2)) == sub.views[0]


def test_a_member_leaving_sends_one_subtree_update_with_the_removed_path() -> None:
    rig = _stack_rig()
    rig.turn(0, "off")
    (update,) = rig.updates
    assert update.tree is None and update.views == ()
    (sub,) = update.subtrees
    assert (sub.root, sub.removed, sub.views) == (CHILD, (_cell(1),), ())
    assert sub.tree == CardTree((), (), ())
    deltas = {d.path: dict(d.changes) for d in update.deltas}
    assert deltas[CHILD]["child_paths"] == (_cell(0),)
    assert deltas[_cell(0)] == {"name": "L2"}
    snapshot = rig.presenter.snapshot()
    assert snapshot is not None and snapshot.tree is not None
    assert _cell(1) not in snapshot.tree.paths
    assert len(snapshot.views) == len(snapshot.tree.paths) == 3


def test_a_change_that_keeps_the_paths_sends_deltas_only() -> None:
    rig = _stack_rig()
    changes = rig.store.apply(
        {"c": {"light.l0": {"+": {"a": {"friendly_name": "Z0"}, "lu": 9.0}}}}
    )
    rig.presenter.on_changes(changes)  # L0 now sorts after L2: same paths, other names
    (update,) = rig.updates
    assert update.tree is None and update.subtrees == ()
    deltas = {d.path: dict(d.changes) for d in update.deltas}
    assert deltas == {_cell(0): {"name": "L2"}, _cell(1): {"name": "Z0"}}


def test_a_stack_that_was_empty_gains_its_first_children_in_one_subtree_update() -> None:
    rig = _stack_rig(("off", "off", "off"))
    assert rig.full.tree is not None and rig.full.tree.paths == (CHILD, NEXT)
    assert rig.view(CHILD).visible is False and rig.view(CHILD).child_paths == ()
    rig.turn(1, "on")
    (update,) = rig.updates
    assert update.tree is None
    (sub,) = update.subtrees
    assert sub.tree.paths == (_cell(0),) and sub.removed == ()
    deltas = {d.path: dict(d.changes) for d in update.deltas}
    assert deltas[CHILD]["visible"] is True and deltas[CHILD]["child_paths"] == (_cell(0),)
    assert deltas[NEXT]["rect"].y > rig.full.views[1].rect.y
    rig.updates.clear()
    rig.turn(1, "off")  # and back: the child leaves and the stack hides again
    (back,) = rig.updates
    assert back.subtrees[0].removed == (_cell(0),)
    assert any(dict(d.changes).get("visible") is False for d in back.deltas)
    assert rig.presenter.tree == rig.full.tree


def test_a_burst_of_membership_changes_is_one_update_and_one_subtree() -> None:
    rig = _stack_rig(("on", "on", "on"))
    changes = rig.store.apply(
        {"c": {f"light.l{i}": {"+": {"s": "off", "lu": 5.0}} for i in (0, 1)}}
    )
    rig.presenter.on_changes(changes)
    (update,) = rig.updates
    (sub,) = update.subtrees
    assert sub.removed == (_cell(1), _cell(2))
    assert update.tree is None


def test_the_same_hash_after_a_missed_membership_change_sends_a_subtree_not_a_tree() -> None:
    rig = _stack_rig()
    rig.store.apply({"c": {"light.l1": {"+": {"s": "on", "lu": 5.0}}}})  # no on_changes
    rig.presenter.on_model(rig.model, rig.model_hash)
    (update,) = rig.updates
    assert update.tree is None and update.views == ()
    (sub,) = update.subtrees
    assert sub.tree.paths == (_cell(2),)
    assert rig.presenter.tree.paths[-2:] == (_cell(2), NEXT)


def test_a_raise_while_a_subtree_is_built_restores_tree_and_views(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _stack_rig()
    before = rig.presenter.snapshot()
    real = presenter_module.tile_view
    armed = [True]

    def failing(*args: Any, **kwargs: Any) -> Any:
        if armed[0]:
            armed[0] = False
            raise RuntimeError("view fault")
        return real(*args, **kwargs)

    monkeypatch.setattr(presenter_module, "tile_view", failing)
    with pytest.raises(RuntimeError):
        rig.turn(1, "on")
    assert rig.updates == []
    assert rig.presenter.snapshot() == before
    # The store already holds the change; the next batch that names the entity builds from it.
    rig.presenter.on_changes([Change("light.l1", ChangeKind.CHANGED)])
    (update,) = rig.updates
    assert update.tree is None and update.subtrees[0].tree.paths == (_cell(2),)
    assert rig.presenter.tree.paths[-3:] == (_cell(1), _cell(2), NEXT)


def test_a_new_hash_is_still_a_full_update_with_no_subtrees() -> None:
    rig = _stack_rig()
    rig.presenter.on_model(rig.model, "another-hash")
    assert rig.updates[-1].tree is not None and rig.updates[-1].subtrees == ()


def test_only_a_vertical_tile_is_vertical() -> None:
    from hapanel.engine.present.views import Rect, tile_view
    from test_card_controls import any_card

    def vertical(**config: object) -> bool:
        node = any_card({"type": "tile", "entity": "person.a", **config})
        return tile_view(
            node, Rect(0, 0, 120, 114), True, None, Registries(), ThemeTokens()
        ).vertical

    assert vertical(vertical=True) and not vertical() and not vertical(vertical=False)
