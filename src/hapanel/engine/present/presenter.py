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

M3.2 draws tiles, M3.4 part 2 adds headings, glances, entities cards and the view badges row; every
other card is a `PlaceholderView`. Cards nested inside a stack get no
view yet; their rectangles come with the containers (M3.5). A native `conditional` card draws its
one child instead of itself (`resolve_drawn`, M3.4 part 2): the view, the rectangle and the
measured height belong to the child's path (`<path>.card`, parent = the wrapper), the wrapper has
no view, and `place_cards` still runs on the wrapper, so its grid options apply. The first view
only is presented (the main view).

View badges (M3.4 part 2): a view with any badge gets one `BadgesView` at the synthetic path
`<view.node_path>.badges` (parent = `<view.node_path>`, first in the tree). Its rectangle spans the
viewport width at the top; its height, `layout.BADGES_HEIGHT` while at least one badge shows and 0
otherwise, is the `header_height` of `place_sections`, so every section shifts by it. A badge hides
by its own `visibility` (host = its entity; cut-short paths keep it) or by being a placeholder, and
that hidden set decides the height, so a flip closes or reopens the space in one update. The row
path depends on every badge entity and every entity its visibility names.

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
`screen` condition follows the width. A conditional card (M3.4 part 2) is hidden when its own
`visibility` fails, when the `conditions` of any conditional on the chain fail (no host entity),
or when the drawn child's own `visibility` fails or the child is `disabled`; a path in the model's
side table under a wrapper's `conditions` keeps that wrapper's conditions true.
Geometry uses `place_sections` and `place_cards` at the logical viewport width; the height of an
auto-row card is `layout.content_height(node, width, measured)` (E21), where `measured` is the
GUI's last reported height for that card at that width. `CardView.rect` is the section offset plus
the card offset. `set_viewport` and `report_height` only record the input; `relayout()` then
places everything once, rebuilds the cards whose rectangle moved and emits deltas for them. A
reported height within 1 px of the height in use is ignored. An entities card is as tall as its
drawn rows (`layout.rows_height` over the row kinds `rows.build_rows` gives now); those kinds are
the engine's height input next to the hidden set, so `_reevaluate` and `relayout` place again when
either differs, and a conditional row that appears or goes moves the cards below in the same
update. A raise restores the rectangles, the hidden set and the row kinds. A hidden or disabled
card takes no cell and has no rectangle; the cards after it close the gap.

Auto-entities (M3.4 part 2): a native `custom:auto-entities` wrapper with its template
(`auto_entities.is_live`) is drawn as its generated child, `<wrapper>.card`, which is always in the
tree (its type comes from the template, default `entities`) even with no member. The presenter
keeps the child of each such wrapper in `_Live`; with `show_empty: false` and no member the child
is hidden, takes no cell and counts as hidden for the section rule. `DependencyIndex` maps every
`candidate_sets.matched` id of the wrapper to the child path; `on_changes` then calls `live_child`
once per affected wrapper per batch, swaps the node and places again through `_reevaluate` (a raise
restores the previous child). A same-hash `on_model` adopts the new model, because the transient
template is outside the hash, and builds every child from the store again, so a change missed
while disconnected is picked up. A child that would change its view type, and a same-hash model
whose tree differs, are presented in full.

The presenter runs on the engine thread only and calls `emit` on that thread.
"""

import logging
import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.session import validate_entity_ids
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.importer.auto_entities import empty_child, is_live, live_child, matched_ids
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.entities import extract_visibility
from hapanel.engine.importer.model import CardNode, Dashboard, GridOptions, Section, View
from hapanel.engine.layout import (
    BADGES_HEIGHT,
    Placement,
    content_height,
    place_cards,
    place_sections,
    rows_height,
)
from hapanel.engine.present.rows import build_rows
from hapanel.engine.present.views import (
    BADGES_TYPE,
    ENTITIES_TYPE,
    GLANCE_TYPE,
    HEADING_TYPE,
    NO_RECT,
    PLACEHOLDER_TYPE,
    TILE_TYPE,
    CardDelta,
    CardTree,
    CardView,
    Rect,
    badge_shown,
    badges_view,
    diff_fields,
    entities_view,
    glance_view,
    heading_view,
    placeholder_view,
    tile_view,
)
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext, evaluate

log = logging.getLogger(__name__)

ContentHeight = Callable[[CardNode, float], float]
RowKinds = Mapping[str, tuple[str, ...]]  # entities card path -> the kinds of its drawn rows


MAX_CONDITIONAL_DEPTH = 8  # wrappers followed down to the drawn card; a deeper one is a placeholder
MEASURE_EPSILON = 1.0  # a reported height closer than this to the one in use is ignored
WIDTH_EPSILON = 0.5  # a measurement counts for a card at this width or within this much of it


@dataclass(frozen=True, slots=True)
class PresenterUpdate:
    """What the presenter hands on: a full update carries `tree` and every view, else deltas."""

    model_hash: str
    tree: CardTree | None
    views: tuple[CardView, ...]
    deltas: tuple[CardDelta, ...]


@dataclass(frozen=True, slots=True)
class _Live:
    """The live auto-entities state, replaced as a whole: the drawn child of each live wrapper
    (always present, keyed by wrapper path), the wrappers with no member that `show_empty: false`
    hides, the wrapper nodes and the entities each one lists as candidates."""

    children: Mapping[str, CardNode] = field(default_factory=dict)
    empty: frozenset[str] = frozenset()
    wrappers: Mapping[str, CardNode] = field(default_factory=dict)
    matched: Mapping[str, frozenset[str]] = field(default_factory=dict)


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
            for badge in view.badges:
                host = badge.fields.get("entity")
                row = badges_path(view)
                add(_valid_ids(badge.entity_refs), row)
                add(
                    _valid_ids(
                        extract_visibility(
                            badge.visibility, host if isinstance(host, str) else None
                        ).ids
                    ),
                    row,
                )
            for section in view.sections:
                ids = _valid_ids(section.entity_refs)
                for card in section.cards:
                    drawn, wrappers = resolve_drawn(card)
                    add(ids, card.path)
                    target = drawn.path
                    if is_live(drawn):
                        # The generated child is drawn in the wrapper's cell and follows every
                        # candidate of the filter (live_child); its template may name conditions.
                        target = child_path(drawn)
                        wrappers = (*wrappers, drawn)
                        add(_valid_ids(matched_ids(drawn)), target)
                        add(_valid_ids(extract_visibility(_template_visibility(drawn), None).ids),
                            target)
                    if target == card.path:
                        continue
                    # The child is drawn in the wrapper's cell, so what decides whether the
                    # wrapper shows (its conditions and visibility, the section's visibility)
                    # moves the child's view too.
                    add(ids, target)
                    for wrapper in wrappers:
                        host = wrapper.fields.get("entity")
                        add(_valid_ids(wrapper.entity_refs), target)
                        add(
                            _valid_ids(
                                extract_visibility(
                                    wrapper.visibility, host if isinstance(host, str) else None
                                ).ids
                            ),
                            target,
                        )
        return cls({entity_id: frozenset(paths) for entity_id, paths in index.items()})

    def paths_for(self, entity_id: str) -> frozenset[str]:
        return self._paths.get(entity_id, frozenset())

    def entity_ids(self) -> frozenset[str]:
        return frozenset(self._paths)


def badges_path(view: View) -> str:
    """The synthetic path of a view's badges row."""
    return f"{view.node_path}.badges"


def _badges_node(view: View) -> CardNode:
    """A stand-in node for the badges row: its children are the badge nodes."""
    return CardNode(
        path=badges_path(view),
        type=BADGES_TYPE,
        grid_options=GridOptions(),
        fields={},
        children=view.badges,
        entity_refs=(),
        candidate_sets=(),
        actions=(),
        visibility=(),
        disabled=False,
        card_class=CardClass.NATIVE,
        reason="",
    )


def child_path(wrapper: CardNode) -> str:
    """The path of the generated child of an auto-entities wrapper (also when it is empty)."""
    return f"{wrapper.path}.card"


def _template_visibility(wrapper: CardNode) -> object:
    template = wrapper.auto_template
    return template.get("visibility") if template is not None else None


def resolve_drawn(
    card: CardNode, live: Mapping[str, CardNode] | None = None
) -> tuple[CardNode, tuple[CardNode, ...]]:
    """The node that is drawn for a section card, and the wrappers above it.

    A native `conditional` with exactly one child resolves to that child, recursively up to
    `MAX_CONDITIONAL_DEPTH` wrappers; every other card resolves to itself. A conditional of class
    PLACEHOLDER, one with no child and one past the bound stays its own placeholder. A live
    auto-entities wrapper (`auto_entities.is_live`) resolves to its generated child
    (`<wrapper>.card`) taken from `live` (wrapper path to child); without an entry it stays the
    node drawn."""
    wrappers: list[CardNode] = []
    node = card
    while len(wrappers) < MAX_CONDITIONAL_DEPTH:
        if (
            node.type == "conditional"
            and node.card_class is not CardClass.PLACEHOLDER
            and len(node.children) == 1
        ):
            nxt = node.children[0]
        elif live is not None and is_live(node) and node.path in live:
            nxt = live[node.path]
        else:
            break
        wrappers.append(node)
        node = nxt
    return node, tuple(wrappers)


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
        self._kinds: RowKinds = {}  # the engine height inputs: drawn row kinds per entities card
        self._hash: str | None = None
        self._index = DependencyIndex({})
        self._nodes: dict[str, CardNode] = {}
        self._rects: dict[str, Rect] = {}
        self._sent: dict[str, CardView] = {}
        self._tree = CardTree((), (), ())
        self._model: Dashboard | None = None
        self._live = _Live()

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

    def _drawn_height(self, drawn: CardNode, width: float, kinds: RowKinds | None = None) -> float:
        """The height of a drawn card. An entities card is as tall as its drawn rows
        (`layout.rows_height`; the QML rows have those fixed heights, so a measured height does
        not apply to it); the others follow `layout.content_height`."""
        if self._height_override is not None:
            return self._height_override(drawn, width)
        rows = (self._kinds if kinds is None else kinds).get(drawn.path)
        if rows is not None:
            return rows_height(drawn.fields.get("title"), rows)
        return content_height(drawn, width, self._measured_for(drawn.path, width))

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
        if node is None or node.type == BADGES_TYPE:
            return
        if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height < 0:
            return
        if abs(self._drawn_height(node, width) - max(height, 0.0)) < MEASURE_EPSILON:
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
        old, old_hidden, old_kinds = self._rects, self._hidden, self._kinds
        try:
            self._hidden = self._evaluate_hidden(self._view_model)
            self._kinds = self._row_kinds(self._nodes)
            self._rects = self._place(self._view_model)
            moved = tuple(path for path in self._nodes if old.get(path) != self._rects.get(path))
            if moved:
                self._refresh(moved, self._hash)
        except Exception:
            # `_sent` still holds the old rects, so keep `_rects` in step and try again next time.
            self._rects, self._hidden, self._kinds = old, old_hidden, old_kinds
            self._dirty = True
            raise
        return bool(moved)

    def on_model(self, model: Dashboard, model_hash: str) -> None:
        """Present the model: a full update for a new hash, else only what differs.

        The same hash again adopts the new model's transient auto-entities templates (the hash does
        not cover them) and evaluates every live list again, so a membership change missed while
        disconnected is picked up. If that changes the tree (a wrapper without a template that
        now has one, or a child of another kind) the model is presented in full."""
        if model_hash == self._hash and self._nodes and self._adopt(model, model_hash):
            return
        self._present_full(model, model_hash, keep_measured=False)

    def _present_full(self, model: Dashboard, model_hash: str, *, keep_measured: bool) -> None:
        # Build everything into locals and record it only once every view exists, so a raise
        # leaves the previous model, hash and sent views intact (`snapshot` never misses a path).
        old_measured, old_dirty = self._measured, self._dirty
        if not keep_measured:
            self._measured = {}
        self._dirty = False
        try:
            index, nodes, view_model, rects, tree, hidden, keep, kinds, live = self._load(model)
            views = tuple(self._view(nodes[path], rects, keep) for path in nodes)
        except Exception:
            self._measured, self._dirty = old_measured, old_dirty
            raise
        self._index, self._nodes, self._view_model = index, nodes, view_model
        self._rects, self._tree, self._hash = rects, tree, model_hash
        self._hidden, self._keep, self._kinds = hidden, keep, kinds
        self._model, self._live = model, live
        self._sent = {view.path: view for view in views}
        self._emit(PresenterUpdate(model_hash, self._tree, views, ()))

    def _adopt(self, model: Dashboard, model_hash: str) -> bool:
        """Take the equal model of the same hash in place of the old one and evaluate it again;
        False (nothing changed) when the tree would differ. A raise restores the old model."""
        view = model.views[0] if model.views else None
        live = self._build_live(view)
        nodes, tree = self._shape(view, live)
        if tree != self._tree:
            return False
        old = (self._model, self._index, self._view_model, self._live, self._nodes)
        self._model, self._index = model, DependencyIndex.build(model)
        self._view_model, self._live, self._nodes = view, live, nodes
        try:
            self._reevaluate(tuple(self._nodes), model_hash)
        except Exception:
            self._model, self._index, self._view_model, self._live, self._nodes = old
            raise
        return True

    def snapshot(self) -> PresenterUpdate | None:
        """The tree and every view as last sent, for a GUI that has none; None before a model."""
        if self._hash is None:
            return None
        views = tuple(self._sent[path] for path in self._tree.paths)
        return PresenterUpdate(self._hash, self._tree, views, ())

    def on_changes(self, changes: list[Change]) -> None:
        """ChangeSink: rebuild the cards that read a changed entity and emit changed fields.

        A change to a candidate of a live auto-entities wrapper (`candidate_sets.matched`) builds
        that wrapper's child again, once per wrapper per batch (`live_child`), and the cards are
        placed again through `_reevaluate`; a raise restores the previous child. If the new child
        is drawn as another kind the model is presented in full instead."""
        if self._hash is None:
            return
        affected: set[str] = set()
        changed: set[str] = set()
        for change in changes:
            affected |= self._index.paths_for(change.entity_id)
            changed.add(change.entity_id)
        stale = tuple(
            path for path, ids in self._live.matched.items() if not ids.isdisjoint(changed)
        )
        old_live, old_nodes = self._live, self._nodes
        try:
            if stale:
                live = self._rebuild_live(stale)
                nodes = dict(self._nodes)
                for path in stale:
                    nodes[live.children[path].path] = live.children[path]
                    affected.add(live.children[path].path)
                kinds = dict(zip(self._tree.paths, self._tree.types, strict=True))
                if any(
                    kinds.get(live.children[p].path) != self._view_type(live.children[p])
                    for p in stale
                ):
                    self._live, self._nodes = live, nodes
                    if self._model is not None:
                        self._present_full(self._model, self._hash, keep_measured=True)
                    return
                self._live, self._nodes = live, nodes
            paths = tuple(path for path in self._nodes if path in affected)
            self._reevaluate(paths, self._hash)
        except Exception:
            self._live, self._nodes = old_live, old_nodes
            raise

    def _reevaluate(self, paths: tuple[str, ...], model_hash: str) -> None:
        """Evaluate visibility and the drawn row kinds again; place again when the hidden set or
        a height input differs (a conditional row that appears or goes changes its card's height),
        then refresh the given cards plus the ones that moved. A raise restores the old
        rectangles, hidden set and row kinds."""
        old_rects, old_hidden, old_kinds = self._rects, self._hidden, self._kinds
        try:
            hidden = self._evaluate_hidden(self._view_model)
            # Only the cards that read a changed entity can change their rows; the rest keep theirs.
            kinds = {**old_kinds, **self._row_kinds({p: self._nodes[p] for p in paths})}
            if hidden != old_hidden or kinds != old_kinds:
                self._hidden, self._kinds = hidden, kinds
                self._rects = self._place(self._view_model)
                moved = {p for p in self._nodes if old_rects.get(p) != self._rects.get(p)}
                paths = tuple(p for p in self._nodes if p in moved or p in paths)
            if paths:
                self._refresh(paths, model_hash)
        except Exception:
            self._rects, self._hidden, self._kinds = old_rects, old_hidden, old_kinds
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

    def _child_of(self, wrapper: CardNode) -> tuple[CardNode, bool]:
        """The generated child of a live wrapper, and whether it is empty and hidden (no member
        and `show_empty: false`); an empty one is still a node, so the tree keeps its path."""
        child = live_child(wrapper, self._registries, self._store)
        if child is None:
            return empty_child(wrapper, self._registries), True
        return child, False

    def _build_live(self, view: View | None) -> _Live:
        """Every live auto-entities wrapper of the view's section cards, evaluated now."""
        wrappers: dict[str, CardNode] = {}
        if view is not None:
            for section in view.sections:
                for card in section.cards:
                    drawn = resolve_drawn(card)[0]
                    if is_live(drawn):
                        wrappers[drawn.path] = drawn
        children: dict[str, CardNode] = {}
        empty: set[str] = set()
        for path, wrapper in wrappers.items():
            children[path], is_empty = self._child_of(wrapper)
            if is_empty:
                empty.add(path)
        return _Live(
            children,
            frozenset(empty),
            wrappers,
            {path: frozenset(_valid_ids(matched_ids(w))) for path, w in wrappers.items()},
        )

    def _rebuild_live(self, stale: tuple[str, ...]) -> _Live:
        """The live state with the given wrappers' children built again (one `live_child` each)."""
        children = dict(self._live.children)
        empty = set(self._live.empty)
        for path in stale:
            children[path], is_empty = self._child_of(self._live.wrappers[path])
            (empty.add if is_empty else empty.discard)(path)
        return _Live(children, frozenset(empty), self._live.wrappers, self._live.matched)

    def _shape(self, view: View | None, live: _Live) -> tuple[dict[str, CardNode], CardTree]:
        """The drawn nodes by path and the tree of the first view."""
        nodes: dict[str, CardNode] = {}
        paths: list[str] = []
        types: list[str] = []
        parents: list[str] = []
        if view is not None:
            if view.badges:
                row = _badges_node(view)
                nodes[row.path] = row
                paths.append(row.path)
                types.append(BADGES_TYPE)
                parents.append(view.node_path)
            for section in view.sections:
                for card in section.cards:
                    drawn, wrappers = resolve_drawn(card, live.children)
                    nodes[drawn.path] = drawn
                    paths.append(drawn.path)
                    types.append(self._view_type(drawn))
                    parents.append(wrappers[-1].path if wrappers else section.path)
        return nodes, CardTree(tuple(paths), tuple(types), tuple(parents))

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
        RowKinds,
        _Live,
    ]:
        index = DependencyIndex.build(model)
        view_model = model.views[0] if model.views else None
        live = self._build_live(view_model)
        nodes, tree = self._shape(view_model, live)
        keep = _cut_short(model, view_model)
        hidden = self._evaluate_hidden(view_model, keep, live)
        kinds = self._row_kinds(nodes)
        rects = self._place(view_model, hidden, kinds, live)
        return index, nodes, view_model, rects, tree, hidden, keep, kinds, live

    def _row_kinds(self, nodes: Mapping[str, CardNode]) -> RowKinds:
        """The kinds of the rows each drawn entities card shows now: the engine's height input."""
        ctx = EvalContext(self._viewport_width, self._user_id)
        return {
            path: tuple(
                row.kind
                for row in build_rows(
                    node.fields.get("entities"),
                    self._store,
                    self._registries,
                    self._tokens,
                    ctx,
                    self._translations,
                    self._codepoints,
                )
            )
            for path, node in nodes.items()
            if self._view_type(node) == ENTITIES_TYPE
        }

    def _evaluate_hidden(
        self, view: View | None, keep: frozenset[str] | None = None, live: _Live | None = None
    ) -> frozenset[str]:
        """The paths of the cards and sections hidden by their visibility conditions."""
        if view is None:
            return frozenset()
        keep = self._keep if keep is None else keep
        live = self._live if live is None else live
        ctx = EvalContext(self._viewport_width, self._user_id)
        hidden: set[str] = set()
        for section in view.sections:
            shown = [self._card_shown(card, keep, ctx, live) for card in section.cards]
            for card, ok in zip(section.cards, shown, strict=True):
                if not ok:
                    hidden.add(card.path)
            # hui-card hides a disabled card, so it does not keep a section shown (hui-section.ts
            # hides the section when every card is hidden); it is not in the hidden set itself.
            alive = [ok and not c.disabled for c, ok in zip(section.cards, shown, strict=True)]
            own = section.path in keep or evaluate(section.visibility, None, self._store, ctx)
            if not own or (alive and not any(alive)):
                hidden.add(section.path)
        for badge in view.badges:
            if not badge_shown(badge, self._store, ctx, keep):
                hidden.add(badge.path)
        return frozenset(hidden)

    def _card_shown(
        self, card: CardNode, keep: frozenset[str], ctx: EvalContext, live: _Live
    ) -> bool:
        """Whether a section card shows: every node on its conditional chain passes its own
        `visibility`, every wrapper's `conditions` hold (no host entity) and no node below the
        section card is disabled. A cut-short list keeps its node visible. An auto-entities
        wrapper with no member and `show_empty: false` hides its child."""
        drawn, wrappers = resolve_drawn(card, live.children)
        if any(wrapper.path in live.empty for wrapper in wrappers):
            return False
        chain = (*wrappers, drawn)
        for position, node in enumerate(chain):
            if position and node.disabled:
                return False
            if node.path not in keep:
                host = node.fields.get("entity")
                if not evaluate(
                    node.visibility, host if isinstance(host, str) else None, self._store, ctx
                ):
                    return False
        return all(
            f"{wrapper.path}.conditions" in keep
            or evaluate(wrapper.fields.get("conditions"), None, self._store, ctx)
            for wrapper in wrappers
        )

    def _place(
        self,
        view: View | None,
        hidden: frozenset[str] | None = None,
        kinds: RowKinds | None = None,
        live: _Live | None = None,
    ) -> dict[str, Rect]:
        """Absolute rectangles (section offset plus card offset) of the cards that take a cell."""
        rects: dict[str, Rect] = {}
        if view is None:
            return rects
        hidden = self._hidden if hidden is None else hidden
        children = (self._live if live is None else live).children

        def height(node: CardNode, width: float) -> float:
            return self._drawn_height(resolve_drawn(node, children)[0], width, kinds)

        header = BADGES_HEIGHT if any(b.path not in hidden for b in view.badges) else 0.0
        if view.badges:
            rects[badges_path(view)] = Rect(0.0, 0.0, self._viewport_width, header)
        grid = place_sections(
            self._viewport_width,
            view,
            lambda s, w: _section_height(s, w, height, hidden),
            lambda s: s.path not in hidden,
            header_height=header,
        )
        origins = {p.path: p for p in grid.sections}
        for section in view.sections:
            origin = origins.get(section.path)
            if origin is None:
                continue
            placed: dict[str, Placement] = {
                p.path: p
                for p in place_cards(section, origin.width, height, lambda n: n.path not in hidden)
            }
            for node in section.cards:
                spot = placed.get(node.path)
                if spot is not None:
                    rects[resolve_drawn(node, children)[0].path] = Rect(
                        round(origin.x + spot.x, 2),
                        round(origin.y + spot.y, 2),
                        spot.width,
                        spot.height,
                    )
        return rects

    @staticmethod
    def _view_type(node: CardNode) -> str:
        """The component key: "tile", "heading", "glance" or "entities" for a drawn card, else
        "placeholder"."""
        if node.card_class is CardClass.PLACEHOLDER:
            return PLACEHOLDER_TYPE
        return _DRAWN_TYPES.get(node.type, PLACEHOLDER_TYPE)

    def _view(
        self, node: CardNode, rects: dict[str, Rect], keep: frozenset[str] | None = None
    ) -> CardView:
        path = node.path
        keep = self._keep if keep is None else keep
        rect = rects.get(path, NO_RECT)
        visible = not node.disabled and path in rects
        if node.type == BADGES_TYPE and node.card_class is not CardClass.PLACEHOLDER:
            return badges_view(
                path,
                node.children,
                rect,
                visible and rect.height > 0,
                self._store,
                self._registries,
                self._tokens,
                EvalContext(self._viewport_width, self._user_id),
                self._translations,
                self._codepoints,
                keep,
            )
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
        if self._view_type(node) == HEADING_TYPE:
            return heading_view(
                node,
                rect,
                visible,
                self._store,
                self._registries,
                self._tokens,
                EvalContext(self._viewport_width, self._user_id),
                self._translations,
                self._codepoints,
                {k[len(path) + 1 :] for k in keep if k.startswith(f"{path}.")},
            )
        if self._view_type(node) == GLANCE_TYPE:
            return glance_view(
                node,
                rect,
                visible,
                self._store,
                self._registries,
                self._tokens,
                self._translations,
                self._codepoints,
            )
        if self._view_type(node) == ENTITIES_TYPE:
            return entities_view(
                node,
                rect,
                visible,
                self._store,
                self._registries,
                self._tokens,
                EvalContext(self._viewport_width, self._user_id),
                self._translations,
                self._codepoints,
            )
        return placeholder_view(node, rect, visible, self._tokens)


def _cut_short(model: Dashboard, view: View | None) -> frozenset[str]:
    """Card and section paths with any key path under their `visibility` in the side table (cut
    short, unknown key, bad entity): they stay visible (docs/ARCHITECTURE.md, `visibility` row).
    The nodes below a conditional count as owners too, and a conditional with a key path under its
    `conditions` adds the marker `<path>.conditions`: those conditions then count as true."""
    if view is None or not model.side_table:
        return frozenset()
    owners = [section.path for section in view.sections]
    owners += [badge.path for badge in view.badges]
    markers: list[str] = []
    for section in view.sections:
        for card in section.cards:
            drawn, wrappers = resolve_drawn(card)
            owners += [node.path for node in (*wrappers, drawn)]
            if is_live(drawn):
                owners.append(child_path(drawn))
            markers += [f"{wrapper.path}.conditions" for wrapper in wrappers]
    badges = [
        f"{node.path}.{match.group(1)}[{match.group(2)}]"
        for section in view.sections
        for card in section.cards
        for node in (resolve_drawn(card)[0],)
        if node.type == "heading"
        for entry in model.side_table
        if entry.startswith(f"{node.path}.")
        for match in (_BADGE_CUT.match(entry[len(node.path) + 1 :]),)
        if match
    ]
    return frozenset(
        [o for o in owners if any(e.startswith(f"{o}.visibility") for e in model.side_table)]
        + [m for m in markers if any(e.startswith(m) for e in model.side_table)]
        + badges
    )


# A heading badge whose own `visibility` the importer cut short: `badges[2].visibility...`.
_BADGE_CUT = re.compile(r"(badges|entities)\[(\d{1,4})\]\.visibility")


_DRAWN_TYPES = {
    "tile": TILE_TYPE,
    "heading": HEADING_TYPE,
    "glance": GLANCE_TYPE,
    "entities": ENTITIES_TYPE,
    BADGES_TYPE: BADGES_TYPE,
}


def _is_tile(node: CardNode) -> bool:
    return node.type == "tile" and node.card_class is not CardClass.PLACEHOLDER
