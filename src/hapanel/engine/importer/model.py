"""The intermediate model: frozen dataclasses and the view, section and card walk (PLAN.md 5.3).

`build_model(expanded_config, registries, states, policy_inputs)` turns a decluttering-expanded
dashboard config into a `Dashboard`. Nothing in the model is mutable and nothing in it holds a
value of an unknown key: `CardNode.fields` holds the schema-validated known fields only, and the
`side_table` holds key paths (never values) of keys the model did not read, so a new frontend
option cannot change behaviour silently and no value reaches a report.

Defaults (frontend 20261125.5, read through the cards review): a view's `max_columns` is 4
(views/const.ts DEFAULT_MAX_COLUMNS) and a section's `column_span` and `row_span` are 1
(data/lovelace/config/section.ts:6, 15-33). The view `type` defaults to `masonry` and a section's
to `grid`. The header's `badges_position` default of `bottom` is UNVERIFIED (view.ts:37-42, 58-85
were not re-read here). The legacy `layout_options` keys are migrated to `grid_options` keys as
common/compute-card-grid-size.ts:11-28 does; where both name a key, `grid_options` wins
(UNVERIFIED: the precedence is read from the cards review, not from the source).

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

Navigate (this slice): a `navigation_path` equal to a view path of this dashboard, with at most one
leading "/", is kept; a path starting with "#" is refused as "pop-up navigate unresolved"
(model-foreach-popups replaces that rule); any other navigate is refused. A bubble-card pop-up
card is a plain CardNode here and `Dashboard.popups` is empty.

`custom:auto-entities` cards are evaluated with `auto_entities.evaluate`; the generated card is
validated like any other card and becomes the node's single child. The node keeps its CandidateSet.
Missing entities are tolerated: a reference to an entity that is not in `states` is kept. Key
paths the entity extractor could not use are added to the side table too.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator, Mapping, Sequence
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
from hapanel.engine.importer.cards import CardClass, classify_card
from hapanel.engine.importer.entities import (
    CandidateSet,
    EntityRefs,
    extract_entities,
    extract_view_badges,
    extract_visibility,
)

DEFAULT_MAX_COLUMNS = 4
DEFAULT_COLUMN_SPAN = 1
DEFAULT_ROW_SPAN = 1
DEFAULT_BADGES_POSITION = "bottom"
REASON_POPUP_NAVIGATE = "pop-up navigate unresolved"
REASON_NAVIGATE_UNKNOWN = "navigate target is not a view of this dashboard"
REASON_DENIED = "denied by action policy"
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
_SECTION_KEYS = frozenset({"type", "column_span", "row_span", "visibility", "disabled", "cards"})
_HEADER_KEYS = frozenset({"layout", "badges_position", "card"})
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
    popups: tuple[Any, ...] = ()  # filled by model-foreach-popups
    side_table: tuple[str, ...] = field(default=())  # key paths only, never values

    def live_nodes(self) -> Iterator[CardNode]:
        """Every card node that may be subscribed, templated or allowlisted."""
        for view in self.views:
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


def _grid_options(fields: Mapping[str, Any]) -> GridOptions:
    merged: dict[str, Any] = {}
    layout = fields.get("layout_options")
    if isinstance(layout, Mapping):
        for old, new in _LAYOUT_TO_GRID.items():
            if old in layout:
                merged[new] = layout[old]
    grid = fields.get("grid_options")
    if isinstance(grid, Mapping):
        merged.update({k: v for k, v in grid.items() if k in _LAYOUT_TO_GRID.values()})
    return GridOptions(**merged)


def _valid_id(raw: str) -> str | None:
    try:
        (entity_id,) = validate_entity_ids([raw])
    except ValueError:
        return None
    return entity_id


def _refuse(spec: ActionSpec, reason: str) -> ActionSpec:
    return dataclasses.replace(spec, kind="refused", reason=reason, gate_classes=())


class _Builder:
    def __init__(
        self,
        registries: Registries,
        states: Mapping[str, EntityState],
        inputs: PolicyInputs,
        view_paths: frozenset[str],
    ) -> None:
        self.registries = registries
        self.states = states
        self.inputs = inputs
        self.view_paths = view_paths
        self.side: list[str] = []

    # --- actions ---------------------------------------------------------------------------

    def _gate(self, spec: ActionSpec) -> ActionSpec:
        if spec.kind == "navigate":
            path = spec.navigation_path or ""
            if path.startswith("#"):
                return _refuse(spec, REASON_POPUP_NAVIGATE)
            if path.removeprefix("/") not in self.view_paths:
                return _refuse(spec, REASON_NAVIGATE_UNKNOWN)
            return spec
        if spec.kind not in ("toggle", "perform_action"):
            return spec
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
        gated = tuple(ActionEntry(e.path, self._gate(e.spec)) for e in entries)
        return gated, tuple(ids)

    # --- nodes -----------------------------------------------------------------------------

    def card(
        self, config: Any, path: str, provenance: Provenance | None, depth: int = 0
    ) -> CardNode:
        cfg: Mapping[str, Any] = config if isinstance(config, Mapping) else {}
        card_type = cfg.get("type")
        classification = classify_card(cfg)
        validation = classification.validation
        self.side.extend(f"{path}.{p}" for p in validation.unknown_key_paths)
        fields = dict(validation.fields)
        type_name = card_type if isinstance(card_type, str) else ""
        card_class, reason = classification.card_class, classification.reason

        refs: EntityRefs = extract_entities(
            type_name, cfg if type_name == "custom:decluttering-card" else fields
        )
        self.side.extend(f"{path}.{p}" for p in refs.unsupported)
        if refs.placeholder_reason and card_class is not CardClass.PLACEHOLDER:
            card_class, reason = CardClass.PLACEHOLDER, refs.placeholder_reason

        if type_name == "custom:decluttering-card":
            template = cfg.get("template")
            provenance = Provenance(
                template if isinstance(template, str) else None, path,
                for_each=bool(cfg.get("for_each")),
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
                evaluated = fields if template_card is None else {**fields, "card": template_card}
                result = auto_entities.evaluate(evaluated, self.registries, self.states)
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
        children = tuple(self.card(c, p, prov, depth + 1) for c, p, prov in child_configs)

        actions, action_ids = self._actions(type_name, fields) if type_name else ((), ())
        visibility = fields.get("visibility", ())
        return CardNode(
            path=path,
            type=type_name,
            grid_options=_grid_options(fields),
            fields=_freeze(fields),
            children=children,
            entity_refs=tuple(dict.fromkeys((*refs.ids, *action_ids))),
            candidate_sets=refs.candidate_sets,
            actions=actions,
            visibility=_freeze(visibility) if isinstance(visibility, list) else (),
            disabled=fields.get("disabled") is True,
            card_class=card_class,
            reason=reason,
            provenance=provenance,
        )

    def badge(self, badge: Any, path: str) -> CardNode:
        is_map = isinstance(badge, Mapping)
        cfg: Mapping[str, Any] = badge if is_map else {"entity": badge}
        badge_type = cfg.get("type", "entity")
        type_name = badge_type if isinstance(badge_type, str) else ""
        refs = extract_view_badges([badge], "badges")
        self.side.extend(f"{path}.{p}" for p in refs.unsupported)
        entries, action_ids = self._actions("heading", {"badges": [dict(cfg) if is_map else badge]})
        native = type_name == "entity"
        return CardNode(
            path=path,
            type=type_name,
            grid_options=GridOptions(),
            fields=_freeze({k: v for k, v in cfg.items() if k in ("type", "entity")}),
            children=(),
            entity_refs=tuple(dict.fromkeys((*refs.ids, *action_ids))),
            candidate_sets=(),
            actions=entries,
            visibility=(),
            disabled=False,
            card_class=CardClass.NATIVE if native else CardClass.PLACEHOLDER,
            reason="" if native else REASON_BAD_BADGE,
        )

    # --- views -----------------------------------------------------------------------------

    def _number(self, cfg: Mapping[str, Any], key: str, default: int, path: str) -> int:
        value = cfg.get(key, default)
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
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
            visibility = _freeze(vis)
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
            cards=tuple(self.card(c, f"{path}.cards[{i}]", None) for i, c in enumerate(cards)),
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


def _view_paths(views: Sequence[Any]) -> frozenset[str]:
    out: set[str] = set()
    for index, raw in enumerate(views):
        if isinstance(raw, Mapping):
            path = raw.get("path")
            out.add(path if isinstance(path, str) and path else str(index))
    return frozenset(out)


def build_model(
    expanded_config: Mapping[str, Any],
    registries: Registries,
    states: Mapping[str, EntityState],
    policy_inputs: PolicyInputs,
) -> Dashboard:
    """Build the immutable model from an expanded dashboard config. Never raises on content."""
    raw_views = expanded_config.get("views")
    views = raw_views if isinstance(raw_views, list) else []
    builder = _Builder(registries, states, policy_inputs, _view_paths(views))
    if raw_views is not None and not isinstance(raw_views, list):
        builder.side.append("views")
    built: list[View] = []
    for index, raw in enumerate(views):
        if isinstance(raw, Mapping):
            built.append(builder.view(raw, index))
        else:
            builder.side.append(f"views[{index}]")
    return Dashboard(tuple(built), (), tuple(dict.fromkeys(builder.side)))
