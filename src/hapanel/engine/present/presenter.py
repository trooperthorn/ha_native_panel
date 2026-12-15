"""The presenter: dependency index, card views and per-card diffs (GUI-DESIGN.md 3.2, E2).

`DependencyIndex.build(model)` maps an entity id to the card paths that read it: each live
node's `entity_refs`, the entities its visibility conditions name, and the entities the visibility
of the section it sits in names. `Presenter.on_model(model, hash)` builds a `CardView` for every
card of the first view's sections and emits a full update when the hash is new (the tree and
every view); the same hash again rebuilds all views and emits only the differences, which is how
a reconnect refreshes the cards. `Presenter.on_changes(changes)` is the `ChangeSink`: it looks
the changed entity ids up in the index, rebuilds only those cards, compares each with the view
last sent field by field and emits a `CardDelta` of the changed fields only. A change that alters
no field emits nothing.

M3.2 draws tiles; every other card is a `PlaceholderView`. Cards nested inside a card (stack
children, a conditional's card) get no view yet; their rectangles come with the containers
(M3.5). The first view only is presented (the main view).

Visibility (E12, M3.4 part 1): the presenter evaluates the `visibility` conditions of every
top-level card (host = the card's string `entity`) and section with `visibility.evaluate`, the
viewport width and the optional `user_id`, and keeps the set of hidden card and section paths. A
section whose own conditions pass but whose cards are all hidden by their conditions is hidden
too (hui-section.ts), and a disabled card counts as hidden for that rule (hui-card.ts); a
section with no cards is not hidden by it. A card or section with any key path under its
`visibility` in the model's side table (conditions cut short, an unknown key, a bad entity)
stays visible, as docs/ARCHITECTURE.md requires when that list is not empty.
`on_changes`, a same-hash `on_model` and `relayout` evaluate again; when the set differs the cards
are placed again and the affected and the moved cards are refreshed in one update, and a raise
restores the old rectangles and hidden set. `set_viewport` makes `relayout` evaluate again, so a
`screen` condition follows the width. A `conditional` card's own `conditions` and any nested
card are part 2.
Geometry uses `place_sections` and `place_cards` at the logical viewport width; the height of an
auto-row card is `layout.content_height(node, width, measured)` (E21), where `measured` is the
GUI's last reported height for that card at that width. `CardView.rect` is the section offset plus
the card offset. `set_viewport` and `report_height` only record the input; `relayout()` then
places everything once, rebuilds the cards whose rectangle moved and emits deltas for them. A
reported height within 1 px of the height in use is ignored. A hidden or disabled card takes no
cell and has no rectangle; the cards after it close the gap.

The presenter runs on the engine thread only and calls `emit` on that thread.
"""

import logging
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.session import validate_entity_ids
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.entities import extract_visibility
from hapanel.engine.importer.model import CardNode, Dashboard, Section, View
from hapanel.engine.layout import Placement, content_height, place_cards, place_sections
from hapanel.engine.present.views import (
    NO_RECT,
    PLACEHOLDER_TYPE,
    TILE_TYPE,
    CardDelta,
    CardTree,
    CardView,
    Rect,
    diff_fields,
    placeholder_view,
    tile_view,
)
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext, evaluate

log = logging.getLogger(__name__)

ContentHeight = Callable[[CardNode, float], float]


MEASURE_EPSILON = 1.0  # a reported height closer than this to the one in use is ignored
WIDTH_EPSILON = 0.5  # a measurement counts for a card at this width or within this much of it


@dataclass(frozen=True, slots=True)
class PresenterUpdate:
    """What the presenter hands on: a full update carries `tree` and every view, else deltas."""

    model_hash: str
    tree: CardTree | None
    views: tuple[CardView, ...]
    deltas: tuple[CardDelta, ...]


class DependencyIndex:
    """Entity id to the card paths that depend on it. Frozen after `build`."""

    def __init__(self, paths_by_entity: dict[str, frozenset[str]]) -> None:
        self._paths = MappingProxyType(paths_by_entity)

    @classmethod
    def build(cls, model: Dashboard) -> "DependencyIndex":
        index: dict[str, set[str]] = {}

        def add(entity_ids: Iterable[str], path: str) -> None:
            for entity_id in entity_ids:
                index.setdefault(entity_id, set()).add(path)

        for node in model.live_nodes():
            host = node.fields.get("entity")
            add(_valid_ids(node.entity_refs), node.path)
            add(
                _valid_ids(
                    extract_visibility(node.visibility, host if isinstance(host, str) else None).ids
                ),
                node.path,
            )
        for view in model.views:
            for section in view.sections:
                ids = _valid_ids(section.entity_refs)
                for card in section.cards:
                    add(ids, card.path)
        return cls({entity_id: frozenset(paths) for entity_id, paths in index.items()})

    def paths_for(self, entity_id: str) -> frozenset[str]:
        return self._paths.get(entity_id, frozenset())

    def entity_ids(self) -> frozenset[str]:
        return frozenset(self._paths)


def _valid_ids(raw: Iterable[str]) -> tuple[str, ...]:
    """The valid ids of `raw`, each checked on its own so one bad id drops only itself."""
    out: list[str] = []
    for item in raw:
        try:
            out.extend(validate_entity_ids([item]))
        except ValueError:
            continue
    return tuple(out)


def _section_height(
    section: Section, width: float, content_height: ContentHeight, hidden: frozenset[str]
) -> float:
    placed = place_cards(section, width, content_height, lambda n: n.path not in hidden)
    return max((p.y + p.height for p in placed), default=0.0)


class Presenter:
    def __init__(
        self,
        store: EntityStore,
        registries: Registries,
        tokens: ThemeTokens,
        viewport_width: float,
        emit: Callable[[PresenterUpdate], None],
        content_height_override: ContentHeight | None = None,
        user_id: str | None = None,
        translations: Translations | None = None,
        codepoints: Mapping[str, int] | None = None,
    ) -> None:
        self._store = store
        self._registries = registries
        self._tokens = tokens
        self._translations = translations or Translations()
        self._codepoints: Mapping[str, int] = codepoints or {}
        self._viewport_width = viewport_width
        self._emit = emit
        self._height_override = content_height_override
        self._user_id = user_id  # never logged
        self._hidden: frozenset[str] = frozenset()  # card and section paths hidden by conditions
        self._keep: frozenset[str] = frozenset()  # paths whose conditions the importer cut short
        self._view_model: View | None = None
        self._measured: dict[str, tuple[float, float]] = {}  # path -> (width, height)
        self._dirty = False
        self._hash: str | None = None
        self._index = DependencyIndex({})
        self._nodes: dict[str, CardNode] = {}
        self._rects: dict[str, Rect] = {}
        self._sent: dict[str, CardView] = {}
        self._tree = CardTree((), (), ())

    @property
    def index(self) -> DependencyIndex:
        return self._index

    @property
    def tokens(self) -> ThemeTokens:
        return self._tokens

    @property
    def translations(self) -> Translations:
        return self._translations

    @property
    def tree(self) -> CardTree:
        return self._tree

    def _content_height(self, node: CardNode, width: float) -> float:
        if self._height_override is not None:
            return self._height_override(node, width)
        return content_height(node, width, self._measured_for(node.path, width))

    def _measured_for(self, path: str, width: float) -> float | None:
        entry = self._measured.get(path)
        if entry is None or abs(entry[0] - width) > WIDTH_EPSILON:
            return None
        return entry[1]

    def set_viewport(self, logical_width: float) -> None:
        """Record a new logical viewport width; `relayout` applies it."""
        if logical_width != self._viewport_width:
            self._viewport_width = logical_width
            self._dirty = True

    def report_height(self, path: str, width: float, height: float) -> None:
        """Record the GUI's measured height of a card at `width`; `relayout` applies it.

        Unknown paths, non-finite or negative numbers, and a height within 1 px of the one in use
        (the stored measurement at this width, else the engine's own height) are ignored."""
        node = self._nodes.get(path)
        if node is None:
            return
        if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height < 0:
            return
        if abs(self._content_height(node, width) - max(height, 0.0)) < MEASURE_EPSILON:
            return
        self._measured[path] = (width, height)
        self._dirty = True

    def relayout(self) -> bool:
        """Place everything again if an input changed; emit rectangle deltas for moved cards."""
        if not self._dirty:
            return False
        self._dirty = False
        if self._hash is None:
            return False
        old, old_hidden = self._rects, self._hidden
        try:
            self._hidden = self._evaluate_hidden(self._view_model)
            self._rects = self._place(self._view_model)
            moved = tuple(path for path in self._nodes if old.get(path) != self._rects.get(path))
            if moved:
                self._refresh(moved, self._hash)
        except Exception:
            # `_sent` still holds the old rects, so keep `_rects` in step and try again next time.
            self._rects, self._hidden = old, old_hidden
            self._dirty = True
            raise
        return bool(moved)

    def on_model(self, model: Dashboard, model_hash: str) -> None:
        """Present the model: a full update for a new hash, else only what differs."""
        if model_hash == self._hash and self._nodes:
            self._reevaluate(tuple(self._nodes), model_hash)
            return
        # Build everything into locals and record it only once every view exists, so a raise
        # leaves the previous model, hash and sent views intact (`snapshot` never misses a path).
        old_measured, old_dirty = self._measured, self._dirty
        self._measured, self._dirty = {}, False
        try:
            index, nodes, view_model, rects, tree, hidden, keep = self._load(model)
            views = tuple(self._view(nodes[path], rects) for path in nodes)
        except Exception:
            self._measured, self._dirty = old_measured, old_dirty
            raise
        self._index, self._nodes, self._view_model = index, nodes, view_model
        self._rects, self._tree, self._hash = rects, tree, model_hash
        self._hidden, self._keep = hidden, keep
        self._sent = {view.path: view for view in views}
        self._emit(PresenterUpdate(model_hash, self._tree, views, ()))

    def snapshot(self) -> PresenterUpdate | None:
        """The tree and every view as last sent, for a GUI that has none; None before a model."""
        if self._hash is None:
            return None
        views = tuple(self._sent[path] for path in self._tree.paths)
        return PresenterUpdate(self._hash, self._tree, views, ())

    def on_changes(self, changes: list[Change]) -> None:
        """ChangeSink: rebuild the cards that read a changed entity and emit changed fields."""
        if self._hash is None:
            return
        affected: set[str] = set()
        for change in changes:
            affected |= self._index.paths_for(change.entity_id)
        paths = tuple(path for path in self._nodes if path in affected)
        self._reevaluate(paths, self._hash)

    def _reevaluate(self, paths: tuple[str, ...], model_hash: str) -> None:
        """Evaluate visibility again; place again when the hidden set differs, then refresh the
        given cards plus the ones that moved. A raise restores the old rectangles and set."""
        old_rects, old_hidden = self._rects, self._hidden
        try:
            hidden = self._evaluate_hidden(self._view_model)
            if hidden != old_hidden:
                self._hidden = hidden
                self._rects = self._place(self._view_model)
                moved = {p for p in self._nodes if old_rects.get(p) != self._rects.get(p)}
                paths = tuple(p for p in self._nodes if p in moved or p in paths)
            if paths:
                self._refresh(paths, model_hash)
        except Exception:
            self._rects, self._hidden = old_rects, old_hidden
            raise

    def _refresh(self, paths: tuple[str, ...], model_hash: str) -> None:
        # Build and diff every view before recording any, so a raise leaves `_sent` unchanged.
        deltas: list[CardDelta] = []
        fresh: dict[str, CardView] = {}
        for path in paths:
            new = self._view(self._nodes[path], self._rects)
            changed = diff_fields(self._sent[path], new)
            if changed:
                fresh[path] = new
                deltas.append(CardDelta(path, changed))
        self._sent.update(fresh)
        if deltas:
            self._emit(PresenterUpdate(model_hash, None, (), tuple(deltas)))

    def _load(
        self, model: Dashboard
    ) -> tuple[
        DependencyIndex,
        dict[str, CardNode],
        View | None,
        dict[str, Rect],
        CardTree,
        frozenset[str],
        frozenset[str],
    ]:
        index = DependencyIndex.build(model)
        nodes: dict[str, CardNode] = {}
        view_model = model.views[0] if model.views else None
        paths: list[str] = []
        types: list[str] = []
        parents: list[str] = []
        if view_model is not None:
            for section in view_model.sections:
                for node in section.cards:
                    nodes[node.path] = node
                    paths.append(node.path)
                    types.append(self._view_type(node))
                    parents.append(section.path)
        keep = _cut_short(model, view_model)
        hidden = self._evaluate_hidden(view_model, keep)
        rects = self._place(view_model, hidden)
        tree = CardTree(tuple(paths), tuple(types), tuple(parents))
        return index, nodes, view_model, rects, tree, hidden, keep

    def _evaluate_hidden(
        self, view: View | None, keep: frozenset[str] | None = None
    ) -> frozenset[str]:
        """The paths of the cards and sections hidden by their visibility conditions."""
        if view is None:
            return frozenset()
        keep = self._keep if keep is None else keep
        ctx = EvalContext(self._viewport_width, self._user_id)
        hidden: set[str] = set()
        for section in view.sections:
            shown = [self._card_shown(card, keep, ctx) for card in section.cards]
            for card, ok in zip(section.cards, shown, strict=True):
                if not ok:
                    hidden.add(card.path)
            # hui-card hides a disabled card, so it does not keep a section shown (hui-section.ts
            # hides the section when every card is hidden); it is not in the hidden set itself.
            alive = [ok and not c.disabled for c, ok in zip(section.cards, shown, strict=True)]
            own = section.path in keep or evaluate(section.visibility, None, self._store, ctx)
            if not own or (alive and not any(alive)):
                hidden.add(section.path)
        return frozenset(hidden)

    def _card_shown(self, card: CardNode, keep: frozenset[str], ctx: EvalContext) -> bool:
        if card.path in keep:
            return True
        host = card.fields.get("entity")
        return evaluate(card.visibility, host if isinstance(host, str) else None, self._store, ctx)

    def _place(self, view: View | None, hidden: frozenset[str] | None = None) -> dict[str, Rect]:
        """Absolute rectangles (section offset plus card offset) of the cards that take a cell."""
        rects: dict[str, Rect] = {}
        if view is None:
            return rects
        hidden = self._hidden if hidden is None else hidden
        grid = place_sections(
            self._viewport_width,
            view,
            lambda s, w: _section_height(s, w, self._content_height, hidden),
            lambda s: s.path not in hidden,
        )
        origins = {p.path: p for p in grid.sections}
        for section in view.sections:
            origin = origins.get(section.path)
            if origin is None:
                continue
            placed: dict[str, Placement] = {
                p.path: p
                for p in place_cards(
                        section, origin.width, self._content_height, lambda n: n.path not in hidden
                    )
            }
            for node in section.cards:
                spot = placed.get(node.path)
                if spot is not None:
                    rects[node.path] = Rect(
                        round(origin.x + spot.x, 2),
                        round(origin.y + spot.y, 2),
                        spot.width,
                        spot.height,
                    )
        return rects

    @staticmethod
    def _view_type(node: CardNode) -> str:
        """The component key: "tile" for a drawn tile, else "placeholder"."""
        return TILE_TYPE if _is_tile(node) else PLACEHOLDER_TYPE

    def _view(self, node: CardNode, rects: dict[str, Rect]) -> CardView:
        path = node.path
        rect = rects.get(path, NO_RECT)
        visible = not node.disabled and path in rects
        if _is_tile(node):
            entity = node.fields.get("entity")
            state = self._store.get(entity) if isinstance(entity, str) else None
            return tile_view(
                node,
                rect,
                visible,
                state,
                self._registries,
                self._tokens,
                self._translations,
                self._codepoints,
            )
        return placeholder_view(node, rect, visible, self._tokens)


def _cut_short(model: Dashboard, view: View | None) -> frozenset[str]:
    """Card and section paths with any key path under their `visibility` in the side table (cut
    short, unknown key, bad entity): they stay visible (docs/ARCHITECTURE.md, `visibility` row)."""
    if view is None or not model.side_table:
        return frozenset()
    owners = [section.path for section in view.sections]
    owners += [card.path for section in view.sections for card in section.cards]
    return frozenset(
        owner
        for owner in owners
        if any(entry.startswith(f"{owner}.visibility") for entry in model.side_table)
    )


def _is_tile(node: CardNode) -> bool:
    return node.type == "tile" and node.card_class is not CardClass.PLACEHOLDER
