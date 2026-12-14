"""The intermediate model built from a synthetic dashboard (PLAN.md 5.3)."""

import dataclasses
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import (
    CardNode,
    Dashboard,
    PolicyInputs,
    build_model,
    iter_nodes,
)
from hapanel.engine.importer.pipeline import load_model, save_model

FIXTURE = Path(__file__).parent / "fixtures" / "model" / "dashboard.yaml"
SENTINEL = "SENTINEL-VALUE-1234"


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def _states(*ids: str) -> dict[str, EntityState]:
    return {i: EntityState(i, "off", {}) for i in ids}


STATES = _states(
    "light.a", "light.b", "light.kitchen", "lock.front", "automation.x", "sensor.host",
)
REGS = Registries.from_payloads(entities=[{"entity_id": "light.a", "platform": "hue"}])
INPUTS = PolicyInputs(_Actions(), pin_enabled=True)


def load() -> dict[str, Any]:
    with FIXTURE.open(encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    assert isinstance(data, dict)
    return data


@pytest.fixture(scope="module")
def model() -> Dashboard:
    return build_model(load(), REGS, STATES, INPUTS)


def by_path(model: Dashboard) -> dict[str, CardNode]:
    return {n.path: n for n in model.live_nodes()}


def cards(model: Dashboard) -> list[CardNode]:
    return list(model.views[0].sections[0].cards)


def find(model: Dashboard, **fields: str) -> CardNode:
    for node in model.live_nodes():
        if all(node.fields.get(k) == v for k, v in fields.items()):
            return node
    raise AssertionError(f"no node with {fields}")


def test_view_header_badges_and_theme(model: Dashboard) -> None:
    view = model.views[0]
    assert view.path == "home" and view.type == "sections"
    assert view.max_columns == 3 and view.dense_section_placement is True
    assert view.theme == "night"
    assert view.header is not None
    assert view.header.badges_position == "top" and view.header.layout == "responsive"
    assert view.header.card is not None and view.header.card.type == "markdown"
    assert [b.path for b in view.badges] == [
        "views[0].badges[0]", "views[0].badges[1]", "views[0].badges[2]",
    ]
    assert view.badges[0].entity_refs == ("sensor.badge_one",)
    assert view.badges[1].card_class is CardClass.NATIVE
    assert view.badges[2].card_class is CardClass.PLACEHOLDER


def test_defaults_when_absent(model: Dashboard) -> None:
    media = model.views[1]
    assert media.max_columns == 4
    section = media.sections[0]
    assert section.column_span == 1 and section.row_span == 1 and section.type == "grid"
    assert section.disabled is False


def test_section_fields(model: Dashboard) -> None:
    section = model.views[0].sections[0]
    assert section.column_span == 2 and section.row_span == 3
    assert section.entity_refs == ("input_boolean.guest",)
    assert len(section.visibility) == 1


def test_grid_options_and_legacy_layout_options(model: Dashboard) -> None:
    grid = find(model, entity="light.kitchen").grid_options
    assert (grid.columns, grid.rows, grid.min_columns) == (6, 2, 3)
    legacy = find(model, entity="switch.legacy").grid_options
    assert (legacy.columns, legacy.rows, legacy.max_rows) == ("full", "auto", 4)
    assert find(model, entity="light.stack_a").grid_options.columns is None


def test_grid_options_win_over_layout_options() -> None:
    config = {"views": [{"sections": [{"cards": [{
        "type": "tile", "entity": "light.a",
        "grid_options": {"columns": 3},
        "layout_options": {"grid_columns": 12, "grid_rows": 2},
    }]}]}]}
    node = build_model(config, REGS, STATES, INPUTS).views[0].sections[0].cards[0]
    assert node.grid_options.columns == 3 and node.grid_options.rows is None


def test_layout_options_columns_multiplied() -> None:
    config = {"views": [{"sections": [{"cards": [{
        "type": "tile", "entity": "light.a",
        "layout_options": {"grid_columns": 2, "grid_rows": 1, "grid_min_columns": 1},
    }]}]}]}
    node = build_model(config, REGS, STATES, INPUTS).views[0].sections[0].cards[0]
    assert (node.grid_options.columns, node.grid_options.rows) == (6, 1)
    assert node.grid_options.min_columns == 3


def test_grid_options_out_of_range_go_to_the_side_table() -> None:
    config = {"views": [{"sections": [{"cards": [{
        "type": "tile", "entity": "light.a",
        "grid_options": {"columns": 13, "rows": 1000000000, "min_rows": 2},
    }]}]}]}
    model = build_model(config, REGS, STATES, INPUTS)
    grid = model.views[0].sections[0].cards[0].grid_options
    assert (grid.columns, grid.rows, grid.min_rows) == (None, None, 2)
    assert "views[0].sections[0].cards[0].grid_options.columns" in model.side_table
    assert "views[0].sections[0].cards[0].grid_options.rows" in model.side_table


def test_row_span_bounded() -> None:
    config = {"views": [{"sections": [{"row_span": 1000000000, "cards": []}]}]}
    model = build_model(config, REGS, STATES, INPUTS)
    assert model.views[0].sections[0].row_span == 1
    assert "views[0].sections[0].row_span" in model.side_table


def test_nested_stack_paths_are_stable(model: Dashboard) -> None:
    paths = [n.path for n in iter_nodes(cards(model)[2])]
    base = "views[0].sections[0].cards[2]"
    assert paths == [
        base, f"{base}.cards[0]", f"{base}.cards[1]",
        f"{base}.cards[1].cards[0]", f"{base}.cards[1].cards[1]",
    ]
    again = build_model(load(), REGS, STATES, INPUTS)
    assert [n.path for n in again.live_nodes()] == [n.path for n in model.live_nodes()]
    assert "cards" not in cards(model)[2].fields


def test_conditional_child_and_refs(model: Dashboard) -> None:
    node = cards(model)[3]
    assert node.type == "conditional"
    assert [c.path for c in node.children] == [f"{node.path}.card"]
    assert node.entity_refs == ("input_boolean.show",)
    assert node.children[0].entity_refs == ("light.cond",)


def test_auto_entities_expands_to_tiles(model: Dashboard) -> None:
    node = cards(model)[4]
    assert node.type == "custom:auto-entities"
    assert node.card_class is CardClass.NATIVE
    assert [c.source for c in node.candidate_sets] == ["auto-entities"]
    (grid,) = node.children
    assert grid.type == "grid" and grid.path == f"{node.path}.card"
    assert grid.provenance is not None and grid.provenance.auto_entities is True
    assert grid.provenance.wrapper_path == node.path
    tiles = list(grid.children)
    assert [t.type for t in tiles] == ["tile", "tile", "tile"]
    assert [t.entity_refs[0] for t in tiles] == ["light.a", "light.b", "light.kitchen"]
    assert [t.path for t in tiles][0] == f"{node.path}.card.cards[0]"
    assert all(t.card_class is CardClass.NATIVE for t in tiles)


def test_live_nodes_covers_every_node(model: Dashboard) -> None:
    paths = {n.path for n in model.live_nodes()}
    assert "views[0].header.card" in paths
    assert "views[0].badges[2]" in paths
    assert "views[1].sections[0].cards[0]" in paths
    assert f"{cards(model)[4].path}.card.cards[2]" in paths


def test_denied_action_is_refused(model: Dashboard) -> None:
    node = find(model, entity="sensor.denied_host")
    spec = next(e.spec for e in node.actions if e.path == "tap_action")
    assert spec.kind == "refused"
    assert spec.reason == "denied by action policy"
    assert spec.gate_classes == ()


def test_scene_apply_entities_map_refused() -> None:
    config = {"views": [{"sections": [{"cards": [{
        "type": "tile",
        "entity": "light.a",
        "tap_action": {
            "action": "perform-action",
            "perform_action": "scene.apply",
            "data": {"entities": {"automation.x": "off"}},
        },
    }]}]}]}
    node = build_model(config, REGS, STATES, INPUTS).views[0].sections[0].cards[0]
    spec = next(e.spec for e in node.actions if e.path == "tap_action")
    assert spec.kind == "refused"
    assert spec.reason == "denied by action policy"


def test_toggle_on_lock_has_two_gate_classes(model: Dashboard) -> None:
    node = find(model, entity="lock.front")
    spec = next(e.spec for e in node.actions if e.path == "tap_action")
    assert spec.kind == "toggle"
    assert [s for s, _ in spec.gate_classes] == ["lock.unlock", "lock.lock"]
    assert all(gate.pin_required for _, gate in spec.gate_classes)


def test_gate_class_follows_policy_inputs() -> None:
    config = {"views": [{"sections": [{"cards": [
        {"type": "tile", "entity": "light.a"},
    ]}]}]}
    inputs = PolicyInputs(_Actions(confirm_entities=("light.a",)))
    node = build_model(config, REGS, STATES, inputs).views[0].sections[0].cards[0]
    toggle = next(e.spec for e in node.actions if e.path == "icon_tap_action")
    assert [s for s, _ in toggle.gate_classes] == ["light.turn_on", "light.turn_off"]
    assert all(gate.confirm for _, gate in toggle.gate_classes)


def test_target_and_action_entity_are_entity_refs(model: Dashboard) -> None:
    perform = find(model, entity="sensor.host")
    assert "light.only_here" in perform.entity_refs
    info = find(model, entity="sensor.host2")
    assert "sensor.only_here" in info.entity_refs
    for node in model.live_nodes():
        if node.path not in (perform.path, info.path):
            assert "light.only_here" not in node.entity_refs
            assert "sensor.only_here" not in node.entity_refs


def test_navigate_rules(model: Dashboard) -> None:
    def action(entity: str) -> Any:
        node = find(model, entity=entity)
        return next(e.spec for e in node.actions if e.path == "tap_action")

    unknown = action("sensor.nav_unknown")
    assert unknown.kind == "refused" and unknown.reason
    popup = action("sensor.nav_popup")
    assert popup.kind == "refused" and popup.reason == "unknown pop-up"
    known = action("sensor.nav_known")
    assert known.kind == "navigate" and known.navigation_path == "media"


def test_popups_empty(model: Dashboard) -> None:
    assert model.popups == ()


def test_model_is_immutable(model: Dashboard) -> None:
    node = cards(model)[0]
    with pytest.raises(dataclasses.FrozenInstanceError):
        node.path = "x"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        model.views = ()  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        model.views[0].sections[0].column_span = 9  # type: ignore[misc]
    with pytest.raises(TypeError):
        node.fields["entity"] = "x"  # type: ignore[index]


def test_unknown_key_value_appears_nowhere(model: Dashboard) -> None:
    assert SENTINEL not in repr(model)
    for node in model.live_nodes():
        assert SENTINEL not in repr(node)
        assert SENTINEL not in repr(dict(node.fields))
    node = find(model, entity="light.unknown_key")
    assert "x_sentinel_key" not in node.fields
    assert f"{node.path}.x_sentinel_key" in model.side_table
    assert all(SENTINEL not in path for path in model.side_table)


def test_missing_entities_are_tolerated(model: Dashboard) -> None:
    node = find(model, entity="light.stack_a")
    assert node.entity_refs == ("light.stack_a",)
    assert node.card_class is CardClass.NATIVE


def test_bad_shapes_do_not_raise() -> None:
    config = {"views": ["x", {"sections": [None, {"cards": [None, 5, {"type": 3}]}]}]}
    model = build_model(config, REGS, STATES, INPUTS)
    (view,) = model.views
    (section,) = view.sections
    assert [c.card_class for c in section.cards] == [CardClass.PLACEHOLDER] * 3
    assert "views[0]" in model.side_table


def _one_card_action(entity: str, path: str) -> Any:
    config = {"views": [
        {"path": "media", "sections": []},
        {"sections": [{"cards": [{
            "type": "tile", "entity": entity,
            "tap_action": {"action": "navigate", "navigation_path": path},
        }]}]},
    ]}
    node = build_model(config, REGS, STATES, INPUTS).views[1].sections[0].cards[0]
    return node.actions[0].spec


def test_navigate_paths() -> None:
    from hapanel.engine.importer.model import REASON_NAVIGATE_UNKNOWN

    for kept in ("media", "/lovelace/media"):
        spec = _one_card_action("light.a", kept)
        assert spec.kind == "navigate" and spec.navigation_path == kept
    for refused in ("/media", "/other/media"):
        spec = _one_card_action("light.a", refused)
        assert spec.kind == "refused" and spec.reason == REASON_NAVIGATE_UNKNOWN


def test_badge_visibility_and_unknown_keys() -> None:
    badge = {
        "entity": "light.a", "visibility": [{"condition": "state", "state": "on"}], "x_new": 1,
    }
    model = build_model({"views": [{"badges": [badge]}]}, REGS, STATES, INPUTS)
    node = model.views[0].badges[0]
    assert node.visibility
    assert "views[0].badges[0].x_new" in model.side_table
    assert "x_new" not in node.fields


def test_badge_unknown_key_value_stays_out_of_fields_and_file(tmp_path: Path) -> None:
    badge = {"entity": "light.a", "x_secret": SENTINEL, "tap_action": {"action": "none", "x_in": 1}}
    model = build_model({"views": [{"badges": [badge]}]}, REGS, STATES, INPUTS)
    node = model.views[0].badges[0]
    assert "x_secret" not in node.fields
    assert "views[0].badges[0].x_secret" in model.side_table
    assert "views[0].badges[0].tap_action.x_in" in model.side_table
    assert SENTINEL not in repr(model)
    path = tmp_path / "model.json"
    save_model(model, path)
    assert SENTINEL not in path.read_text(encoding="ascii")


def test_badge_bad_field_type_is_placeholder() -> None:
    model = build_model({"views": [{"badges": [{"entity": "light.a", "name": 5}]}]},
                        REGS, STATES, INPUTS)
    node = model.views[0].badges[0]
    assert node.card_class is CardClass.PLACEHOLDER
    assert node.reason == "invalid badge field: name: expected string or map or list"
    assert "name" not in node.fields


def test_valid_badge_round_trips(tmp_path: Path) -> None:
    badge = {
        "type": "entity", "entity": "light.a", "name": "Lamp", "icon": "mdi:lamp", "color": "red",
        "show_name": True, "show_state": False, "show_icon": True, "show_entity_picture": False,
        "state_content": ["state", "name"], "tap_action": {"action": "toggle"},
    }
    model = build_model({"views": [{"badges": [badge]}]}, REGS, STATES, INPUTS)
    node = model.views[0].badges[0]
    assert node.card_class is CardClass.NATIVE and node.reason == ""
    assert dict(node.fields)["name"] == "Lamp" and dict(node.fields)["show_icon"] is True
    assert dict(node.fields)["show_entity_picture"] is False
    assert not [p for p in model.side_table if "badges" in p]
    path = tmp_path / "model.json"
    save_model(model, path)
    assert load_model(path).model == model


def test_masonry_view_reported() -> None:
    config = {"views": [{"type": "masonry", "cards": [{"type": "tile"}], "subview": True}]}
    model = build_model(config, REGS, STATES, INPUTS)
    assert "views[0].cards" in model.side_table
    assert "views[0].subview" in model.side_table
    assert model.views[0].sections == ()


def test_action_data_and_selector_immutable() -> None:
    config = {"views": [{"sections": [{"cards": [
        {"type": "tile", "entity": "light.a", "tap_action": {
            "action": "perform-action", "perform_action": "light.turn_on",
            "target": {"entity_id": "light.a"}, "data": {"brightness": 5}}},
        {"type": "custom:auto-entities", "filter": {"include": [{"domain": "light"}]},
         "card": {"type": "entities"}},
    ]}]}]}
    model = build_model(config, REGS, STATES, INPUTS)
    tile, auto = model.views[0].sections[0].cards
    spec = tile.actions[0].spec
    assert spec.kind == "perform_action" and spec.data is not None
    with pytest.raises(TypeError):
        spec.data["x"] = 1  # type: ignore[index]
    with pytest.raises(TypeError):
        auto.candidate_sets[0].selector["x"] = 1  # type: ignore[index]
