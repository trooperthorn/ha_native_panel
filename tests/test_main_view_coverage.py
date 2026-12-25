"""The PLAN.md 14.2 M3 exit rule as a test: no main-view card of the synthetic scenario is drawn
by the placeholder component, except the weatherwise card, which is drawn as `radar`.

The check covers the synthetic scenario, not the real dashboard. Hidden conditional children and
the drawn child of an auto-entities card are main-view nodes and are checked. Pop-ups are not
main-view nodes (the presenter draws the first view only), so they are left out on purpose.
`weather-forecast` stays current-only by design and is drawn natively, so it passes."""

import re
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.fake import read_scenario
from hapanel.engine.ha.registries import Registries
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import CardNode, Dashboard, iter_nodes
from hapanel.engine.layout import is_radar_card
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

ROOT = Path(__file__).parent
SCENARIO = ROOT / "fixtures" / "scenarios" / "overview-synthetic"
REGISTRY_QML = ROOT.parent / "src" / "hapanel" / "ui" / "qml" / "cards" / "CardRegistry.qml"
PLACEHOLDER = "placeholder"
RADAR = "radar"


def registry_branches(text: str) -> frozenset[str]:
    """The view types that CardRegistry.qml gives a component of their own."""
    return frozenset(re.findall(r'type === "([a-z_]+)"', text)) - {PLACEHOLDER}


def undrawn(update: PresenterUpdate, model: Dashboard, branches: frozenset[str]) -> list[str]:
    """'path: card type' for each main-view node that no component of its own draws."""
    assert update.tree is not None
    nodes: dict[str, CardNode] = {n.path: n for n in model.live_nodes()}
    for node in list(nodes.values()):
        nodes.update((n.path, n) for n in iter_nodes(node))
    found: list[str] = []
    for path, view_type in zip(update.tree.paths, update.tree.types, strict=True):
        node = nodes.get(path)
        card_type = node.type if node is not None else "unknown"
        radar_ok = node is not None and is_radar_card(node) and view_type == RADAR
        placeholder_class = node is not None and node.card_class is CardClass.PLACEHOLDER
        if view_type == PLACEHOLDER or view_type not in branches:
            found.append(f"{path}: {card_type}")
        elif placeholder_class and not radar_ok:
            found.append(f"{path}: {card_type}")
    # The badges row is one node in the tree and leaves a placeholder badge out, so look at each.
    for badge in model.views[0].badges:
        if badge.card_class is CardClass.PLACEHOLDER:
            found.append(f"{badge.path}: {badge.type}")
    return found


def present(raw: Any, registries: Registries, states: Any) -> tuple[PresenterUpdate, Dashboard]:
    from hapanel.engine.ha.store import EntityStore

    model, digest = _import(raw, registries, states)
    updates: list[PresenterUpdate] = []
    presenter = Presenter(EntityStore(), registries, ThemeTokens(), 1920.0, updates.append)
    presenter.on_model(model, digest)
    return updates.pop(), model


def _branches() -> frozenset[str]:
    return registry_branches(REGISTRY_QML.read_text(encoding="utf-8"))


def _cards(*cards: dict[str, Any]) -> dict[str, Any]:
    return {"views": [{"type": "sections", "max_columns": 1,
                       "sections": [{"type": "grid", "cards": list(cards)}]}]}


def test_the_registry_text_has_the_expected_branches() -> None:
    branches = _branches()
    assert {"tile", "radar", "picture_glance", "weather", "flow", "container"} <= branches
    assert PLACEHOLDER not in branches


def test_no_main_view_node_of_the_synthetic_scenario_is_a_placeholder() -> None:
    scenario = read_scenario(SCENARIO)
    update, model = present(scenario.dashboard, scenario.registries, scenario.states)
    assert update.tree is not None and len(update.tree.paths) > 20
    assert PLACEHOLDER not in update.tree.types
    assert RADAR in update.tree.types  # the one allowed gap is drawn as the radar card
    assert undrawn(update, model, _branches()) == []


def test_the_synthetic_scenario_includes_hidden_conditional_and_auto_entities_children() -> None:
    scenario = read_scenario(SCENARIO)
    update, model = present(scenario.dashboard, scenario.registries, scenario.states)
    assert update.tree is not None
    tree = set(update.tree.paths)
    hidden = {view.path for view in update.views if not view.visible}
    nodes = [n for top in model.live_nodes() for n in iter_nodes(top)]
    for wrapper in ("conditional", "custom:auto-entities"):
        paths = {n.path for n in nodes if n.type == wrapper}
        assert paths, wrapper
        children = {p for p in tree if any(p.startswith(f"{w}.card") for w in paths)}
        assert children, wrapper
        if wrapper == "conditional":
            assert children & hidden  # a hidden child is still checked


def test_an_unsupported_card_type_fails_naming_its_path_and_type() -> None:
    update, model = present(
        _cards({"type": "tile", "entity": "light.a"}, {"type": "custom:universal-remote-card"}),
        Registries(), {},
    )
    assert PLACEHOLDER in (update.tree.types if update.tree else ())
    assert undrawn(update, model, _branches()) == [
        "views[0].sections[0].cards[1]: custom:universal-remote-card"
    ]


def test_a_weatherwise_card_is_allowed_only_as_the_radar() -> None:
    update, model = present(
        _cards({"type": "custom:weatherwise-card", "title": "Radar"}), Registries(), {}
    )
    assert update.tree is not None and update.tree.types == (RADAR,)
    assert undrawn(update, model, _branches()) == []


def test_a_weatherwise_card_with_an_invalid_config_fails() -> None:
    update, model = present(
        _cards({"type": "custom:weatherwise-card", "view": 5}), Registries(), {}
    )
    assert undrawn(update, model, _branches()) == [
        "views[0].sections[0].cards[0]: custom:weatherwise-card"
    ]


def test_a_view_type_missing_from_the_registry_text_fails() -> None:
    update, model = present(
        _cards({"type": "tile", "entity": "light.a"}, {"type": "custom:weatherwise-card"}),
        Registries(), {},
    )
    text = REGISTRY_QML.read_text(encoding="utf-8").replace('type === "radar"', 'type === "x"')
    assert undrawn(update, model, registry_branches(text)) == [
        "views[0].sections[0].cards[1]: custom:weatherwise-card"
    ]


@pytest.mark.parametrize(
    ("dropped", "card"),
    [("tile", {"type": "tile", "entity": "light.a"}),
     ("picture_glance", {"type": "picture-glance", "entities": ["light.a"]}),
     ("map", {"type": "map", "entities": ["person.a"]}),
     ("home", {"type": "custom:hapanel-home", "boxes": [], "rooms": [], "note": ""})],
)
def test_removing_a_registry_branch_is_caught(dropped: str, card: dict[str, Any]) -> None:
    update, model = present(_cards(card), Registries(), {})
    assert undrawn(update, model, _branches()) == []
    assert undrawn(update, model, _branches() - {dropped}) == [
        f"views[0].sections[0].cards[0]: {card['type']}"
    ]


def test_an_unsupported_badge_fails_naming_its_path() -> None:
    raw = _cards({"type": "tile", "entity": "light.a"})
    raw["views"][0]["badges"] = [
        {"type": "entity", "entity": "light.a"}, {"type": "custom:mystery-badge"},
    ]
    update, model = present(raw, Registries(), {})
    found = undrawn(update, model, _branches())
    assert len(found) == 1 and found[0].startswith("views[0].badges[1]: ")
