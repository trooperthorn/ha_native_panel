"""The intermediate model: frozen dataclasses and the view, section and card walk (PLAN.md 5.3).

`build_model(expanded_config, registries, states, policy_inputs)` turns a decluttering-expanded
dashboard config into a `Dashboard`. Nothing in the model is mutable and nothing in it holds a
value of an unknown key: `CardNode.fields` holds the schema-validated known fields only, and the
`side_table` holds key paths (never values) of keys the model did not read, so a new frontend
option cannot change behaviour silently and no value reaches a report. Action maps and visibility
conditions have schemas of known keys. The one exception is `data`, `service_data` and `target`,
which are free-form (their keys are the service's own). A `perform_action` whose data holds a
`code` is refused first, and `code` is removed from every `data` and `service_data` map in the
card fields whatever else refused it. A card left unexpanded keeps a fixed
"decluttering expansion failed: <code>" reason, never the error text that names templates.

Defaults (frontend 20261125.5, read through the cards review): a view's `max_columns` is 4
(views/const.ts DEFAULT_MAX_COLUMNS) and a section's `column_span` and `row_span` are 1
(data/lovelace/config/section.ts:6, 15-33). The view `type` defaults to `masonry` and a section's
to `grid`. The header's `badges_position` default of `bottom` is read from
hui-view-header.ts:26,202. A card's `grid_options` map is used as it is, and only its keys;
`layout_options` is read only when `grid_options` is not a map (cards/hui-card.ts:101-110) and its
keys are migrated as common/compute-card-grid-size.ts:4,11-28 does: `grid_columns`,
`grid_min_columns` and `grid_max_columns` times 3 when numeric ("full" unchanged), rows unchanged.
Columns are kept only as 1..12 or "full", rows as 1..100 or "auto", min and max as numbers in the
same ranges, all finite; a section's spans and a view's `max_columns` are integers 1..12.
Anything else goes to the side table and the default applies.

Paths are stable: `views[0]`, `views[0].sections[1]`, `views[0].sections[1].cards[2]`, a stack's
children `<path>.cards[n]`, a conditional's card `<path>.card`, an auto-entities card's generated
card `<path>.card`, a view badge `views[0].badges[n]` and a header card `views[0].header.card`.

Every node runs `cards.classify_card` (which runs `validate_card`), the entity extractor, the
action extractor and `control_actions`. A node's `entity_refs` are the extractor ids, then the
`entity_id` and every `target_entity_ids` of each of its `ActionSpec`s (actions and control
specs, the latter kept in `actions` under the path `controls[n]`), each checked with
`validate_entity_ids`. Each spec's `gate_classes` hold one `(service, GateClass)` entry per
service, from `policy.classify`. A spec that cannot be normalised, or that `policy.is_denied`
matches, becomes `refused` with a fixed reason.

Navigate: a `navigation_path` equal to a view path of this dashboard, or "/lovelace/<view path>"
(`lovelace` is the default dashboard's url_path), is kept; a bare "/<view path>" and any other
"/..." path are refused; a "#hash" naming a collected pop-up is kept, any other "#hash" is
refused as "unknown pop-up"; any other navigate is refused. The walk runs twice when it finds
pop-ups, so a navigate that comes before its pop-up in the config still resolves. A room link
(`room.room_link`, for example "/homescape?room=<area_id>") is judged first: it is kept when its
id is an area of the registries and refused as "room link names no area of this Home Assistant"
otherwise. The home link (`room.home_link`, "/homescape" without a room) is kept, unless it is
"/<dashboard>/<view>" of this dashboard, which stays a view (`home_path`).

Pop-ups: a valid `custom:bubble-card` pop-up in a section, a stack or another pop-up is collected
into `Dashboard.popups` as `PopupDef(hash, name, header, cards, card_class)` and is not a card of
its parent (the other cards keep the paths of their config position). `header` is the pop-up card
without its `cards`, at `<path>.header`; its children are `<path>.cards[n]`. A hash that is not
"#" plus text, or that repeats, leaves a placeholder card in place. A pop-up is reachable when a
kept navigate in a view, or in a reachable pop-up, names its hash (a fixed point); otherwise it is
DROPPED with reason "unreachable". It keeps its nodes (refs and actions) for the coverage report,
but `live_nodes()` skips them. A pop-up directly under a conditional is a placeholder
("pop-up inside conditional"). A pop-up inside a `for_each` card is collected from the first
match; later matches repeat its hash and become "duplicate pop-up hash" placeholders.

A `custom:decluttering-card` with `for_each` and no `repeat` is expanded with
`for_each.expand_for_each`. Each card is expanded with `decluttering.expand_card` (nested
templates resolve against the whole dashboard; the chain of for_each templates guards cycles) and
built like any card, so it is validated against its schema and fails alone as a placeholder. The
node keeps its decluttering provenance, has grid options columns 12 and min_columns 1, holds the
cards as `children` (flat, sorted) and the same nodes by group in `ForEachNode`
(`layout` stack or grid, `columns` default 2, `grouped` is `group_by == "area"`, `empty_message`).
`debug: true`, a selector error and a template error make it a placeholder; notes (an unknown
`sort_by` or `group_by`) are its reason on a native node. Its CandidateSet records the matched ids.
Deviation: the fork treats any `group_by` as grouped; here only `area` groups, as the expansion
does.

`custom:auto-entities` cards are evaluated with `auto_entities.evaluate`; the generated card is
validated like any other card and becomes the node's single child. The node keeps its CandidateSet,
whose `matched` holds the evaluation's `candidate_ids` (the subscription rule, PLAN.md 4.2 step 8).
Missing entities are tolerated: a reference to an entity that is not in `states` is kept. Key
paths the entity extractor could not use are added to the side table too.

A view badge keeps its visibility on `CardNode.visibility` (the host entity is the badge entity,
hui-badge.ts:106) and the keys of an entity badge in `fields`; any other badge key is a side
table path. Release 1 builds `sections` views only: the cards of a masonry view and the view keys
the model does not read (title, icon, visible, subview, back_path, background, panel) are
reported as side table paths. `ActionSpec.data` and a `CandidateSet.selector` are frozen, so the
model is immutable all the way down.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from hapanel.engine.actions import policy
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.session import validate_entity_ids
from hapanel.engine.ha.store import EntityState, _freeze
from hapanel.engine.importer import auto_entities
from hapanel.engine.importer.actions import (
    ActionEntry,
    ActionSpec,
    control_actions,
    extract_actions,
)
from hapanel.engine.importer.cards import (
    BADGE_SCHEMA,
    CardClass,
    classify_card,
    clean_visibility,
    validate_badge,
)
from hapanel.engine.importer.decluttering import (
    CARD_TYPE as DECLUTTERING_TYPE,
)
from hapanel.engine.importer.decluttering import (
    ExpansionError,
    _truthy,
    expand_card,
    find_template,
    reason_code,
    thing_type,
)
from hapanel.engine.importer.entities import (
    CandidateSet,
    EntityRefs,
    extract_entities,
    extract_view_badges,
    extract_visibility,
)
from hapanel.engine.importer.for_each import ForEachCard, expand_for_each
from hapanel.engine.importer.room import home_link, room_link

DEFAULT_MAX_COLUMNS = 4
DEFAULT_COLUMN_SPAN = 1
DEFAULT_ROW_SPAN = 1
DEFAULT_BADGES_POSITION = "bottom"
REASON_UNKNOWN_POPUP = "unknown pop-up"
REASON_UNREACHABLE = "unreachable"
REASON_BAD_POPUP_HASH = "invalid pop-up hash"
REASON_DUPLICATE_POPUP = "duplicate pop-up hash"
REASON_POPUP_IN_CONDITIONAL = "pop-up inside conditional"
REASON_FOR_EACH_DEBUG = "for_each debug mode"
DEFAULT_FOR_EACH_COLUMNS = 2
FOR_EACH_GRID_COLUMNS = 12
DEFAULT_DASHBOARD = "lovelace"  # url_path of the default dashboard
REASON_NAVIGATE_UNKNOWN = "navigate target is not a view of this dashboard"
REASON_ROOM_UNKNOWN = "room link names no area of this Home Assistant"
REASON_DENIED = "denied by action policy"
REASON_HARDCODED_CODE = "hardcoded code"
REASON_BAD_ENTITY = "action names an invalid entity id"
REASON_TOO_DEEP = "card is nested too deeply"
REASON_BAD_BADGE = "unsupported badge type"

_MAX_DEPTH = 32
_STACKS = frozenset({
    "horizontal-stack", "vertical-stack", "grid", "custom:vertical-stack-in-card",
})
_VIEW_KEYS = frozenset({
    "type", "path", "title", "icon", "theme", "subview", "back_path", "visible", "background",
    "max_columns", "dense_section_placement", "badges", "header", "sections", "panel",
})
_UNREAD_VIEW_KEYS = ("title", "icon", "visible", "subview", "back_path", "background", "panel")
_SECTION_KEYS = frozenset({"type", "column_span", "row_span", "visibility", "disabled", "cards"})
_HEADER_KEYS = frozenset({"layout", "badges_position", "card"})
MAX_GRID_COLUMNS = 12
MAX_GRID_ROWS = 100
MAX_SPAN = 12  # a view's max_columns, a section's column_span and row_span

_LAYOUT_TO_GRID = {
    "grid_columns": "columns", "grid_rows": "rows", "grid_min_columns": "min_columns",
    "grid_max_columns": "max_columns", "grid_min_rows": "min_rows", "grid_max_rows": "max_rows",
}


class PolicyActions(Protocol):
    @property
    def confirm_entities(self) -> tuple[str, ...]: ...

    @property
    def pin_entities(self) -> tuple[str, ...]: ...


@dataclass(frozen=True)
class PolicyInputs:
    """What `policy.classify` needs besides the call: the config lists and the PIN switch."""

    actions_config: PolicyActions
    pin_enabled: bool = False


@dataclass(frozen=True)
class GridOptions:
    columns: int | str | None = None  # int or "full"
    rows: int | float | str | None = None  # number or "auto"
    min_columns: int | float | None = None
    max_columns: int | float | None = None
    min_rows: int | float | None = None
    max_rows: int | float | None = None


TRANSIENT = "transient"  # field metadata key: the pipeline neither saves nor hashes the field


@dataclass(frozen=True)
class Provenance:
    """Where a node came from. The decluttering and for_each facts belong to the wrapper card
    that is still in the tree (an unexpanded one); auto-entities marks its generated nodes."""

    template: str | None = None
    wrapper_path: str | None = None
    for_each: bool = False
    auto_entities: bool = False


@dataclass(frozen=True)
class CardNode:
    path: str
    type: str
    grid_options: GridOptions
    fields: Mapping[str, Any]
    children: tuple[CardNode, ...]
    entity_refs: tuple[str, ...]
    candidate_sets: tuple[CandidateSet, ...]
    actions: tuple[ActionEntry, ...]
    visibility: tuple[Any, ...]
    disabled: bool
    card_class: CardClass
    reason: str
    provenance: Provenance | None = None
    for_each: ForEachNode | None = None
    # Transient, never saved or hashed: the configured `card` of a native auto-entities card,
    # frozen, so the panel can re-evaluate the list from live state (auto_entities.live_child).
    # None after a load from model.json.
    auto_template: Mapping[str, Any] | None = field(
        default=None, repr=False, compare=False, metadata={TRANSIENT: True}
    )


@dataclass(frozen=True)
class ForEachGroupNode:
    label: str  # the area name or "Ungrouped"; "" when the card is not grouped
    cards: tuple[CardNode, ...]


@dataclass(frozen=True)
class ForEachNode:
    """The layout facts of an expanded `for_each` card (fork types.ts:36-54). The cards are also
    the node's `children`, flat and in sorted order; `groups` holds the same nodes by group."""

    groups: tuple[ForEachGroupNode, ...]
    layout: str = "stack"  # "stack" or "grid"
    columns: int = DEFAULT_FOR_EACH_COLUMNS  # used only for grid
    grouped: bool = False
    empty_message: str | None = None  # shown only when nothing matched


@dataclass(frozen=True)
class PopupDef:
    """A bubble-card pop-up (cards review M5): `header` is the card for its entity and actions."""

    hash: str
    name: str | None
    header: CardNode
    cards: tuple[CardNode, ...]
    card_class: CardClass  # NATIVE, or DROPPED when no kept navigate reaches it
    path: str = ""
    reason: str = ""


@dataclass(frozen=True)
class Section:
    path: str
    type: str
    column_span: int
    row_span: int
    visibility: tuple[Any, ...]
    disabled: bool
    cards: tuple[CardNode, ...]
    entity_refs: tuple[str, ...] = ()  # entities named by the section's visibility


@dataclass(frozen=True)
class Header:
    layout: str | None
    badges_position: str
    card: CardNode | None


@dataclass(frozen=True)
class View:
    path: str  # the view's URL path (its `path`, else its index)
    node_path: str  # the stable model path, `views[n]`
    type: str
    max_columns: int
    dense_section_placement: bool
    theme: str | None
    badges: tuple[CardNode, ...]
    header: Header | None
    sections: tuple[Section, ...]


@dataclass(frozen=True)
class Dashboard:
    views: tuple[View, ...]
    popups: tuple[PopupDef, ...] = ()
    side_table: tuple[str, ...] = field(default=())  # key paths only, never values

    def live_nodes(self) -> Iterator[CardNode]:
        """Every card node that may be subscribed, templated or allowlisted.

        The nodes of a DROPPED pop-up (its header included) are not live."""
        yield from _view_nodes(self.views)
        for popup in self.popups:
            if popup.card_class is CardClass.DROPPED:
                continue
            yield from iter_nodes(popup.header)
            for card in popup.cards:
                yield from iter_nodes(card)


def _view_nodes(views: Sequence[View]) -> Iterator[CardNode]:
    for view in views:
        for badge in view.badges:
            yield from iter_nodes(badge)
        if view.header is not None and view.header.card is not None:
            yield from iter_nodes(view.header.card)
        for section in view.sections:
            for card in section.cards:
                yield from iter_nodes(card)


def iter_nodes(node: CardNode) -> Iterator[CardNode]:
    """The node and every descendant, parents first."""
    yield node
    for child in node.children:
        yield from iter_nodes(child)


def _in_range(value: Any, low: float, high: float, word: str | None) -> bool:
    if isinstance(value, str):
        return word is not None and value == word
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return (isinstance(value, int) or math.isfinite(value)) and low <= value <= high


def _grid_value_ok(key: str, value: Any) -> bool:
    if key == "columns":
        return _in_range(value, 1, MAX_GRID_COLUMNS, "full")
    if key == "rows":
        return _in_range(value, 1, MAX_GRID_ROWS, "auto")
    if key.endswith("columns"):
        return _in_range(value, 1, MAX_GRID_COLUMNS, None)
    return _in_range(value, 1, MAX_GRID_ROWS, None)


def _grid_options(fields: Mapping[str, Any], path: str, side: list[str]) -> GridOptions:
    """`grid_options` when it is a map, else the migrated `layout_options`. A value out of range
    or not finite goes to the side table and the key is left unset."""
    grid = fields.get("grid_options")
    chosen: dict[str, Any] = {}
    if isinstance(grid, Mapping):
        name = "grid_options"
        chosen = {k: v for k, v in grid.items() if k in _LAYOUT_TO_GRID.values()}
    else:
        layout = fields.get("layout_options")
        name = "layout_options"
        if isinstance(layout, Mapping):
            for old, new in _LAYOUT_TO_GRID.items():
                if old in layout:
                    value = layout[old]
                    if old.endswith("columns") and isinstance(value, (int, float)) \
                            and not isinstance(value, bool):
                        value = value * 3  # compute-card-grid-size.ts:11-28
                    chosen[new] = value
    merged: dict[str, Any] = {}
    for key, value in chosen.items():
        if _grid_value_ok(key, value):
            merged[key] = value
        else:
            old_key = next((o for o, n in _LAYOUT_TO_GRID.items() if n == key), key)
            side.append(f"{path}.{name}.{key if name == 'grid_options' else old_key}")
    return GridOptions(**merged)


def _valid_id(raw: str) -> str | None:
    try:
        (entity_id,) = validate_entity_ids([raw])
    except ValueError:
        return None
    return entity_id


def _without_codes(value: Any) -> Any:
    """`value` with `code` removed from every `data` and `service_data` map (an alarm PIN)."""
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for key, item in value.items():
            if key in ("data", "service_data") and isinstance(item, dict):
                item = {k: v for k, v in item.items() if k != "code"}
            out[key] = _without_codes(item)
        return out
    if isinstance(value, list):
        return [_without_codes(item) for item in value]
    return value


def _frozen_data(spec: ActionSpec) -> ActionSpec:
    if spec.data is None:
        return spec
    return dataclasses.replace(spec, data=_freeze(spec.data))


def _refuse(spec: ActionSpec, reason: str) -> ActionSpec:
    return dataclasses.replace(spec, kind="refused", reason=reason, gate_classes=())


@dataclass(frozen=True)
class _ForEachOutcome:
    card_class: CardClass
    reason: str
    children: tuple[CardNode, ...] | None = None
    node: ForEachNode | None = None
    matched: tuple[str, ...] | None = None


def _for_each_option_ok(key: str, value: Any) -> bool:
    if key == "layout":
        return value in ("stack", "grid")
    if key == "columns":
        return isinstance(value, int) and not isinstance(value, bool) and value >= 1
    return isinstance(value, str)


def _is_popup(config: Any) -> bool:
    return (
        isinstance(config, Mapping)
        and config.get("type") == "custom:bubble-card"
        and config.get("card_type") == "pop-up"
    )


class _Builder:
    def __init__(
        self,
        registries: Registries,
        states: Mapping[str, EntityState],
        inputs: PolicyInputs,
        view_paths: frozenset[str],
        dashboard: Mapping[str, Any],
        popup_hashes: frozenset[str],
    ) -> None:
        self.registries = registries
        self.states = states
        self.inputs = inputs
        self.view_paths = view_paths
        self.dashboard = dashboard
        self.popup_hashes = popup_hashes  # the hashes a navigate may name (known after pass one)
        self.side: list[str] = []
        self.expansion_reasons: dict[str, str] = {}  # path of a card left unexpanded -> reason
        self.popup_slots: list[PopupDef | None] = []
        self.seen_hashes: list[str] = []

    # --- actions ---------------------------------------------------------------------------

    def _gate(self, spec: ActionSpec) -> ActionSpec:
        if spec.kind == "navigate":
            path = spec.navigation_path or ""
            area_id = room_link(path)
            if area_id is not None:
                known = area_id in self.registries.areas
                return spec if known else _refuse(spec, REASON_ROOM_UNKNOWN)
            if home_path(path, self.view_paths):
                return spec
            if path.startswith("#"):
                return spec if path in self.popup_hashes else _refuse(spec, REASON_UNKNOWN_POPUP)
            if path.startswith("/"):
                dashboard, _, path = path[1:].partition("/")
                if dashboard != DEFAULT_DASHBOARD:
                    return _refuse(spec, REASON_NAVIGATE_UNKNOWN)
            if path not in self.view_paths:
                return _refuse(spec, REASON_NAVIGATE_UNKNOWN)
            return spec
        if spec.kind not in ("toggle", "perform_action"):
            return spec
        if spec.kind == "perform_action" and spec.data is not None and "code" in spec.data:
            # A hardcoded code (an alarm PIN) must not reach the model or any saved file.
            return dataclasses.replace(_refuse(spec, REASON_HARDCODED_CODE), data=None)
        ids = {spec.entity_id} if spec.entity_id else set()
        ids |= set(spec.target_entity_ids)
        targets: list[str] = []
        for raw in sorted(ids):
            entity_id = _valid_id(raw)
            if entity_id is None:
                return _refuse(spec, REASON_BAD_ENTITY)
            targets.append(entity_id)
        classes: list[tuple[str, Any]] = []
        for service in spec.services:
            domain, _, name = service.partition(".")
            call = policy.normalise_call(domain, name, None, {"entity_id": targets})
            if isinstance(call, policy.Refusal):
                return _refuse(spec, call.reason)
            if policy.is_denied(call, self.registries):
                return _refuse(spec, REASON_DENIED)
            gate = policy.classify(
                call, self.states, self.inputs.actions_config, self.inputs.pin_enabled
            )
            classes.append((service, gate))
        return dataclasses.replace(spec, gate_classes=tuple(classes))

    def _actions(
        self, card_type: str, fields: Mapping[str, Any]
    ) -> tuple[tuple[ActionEntry, ...], tuple[str, ...]]:
        entries = list(extract_actions(card_type, fields))
        host = fields.get("entity")
        entries.extend(
            ActionEntry(f"controls[{i}]", spec)
            for i, spec in enumerate(
                control_actions(card_type, fields, host if isinstance(host, str) else None)
            )
        )
        ids: list[str] = []
        for entry in entries:
            raw = ([entry.spec.entity_id] if entry.spec.entity_id else []) + sorted(
                entry.spec.target_entity_ids
            )
            for value in raw:
                entity_id = _valid_id(value)
                if entity_id is not None and entity_id not in ids:
                    ids.append(entity_id)
        gated = tuple(ActionEntry(e.path, _frozen_data(self._gate(e.spec))) for e in entries)
        return gated, tuple(ids)

    # --- card lists, pop-ups and for_each -------------------------------------------------

    def cards(
        self,
        items: Sequence[tuple[Any, str, Provenance | None]],
        depth: int,
        chain: tuple[str, ...],
        in_conditional: bool = False,
    ) -> tuple[CardNode, ...]:
        """Build a list of cards. A valid pop-up card is collected into the pop-up list and is
        not a card of the list; paths keep the position the config gave. A pop-up directly under
        a conditional is not collected (its condition would be lost): it is a placeholder."""
        out: list[CardNode] = []
        for config, path, provenance in items:
            if in_conditional and _is_popup(config):
                built = self.card(config, path, provenance, depth, chain)
                out.append(dataclasses.replace(
                    built, card_class=CardClass.PLACEHOLDER, reason=REASON_POPUP_IN_CONDITIONAL
                ))
            elif _is_popup(config) and depth < _MAX_DEPTH:
                node = self._popup(config, path, depth, chain)
                if node is None:
                    continue
                out.append(node)
            else:
                out.append(self.card(config, path, provenance, depth, chain))
        return tuple(out)

    def _popup(
        self, cfg: Mapping[str, Any], path: str, depth: int, chain: tuple[str, ...]
    ) -> CardNode | None:
        """Collect a pop-up; returns a placeholder node instead when it cannot be one."""
        probe = classify_card(cfg)
        if probe.card_class is CardClass.PLACEHOLDER:
            return self.card(cfg, path, None, depth, chain)
        raw = cfg.get("hash")
        popup_hash = raw if isinstance(raw, str) else ""
        if len(popup_hash) < 2 or not popup_hash.startswith("#"):
            reason = REASON_BAD_POPUP_HASH
        elif popup_hash in self.seen_hashes:
            reason = REASON_DUPLICATE_POPUP
        else:
            reason = ""
        if reason:
            node = self.card(cfg, path, None, depth, chain)
            return dataclasses.replace(node, card_class=CardClass.PLACEHOLDER, reason=reason)
        self.seen_hashes.append(popup_hash)
        slot = len(self.popup_slots)
        self.popup_slots.append(None)
        header_cfg = {k: v for k, v in cfg.items() if k != "cards"}
        header = self.card(header_cfg, f"{path}.header", None, depth + 1, chain)
        raw_cards = cfg.get("cards")
        items = (
            [(c, f"{path}.cards[{i}]", None) for i, c in enumerate(raw_cards)]
            if isinstance(raw_cards, list) else []
        )
        name = header.fields.get("name")
        self.popup_slots[slot] = PopupDef(
            hash=popup_hash,
            name=name if isinstance(name, str) else None,
            header=header,
            cards=self.cards(items, depth + 1, chain),
            card_class=CardClass.NATIVE,
            path=path,
        )
        return None

    def _for_each(
        self,
        cfg: Mapping[str, Any],
        path: str,
        provenance: Provenance,
        depth: int,
        chain: tuple[str, ...],
    ) -> _ForEachOutcome:
        """Expand a `for_each` decluttering card; every card is expanded for nested templates,
        built (so validated against its schema) and fails alone."""
        spec = cfg.get("for_each")
        template_name = cfg.get("template")
        try:
            if not isinstance(spec, Mapping):
                raise ExpansionError("for_each must be a map")
            if not isinstance(template_name, str) or not template_name:
                raise ExpansionError("decluttering card has no template name")
            if template_name in chain:
                raise ExpansionError(f'template "{template_name}" references itself')
            template = find_template(template_name, self.dashboard)
            if template is None:
                raise ExpansionError(f'template "{template_name}" was not found')
            if thing_type(template) is None:
                raise ExpansionError(
                    f'template "{template_name}" must define exactly one of card, row, element'
                )
            variables = cfg.get("variables")
            if _truthy(variables) and not isinstance(variables, list):
                raise ExpansionError("variables must be a list of single-key maps")
            if spec.get("debug") is True:
                return _ForEachOutcome(CardClass.PLACEHOLDER, REASON_FOR_EACH_DEBUG)
            expansion = expand_for_each(
                spec, template, self.registries, self.states,
                variables if _truthy(variables) else None,
            )
        except ExpansionError as exc:
            return _ForEachOutcome(CardClass.PLACEHOLDER, exc.reason)
        except RecursionError:
            return _ForEachOutcome(CardClass.PLACEHOLDER, REASON_TOO_DEEP)

        inner = (*chain, template_name)
        built: dict[int, CardNode] = {}
        for index, item in enumerate(expansion.cards):
            built[id(item)] = self._for_each_card(item, f"{path}.cards[{index}]", provenance,
                                                  depth, inner)
        layout = spec.get("layout")
        columns = spec.get("columns")
        message = spec.get("empty_message")
        for key, value in (("layout", layout), ("columns", columns), ("empty_message", message)):
            if value is not None and not _for_each_option_ok(key, value):
                self.side.append(f"{path}.for_each.{key}")
        option_columns = columns if _for_each_option_ok("columns", columns) else None
        node = ForEachNode(
            groups=tuple(
                ForEachGroupNode(g.label, tuple(built[id(c)] for c in g.cards))
                for g in expansion.groups
            ),
            layout="grid" if layout == "grid" else "stack",
            columns=option_columns or DEFAULT_FOR_EACH_COLUMNS,
            grouped=spec.get("group_by") == "area",
            empty_message=message if isinstance(message, str) and message else None,
        )
        return _ForEachOutcome(
            CardClass.NATIVE,
            "; ".join(expansion.notes),
            tuple(built[id(c)] for c in expansion.cards),
            node,
            tuple(c.entity_id for c in expansion.cards),
        )

    def _for_each_card(
        self,
        item: ForEachCard,
        path: str,
        provenance: Provenance,
        depth: int,
        chain: tuple[str, ...],
    ) -> CardNode:
        result = expand_card(self.dashboard, item.config, path, chain)
        for error in result.errors:
            self.expansion_reasons.setdefault(
                error.path, f"decluttering expansion failed: {reason_code(error.reason)}"
            )
        return self.card(result.config, path, provenance, depth + 1, chain)

    # --- nodes -----------------------------------------------------------------------------

    def card(
        self,
        config: Any,
        path: str,
        provenance: Provenance | None,
        depth: int = 0,
        chain: tuple[str, ...] = (),
    ) -> CardNode:
        cfg: Mapping[str, Any] = config if isinstance(config, Mapping) else {}
        card_type = cfg.get("type")
        classification = classify_card(cfg, self.expansion_reasons.get(path))
        validation = classification.validation
        self.side.extend(f"{path}.{p}" for p in validation.unknown_key_paths)
        fields = dict(validation.fields)
        type_name = card_type if isinstance(card_type, str) else ""
        card_class, reason = classification.card_class, classification.reason

        refs: EntityRefs = extract_entities(
            type_name, cfg if type_name == DECLUTTERING_TYPE else fields
        )
        self.side.extend(f"{path}.{p}" for p in refs.unsupported)
        if refs.placeholder_reason and card_class is not CardClass.PLACEHOLDER:
            card_class, reason = CardClass.PLACEHOLDER, refs.placeholder_reason

        grid_override: GridOptions | None = None
        for_each_node: ForEachNode | None = None
        auto_template: Mapping[str, Any] | None = None
        prebuilt: tuple[CardNode, ...] | None = None
        candidate_sets = tuple(
            dataclasses.replace(c, selector=_freeze(c.selector)) for c in refs.candidate_sets
        )
        if type_name == DECLUTTERING_TYPE:
            template = cfg.get("template")
            provenance = Provenance(
                template if isinstance(template, str) else None, path,
                for_each=bool(cfg.get("for_each")),
            )
            if _truthy(cfg.get("for_each")) and not _truthy(cfg.get("repeat")):
                grid_override = GridOptions(columns=FOR_EACH_GRID_COLUMNS, min_columns=1)
                if depth >= _MAX_DEPTH:
                    card_class, reason = CardClass.PLACEHOLDER, REASON_TOO_DEEP
                else:
                    outcome = self._for_each(cfg, path, provenance, depth, chain)
                    card_class, reason = outcome.card_class, outcome.reason
                    prebuilt, for_each_node = outcome.children, outcome.node
                    if outcome.matched is not None:
                        candidate_sets = tuple(
                            dataclasses.replace(c, matched=outcome.matched)
                            if c.source == "for_each" else c
                            for c in candidate_sets
                        )

        child_configs: list[tuple[Any, str, Provenance | None]] = []
        if type_name in _STACKS or type_name == "conditional":
            raw_cards = fields.pop("cards", None)
            raw_card = fields.pop("card", None)
            if isinstance(raw_cards, list):
                child_configs = [
                    (c, f"{path}.cards[{i}]", provenance) for i, c in enumerate(raw_cards)
                ]
            elif isinstance(raw_card, Mapping):
                child_configs = [(raw_card, f"{path}.card", provenance)]
        elif type_name == "custom:auto-entities":
            template_card = fields.pop("card", None)
            if card_class is not CardClass.PLACEHOLDER:
                auto_template = _freeze(
                    _without_codes(auto_entities.template_fields(template_card))
                )
                evaluated = fields if template_card is None else {**fields, "card": template_card}
                result = auto_entities.evaluate(evaluated, self.registries, self.states)
                candidate_sets = tuple(
                    dataclasses.replace(c, matched=result.candidate_ids)
                    if c.source == auto_entities.SOURCE else c
                    for c in candidate_sets
                )
                if result.card_class is CardClass.PLACEHOLDER:
                    card_class, reason = CardClass.PLACEHOLDER, result.reason
                elif result.card is not None:
                    child_configs = [(
                        result.card, f"{path}.card",
                        Provenance(wrapper_path=path, auto_entities=True),
                    )]
        if child_configs and depth >= _MAX_DEPTH:
            child_configs = []
            card_class, reason = CardClass.PLACEHOLDER, REASON_TOO_DEEP
        if prebuilt is not None:
            children = prebuilt
        else:
            children = self.cards(
                child_configs, depth + 1, chain, in_conditional=type_name == "conditional"
            )

        actions, action_ids = self._actions(type_name, fields) if type_name else ((), ())
        fields = _without_codes(fields)  # whatever refusal fired, a code never reaches a file
        visibility = fields.get("visibility", ())
        return CardNode(
            path=path,
            type=type_name,
            grid_options=(
                grid_override if grid_override is not None
                else _grid_options(fields, path, self.side)
            ),
            fields=_freeze(fields),
            children=children,
            entity_refs=tuple(dict.fromkeys((*refs.ids, *action_ids))),
            candidate_sets=candidate_sets,
            actions=actions,
            visibility=_freeze(visibility) if isinstance(visibility, list) else (),
            disabled=fields.get("disabled") is True,
            card_class=card_class,
            reason=reason,
            provenance=provenance,
            for_each=for_each_node,
            auto_template=auto_template,
        )

    def badge(self, badge: Any, path: str) -> CardNode:
        is_map = isinstance(badge, Mapping)
        cfg: Mapping[str, Any] = badge if is_map else {"entity": badge}
        badge_type = cfg.get("type", "entity")
        type_name = badge_type if isinstance(badge_type, str) else ""
        refs = extract_view_badges([badge], "badges")
        self.side.extend(f"{path}.{p}" for p in refs.unsupported)
        entries, action_ids = self._actions("heading", {"badges": [dict(cfg) if is_map else badge]})
        self._unknown(cfg, frozenset(BADGE_SCHEMA), path)
        validation = validate_badge(cfg)
        self.side.extend(f"{path}.{p}" for p in validation.unknown_key_paths)
        fields = {k: v for k, v in validation.fields.items() if k != "visibility"}
        visibility: tuple[Any, ...] = ()
        vis = cfg.get("visibility")
        if isinstance(vis, list):
            visibility, unknown = clean_visibility(vis, f"{path}.visibility")
            self.side.extend(unknown)
        elif vis is not None:
            self.side.append(f"{path}.visibility")
        native = type_name == "entity" and not validation.errors
        if type_name != "entity":
            reason = REASON_BAD_BADGE
        elif validation.errors:
            reason = f"invalid badge field: {validation.errors[0]}"
        else:
            reason = ""
        return CardNode(
            path=path,
            type=type_name,
            grid_options=GridOptions(),
            fields=_freeze(_without_codes(fields)),
            children=(),
            entity_refs=tuple(dict.fromkeys((*refs.ids, *action_ids))),
            candidate_sets=(),
            actions=entries,
            visibility=visibility,
            disabled=False,
            card_class=CardClass.NATIVE if native else CardClass.PLACEHOLDER,
            reason=reason,
        )

    # --- views -----------------------------------------------------------------------------

    def _number(self, cfg: Mapping[str, Any], key: str, default: int, path: str) -> int:
        value = cfg.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= MAX_SPAN:
            self.side.append(f"{path}.{key}")
            return default
        return value

    def _text(self, cfg: Mapping[str, Any], key: str, path: str) -> str | None:
        value = cfg.get(key)
        if value is None:
            return None
        if isinstance(value, str):
            return value
        self.side.append(f"{path}.{key}")
        return None

    def _unknown(self, cfg: Mapping[Any, Any], known: frozenset[str], path: str) -> None:
        self.side.extend(f"{path}.{k}" for k in cfg if not isinstance(k, str) or k not in known)

    def section(self, raw: Any, path: str) -> Section | None:
        if not isinstance(raw, Mapping):
            self.side.append(path)
            return None
        self._unknown(raw, _SECTION_KEYS, path)
        section_type = self._text(raw, "type", path) or "grid"
        vis = raw.get("visibility")
        visibility: tuple[Any, ...] = ()
        refs = EntityRefs()
        if isinstance(vis, list):
            visibility, unknown = clean_visibility(vis, f"{path}.visibility")
            self.side.extend(unknown)
            refs = extract_visibility(vis, None, "visibility")
            self.side.extend(f"{path}.{p}" for p in refs.unsupported)
        elif vis is not None:
            self.side.append(f"{path}.visibility")
        cards = raw.get("cards", [])
        if not isinstance(cards, list):
            self.side.append(f"{path}.cards")
            cards = []
        disabled = raw.get("disabled")
        if disabled is not None and not isinstance(disabled, bool):
            self.side.append(f"{path}.disabled")
        return Section(
            path=path,
            type=section_type,
            column_span=self._number(raw, "column_span", DEFAULT_COLUMN_SPAN, path),
            row_span=self._number(raw, "row_span", DEFAULT_ROW_SPAN, path),
            visibility=visibility,
            disabled=disabled is True,
            cards=self.cards([(c, f"{path}.cards[{i}]", None) for i, c in enumerate(cards)], 0, ()),
            entity_refs=refs.ids,
        )

    def header(self, raw: Any, path: str) -> Header | None:
        if raw is None:
            return None
        if not isinstance(raw, Mapping):
            self.side.append(path)
            return None
        self._unknown(raw, _HEADER_KEYS, path)
        card = raw.get("card")
        return Header(
            layout=self._text(raw, "layout", path),
            badges_position=self._text(raw, "badges_position", path) or DEFAULT_BADGES_POSITION,
            card=self.card(card, f"{path}.card", None) if isinstance(card, Mapping) else None,
        )

    def view(self, raw: Mapping[str, Any], index: int) -> View:
        path = f"views[{index}]"
        self._unknown(raw, _VIEW_KEYS, path)
        url_path = raw.get("path")
        dense = raw.get("dense_section_placement")
        if dense is not None and not isinstance(dense, bool):
            self.side.append(f"{path}.dense_section_placement")
        badges = raw.get("badges", [])
        if not isinstance(badges, list):
            self.side.append(f"{path}.badges")
            badges = []
        sections = raw.get("sections", [])
        if not isinstance(sections, list):
            self.side.append(f"{path}.sections")
            sections = []
        self.side.extend(f"{path}.{k}" for k in _UNREAD_VIEW_KEYS if k in raw)
        if "cards" in raw:
            self.side.append(f"{path}.cards")
        built = [self.section(s, f"{path}.sections[{i}]") for i, s in enumerate(sections)]
        return View(
            path=url_path if isinstance(url_path, str) and url_path else str(index),
            node_path=path,
            type=self._text(raw, "type", path) or "masonry",
            max_columns=self._number(raw, "max_columns", DEFAULT_MAX_COLUMNS, path),
            dense_section_placement=dense is True,
            theme=self._text(raw, "theme", path),
            badges=tuple(self.badge(b, f"{path}.badges[{i}]") for i, b in enumerate(badges)),
            header=self.header(raw.get("header"), f"{path}.header"),
            sections=tuple(s for s in built if s is not None),
        )


def home_path(path: str, view_paths: Collection[str]) -> bool:
    """True when a navigate to `path` opens the home view: a home link (`room.home_link`) that
    is not a view of this dashboard, whose paths are `view_paths`."""
    dashboard, _, view = path[1:].partition("/")
    return home_link(path) and not (dashboard == DEFAULT_DASHBOARD and view in view_paths)


def _view_paths(views: Sequence[Any]) -> frozenset[str]:
    out: set[str] = set()
    for index, raw in enumerate(views):
        if isinstance(raw, Mapping):
            path = raw.get("path")
            out.add(path if isinstance(path, str) and path else str(index))
    return frozenset(out)


def _popup_targets(nodes: Iterator[CardNode]) -> set[str]:
    """The hashes that kept navigate actions of `nodes` name."""
    found: set[str] = set()
    for node in nodes:
        for entry in node.actions:
            target = entry.spec.navigation_path
            if entry.spec.kind == "navigate" and target is not None and target.startswith("#"):
                found.add(target)
    return found


def _drop_unreachable(views: Sequence[View], popups: Sequence[PopupDef]) -> tuple[PopupDef, ...]:
    """Mark a pop-up DROPPED unless a kept navigate in a view or in a reachable pop-up names its
    hash (a fixed point). Dropped pop-ups keep their nodes for the coverage report."""
    reachable = _popup_targets(_view_nodes(views))
    while True:
        grown = set(reachable)
        for popup in popups:
            if popup.hash in reachable:
                nodes = (n for c in (popup.header, *popup.cards) for n in iter_nodes(c))
                grown |= _popup_targets(nodes)
        if grown == reachable:
            break
        reachable = grown
    return tuple(
        p if p.hash in reachable
        else dataclasses.replace(p, card_class=CardClass.DROPPED, reason=REASON_UNREACHABLE)
        for p in popups
    )


def _build(
    expanded_config: Mapping[str, Any],
    registries: Registries,
    states: Mapping[str, EntityState],
    policy_inputs: PolicyInputs,
    popup_hashes: frozenset[str],
) -> tuple[_Builder, list[View]]:
    raw_views = expanded_config.get("views")
    views = raw_views if isinstance(raw_views, list) else []
    builder = _Builder(
        registries, states, policy_inputs, _view_paths(views), expanded_config, popup_hashes
    )
    if raw_views is not None and not isinstance(raw_views, list):
        builder.side.append("views")
    built: list[View] = []
    for index, raw in enumerate(views):
        if isinstance(raw, Mapping):
            built.append(builder.view(raw, index))
        else:
            builder.side.append(f"views[{index}]")
    return builder, built


def build_model(
    expanded_config: Mapping[str, Any],
    registries: Registries,
    states: Mapping[str, EntityState],
    policy_inputs: PolicyInputs,
) -> Dashboard:
    """Build the immutable model from an expanded dashboard config. Never raises on content.

    A navigate to a pop-up needs the pop-up hashes, which the walk finds, so the walk runs a
    second time when it found any."""
    builder, built = _build(expanded_config, registries, states, policy_inputs, frozenset())
    if builder.seen_hashes:
        builder, built = _build(
            expanded_config, registries, states, policy_inputs, frozenset(builder.seen_hashes)
        )
    popups = tuple(p for p in builder.popup_slots if p is not None)
    return Dashboard(
        tuple(built), _drop_unreachable(built, popups), tuple(dict.fromkeys(builder.side))
    )
