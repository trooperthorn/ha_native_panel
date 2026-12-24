"""Container bounds, the held-update merge in the runtime and placeholders (M3.5 part 2)."""

from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.config import Config
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.layout import MAX_CONTAINER_CHILDREN, MAX_CONTAINER_DEPTH
from hapanel.engine.present.presenter import REASON_TOO_DEEP, PresenterUpdate
from hapanel.engine.present.views import (
    NO_RECT,
    CardDelta,
    CardTree,
    ContainerView,
    PlaceholderView,
    SubtreeUpdate,
)
from test_presenter import _import
from test_presenter_geometry import SWITCH_ON, Rig, _flip, _switch_store
from test_runtime_fake import _scenario, _switches

ROOT = "views[0].sections[0].cards[0]"


def _rig(
    config: dict[str, Any], width: float = 1000.0, *after: dict[str, Any],
    store: EntityStore | None = None,
) -> Rig:
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [config, *after]}]}]}
    model, digest = _import(raw, Registries(), {})
    return Rig(model, digest, width, Registries(), store if store is not None else EntityStore())


def _nest(levels: int) -> dict[str, Any]:
    card: dict[str, Any] = {"type": "tile", "entity": "light.leaf"}
    for _ in range(levels):
        card = {"type": "vertical-stack", "cards": [card]}
    return card


def test_a_container_nested_too_deep_is_a_placeholder_with_a_fixed_reason_and_no_children() -> None:
    rig = _rig(_nest(MAX_CONTAINER_DEPTH + 2))
    assert rig.full.tree is not None
    paths = rig.full.tree.paths
    assert len(paths) == MAX_CONTAINER_DEPTH + 1  # nine levels: eight containers and one cut
    cut = next(v for v in rig.full.views if v.path == paths[-1])
    assert isinstance(cut, PlaceholderView) and cut.reason == REASON_TOO_DEEP
    assert cut.type_name == "vertical-stack"
    inner = next(v for v in rig.full.views if v.path == paths[-2])
    assert isinstance(inner, ContainerView) and inner.child_paths == (paths[-1],)
    # Every level has a rectangle, the cut one the placeholder height.
    assert all(v.visible and v.rect.width > 0 for v in rig.full.views)
    assert cut.rect.height == 56.0


def test_a_container_at_the_depth_limit_still_draws() -> None:
    rig = _rig(_nest(MAX_CONTAINER_DEPTH - 1))
    leaf = rig.full.views[-1]
    assert leaf.type == "tile" and leaf.visible and leaf.rect.height == 56.0


def test_children_past_the_cap_are_not_in_the_tree() -> None:
    cards = [{"type": "tile", "entity": f"light.l{i}"} for i in range(MAX_CONTAINER_CHILDREN + 5)]
    rig = _rig({"type": "vertical-stack", "cards": cards})
    box = rig.full.views[0]
    assert isinstance(box, ContainerView)
    assert len(box.child_paths) == len(rig.full.views) - 1 == MAX_CONTAINER_CHILDREN


def test_a_placeholder_container_has_no_nested_views() -> None:
    rig = _rig({"type": "vertical-stack", "cards": "not a list"})
    assert rig.full.tree is not None
    assert rig.full.tree.paths == (ROOT,) and rig.full.tree.types == ("placeholder",)


def test_a_nested_card_that_is_not_drawn_is_a_placeholder_in_the_container() -> None:
    rig = _rig({"type": "vertical-stack", "cards": [
        {"type": "tile", "entity": "light.a"}, {"type": "custom:universal-remote-card"}]})
    assert rig.full.tree is not None
    assert rig.full.tree.types == ("container", "tile", "placeholder")
    assert rig.full.tree.parents == ("views[0].sections[0]", ROOT, ROOT)


def test_the_runtime_merges_a_held_update_with_a_subtree_update(tmp_path: Path) -> None:
    from hapanel.engine.runtime import PanelRuntime

    class Sink:
        def on_frame(self, frame: object) -> None:
            pass

    scenario = _scenario(tmp_path, [])
    runtime = PanelRuntime(Config(), _switches(scenario), tmp_path / "state", Sink())
    tree = CardTree(("r", "r.a"), ("container", "tile"), ("s", "r"))
    runtime._on_present(PresenterUpdate("h", tree, (), (CardDelta("r.a", (("x", 1),)),)))  # noqa: SLF001
    sub = SubtreeUpdate("r", ("r.a",), CardTree((), (), ()), ())
    runtime._on_present(  # noqa: SLF001
        PresenterUpdate("h", None, (), (CardDelta("r", (("y", 1),)),), (sub,))
    )
    held = runtime._outbox  # noqa: SLF001
    assert held is not None
    assert held.tree == tree and held.subtrees == (sub,)
    assert held.deltas == (CardDelta("r", (("y", 1),)),)  # r.a was removed: its delta is gone
    runtime._on_present(PresenterUpdate("h2", tree, (), ()))  # noqa: SLF001
    assert runtime._outbox is not None and runtime._outbox.subtrees == ()  # noqa: SLF001


HEADER = 68.8  # the card header of a titled stack or grid: 24 above, a 28.8 line, 16 below


def _two_tiles(**extra: Any) -> dict[str, Any]:
    cards = [{"type": "tile", "entity": f"light.{i}"} for i in ("a", "b")]
    return {"type": "grid", "cards": cards, **extra}


def test_a_titled_container_reserves_a_header_above_its_children() -> None:
    plain = _rig(_two_tiles())
    titled = _rig(_two_tiles(title="Batteries"))
    box = titled.full.views[0]
    assert isinstance(box, ContainerView) and box.title == "Batteries"
    bare = plain.full.views[0]
    assert isinstance(bare, ContainerView) and bare.title == ""
    assert box.rect.height == pytest.approx(bare.rect.height + HEADER, abs=0.01)
    assert titled.full.views[1].rect.y == pytest.approx(box.rect.y + HEADER, abs=0.01)
    # Without a title nothing moves, and a blank one counts as none.
    assert plain.full.views[1].rect.y == bare.rect.y
    blank = _rig(_two_tiles(title="  "))
    assert [v.rect for v in blank.full.views] == [v.rect for v in plain.full.views]
    assert isinstance(blank.full.views[0], ContainerView) and blank.full.views[0].title == ""


def test_a_hidden_titled_container_shows_no_header_and_takes_no_room() -> None:
    config = _two_tiles(title="Batteries", visibility=[SWITCH_ON])
    after = {"type": "tile", "entity": "light.after"}
    rig = _rig(config, 1000.0, after, store=_switch_store())
    stack, below = ROOT, "views[0].sections[0].cards[1]"
    before = rig.rects()
    _flip(rig, "off")
    now = rig.rects()
    assert {now[stack], now[f"{stack}.cards[0]"], now[f"{stack}.cards[1]"]} == {NO_RECT}
    deltas = {d.path: dict(d.changes) for u in rig.updates for d in u.deltas}
    assert deltas[stack]["visible"] is False
    assert now[below].y == before[stack].y
    _flip(rig, "on")
    assert rig.rects() == before
