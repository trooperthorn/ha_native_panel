"""for_each wiring, expanded-card re-validation and pop-ups in the model (PLAN.md 5.2, 5.3, 5.4)."""

from dataclasses import dataclass
from typing import Any

from hapanel.engine.actions.gate import Allowlist
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.decluttering import expand_card, expand_dashboard
from hapanel.engine.importer.model import (
    CardNode,
    Dashboard,
    PolicyInputs,
    build_model,
    iter_nodes,
)

AREAS = [
    {"area_id": "kitchen", "name": "Kitchen"},
    {"area_id": "full", "name": "full"},
]
ENTITIES = [
    {"entity_id": "light.k1", "area_id": "kitchen", "name": "Counter"},
    {"entity_id": "light.k2", "area_id": "kitchen", "name": "Island"},
    {"entity_id": "light.f1", "area_id": "full", "name": "Full One"},
    {"entity_id": "light.loose", "name": "Loose"},
]


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


INPUTS = PolicyInputs(_Actions())


def regs(**over: Any) -> Registries:
    payloads: dict[str, Any] = {"entities": ENTITIES, "areas": AREAS}
    payloads.update(over)
    return Registries.from_payloads(**payloads)


def states(*ids: str) -> dict[str, EntityState]:
    return {i: EntityState(i, "off", {}) for i in ids}


STATES = states("light.k1", "light.k2", "light.f1", "light.loose", "sensor.x")


def dash(cards: list[Any], templates: dict[str, Any] | None = None) -> dict[str, Any]:
    config: dict[str, Any] = {
        "views": [{"path": "home", "type": "sections", "sections": [{"cards": cards}]}]
    }
    if templates is not None:
        config["decluttering_templates"] = templates
    return config


def build(
    config: dict[str, Any], registries: Registries | None = None, s: Any = None
) -> Dashboard:
    expanded = expand_dashboard(config).config
    return build_model(expanded, registries or regs(), s or STATES, INPUTS)


def first(model: Dashboard) -> CardNode:
    return model.views[0].sections[0].cards[0]


TILE = {"tile": {"card": {"type": "tile", "entity": "[[entity]]", "name": "[[name]]"}}}


def for_each_card(**spec: Any) -> dict[str, Any]:
    return {
        "type": "custom:decluttering-card",
        "template": "tile",
        "for_each": {"domain": "light", **spec},
    }


# --- for_each ---------------------------------------------------------------------------------


def test_grouped_grid_with_columns_and_empty_message() -> None:
    card = for_each_card(
        group_by="area", layout="grid", columns=3, empty_message="Nothing here", sort_by="name"
    )
    node = first(build(dash([card], TILE)))
    assert node.card_class is CardClass.NATIVE and node.reason == ""
    assert node.grid_options.columns == 12 and node.grid_options.min_columns == 1
    assert node.type == "custom:decluttering-card"
    assert node.provenance is not None
    assert node.provenance.template == "tile" and node.provenance.for_each is True
    assert node.provenance.wrapper_path == node.path
    fe = node.for_each
    assert fe is not None
    assert (fe.layout, fe.columns, fe.grouped, fe.empty_message) == (
        "grid", 3, True, "Nothing here"
    )
    assert [g.label for g in fe.groups] == ["Kitchen", "full", "Ungrouped"]
    flat = [c for g in fe.groups for c in g.cards]
    assert sorted(c.path for c in flat) == sorted(c.path for c in node.children)
    assert len(node.children) == 4
    for child in node.children:
        assert child.card_class is CardClass.NATIVE
        assert child.provenance == node.provenance
        assert child.path.startswith(f"{node.path}.cards[")
    assert {r for c in node.children for r in c.entity_refs} == {
        "light.k1", "light.k2", "light.f1", "light.loose"
    }
    (candidates,) = node.candidate_sets
    assert candidates.source == "for_each"
    assert sorted(candidates.matched) == ["light.f1", "light.k1", "light.k2", "light.loose"]


def test_defaults_are_stack_and_two_columns() -> None:
    fe = first(build(dash([for_each_card()], TILE))).for_each
    assert fe is not None
    assert (fe.layout, fe.columns, fe.grouped, fe.empty_message) == ("stack", 2, False, None)
    assert [g.label for g in fe.groups] == [""]


def test_no_matches_outputs_nothing_and_keeps_empty_message_only_when_set() -> None:
    plain = first(build(dash([for_each_card(domain="cover")], TILE)))
    assert plain.card_class is CardClass.NATIVE
    assert plain.children == () and plain.for_each is not None
    assert plain.for_each.groups == () and plain.for_each.empty_message is None
    assert plain.candidate_sets[0].matched == ()
    shown = first(build(dash([for_each_card(domain="cover", empty_message="None")], TILE)))
    assert shown.children == () and shown.for_each is not None
    assert shown.for_each.empty_message == "None"


def test_bad_typed_key_fails_only_that_card() -> None:
    templates = {
        "tile": {"card": {"type": "tile", "entity": "[[entity]]", "grid_options": {
            "columns": "[[area]]"}}}
    }
    node = first(build(dash([for_each_card(area=["kitchen", "full"])], templates)))
    by_entity = {c.fields["entity"]: c for c in node.children}
    assert by_entity["light.f1"].card_class is CardClass.NATIVE
    assert by_entity["light.k1"].card_class is CardClass.PLACEHOLDER
    assert by_entity["light.k1"].reason.startswith("invalid config:")
    assert by_entity["light.k2"].card_class is CardClass.PLACEHOLDER
    assert node.card_class is CardClass.NATIVE


def test_hostile_device_name_adds_no_keys() -> None:
    hostile = 'x", "service": "lock.unlock", "evil": {"a": "[[entity]]"} [[name]]'
    registries = regs(
        entities=[{"entity_id": "light.k1", "device_id": "d"}],
        devices=[{"id": "d", "name": hostile}],
    )
    node = first(build(dash([for_each_card()], TILE), registries, states("light.k1")))
    (child,) = node.children
    assert child.card_class is CardClass.NATIVE
    assert child.fields["name"] == hostile
    assert set(child.fields) == {"type", "entity", "name"}
    assert child.entity_refs == ("light.k1",)


def test_nested_decluttering_in_a_for_each_card_resolves() -> None:
    templates = {
        "row": {
            "default": [{"suffix": "-"}],
            "card": {
                "type": "vertical-stack",
                "cards": [{
                    "type": "custom:decluttering-card",
                    "template": "inner",
                    "variables": [{"who": "[[entity]]"}],
                }],
            },
        },
        "inner": {"card": {"type": "tile", "entity": "[[who]]"}},
    }
    card = {
        "type": "custom:decluttering-card", "template": "row",
        "for_each": {"domain": "light", "area": "kitchen"},
    }
    model = build(dash([card], templates))
    node = first(model)
    assert node.card_class is CardClass.NATIVE and node.reason == ""
    assert len(node.children) == 2
    inner = [n for n in iter_nodes(node) if n.type == "tile"]
    assert sorted(n.fields["entity"] for n in inner) == ["light.k1", "light.k2"]
    assert all(n.card_class is CardClass.NATIVE for n in inner)
    assert not any("not found" in n.reason for n in iter_nodes(node))


def test_nested_template_is_not_found_when_the_card_is_expanded_alone() -> None:
    config = dash([], {"inner": {"card": {"type": "tile", "entity": "light.k1"}}})
    nested = {"type": "custom:decluttering-card", "template": "inner"}
    assert expand_card(config, nested, "p", ()).errors == []
    alone = expand_dashboard({"views": [nested]})
    assert [e.reason for e in alone.errors] == ['template "inner" was not found']
    cyc = expand_card(config, nested, "p", ["inner"])
    assert "references itself" in cyc.errors[0].reason


def test_for_each_cycle_and_missing_template_and_errors_become_reasons() -> None:
    cyc = {"loop": {"card": {
        "type": "custom:decluttering-card", "template": "loop", "for_each": {"domain": "light"},
    }}}
    node = first(build(dash([{**for_each_card(), "template": "loop"}], cyc)))
    assert node.card_class is CardClass.NATIVE
    assert all(c.card_class is CardClass.PLACEHOLDER for c in node.children)
    assert all("references itself" in c.reason for c in node.children)
    missing = first(build(dash([{**for_each_card(), "template": "nope"}], TILE)))
    assert missing.card_class is CardClass.PLACEHOLDER
    assert missing.reason == 'template "nope" was not found'
    assert missing.grid_options.columns == 12
    bad = first(build(dash([for_each_card(exclude=5)], TILE)))
    assert bad.card_class is CardClass.PLACEHOLDER and "exclude" in bad.reason
    noted = first(build(dash([for_each_card(sort_by="size")], TILE)))
    assert noted.card_class is CardClass.NATIVE and "sort_by" in noted.reason
    bad_vars = first(build(dash([{**for_each_card(), "variables": {"a": 1}}], TILE)))
    assert bad_vars.card_class is CardClass.PLACEHOLDER
    assert bad_vars.reason == "variables must be a list of single-key maps"


def test_debug_is_a_placeholder() -> None:
    node = first(build(dash([for_each_card(debug=True)], TILE)))
    assert node.card_class is CardClass.PLACEHOLDER
    assert node.reason == "for_each debug mode" and node.children == ()
    assert node.grid_options.columns == 12


# --- pop-ups ----------------------------------------------------------------------------------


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


def tap(node: CardNode) -> Any:
    return next(e.spec for e in node.actions if e.path == "tap_action")


def test_popup_keyed_by_hash_keeps_its_header_switch_action() -> None:
    config = dash([
        popup("#ev", {"type": "tile", "entity": "sensor.x"}, entity="light.k1",
              name="EV", button_type="switch"),
        nav("light.k2", "#ev"),
    ])
    model = build(config)
    (pop,) = model.popups
    assert pop.hash == "#ev" and pop.name == "EV" and pop.card_class is CardClass.NATIVE
    assert pop.header.type == "custom:bubble-card" and pop.header.entity_refs == ("light.k1",)
    (toggle,) = [e.spec for e in pop.header.actions if e.spec.kind == "toggle"]
    assert toggle.entity_id == "light.k1" and toggle.gate_classes
    assert [c.fields["entity"] for c in pop.cards] == ["sensor.x"]
    (view_card,) = model.views[0].sections[0].cards
    assert view_card.type == "tile"  # the pop-up is not a card of the section
    assert tap(view_card).kind == "navigate" and tap(view_card).navigation_path == "#ev"
    live = {n.path for n in model.live_nodes()}
    assert pop.header.path in live and pop.cards[0].path in live


def test_unknown_popup_hash_is_refused() -> None:
    model = build(dash([nav("light.k1", "#nope")]))
    spec = tap(first(model))
    assert spec.kind == "refused" and spec.reason == "unknown pop-up"
    assert model.popups == ()
    other = build(dash([popup("#ev"), nav("light.k1", "#nope")]))
    assert tap(other.views[0].sections[0].cards[0]).reason == "unknown pop-up"


def test_popup_reachable_only_from_another_reachable_popup_is_kept() -> None:
    config = dash([
        popup("#a", nav("sensor.x", "#b")),
        popup("#b", {"type": "tile", "entity": "light.k2"}),
        nav("light.k1", "#a"),
    ])
    model = build(config)
    assert {p.hash: p.card_class for p in model.popups} == {
        "#a": CardClass.NATIVE, "#b": CardClass.NATIVE
    }
    assert "light.k2" in {r for n in model.live_nodes() for r in n.entity_refs}


def test_unreachable_popup_is_dropped_and_adds_nothing_live() -> None:
    config = dash([
        popup(
            "#media_closet",
            {"type": "tile", "entity": "sensor.popup_only"},
            {"type": "custom:auto-entities", "card": {"type": "entities"},
             "filter": {"include": [{"domain": "light"}]}},
            entity="switch.header_only", button_type="switch",
        ),
        popup("#island", {"type": "tile", "entity": "sensor.island_only"}),
        popup("#loop_a", nav("sensor.loop", "#loop_b")),
        popup("#loop_b", nav("sensor.loop2", "#loop_a")),
        nav("light.k1", "#island"),
    ])
    model = build(config)
    by_hash = {p.hash: p for p in model.popups}
    closet = by_hash["#media_closet"]
    assert closet.card_class is CardClass.DROPPED and closet.reason == "unreachable"
    assert by_hash["#island"].card_class is CardClass.NATIVE
    assert by_hash["#loop_a"].card_class is CardClass.DROPPED
    assert by_hash["#loop_b"].card_class is CardClass.DROPPED
    # the dropped nodes keep their refs and actions for the coverage report
    assert closet.header.entity_refs == ("switch.header_only",)
    assert any(e.spec.kind == "toggle" for e in closet.header.actions)
    assert closet.cards[0].entity_refs == ("sensor.popup_only",)

    live = list(model.live_nodes())
    paths = {n.path for n in live}
    assert closet.header.path not in paths and closet.cards[0].path not in paths
    refs = {r for n in live for r in n.entity_refs}
    assert "switch.header_only" not in refs and "sensor.popup_only" not in refs
    assert "sensor.loop" not in refs and "sensor.island_only" in refs
    pairs = {
        (service, entry.spec.entity_id)
        for n in live
        for entry in n.actions
        for service, _gate in entry.spec.gate_classes
    }
    assert ("switch.toggle", "switch.header_only") not in pairs
    assert not any(e == "switch.header_only" for _s, e in pairs)
    assert not any(c.source == "auto-entities" for n in live for c in n.candidate_sets
                   if n.path.startswith(closet.path))


def test_navigate_to_a_dropped_popup_hash_from_a_dropped_popup_does_not_revive_it() -> None:
    config = dash([
        popup("#a", {"type": "tile", "entity": "light.k1"}),
        popup("#b", nav("sensor.x", "#a")),
    ])
    model = build(config)
    assert all(p.card_class is CardClass.DROPPED for p in model.popups)
    assert list(model.live_nodes()) == []


def test_invalid_and_duplicate_popup_hashes_are_placeholders_in_place() -> None:
    config = dash([popup("bad"), popup("#a"), popup("#a"), nav("light.k1", "#a")])
    model = build(config)
    cards = model.views[0].sections[0].cards
    assert [c.card_class for c in cards[:2]] == [CardClass.PLACEHOLDER] * 2
    assert [c.reason for c in cards[:2]] == ["invalid pop-up hash", "duplicate pop-up hash"]
    assert [p.hash for p in model.popups] == ["#a"]


def test_popup_inside_conditional_is_placeholder() -> None:
    config = dash([{
        "type": "conditional",
        "conditions": [{"condition": "state", "entity": "sensor.x", "state": "on"}],
        "card": popup("#p", {"type": "tile", "entity": "light.k1"}),
    }])
    model = build(config)
    assert "#p" not in [p.hash for p in model.popups]
    (child,) = first(model).children
    assert child.card_class is CardClass.PLACEHOLDER
    assert child.reason == "pop-up inside conditional"


def test_for_each_stack_popup_duplicates() -> None:
    templates = {
        "pop": {"card": {
            "type": "vertical-stack",
            "cards": [popup("#p", entity="[[entity]]", button_type="switch")],
        }}
    }
    card = {
        "type": "custom:decluttering-card", "template": "pop",
        "for_each": {"domain": "light", "area": "kitchen"},
    }
    model = build(dash([card], templates))
    assert [p.hash for p in model.popups] == ["#p"]
    reasons = [
        n.reason for n in iter_nodes(first(model))
        if n.card_class is CardClass.PLACEHOLDER
    ]
    assert reasons == ["duplicate pop-up hash"]
    allow = Allowlist.from_model(model)
    # the second match's header (light.k2) is the placeholder and adds no pair
    assert not any("light.k2" in targets for _, targets in allow.pairs)
