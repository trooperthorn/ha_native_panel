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
    CardDelta,
    PlaceholderView,
    TileView,
)
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations

SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
ALPHA = "views[0].sections[1].cards[1]"  # tile, light.fx_alpha
BETA = "views[0].sections[1].cards[2]"  # tile, light.fx_beta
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
    (delta,) = rig.deltas()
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
    (delta,) = rig.deltas()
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
    (delta,) = rig.deltas()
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
    (delta,) = rig.deltas()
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
    (delta,) = rig.deltas()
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
    (delta,) = rig.deltas()
    assert dict(delta.changes) == {"state_text": "21 K"}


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
    assert len(full.views) == len(full.tree.paths) == 50
    assert full.tree.paths == tuple(v.path for v in full.views)
    assert full.tree.types == tuple(v.type for v in full.views)
    assert set(full.tree.parents) == {f"views[0].sections[{i}]" for i in range(6)}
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
    assert index.paths_for("input_boolean.section_switch") == {first, second, third}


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
    assert len(snapshot.views) == 50 and snapshot.deltas == ()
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
    (delta,) = rig.deltas()
    changes = dict(delta.changes)
    assert changes["icon"] == "mdi:lightbulb-off"
    assert changes["icon_glyph"] == chr(0xF0336)


def test_an_empty_codepoint_table_gives_an_empty_glyph_and_a_name_missing_from_it_too() -> None:
    assert Rig().view(ALPHA).icon_glyph == ""
    assert Rig({"thermometer": 0xF050F}).view(ALPHA).icon_glyph == ""
