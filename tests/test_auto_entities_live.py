"""Live auto-entities evaluation over the imported node (live_child), with synthetic data."""

from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.auto_entities import (
    empty_child,
    is_live,
    live_child,
    template_visibility,
)
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.entities import extract_visibility
from hapanel.engine.importer.model import CardNode, PolicyInputs
from hapanel.engine.importer.pipeline import import_dashboard

REGS = Registries.from_payloads(
    entities=[
        {"entity_id": "sensor.bat_a", "platform": "zha"},
        {"entity_id": "sensor.bat_b", "platform": "zha"},
    ]
)


class _NoActions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def st(entity_id: str, state: str, **attrs: Any) -> EntityState:
    return EntityState(entity_id, state, attrs)


STATES = [
    st("light.a", "on", friendly_name="Alpha"),
    st("light.b", "off", friendly_name="bravo"),
    st("light.c", "on", friendly_name="Charlie"),
    st("sensor.bat_a", "50", friendly_name="Bat A"),
    st("sensor.bat_b", "9", friendly_name="Bat B"),
    st("sensor.bat_c", "100", friendly_name="Bat C"),
    st("sensor.bat_d", "n/a", friendly_name="Bat D"),
]


def make_store(states: list[EntityState] = STATES) -> EntityStore:
    store = EntityStore()
    store.replace(
        {
            s.entity_id: {"s": s.state, "a": dict(s.attributes), "lc": 1.0, "lu": 1.0, "c": None}
            for s in states
        }
    )
    return store


def build(card_config: dict[str, Any], states: list[EntityState] = STATES) -> CardNode:
    config = {"views": [{"type": "sections", "path": "v", "sections": [{"cards": [card_config]}]}]}
    result = import_dashboard(
        config, REGS, {s.entity_id: s for s in states}, PolicyInputs(_NoActions())
    )
    assert result.model is not None
    return result.model.views[0].sections[0].cards[0]


def ae(include: list[dict[str, Any]], **rest: Any) -> dict[str, Any]:
    filt: dict[str, Any] = {"include": include}
    filt.update(rest.pop("filter", {}))
    return {"type": "custom:auto-entities", "filter": filt, **rest}


def entity_ids(child: CardNode | None, param: str = "entities") -> list[str]:
    assert child is not None
    return [
        item["entity"] if hasattr(item, "get") else item for item in child.fields.get(param, ())
    ]


def live(node: CardNode, store: EntityStore | None = None) -> CardNode | None:
    return live_child(node, REGS, store or make_store())


def test_state_filter_moves_an_entity_in_and_out() -> None:
    node = build(ae([{"domain": "light", "state": "on"}]))
    store = make_store()
    assert entity_ids(live(node, store)) == ["light.a", "light.c"]
    store.apply({"c": {"light.b": {"+": {"s": "on"}}}})
    assert entity_ids(live(node, store)) == ["light.a", "light.b", "light.c"]
    store.apply({"c": {"light.a": {"+": {"s": "off"}}}})
    assert entity_ids(live(node, store)) == ["light.b", "light.c"]


def test_numeric_filter() -> None:
    node = build(ae([{"domain": "sensor", "state": ">= 50"}]))
    store = make_store()
    assert entity_ids(live(node, store)) == ["sensor.bat_a", "sensor.bat_c"]
    store.apply({"c": {"sensor.bat_b": {"+": {"s": "75"}}}})
    assert entity_ids(live(node, store)) == ["sensor.bat_a", "sensor.bat_b", "sensor.bat_c"]


def test_exclude_and_not() -> None:
    node = build(ae([{"domain": "light"}], filter={"exclude": [{"state": "off"}]}))
    store = make_store()
    assert entity_ids(live(node, store)) == ["light.a", "light.c"]
    store.apply({"c": {"light.b": {"+": {"s": "on"}}}})
    assert entity_ids(live(node, store)) == ["light.a", "light.b", "light.c"]
    node = build(ae([{"domain": "light", "not": {"state": "on"}}]))
    assert entity_ids(live(node)) == ["light.b"]


def test_sort_by_name_and_by_numeric_state_and_reverse() -> None:
    node = build(ae([{"domain": "light"}], sort={"method": "name", "ignore_case": True}))
    assert entity_ids(live(node)) == ["light.a", "light.b", "light.c"]
    node = build(ae([{"domain": "light"}], sort={"method": "name", "reverse": True}))
    assert entity_ids(live(node)) == ["light.c", "light.b", "light.a"]
    node = build(ae([{"domain": "sensor"}], sort={"method": "state", "numeric": True}))
    store = make_store()
    assert entity_ids(live(node, store)) == [
        "sensor.bat_b", "sensor.bat_a", "sensor.bat_c", "sensor.bat_d",
    ]
    store.apply({"c": {"sensor.bat_b": {"+": {"s": "200"}}}})
    assert entity_ids(live(node, store)) == [
        "sensor.bat_a", "sensor.bat_c", "sensor.bat_b", "sensor.bat_d",
    ]


def test_unique_true_and_entity() -> None:
    includes = [{"domain": "light"}, {"entity_id": "light.a", "options": {"name": "x"}}]
    base = build(ae(includes))
    assert entity_ids(live(base)) == ["light.a", "light.b", "light.c", "light.a"]
    same = [{"domain": "light"}, {"entity_id": "light.a"}]
    assert entity_ids(live(build(ae(same)))) == ["light.a", "light.b", "light.c", "light.a"]
    assert entity_ids(live(build(ae(same, unique=True)))) == ["light.a", "light.b", "light.c"]
    assert entity_ids(live(build(ae(includes, unique=True)))) == [
        "light.a", "light.b", "light.c", "light.a",
    ]
    assert entity_ids(live(build(ae(includes, unique="entity")))) == [
        "light.a", "light.b", "light.c",
    ]


def test_options_merged_per_item() -> None:
    node = build(ae([{"domain": "light", "options": {"secondary_info": "last-changed"}}]))
    child = live(node)
    assert child is not None
    items = child.fields["entities"]
    assert items[0]["secondary_info"] == "last-changed"
    assert child.entity_refs[:3] == ("light.a", "light.b", "light.c")


def test_card_param_entities_cards_and_badges() -> None:
    node = build(
        ae([{"domain": "light", "options": {"type": "tile"}}], card_param="cards",
           card={"type": "grid", "columns": 2})
    )
    child = live(node)
    assert child is not None and child.type == "grid"
    assert [c.type for c in child.children] == ["tile"] * 3
    assert [c.fields["entity"] for c in child.children] == ["light.a", "light.b", "light.c"]
    assert all(c.actions == () for c in child.children)
    imported = node.children[0]
    assert [c.fields["entity"] for c in imported.children] == ["light.a", "light.b", "light.c"]
    node = build(ae([{"domain": "light"}], card_param="entities", card={"type": "entities"}))
    assert entity_ids(live(node)) == ["light.a", "light.b", "light.c"]
    node = build(ae([{"domain": "light"}], card_param="badges", card={"type": "heading"}))
    child = live(node)
    assert child is not None and child.type == "heading"
    assert [b["entity"] for b in child.fields["badges"]] == ["light.a", "light.b", "light.c"]


def test_show_empty_false_and_true() -> None:
    hidden = build(ae([{"domain": "cover"}], show_empty=False))
    assert live(hidden) is None
    shown = build(ae([{"domain": "cover"}]))
    child = live(shown)
    assert child is not None and entity_ids(child) == []


def test_empty_at_import_then_one_match() -> None:
    off = [s if not s.entity_id.startswith("light.") else st(s.entity_id, "off") for s in STATES]
    node = build(ae([{"domain": "light", "state": "on"}], show_empty=False), off)
    assert node.children == () and node.auto_template is not None
    store = make_store(off)
    assert live(node, store) is None
    store.apply({"c": {"light.b": {"+": {"s": "on"}}}})
    assert entity_ids(live(node, store)) == ["light.b"]


def test_candidate_missing_from_the_store_is_skipped() -> None:
    node = build(ae([{"domain": "light"}]))
    store = make_store([s for s in STATES if s.entity_id != "light.b"])
    assert entity_ids(live(node, store)) == ["light.a", "light.c"]


def test_entity_outside_the_candidate_set_is_ignored() -> None:
    node = build(ae([{"domain": "light"}]))
    store = make_store([*STATES, st("light.new", "on")])
    assert "light.new" not in entity_ids(live(node, store))


def test_invalid_template_gives_a_placeholder_child() -> None:
    node = build(ae([{"domain": "light"}], card={"type": "entities", "title": 5}))
    child = live(node)
    assert child is not None and child.card_class is CardClass.PLACEHOLDER
    assert child.reason.startswith("invalid config")
    node = build(ae([{"domain": "light"}], card={"type": "custom:no-such-card"}))
    child = live(node)
    assert child is not None and child.card_class is CardClass.PLACEHOLDER


@pytest.mark.parametrize("bad", [
    {"grid_options": {"columns": "x"}},
    {"visibility": [5]},
    {"visibility": [{"condition": "state", "entity": 5}]},
])
def test_nested_wrong_type_gives_a_placeholder_child_like_the_import(bad: dict) -> None:
    node = build(ae([{"domain": "light"}], card={"type": "entities", **bad}))
    assert node.children[0].card_class is CardClass.PLACEHOLDER
    child = live(node)
    assert child is not None and child.card_class is CardClass.PLACEHOLDER
    assert child.reason == node.children[0].reason


def test_placeholder_node_has_no_live_child() -> None:
    node = build(ae([{"entity_id": "/(/"}]))
    assert node.card_class is CardClass.PLACEHOLDER
    assert live(node) is None


def test_no_template_keeps_the_imported_child() -> None:
    import dataclasses

    node = build(ae([{"domain": "light"}]))
    stripped = dataclasses.replace(node, auto_template=None)
    assert live(stripped) is node.children[0]
    empty = dataclasses.replace(build(ae([{"domain": "cover"}], show_empty=False)),
                                auto_template=None)
    assert live(empty) is None


def test_unknown_template_keys_are_dropped_and_codes_removed() -> None:
    card = {
        "type": "entities", "x_unknown": 1, "title": "T",
        "grid_options": {"columns": 2, "x_nested": 2},
        "entities": [{"entity": "light.a", "tap_action": {"action": "perform_action",
                      "perform_action": "x.y", "data": {"code": "1234"}}}],
    }
    node = build(ae([{"domain": "light"}], card=card))
    assert node.auto_template is not None and "x_unknown" not in node.auto_template
    assert node.auto_template["type"] == "entities"
    assert "1234" not in repr(node.auto_template)
    assert "x_nested" not in repr(node.auto_template)


def test_card_without_a_type_keeps_its_valid_fields() -> None:
    node = build(ae([{"domain": "light"}], card={"title": "Lights"}))
    assert node.auto_template is not None and node.auto_template["title"] == "Lights"
    assert "type" not in node.auto_template
    child = live(node)
    assert child is not None and child.type == "entities"
    assert child.fields["title"] == "Lights"
    assert entity_ids(child) == ["light.a", "light.b", "light.c"]
    assert child.fields == node.children[0].fields


def test_inputs_are_not_mutated() -> None:
    node = build(ae([{"domain": "light", "options": {"o": [1]}}], sort={"method": "name"},
                    card={"type": "entities", "title": "T"}))
    store = make_store()
    before_states = [store.get(s.entity_id) for s in STATES]
    fields, template = node.fields, node.auto_template
    first = live(node, store)
    second = live(node, store)
    assert first == second
    assert node.fields is fields and node.auto_template is template
    assert [store.get(s.entity_id) for s in STATES] == before_states
    assert first is not None and first.fields["entities"][0]["o"] == (1,)


def test_a_template_that_builds_no_card_gives_a_placeholder_when_empty() -> None:
    """A pop-up is collected apart from the cards, so the builder returns nothing for it."""
    node = build(ae(
        [{"domain": "light", "state": "never"}],
        show_empty=False,
        card={"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#x"},
    ))
    if not is_live(node):
        pytest.skip("the importer already refuses this template")
    child = empty_child(node, REGS)
    assert (child.path, child.card_class) == (f"{node.path}.card", CardClass.PLACEHOLDER)


def test_the_entities_of_a_frozen_template_visibility_are_found() -> None:
    condition = {"condition": "state", "entity": "light.b", "state": "on"}
    node = build(ae(
        [{"domain": "light", "state": "on"}],
        card={"type": "entities", "visibility": [condition]},
    ))
    assert extract_visibility(template_visibility(node), None).ids == ("light.b",)
