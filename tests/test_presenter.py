"""Presenter, dependency index, card views and diffs (GUI-DESIGN.md 3.2, E1, E2)."""

from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.fake import Scenario, read_scenario
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityStore
from hapanel.engine.importer.model import Dashboard, PolicyInputs
from hapanel.engine.importer.pipeline import import_dashboard
from hapanel.engine.present.presenter import DependencyIndex, Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    NO_RECT,
    UNSUPPORTED_TYPE,
    BadgesView,
    CardDelta,
    EntitiesView,
    GlanceView,
    HeadingView,
    PlaceholderView,
    TileView,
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
        "feature_count": 0,
    }
    assert (view.path, view.type) == (ALPHA, "tile")


def test_tile_golden_off(rig: Rig) -> None:
    rig.event("light.fx_alpha", s="off", lu=5.0)
    (delta,) = rig.deltas_for(ALPHA)
    assert dict(delta.changes) == {
        "state_text": "Off",
        "background": TOKENS.card_off,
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
        "feature_count": 0,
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
    assert (view.name, view.icon, view.feature_count) == ("Gone", "mdi:lamp", 1)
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
    (delta,) = update.deltas
    assert delta.path == BETA
    assert [name for name, _ in delta.changes] == [
        "background", "icon_color", "name_color", "state_color", "icon", "state_text",
    ]  # fmt: skip
    # light.fx_beta is also read by bubble-card placeholders and stack children; none of them moved.
    assert rig.presenter.index.paths_for("light.fx_beta") > {BETA}


def test_on_to_off_sends_exactly_the_changed_fields(rig: Rig) -> None:
    rig.event("light.fx_alpha", s="off", lu=5.0)
    (delta,) = rig.deltas_for(ALPHA)
    assert dict(delta.changes) == {
        "state_text": "Off",
        "background": TOKENS.card_off,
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
    changes = rig.event("light.fx_beta", a={"brightness": 100}, lu=9.0)
    assert changes and changes[0].changed_attribute_keys == {"brightness"}
    assert rig.updates == []


def test_a_read_attribute_does_change_the_card(rig: Rig) -> None:
    rig.event("sensor.fx_beta_temperature", a={"unit_of_measurement": "K"}, lu=9.0)
    by_path = {d.path: dict(d.changes) for d in rig.deltas()}
    assert by_path[TEMPERATURE] == {"state_text": "21 K"}
    assert list(by_path[GLANCE]) == ["items"]  # the glance reads the same entity


def test_a_second_identical_change_is_silent(rig: Rig) -> None:
    rig.event("light.fx_beta", s="off", lu=5.0)
    rig.event("light.fx_beta", s="off", lu=6.0)
    assert len(rig.deltas()) == 1


def test_an_unknown_entity_and_a_removal_are_handled(rig: Rig) -> None:
    rig.presenter.on_changes([Change("light.not_on_the_dashboard", ChangeKind.ADDED)])
    assert rig.updates == []
    changes = rig.store.apply({"r": ["light.fx_beta"]})
    rig.presenter.on_changes(changes)
    (delta,) = rig.deltas()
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
    assert len(full.views) == len(full.tree.paths) == 51
    assert full.tree.paths == tuple(v.path for v in full.views)
    assert full.tree.types == tuple(v.type for v in full.views)
    # The conditional's tile is drawn in its place and its parent is the wrapper.
    assert set(full.tree.parents) == {f"views[0].sections[{i}]" for i in range(6)} | {
        "views[0].sections[1].cards[8]",
        "views[0]",  # the view badges row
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
    assert [d.path for d in update.deltas] == [BETA]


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
    assert isinstance(native, PlaceholderView)
    assert (native.type, native.type_name, native.reason) == (
        "placeholder", "weather-forecast", "not drawn in this build"
    )
    assert isinstance(gap, PlaceholderView)
    assert gap.reason == "radar not available on this display"
    assert updates[0].tree is not None
    assert updates[0].tree.types == ("placeholder", "placeholder", "placeholder")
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


def test_a_placeholder_does_not_move_with_its_entity(rig: Rig) -> None:
    placeholder = rig.view("views[0].sections[1].cards[9]")  # bubble-card on light.fx_beta
    assert isinstance(placeholder, PlaceholderView)
    rig.event("light.fx_beta", s="off", lu=5.0)
    assert [d.path for d in rig.deltas()] == [BETA]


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


def test_a_snapshot_carries_the_views_as_last_sent(rig: Rig) -> None:
    rig.event("light.fx_alpha", s="off", lu=5.0)
    snapshot = rig.presenter.snapshot()
    assert snapshot is not None and snapshot.tree == rig.presenter.tree
    assert len(snapshot.views) == 51 and snapshot.deltas == ()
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
    rig.level("9")  # the old set was restored, so the flip is found again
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
