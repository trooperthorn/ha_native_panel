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

M3.2 draws tiles, M3.4 part 2 adds headings, glances, entities cards and the view badges row, M3.5
part 2 adds the four containers (`ContainerView`); every other card is a `PlaceholderView`. A native
`conditional` card draws its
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
`on_changes` (for a batch that touches an indexed entity or a live wrapper's candidate, and for
the batch after one that raised), a same-hash `on_model` and `relayout` evaluate again; when the
set differs the cards are placed again and the affected and the moved cards are refreshed in one
update, and a raise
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
reported height within 1 px of the height in use, or above `MAX_MEASURED_HEIGHT`, is ignored;
`measure.HeightGate` is the GUI side's send gate (width beyond `WIDTH_EPSILON` or height by
1 px). An entities card is as tall as its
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

Containers (M3.5 part 2): a native `vertical-stack`, `horizontal-stack`, `grid` or
`custom:vertical-stack-in-card` is drawn as a `ContainerView` (type key `container`) and every child
in `node.children` is drawn too, recursively, each with its own view, parent = the container's path
(`<path>.cards[n]`) and an absolute rectangle: the section origin plus the card offset plus the
offsets `layout.place_descendants` gives. `prepare(node)` is the node as drawn: at most
`MAX_CONTAINER_CHILDREN` children, and a container nested `MAX_CONTAINER_DEPTH` deep becomes a
placeholder with the fixed reason `nested too deep`. A nested `conditional`, auto-entities or
decluttering wrapper stays the placeholder it is (only section cards resolve). A container's height
is `layout.content_height` over its visible children, each leaf as tall as `_leaf_height` says (an
entities card its drawn rows, a measured height for the others), so a hidden nested child (its own
`visibility`, host = its own entity; a disabled one takes no cell) closes its gap and moves its
siblings, the container's height and the cards below in the one update that placed everything
again. A nested change rebuilds only the nested card: the dependency index already holds every node
below a section card, so a state change gives one `CardDelta` for that path.
An auto-entities wrapper whose template is a stack or grid draws its generated child as a container
and the generated grandchildren (`<wrapper>.card.cards[n]`) as its children. A candidate change
builds the child again; every path below it is refreshed. When the set of (path, type, parent)
entries below `<wrapper>.card` differs, the update carries one `SubtreeUpdate` for that root
(D42: removed paths, added views with their parents; the root itself and the rest of the tree are
untouched) next to the plain deltas of the other cards, in one `PresenterUpdate`; a membership
change that keeps the paths sends deltas only. A change anywhere else in the tree (the root's own
type, another card) is still presented in full.

Clock (M3.5 part 4): a native `clock` card is drawn as a `ClockView` with its time and date text
formatted in the engine from the injected `now` (`Presenter(now=...)`; the runtime gives the wall
clock, a test a fake) in the card's `time_zone`, else the zone `set_time_zone` was given (Home
Assistant's), else the host's (D43). Nothing in the store changes it, so `tick_clock()` rebuilds
the clock views and the radar cards (the strip moves on with the hour) and emits
`CardDelta`s for the ones whose content changed, none otherwise;
`clock_period()` says how often to call it (60 s, or 1 s while a clock shows seconds). Without a
`now` the clock text is empty.

Markdown (M3.6 part 1): a native `markdown` card is drawn as a `MarkdownView`: its `content`
tokenized by `engine.markdown` into blocks of plain word runs. A templated `content` takes its text
from `template_lookup(node)` (the constructor argument; the runtime gives the scenario's or the
startup sequence's `template_result`), keeps the last text while the result is stale, and shows the
fixed `Template error` (no blocks) after an error; with no result yet it has no blocks and
`template_stale`. `refresh_templates()` rebuilds only the markdown cards and emits changed fields
only. A markdown card stays an auto-height card of `layout.content_height`.

Stills (M3.7, picture-view slice): a native `picture-entity` of a `camera.*` entity is drawn as a
`PictureView` (an image or person entity stays a placeholder, a stated gap). Each picture card gets
an integer slot in model order, kept while the model hash is the same and never an entity id; a
new hash starts again at 0 and forgets the still state. `set_still(slot, generation, age_seconds)`
records the still state the fetcher reports and emits only the `has_still`, `generation` and
`age_text` deltas that changed. `wanted_stills(top, height)` is the (slot, entity id) pairs the
fetcher may poll now: cards that are shown, not hidden, not disabled, on the camera allowlist and
whose rectangle intersects the logical window `[top, top + height)`, at most `MAX_STILL_SLOTS`
(default, open to change), in slot order. Picture-glance (M3.11): a card whose `image` is a strict
/api/image/serve/ path (`picture_glance_image`) also gets a slot, and `wanted_stills` lists those
paths after the cameras, at most `MAX_IMAGE_SLOTS` (default, open to change) and whatever the
camera allowlist says; `set_still` covers both card kinds. Album art (`faces.media_art`) is listed
with those images. A media player keeps one slot whatever it plays, so its still counts only while
its source is the one it was recorded for. A map card (`MapView`) has one slot too, and with
`map_tiles` its tile is listed with those images; its still counts only while the entity is on the
tile it was recorded for. The presenter never touches the network or image bytes.

The presenter runs on the engine thread only and calls `emit` on that thread.
"""

import dataclasses
import logging
import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType

from hapanel.engine.ha.calendar import CalendarSnapshot
from hapanel.engine.ha.forecast import ForecastSnapshot, forecast_entity
from hapanel.engine.ha.history import EnergySnapshot, HistorySnapshot
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.session import validate_entity_ids
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.ha.subscriptions import implicit_entity_ids
from hapanel.engine.ha.templates import TemplateResult
from hapanel.engine.importer.auto_entities import (
    empty_child,
    is_live,
    live_child,
    matched_ids,
    option_conditions,
    template_visibility,
)
from hapanel.engine.importer.cards import HOME_CARD, CardClass
from hapanel.engine.importer.entities import extract_visibility
from hapanel.engine.importer.model import (
    CardNode,
    Dashboard,
    GridOptions,
    Section,
    View,
    iter_nodes,
)
from hapanel.engine.layout import (
    BADGES_HEIGHT,
    CONTAINER_TYPES,
    DIAL_FACE_HEIGHT,
    MAX_CONTAINER_CHILDREN,
    MAX_CONTAINER_DEPTH,
    MEDIA_FACE_HEIGHT,
    RADAR_PICTURE_ASPECT,
    ROW_HEIGHT,
    Placement,
    content_height,
    control_card_height,
    is_bubble_button,
    is_camera_picture,
    is_picture_glance,
    is_radar_card,
    place_cards,
    place_descendants,
    place_sections,
    rows_height,
)
from hapanel.engine.present.astro import Place
from hapanel.engine.present.charts import StatPoint
from hapanel.engine.present.controls import (
    control_rows,
    is_bubble_slider,
    is_climate_card,
    is_control_card,
    is_media_card,
)
from hapanel.engine.present.faces import (
    CLIMATE_TYPE,
    MEDIA_TYPE,
    climate_view,
    media_art,
    media_view,
)
from hapanel.engine.present.foreach import drawable
from hapanel.engine.present.items import age_text, shows_age
from hapanel.engine.present.measure import MEASURE_EPSILON, WIDTH_EPSILON
from hapanel.engine.present.receiver import (
    RECEIVER_TYPE,
    receiver_entities,
    receiver_height,
    receiver_view,
)
from hapanel.engine.present.remote import (
    REMOTE_TYPE,
    remote_height,
    remote_layout,
    remote_view,
)
from hapanel.engine.present.rows import build_rows
from hapanel.engine.present.taps import item_taps
from hapanel.engine.present.views import (
    BADGES_TYPE,
    BUBBLE_TYPE,
    CALENDAR_TYPE,
    CLOCK_TYPE,
    CONTAINER_TYPE,
    ENERGY_TYPE,
    ENTITIES_TYPE,
    FLOW_TYPE,
    GAUGE_TYPE,
    GLANCE_TYPE,
    GRAPH_TYPE,
    HEADING_TYPE,
    HOME_TYPE,
    HORIZON_TYPE,
    MAP_TYPE,
    MARKDOWN_TYPE,
    NO_RECT,
    NO_SLOT,
    PICTURE_GLANCE_TYPE,
    PICTURE_TYPE,
    PLACEHOLDER_TYPE,
    RADAR_TYPE,
    TILE_TYPE,
    WEATHER_TYPE,
    WINDROSE_TYPE,
    CardDelta,
    CardTree,
    CardView,
    HomeView,
    MapSpot,
    Rect,
    RoseCache,
    SubtreeUpdate,
    badge_shown,
    badges_view,
    bubble_button_view,
    calendar_view,
    clock_view,
    container_view,
    diff_fields,
    energy_view,
    entities_view,
    flow_view,
    gauge_view,
    glance_view,
    graph_view,
    heading_view,
    home_view,
    horizon_view,
    map_entity,
    map_spot,
    map_view,
    markdown_view,
    picture_glance_image,
    picture_glance_view,
    picture_view,
    placeholder_view,
    radar_view,
    tile_picture,
    tile_view,
    wants_picture,
    weather_view,
    windrose_view,
)
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext, evaluate

log = logging.getLogger(__name__)

ContentHeight = Callable[[CardNode, float], float]
RowKinds = Mapping[str, tuple[str, ...]]  # entities card path -> the kinds of its drawn rows
_Entry = tuple[str, str, str]  # a tree entry: path, type, parent


MAX_CONDITIONAL_DEPTH = 8  # wrappers followed down to the drawn card; a deeper one is a placeholder
MAX_MEASURED_HEIGHT = 20000.0  # UNVERIFIED, default open to change: a taller report is ignored
MAX_STILL_SLOTS = 8  # default, open to change: at most this many cameras are polled at once
MAX_IMAGE_SLOTS = 6  # default, open to change: at most this many uploaded images are wanted
REASON_TOO_DEEP = "nested too deep"  # the fixed reason of a container past MAX_CONTAINER_DEPTH


@dataclass(frozen=True, slots=True)
class PresenterUpdate:
    """What the presenter hands on: a full update carries `tree` and every view, else deltas."""

    model_hash: str
    tree: CardTree | None
    views: tuple[CardView, ...]
    deltas: tuple[CardDelta, ...]
    # Additive (D42): the structural change below an auto-entities container. A receiver applies
    # them in order after any tree and before the deltas. Never set together with a full tree.
    subtrees: tuple[SubtreeUpdate, ...] = ()


@dataclass(frozen=True, slots=True)
class _Live:
    """The live auto-entities state, replaced as a whole: the drawn child of each live wrapper
    (always present, keyed by wrapper path), the wrappers with no member that `show_empty: false`
    hides, the wrapper nodes and the entities each one lists as candidates."""

    children: Mapping[str, CardNode] = field(default_factory=dict)
    empty: frozenset[str] = frozenset()
    wrappers: Mapping[str, CardNode] = field(default_factory=dict)
    matched: Mapping[str, frozenset[str]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class _Restructure:
    """The paths below `root` that left the tree and those that joined it."""

    root: str
    removed: tuple[str, ...]
    added: tuple[str, ...]


class DependencyIndex:
    """Entity id to the card paths that depend on it. Frozen after `build`."""

    def __init__(self, paths_by_entity: dict[str, frozenset[str]]) -> None:
        self._paths = MappingProxyType(paths_by_entity)

    @classmethod
    def build(cls, model: Dashboard, configured: str | None = None) -> "DependencyIndex":
        index: dict[str, set[str]] = {}

        def add(entity_ids: Iterable[str], path: str) -> None:
            for entity_id in entity_ids:
                index.setdefault(entity_id, set()).add(path)

        forecast = forecast_entity(model, configured)
        for node in model.live_nodes():
            host = node.fields.get("entity")
            add(_valid_ids(node.entity_refs), node.path)
            add(_valid_ids(implicit_entity_ids(node, forecast)), node.path)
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
                if not section.cards:
                    # No card carries the section's visibility, yet it still takes a cell.
                    add(ids, section.path)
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
                        add(_valid_ids(extract_visibility(template_visibility(drawn), None).ids),
                            target)
                        # A member that joins later brings the conditions of its options.
                        for conditions in option_conditions(drawn):
                            add(_valid_ids(extract_visibility(conditions, None).ids), target)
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


def is_container(node: CardNode) -> bool:
    """Whether `node` is drawn as a container: a native stack, grid or vertical-stack-in-card."""
    return node.type in CONTAINER_TYPES and node.card_class is not CardClass.PLACEHOLDER


def prepare(node: CardNode, depth: int = 0) -> CardNode:
    """The node as drawn: a container keeps at most `MAX_CONTAINER_CHILDREN` children, and one
    nested `MAX_CONTAINER_DEPTH` deep becomes a placeholder with no children (the layout gives it
    `ROW_HEIGHT`). Returns `node` itself when nothing changes, so a prepared tree is stable."""
    if not is_container(node):
        return node
    if depth >= MAX_CONTAINER_DEPTH:
        return dataclasses.replace(
            node, card_class=CardClass.PLACEHOLDER, reason=REASON_TOO_DEEP, children=()
        )
    kept = node.children[:MAX_CONTAINER_CHILDREN]
    children = tuple(prepare(child, depth + 1) for child in kept)
    if len(children) == len(node.children) and all(
        a is b for a, b in zip(children, node.children, strict=True)
    ):
        return node
    return dataclasses.replace(node, children=children)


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
        now: Callable[[], datetime] | None = None,
        time_zone: str | None = None,
        place: Place | None = None,
        template_lookup: Callable[[CardNode], TemplateResult | None] | None = None,
        camera_allowlist: Iterable[str] = (),
        radar_cameras: Iterable[str] = (),
        first_slot: int = 0,
        data_age: Callable[[CardNode], float | None] | None = None,
        forecast_entity: str | None = None,
        radar_warned: set[tuple[int, int]] | None = None,
        map_tiles: bool = False,
        miles: bool = False,
    ) -> None:
        self._map_tiles = map_tiles  # `[map] tiles`: the tile of a map card may be fetched
        self._miles = miles  # distances in miles, as Home Assistant's unit system
        self._data_age = data_age  # seconds since a graph card's data was last confirmed
        self._aged_minute: int | None = None
        self._first_slot = first_slot  # so that two presenters never share a still slot
        self._cameras = frozenset(camera_allowlist)
        self._radar_cameras = tuple(radar_cameras)
        self._radars: dict[str, str] = {}  # radar card path -> its camera, set with each model
        # (radar cards, radar cameras) pairs already warned about; the runtime shares one set
        # among its presenters, so a pop-up opened again says nothing new.
        self._radar_warned: set[tuple[int, int]] = set() if radar_warned is None else radar_warned
        self._slots: dict[str, int] = {}  # `_slot_key` -> slot, per model hash
        self._stills: dict[int, tuple[int, float]] = {}  # slot -> (generation, age seconds)
        # slot -> the art or the map tile its still was recorded for
        self._art_held: dict[int, str | None] = {}
        self._home_last: tuple[CardNode | None, HomeView | None] = (None, None)
        self._now = now
        self._template_lookup = template_lookup
        self._time_zone = time_zone
        self._home = place  # Home Assistant's location, for the horizon and map cards
        self._stats: Mapping[tuple[str, str], tuple[StatPoint, ...]] = {}  # fetched series
        self._stats_at: float | None = None  # epoch seconds of the fetch that made them
        self._energy: EnergySnapshot | None = None  # today's energy prefs and statistics
        self._calendar: CalendarSnapshot | None = None  # this week's events
        self._forecast: ForecastSnapshot | None = None  # the forecast of the radar strip entity
        self._configured_forecast = forecast_entity  # `[weather] forecast_entity`
        self._forecast_id: str | None = None  # that entity: it, else the first weather card's
        self._history: HistorySnapshot | None = None  # wind history of the windrose cards
        self._rose_cache: RoseCache = {}  # windrose path -> last bins, keyed by snapshot and unit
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
        self._aged_nodes: dict[str, CardNode] | None = None  # the nodes `_aged` was made from
        self._aged: tuple[str, ...] = ()  # cards that show `last_changed` or `last_updated`
        self._rects: dict[str, Rect] = {}
        self._sent: dict[str, CardView] = {}
        self._tree = CardTree((), (), ())
        self._model: Dashboard | None = None
        self._live = _Live()
        self._raised = False  # the last `on_changes` batch raised, so the next is not skipped

    @property
    def index(self) -> DependencyIndex:
        return self._index

    @property
    def tokens(self) -> ThemeTokens:
        return self._tokens

    def node(self, path: str) -> CardNode | None:
        """The live card at `path`, for its actions; None when it is not in the tree."""
        return self._nodes.get(path)

    @property
    def translations(self) -> Translations:
        return self._translations

    @property
    def miles(self) -> bool:
        return self._miles

    @property
    def tree(self) -> CardTree:
        return self._tree

    def set_registries(self, registries: Registries) -> None:
        """Take the registries of a later fetch; the next `on_model` draws what differs."""
        self._registries = registries

    def set_time_zone(self, name: str | None) -> None:
        """Record Home Assistant's `time_zone` (D43); the next tick or view build uses it. A
        horizon card shows times that change with the zone and `sun.sun` may not change for 20
        minutes, so a changed zone builds the horizon and radar cards again and emits what
        differs. A raise restores the previous zone."""
        zone = name if isinstance(name, str) and name else None
        before = self._time_zone
        self._time_zone = zone
        if zone == before or self._hash is None:
            return
        paths = tuple(
            p for p, n in self._nodes.items() if self._view_type(n) in (HORIZON_TYPE, RADAR_TYPE)
        )
        try:
            self._refresh(paths, self._hash)
        except Exception:
            self._time_zone = before
            raise

    def set_place(self, place: Place | None) -> None:
        """Record Home Assistant's location; a change builds the horizon cards again. A raise
        restores the previous one."""
        before, self._home = self._home, place
        if place == before or self._hash is None:
            return
        try:
            self._refresh(self._horizon_paths(), self._hash)
        except Exception:
            self._home = before
            raise

    def _horizon_paths(self) -> tuple[str, ...]:
        return tuple(p for p, n in self._nodes.items() if self._view_type(n) == HORIZON_TYPE)

    def _clock_paths(self) -> tuple[str, ...]:
        return tuple(p for p, n in self._nodes.items() if self._view_type(n) == CLOCK_TYPE)

    def _calendar_paths(self) -> tuple[str, ...]:
        return tuple(p for p, n in self._nodes.items() if self._view_type(n) == CALENDAR_TYPE)

    def _radar_paths(self) -> tuple[str, ...]:
        return tuple(p for p, n in self._nodes.items() if self._view_type(n) == RADAR_TYPE)

    def _aged_paths(self) -> tuple[str, ...]:
        if self._aged_nodes is not self._nodes:
            self._aged_nodes = self._nodes
            self._aged = tuple(
                path for path, node in self._nodes.items()
                if shows_age(node.fields) or self._view_type(node) == MAP_TYPE or (
                    node.type == BADGES_TYPE and any(shows_age(b.fields) for b in node.children)
                )
            )
        return self._aged

    def _fetched_paths(self) -> tuple[str, ...]:
        if self._data_age is None:
            return ()
        return tuple(p for p, n in self._nodes.items() if self._view_type(n) in _FETCHED_LIMITS)

    def _data_note(self, node: CardNode) -> str:
        """"Last update 3 hours ago" once a graph card's data has missed about two refreshes;
        "" while it is fresh or nothing was ever fetched."""
        age = self._data_age(node) if self._data_age is not None else None
        if age is None or age <= _FETCHED_LIMITS[self._view_type(node)]:
            return ""
        return f"Last update {age_text(age)}"

    def clock_period(self) -> int:
        """Seconds between clock ticks: 1 while any clock card shows seconds, else 60."""
        seconds = any(
            self._nodes[p].fields.get("show_seconds") is True for p in self._clock_paths()
        )
        return 1 if seconds else 60

    def tick_clock(self) -> bool:
        """Build every clock, radar and horizon card again from `now`; emit a delta for each that
        changed (a radar strip drops the entries that have ended, the sun moves on).

        Nothing is emitted when no text changed (or before a model); returns True if a delta went
        out. The caller offers the update to the frame throttle."""
        if self._hash is None or self._now is None:
            return False
        # A card that shows how long ago something changed grows older.
        # The radar strip moves on with the hour, the sun with the clock, the calendar's today with
        # the day.
        paths = (
            self._clock_paths() + self._radar_paths() + self._horizon_paths()
            + self._calendar_paths()
        )
        minute = int(self._now().timestamp() // 60)
        if minute != self._aged_minute:  # an age changes once a minute; a clock ticks each second
            self._aged_minute = minute
            paths += self._aged_paths() + self._fetched_paths()
        before = {p: self._sent.get(p) for p in paths}
        self._refresh(paths, self._hash)
        return any(self._sent.get(p) is not before[p] for p in paths)

    def refresh_templates(self) -> bool:
        """Build every markdown card again from the template results; emit changed fields only.

        Nothing is emitted when no result changed what a card shows (or before a model); returns
        True if a delta went out. The caller offers the update to the frame throttle."""
        if self._hash is None:
            return False
        paths = tuple(p for p, n in self._nodes.items() if self._view_type(n) == MARKDOWN_TYPE)
        before = {p: self._sent.get(p) for p in paths}
        self._refresh(paths, self._hash)
        return any(self._sent.get(p) is not before[p] for p in paths)

    def _drawn_height(
        self,
        drawn: CardNode,
        width: float,
        kinds: RowKinds | None = None,
        hidden: frozenset[str] | None = None,
    ) -> float:
        """The height of a drawn card or nested child. A container is as tall as its visible
        children (`layout.content_height` with `_leaf_height` for the leaves; a measured height
        does not apply to it); every other card is `_leaf_height`."""
        if not is_container(drawn):
            return self._leaf_height(drawn, width, kinds)
        gone = self._hidden if hidden is None else hidden
        return content_height(
            prepare(drawn),
            width,
            visible=lambda node: node.path not in gone,
            leaf_height=lambda node, w: self._leaf_height(node, w, kinds),
        )

    def _leaf_height(self, drawn: CardNode, width: float, kinds: RowKinds | None = None) -> float:
        """The height of a card that is not a container. An entities card is as tall as its drawn
        rows (`layout.rows_height`; the QML rows have those fixed heights, so a measured height
        does not apply to it); the others follow `layout.content_height`."""
        if self._height_override is not None:
            return self._height_override(drawn, width)
        rows = (self._kinds if kinds is None else kinds).get(drawn.path)
        if rows is not None and is_control_card(drawn):
            face = (
                DIAL_FACE_HEIGHT if is_climate_card(drawn)
                else MEDIA_FACE_HEIGHT if is_media_card(drawn) else ROW_HEIGHT
            )
            return control_card_height(len(rows), face)
        if rows is not None:
            return rows_height(drawn.fields.get("title"), rows)
        remote = remote_layout(drawn)
        if remote is not None:
            return remote_height(remote, width)
        if receiver_entities(drawn) is not None:
            return receiver_height(width)
        height = content_height(drawn, width, self._measured_for(drawn.path, width))
        if drawn.path in self._radars:
            height += width * RADAR_PICTURE_ASPECT
        return height

    def _pair_radars(self, model: Dashboard) -> dict[str, str]:
        """The camera whose picture each radar card shows: the first radar card of the dashboard
        takes the first one of `[cameras] radar`, and so on; a card past the list has none.
        More cards on the one screen this presenter draws than cameras is warned about once for
        each pair of counts, never by name."""
        paths = [node.path for node in model.live_nodes() if is_radar_card(node)]
        drawn = sum(
            is_radar_card(node) for view in model.views[:1] for section in view.sections
            for card in section.cards for node in iter_nodes(card)
        )
        counts = (drawn, len(self._radar_cameras))
        if 0 < counts[1] < counts[0] and counts not in self._radar_warned:
            self._radar_warned.add(counts)
            log.warning(
                "cameras.radar has %d camera(s) for %d radar cards; "
                "the later cards show no picture", counts[1], counts[0],
            )
        return dict(zip(paths, self._radar_cameras, strict=False))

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

        Unknown paths, non-finite or negative numbers, a height above `MAX_MEASURED_HEIGHT` and a
        height within 1 px of the one in use
        (the stored measurement at this width, else the engine's own height) are ignored."""
        node = self._nodes.get(path)
        if node is None or node.type == BADGES_TYPE or is_container(node):
            return
        if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height < 0:
            return
        if height > MAX_MEASURED_HEIGHT:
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
        model = drawable(model)
        if model_hash == self._hash and self._nodes and self._adopt(model, model_hash):
            return
        self._present_full(model, model_hash, keep_measured=False)

    def _present_full(self, model: Dashboard, model_hash: str, *, keep_measured: bool) -> None:
        # Build everything into locals and record it only once every view exists, so a raise
        # leaves the previous model, hash and sent views intact (`snapshot` never misses a path).
        old_measured, old_dirty = self._measured, self._dirty
        old_slots, old_stills = self._slots, self._stills
        if model_hash != self._hash:
            self._slots, self._stills = {}, {}
        else:
            self._slots = dict(self._slots)
        if not keep_measured:
            self._measured = {}
        self._dirty = False
        old_forecast_id = self._forecast_id
        self._forecast_id = forecast_entity(model, self._configured_forecast)
        old_radars, self._radars = self._radars, self._pair_radars(model)
        try:
            index, nodes, view_model, rects, tree, hidden, keep, kinds, live = self._load(model)
            views = tuple(self._view(nodes[path], rects, keep) for path in nodes)
        except Exception:
            self._forecast_id, self._radars = old_forecast_id, old_radars
            self._measured, self._dirty = old_measured, old_dirty
            self._slots, self._stills = old_slots, old_stills
            raise
        self._index, self._nodes, self._view_model = index, nodes, view_model
        self._rects, self._tree, self._hash = rects, tree, model_hash
        self._hidden, self._keep, self._kinds = hidden, keep, kinds
        self._model, self._live = model, live
        for stale in [
            path for path in self._rose_cache
            if path not in nodes or self._view_type(nodes[path]) != WINDROSE_TYPE
        ]:
            del self._rose_cache[stale]
        self._sent = {view.path: view for view in views}
        self._emit(PresenterUpdate(model_hash, self._tree, views, ()))

    def _adopt(self, model: Dashboard, model_hash: str) -> bool:
        """Take the equal model of the same hash in place of the old one and evaluate it again;
        False (nothing changed) when the tree would differ. A raise restores the old model."""
        view = model.views[0] if model.views else None
        live = self._build_live(view)
        nodes, tree = self._shape(view, live)
        structure = self._restructure(tree, tuple(c.path for c in live.children.values()))
        if structure is None:
            return False
        old = (self._model, self._index, self._view_model, self._live, self._nodes, self._tree)
        old_forecast_id, old_radars = self._forecast_id, self._radars
        self._model = model
        self._index = DependencyIndex.build(model, self._configured_forecast)
        self._forecast_id = forecast_entity(model, self._configured_forecast)
        self._radars = self._pair_radars(model)
        self._view_model, self._live, self._nodes, self._tree = view, live, nodes, tree
        try:
            # A new template can change a height input that no other check sees (a title).
            self._reevaluate(tuple(self._nodes), model_hash, structure, place=True)
        except Exception:
            (self._model, self._index, self._view_model, self._live, self._nodes,
             self._tree) = old
            self._forecast_id, self._radars = old_forecast_id, old_radars
            raise
        return True

    def _restructure(
        self, new: CardTree, roots: tuple[str, ...]
    ) -> tuple[_Restructure, ...] | None:
        """What changed between the sent tree and `new` below each of `roots`, one entry per root
        that changed; None when the trees also differ anywhere else (then it is a full update).
        An entry whose type or parent changed counts as removed and added."""
        prefixes = {root: f"{root}." for root in roots}

        def split(tree: CardTree) -> tuple[list[_Entry], dict[str, list[_Entry]]]:
            outside: list[_Entry] = []
            inside: dict[str, list[_Entry]] = {root: [] for root in roots}
            for entry in zip(tree.paths, tree.types, tree.parents, strict=True):
                owner = next((r for r, pre in prefixes.items() if entry[0].startswith(pre)), None)
                (outside if owner is None else inside[owner]).append(entry)
            return outside, inside

        old_outside, old_inside = split(self._tree)
        new_outside, new_inside = split(new)
        if old_outside != new_outside:
            return None
        changes: list[_Restructure] = []
        for root in roots:
            before, after = set(old_inside[root]), set(new_inside[root])
            removed = tuple(e[0] for e in old_inside[root] if e not in after)
            added = tuple(e[0] for e in new_inside[root] if e not in before)
            if removed or added:
                changes.append(_Restructure(root, removed, added))
        return tuple(changes)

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
        placed again through `_reevaluate`; every card below the child is refreshed too. When the
        paths below the child differ, the update carries a `SubtreeUpdate` for it (D42). A raise
        restores the previous child. If the child is drawn as another kind, or anything outside
        the subtrees would differ, the model is presented in full instead. A batch that no card
        and no live wrapper depends on is skipped: visibility reads only indexed entities. The
        batch after a raise is never skipped, so it finds what the restored state missed."""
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
        if not affected and not stale and not self._raised:
            return
        self._raised = False
        old_live, old_nodes, old_tree = self._live, self._nodes, self._tree
        try:
            structure: tuple[_Restructure, ...] = ()
            if stale:
                live = self._rebuild_live(stale)
                nodes, tree = self._shape(self._view_model, live)
                roots = tuple(live.children[p].path for p in stale)
                kinds = dict(zip(self._tree.paths, self._tree.types, strict=True))
                shape = dict(zip(tree.paths, tree.types, strict=True))
                restructure = (
                    None
                    if any(kinds.get(r) != shape.get(r) for r in roots)
                    else self._restructure(tree, roots)
                )
                if restructure is None:
                    self._live, self._nodes = live, nodes
                    if self._model is not None:
                        self._present_full(self._model, self._hash, keep_measured=True)
                    return
                structure = restructure
                self._live, self._nodes, self._tree = live, nodes, tree
                for root in roots:
                    affected |= {
                        path for path in nodes if path == root or path.startswith(f"{root}.")
                    }
            paths = tuple(path for path in self._nodes if path in affected)
            self._reevaluate(paths, self._hash, structure)
        except Exception:
            self._live, self._nodes, self._tree = old_live, old_nodes, old_tree
            self._raised = True
            raise

    def _reevaluate(
        self,
        paths: tuple[str, ...],
        model_hash: str,
        structure: tuple[_Restructure, ...] = (),
        *,
        place: bool = False,
    ) -> None:
        """Evaluate visibility and the drawn row kinds again; place again when `place` is set or
        the hidden set, a height input or the tree below a container differs (a conditional row
        that appears or goes changes its card's height, so does a stack that gains a child),
        then refresh the given cards plus the ones that moved. `structure` names the subtrees whose
        paths changed (already in `_nodes` and `_tree`): their added cards are sent as views in
        a `SubtreeUpdate`, the others as deltas. A raise restores the old rectangles, hidden set
        and row kinds."""
        old_rects, old_hidden, old_kinds = self._rects, self._hidden, self._kinds
        try:
            hidden = self._evaluate_hidden(self._view_model)
            # Only the cards that read a changed entity can change their rows; the rest keep theirs.
            kinds = {**old_kinds, **self._row_kinds({p: self._nodes[p] for p in paths})}
            if place or hidden != old_hidden or kinds != old_kinds or structure:
                self._hidden, self._kinds = hidden, kinds
                self._rects = self._place(self._view_model)
                moved = {p for p in self._nodes if old_rects.get(p) != self._rects.get(p)}
                paths = tuple(p for p in self._nodes if p in moved or p in paths)
            if paths or structure:
                self._refresh(paths, model_hash, structure)
        except Exception:
            self._rects, self._hidden, self._kinds = old_rects, old_hidden, old_kinds
            raise

    def _refresh(
        self,
        paths: tuple[str, ...],
        model_hash: str,
        structure: tuple[_Restructure, ...] = (),
    ) -> None:
        # Build and diff every view before recording any, so a raise leaves `_sent` unchanged.
        deltas: list[CardDelta] = []
        fresh: dict[str, CardView] = {}
        added = {path for change in structure for path in change.added}
        for path in paths:
            if path in added:
                continue
            new = self._view(self._nodes[path], self._rects)
            changed = diff_fields(self._sent[path], new)
            if changed:
                fresh[path] = new
                deltas.append(CardDelta(path, changed))
        subtrees: list[SubtreeUpdate] = []
        entries = list(zip(self._tree.paths, self._tree.types, self._tree.parents, strict=True))
        for change in structure:
            joined = set(change.added)
            rows = [entry for entry in entries if entry[0] in joined]
            views = tuple(self._view(self._nodes[row[0]], self._rects) for row in rows)
            fresh.update({view.path: view for view in views})
            subtrees.append(
                SubtreeUpdate(
                    change.root,
                    change.removed,
                    CardTree(
                        tuple(r[0] for r in rows), tuple(r[1] for r in rows),
                        tuple(r[2] for r in rows),
                    ),
                    views,
                )
            )
        for change in structure:
            for path in change.removed:
                self._sent.pop(path, None)
        self._sent.update(fresh)
        if deltas or subtrees:
            self._emit(PresenterUpdate(model_hash, None, (), tuple(deltas), tuple(subtrees)))

    def set_statistics(
        self, snapshot: Mapping[tuple[str, str], tuple[StatPoint, ...]], fetched_at: datetime
    ) -> bool:
        """Store the fetched series and the fetch time (aware; naive counts as UTC) and rebuild
        only the statistics-graph cards, emitting their changed fields; False when nothing was
        sent. The time range of a graph ends at `fetched_at`, so the same snapshot again changes
        nothing. A raise restores the previous series."""
        before = (self._stats, self._stats_at)
        stamp = fetched_at if fetched_at.tzinfo is not None else fetched_at.replace(tzinfo=UTC)
        self._stats, self._stats_at = dict(snapshot), stamp.timestamp()
        if self._hash is None:
            return False
        paths = tuple(p for p, n in self._nodes.items() if self._view_type(n) == GRAPH_TYPE)
        sent = {p: self._sent.get(p) for p in paths}
        try:
            self._refresh(paths, self._hash)
        except Exception:
            self._stats, self._stats_at = before
            raise
        return any(self._sent.get(p) is not sent[p] for p in paths)

    def set_history(self, snapshot: HistorySnapshot | None) -> bool:
        """Store the history snapshot and rebuild only the windrose cards, emitting their changed
        fields; False when nothing was sent. The same snapshot again changes nothing. A raise
        restores the previous snapshot."""
        before = self._history
        self._history = snapshot
        if self._hash is None:
            return False
        paths = tuple(p for p, n in self._nodes.items() if self._view_type(n) == WINDROSE_TYPE)
        sent = {p: self._sent.get(p) for p in paths}
        try:
            self._refresh(paths, self._hash)
        except Exception:
            self._history = before
            raise
        return any(self._sent.get(p) is not sent[p] for p in paths)

    def set_energy(self, snapshot: EnergySnapshot | None) -> bool:
        """Store the energy snapshot and rebuild only the energy-usage cards, emitting their
        changed fields; False when nothing was sent. The same snapshot again changes nothing. A
        raise restores the previous snapshot."""
        before = self._energy
        self._energy = snapshot
        if self._hash is None:
            return False
        paths = tuple(p for p, n in self._nodes.items() if self._view_type(n) == ENERGY_TYPE)
        sent = {p: self._sent.get(p) for p in paths}
        try:
            self._refresh(paths, self._hash)
        except Exception:
            self._energy = before
            raise
        return any(self._sent.get(p) is not sent[p] for p in paths)

    def set_calendar(self, snapshot: CalendarSnapshot | None) -> bool:
        """Store the calendar snapshot and rebuild only the calendar cards, emitting their
        changed fields; False when nothing was sent. The same snapshot again changes nothing. A
        raise restores the previous snapshot."""
        before = self._calendar
        self._calendar = snapshot
        if self._hash is None:
            return False
        paths = self._calendar_paths()
        sent = {p: self._sent.get(p) for p in paths}
        try:
            self._refresh(paths, self._hash)
        except Exception:
            self._calendar = before
            raise
        return any(self._sent.get(p) is not sent[p] for p in paths)

    def set_forecast(self, snapshot: ForecastSnapshot | None) -> bool:
        """Store the forecast snapshot and rebuild only the radar cards, emitting their changed
        fields; False when nothing was sent. The same snapshot again changes nothing. A raise
        restores the previous snapshot."""
        before = self._forecast
        self._forecast = snapshot
        if self._hash is None:
            return False
        paths = self._radar_paths()
        sent = {p: self._sent.get(p) for p in paths}
        try:
            self._refresh(paths, self._hash)
        except Exception:
            self._forecast = before
            raise
        return any(self._sent.get(p) is not sent[p] for p in paths)

    def _slot_key(self, node: CardNode) -> str:
        """What a slot belongs to: the card, and for a tile also the photo it shows now, so a tile
        whose person or photo changes never keeps the face of the one before."""
        if not wants_picture(node):
            return node.path
        return f"{node.path}\n{self._tile_picture(node)}"

    def _tile_picture(self, node: CardNode) -> str | None:
        entity = node.fields.get("entity")
        return tile_picture(node, self._store.get(entity) if isinstance(entity, str) else None)

    def _art(self, node: CardNode) -> str | None:
        """The source of a media player's album art now."""
        entity = node.fields.get("entity")
        return media_art(node, self._store.get(entity) if isinstance(entity, str) else None)

    def _map_spot(self, node: CardNode) -> MapSpot | None:
        """Where the entity of a map card is now."""
        return map_spot(self._store.get(map_entity(node)))

    def _map_tile(self, node: CardNode) -> str | None:
        """The source of the tile that entity is on now."""
        spot = self._map_spot(node)
        return None if spot is None else spot.source

    def _slot_of(self, node: CardNode) -> int:
        """The slot of a picture card: the next free integer the first time it is built."""
        key = self._slot_key(node)
        slot = self._slots.get(key)
        if slot is None:
            slot = self._slots[key] = self._first_slot + len(self._slots)
        return slot

    def _picture_nodes(self) -> dict[int, CardNode]:
        found: dict[int, CardNode] = {}
        for node in self._nodes.values():
            slot = self._slots.get(self._slot_key(node))
            if slot is not None and self._view_type(node) in (
                PICTURE_TYPE, PICTURE_GLANCE_TYPE, RADAR_TYPE, TILE_TYPE, MEDIA_TYPE, MAP_TYPE,
            ):
                found[slot] = node
        return found

    def set_still(self, slot: int, generation: int, age_seconds: float) -> bool:
        """Record the still state of a slot and emit the changed `has_still`, `generation` and
        `age_text` fields of its card; False for an unknown slot or when nothing changed."""
        node = self._picture_nodes().get(slot)
        if node is None or self._hash is None:
            return False
        if not isinstance(generation, int) or isinstance(generation, bool) or generation < 0:
            return False
        if not isinstance(age_seconds, int | float) or isinstance(age_seconds, bool):
            return False
        before = self._stills.get(slot)
        self._stills[slot] = (generation, float(age_seconds))
        if self._view_type(node) == MEDIA_TYPE:
            self._art_held[slot] = self._art(node)
        if self._view_type(node) == MAP_TYPE:
            self._art_held[slot] = self._map_tile(node)
        sent = self._sent.get(node.path)
        try:
            self._refresh((node.path,), self._hash)
        except Exception:
            if before is None:
                self._stills.pop(slot, None)
            else:
                self._stills[slot] = before
            raise
        return self._sent.get(node.path) is not sent

    def wanted_stills(self, top: float, height: float) -> tuple[tuple[int, str], ...]:
        """The (slot, entity id) pairs to poll now, in slot order, at most `MAX_STILL_SLOTS`: the
        picture cards that are shown (they have a rectangle: not hidden, not disabled), on the
        camera allowlist and whose rectangle intersects the logical window `[top, top + height)`;
        then the uploaded image paths of shown picture-glance cards and tiles, the album art of
        shown media players and the tiles of shown map cards in the window, at most
        `MAX_IMAGE_SLOTS`, whatever the camera allowlist says."""
        if not (math.isfinite(top) and math.isfinite(height)) or height <= 0:
            return ()
        wanted: list[tuple[int, str]] = []
        images: list[tuple[int, str]] = []
        for slot, node in sorted(self._picture_nodes().items()):
            rect = self._rects.get(node.path)
            if (
                rect is None
                or node.disabled
                or node.path in self._hidden
                or rect.height <= 0
                or rect.y >= top + height
                or rect.y + rect.height <= top
            ):
                continue
            if self._view_type(node) in (PICTURE_GLANCE_TYPE, TILE_TYPE, MEDIA_TYPE, MAP_TYPE):
                source = (
                    self._tile_picture(node) if self._view_type(node) == TILE_TYPE
                    else self._art(node) if self._view_type(node) == MEDIA_TYPE
                    else self._map_tile(node) if self._view_type(node) == MAP_TYPE
                    else picture_glance_image(node)
                )
                if source is not None and len(images) < MAX_IMAGE_SLOTS:
                    images.append((slot, source))
                continue
            entity = self._radars.get(node.path) or node.fields.get("entity")
            if (
                isinstance(entity, str)
                and entity in self._cameras
                and len(wanted) < MAX_STILL_SLOTS
            ):
                wanted.append((slot, entity))
        wanted.extend(images)
        return tuple(wanted)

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

            def add(node: CardNode, parent: str) -> None:
                nodes[node.path] = node
                paths.append(node.path)
                types.append(self._view_type(node))
                parents.append(parent)
                if is_container(node):
                    for child in node.children:
                        add(child, node.path)

            for section in view.sections:
                for card in section.cards:
                    drawn, wrappers = resolve_drawn(card, live.children)
                    add(prepare(drawn), wrappers[-1].path if wrappers else section.path)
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
        index = DependencyIndex.build(model, self._configured_forecast)
        view_model = model.views[0] if model.views else None
        live = self._build_live(view_model)
        nodes, tree = self._shape(view_model, live)
        keep = _cut_short(model, view_model)
        hidden = self._evaluate_hidden(view_model, keep, live)
        kinds = self._row_kinds(nodes)
        rects = self._place(view_model, hidden, kinds, live)
        return index, nodes, view_model, rects, tree, hidden, keep, kinds, live

    def _row_kinds(self, nodes: Mapping[str, CardNode]) -> RowKinds:
        """The kinds of the rows each drawn entities card shows now, and the control rows of a
        control card: the engine's height input."""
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
        } | {
            path: ("control",) * control_rows(node, self._store.get(str(node.fields.get("entity"))))
            for path, node in nodes.items()
            if is_control_card(node)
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
                else:
                    self._hide_nested(
                        prepare(resolve_drawn(card, live.children)[0]), keep, ctx, hidden
                    )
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

    def _hide_nested(
        self, node: CardNode, keep: frozenset[str], ctx: EvalContext, hidden: set[str]
    ) -> None:
        """Add the paths of the nested children of a shown container that its children's own
        `visibility` hides (host = the child's own `entity`; a cut-short list keeps the child). A
        disabled child takes no cell without being in the set; a hidden container's children are
        not looked at, they have no cell either."""
        if not is_container(node):
            return
        for child in node.children:
            if child.disabled:
                continue
            host = child.fields.get("entity")
            if child.path not in keep and not evaluate(
                child.visibility, host if isinstance(host, str) else None, self._store, ctx
            ):
                hidden.add(child.path)
            else:
                self._hide_nested(child, keep, ctx, hidden)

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
            return self._drawn_height(resolve_drawn(node, children)[0], width, kinds, hidden)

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
                if spot is None:
                    continue
                drawn = prepare(resolve_drawn(node, children)[0])
                rect = Rect(
                    round(origin.x + spot.x, 2),
                    round(origin.y + spot.y, 2),
                    spot.width,
                    spot.height,
                )
                rects[drawn.path] = rect
                if is_container(drawn):
                    rects.update(self._place_nested(drawn, rect, kinds, hidden))
        return rects

    def _place_nested(
        self, container: CardNode, rect: Rect, kinds: RowKinds | None, hidden: frozenset[str]
    ) -> dict[str, Rect]:
        """Absolute rectangles of every shown descendant of a placed container."""
        spot = Placement(
            container.path, rect.x, rect.y, rect.width, rect.height, 0, 0, 1, None
        )
        placed = place_descendants(
            container,
            spot,
            lambda node, width: self._drawn_height(node, width, kinds, hidden),
            lambda node: node.path not in hidden,
        )
        return {p.path: Rect(p.x, p.y, p.width, p.height) for p in placed}

    @staticmethod
    def _view_type(node: CardNode) -> str:
        """The component key: "tile", "heading", "glance", "entities", "bubble" or "container" for a
        drawn card, else "placeholder"."""
        if is_radar_card(node):
            return RADAR_TYPE
        if remote_layout(node) is not None:
            return REMOTE_TYPE
        if receiver_entities(node) is not None:
            return RECEIVER_TYPE
        if node.card_class is CardClass.PLACEHOLDER:
            return PLACEHOLDER_TYPE
        if is_climate_card(node):
            return CLIMATE_TYPE
        if is_media_card(node):
            return MEDIA_TYPE
        if is_bubble_slider(node):
            return BUBBLE_TYPE
        if is_control_card(node):
            return TILE_TYPE
        if node.type == "custom:bubble-card":
            return BUBBLE_TYPE if is_bubble_button(node) else PLACEHOLDER_TYPE
        if node.type == "picture-entity" and not is_camera_picture(node):
            return PLACEHOLDER_TYPE
        if is_picture_glance(node):
            return PICTURE_GLANCE_TYPE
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
                node,
                rect,
                visible and rect.height > 0,
                self._store,
                self._registries,
                self._tokens,
                EvalContext(self._viewport_width, self._user_id),
                self._translations,
                self._codepoints,
                keep,
                now=self._now() if self._now is not None else None,
            )
        if self._view_type(node) == PICTURE_GLANCE_TYPE:
            image = picture_glance_image(node)
            slot = NO_SLOT if image is None else self._slot_of(node)
            generation, _age = self._stills.get(slot, (0, 0.0))
            return picture_glance_view(
                node, rect, visible, self._store, self._registries, self._tokens,
                self._translations, self._codepoints, slot=slot, generation=generation,
            )
        if self._view_type(node) == PICTURE_TYPE:
            entity = node.fields.get("entity")
            entity_id = entity if isinstance(entity, str) else ""
            slot = self._slot_of(node)
            generation, age = self._stills.get(slot, (0, 0.0))
            return picture_view(
                node, rect, visible, self._store.get(entity_id), self._registries, self._tokens,
                self._translations, self._codepoints,
                slot=slot, generation=generation, age_seconds=age,
                allowlisted=entity_id in self._cameras,
            )
        if self._view_type(node) == CLOCK_TYPE:
            return clock_view(
                node, rect, visible, self._tokens,
                self._now() if self._now is not None else None, self._time_zone,
            )
        if self._view_type(node) == MARKDOWN_TYPE:
            lookup = self._template_lookup
            return markdown_view(
                node, rect, visible, self._tokens, lookup(node) if lookup is not None else None
            )
        if self._view_type(node) == WEATHER_TYPE:
            return weather_view(
                node, rect, visible, self._store, self._registries, self._tokens,
                self._translations, self._codepoints,
            )
        if self._view_type(node) == GAUGE_TYPE:
            entity = node.fields.get("entity")
            return gauge_view(
                node, rect, visible,
                self._store.get(entity) if isinstance(entity, str) else None,
                self._registries, self._tokens,
            )
        if self._view_type(node) == GRAPH_TYPE:
            return graph_view(
                node, rect, visible, self._store, self._tokens, self._stats, self._stats_at,
                self._time_zone, self._registries, self._data_note(node),
            )
        if self._view_type(node) == ENERGY_TYPE:
            return energy_view(
                node, rect, visible, self._tokens, self._energy, self._time_zone,
                self._now() if self._now is not None else None, self._data_note(node),
            )
        if self._view_type(node) == WINDROSE_TYPE:
            rose = windrose_view(
                node, rect, visible, self._store, self._tokens, self._history, self._rose_cache
            )
            return dataclasses.replace(rose, note=self._data_note(node) or rose.note)
        if self._view_type(node) == HORIZON_TYPE:
            return horizon_view(
                node, rect, visible, self._store, self._tokens, self._time_zone,
                self._now() if self._now is not None else None, self._home, self._codepoints,
            )
        if self._view_type(node) == FLOW_TYPE:
            return flow_view(
                node, rect, visible, self._store, self._registries, self._tokens, self._codepoints
            )
        if self._view_type(node) == CALENDAR_TYPE:
            return calendar_view(
                node, rect, visible, self._tokens, self._calendar, self._time_zone,
                self._now() if self._now is not None else None,
            )
        if self._view_type(node) == RADAR_TYPE:
            entity = self._forecast_id
            slot = self._slot_of(node) if path in self._radars else NO_SLOT
            generation, age = self._stills.get(slot, (0, 0.0))
            return radar_view(
                node, rect, visible, self._tokens, entity,
                self._store.get(entity) if entity is not None else None,
                self._forecast, self._now() if self._now is not None else None,
                self._time_zone, self._codepoints, slot=slot, generation=generation,
                age=age, translations=self._translations,
            )
        if self._view_type(node) == CONTAINER_TYPE:
            return container_view(
                node, rect, visible, self._tokens, tuple(child.path for child in node.children)
            )
        players = receiver_entities(node)
        if players is not None:
            return receiver_view(node, players, rect, visible, self._store)
        remote = remote_layout(node)
        if remote is not None:
            return remote_view(
                node, remote, rect, visible, self._store, self._registries, self._tokens,
                self._translations, self._codepoints,
            )
        if self._view_type(node) == CLIMATE_TYPE:
            return climate_view(
                node, rect, visible, self._store.get(str(node.fields.get("entity"))),
                self._registries, self._tokens, self._translations, self._codepoints,
            )
        if self._view_type(node) == MEDIA_TYPE:
            art = self._art(node)
            slot = NO_SLOT if art is None else self._slot_of(node)
            held = art is not None and self._art_held.get(slot) == art
            return media_view(
                node, rect, visible, self._store.get(str(node.fields.get("entity"))),
                self._registries, self._tokens, self._translations, self._codepoints,
                slot=slot, generation=self._stills.get(slot, (0, 0.0))[0] if held else 0,
            )
        if self._view_type(node) == MAP_TYPE:
            spot = self._map_spot(node)
            slot = self._slot_of(node) if self._map_tiles and spot is not None else NO_SLOT
            held = spot is not None and self._art_held.get(slot) == spot.source
            return map_view(
                node, rect, visible, self._store.get(map_entity(node)), spot, self._registries,
                self._tokens, self._translations,
                slot=slot, generation=self._stills.get(slot, (0, 0.0))[0] if held else 0,
                home=self._home, miles=self._miles,
                now=self._now() if self._now is not None else None,
            )
        if self._view_type(node) == HOME_TYPE:
            made_of, last = self._home_last
            home = home_view(
                node, rect, visible, self._store, self._registries, self._tokens,
                self._translations, self._codepoints, item_taps(node, self._store),
                last if made_of is node else None,
            )
            self._home_last = (node, home)
            return home
        if self._view_type(node) == TILE_TYPE:
            entity = node.fields.get("entity")
            state = self._store.get(entity) if isinstance(entity, str) else None
            slot = NO_SLOT if self._tile_picture(node) is None else self._slot_of(node)
            return tile_view(
                node,
                rect,
                visible,
                state,
                self._registries,
                self._tokens,
                self._translations,
                self._codepoints,
                slot=slot,
                generation=self._stills.get(slot, (0, 0.0))[0],
                now=self._now() if self._now is not None else None,
            )
        if self._view_type(node) == BUBBLE_TYPE:
            return bubble_button_view(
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
                now=self._now() if self._now is not None else None,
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
                now=self._now() if self._now is not None else None,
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
                self._now() if self._now is not None else None,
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
            owners += [node.path for node in wrappers]
            owners += [node.path for node in iter_nodes(drawn)]
            if is_live(drawn):
                owners.append(child_path(drawn))
            markers += [f"{wrapper.path}.conditions" for wrapper in wrappers]
    badges = [
        f"{node.path}.{match.group(1)}[{match.group(2)}]"
        for section in view.sections
        for card in section.cards
        for node in iter_nodes(resolve_drawn(card)[0])
        if node.type == "heading"
        for entry in model.side_table
        if entry.startswith(f"{node.path}.")
        for match in (_BADGE_CUT.match(entry[len(node.path) + 1 :]),)
        if match
    ]
    subs = [
        f"{node.path}.{match.group(1)}"
        for section in view.sections
        for card in section.cards
        for node in iter_nodes(resolve_drawn(card)[0])
        if node.type == "custom:bubble-card"
        for entry in model.side_table
        if entry.startswith(f"{node.path}.")
        for match in (_SUB_CUT.match(entry[len(node.path) + 1 :]),)
        if match
    ]
    return frozenset(
        [o for o in owners if any(e.startswith(f"{o}.visibility") for e in model.side_table)]
        + [m for m in markers if any(e.startswith(m) for e in model.side_table)]
        + badges
        + subs
    )


# A heading badge whose own `visibility` the importer cut short: `badges[2].visibility...`.
_BADGE_CUT = re.compile(r"(badges|entities)\[(\d{1,4})\]\.visibility")
# A bubble sub-button whose `visibility` was cut short: `sub_button[1].visibility...` or
# `sub_button.main[0].visibility...`. The group is the name `bubble_button_view` takes in `keep`.
_SUB_CUT = re.compile(r"(sub_button(?:\.main|\.bottom)?\[\d{1,4}\])\.visibility")


# Seconds without a good answer after which a graph card says so: two refreshes and a margin
# (statistics and energy hourly, history every HISTORY_SECONDS).
_FETCHED_LIMITS = {GRAPH_TYPE: 9000.0, ENERGY_TYPE: 9000.0, WINDROSE_TYPE: 2700.0}

_DRAWN_TYPES = {
    "tile": TILE_TYPE,
    "heading": HEADING_TYPE,
    "glance": GLANCE_TYPE,
    "entities": ENTITIES_TYPE,
    BADGES_TYPE: BADGES_TYPE,
    "clock": CLOCK_TYPE,
    "markdown": MARKDOWN_TYPE,
    "weather-forecast": WEATHER_TYPE,
    "picture-entity": PICTURE_TYPE,
    "gauge": GAUGE_TYPE,
    "map": MAP_TYPE,
    HOME_CARD: HOME_TYPE,
    "statistics-graph": GRAPH_TYPE,
    "energy-usage-graph": ENERGY_TYPE,
    "calendar": CALENDAR_TYPE,
    "custom:windrose-card": WINDROSE_TYPE,
    "custom:horizon-card": HORIZON_TYPE,
    "custom:power-flow-card-plus": FLOW_TYPE,
    **dict.fromkeys(sorted(CONTAINER_TYPES), CONTAINER_TYPE),
}

