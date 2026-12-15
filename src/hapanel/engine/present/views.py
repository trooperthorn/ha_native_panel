"""Frozen per-card view models, the card tree and the card delta (GUI-DESIGN.md 1.4, 2.3, E1).

A `CardView` is everything QML needs to draw one card: its rectangle, whether it is shown and
inert, its colours and the plain text of its fields. `TileView` carries a tile (icon name, name,
state text, feature count); `PlaceholderView` carries every other card in M3.2, with a type name
taken from the registry key set (else the literal "unsupported type") and the model's fixed
reason, cleaned and capped, so no free Home Assistant text reaches the GUI through either. The
`type` of a view (and of the tree) is the component key the GUI loads: "tile" or "placeholder",
never the card's own type, so a card whose tile config is invalid loads the placeholder.
A reason can name a config word (a condition kind); the GUI draws it as Text.PlainText only.

`CardView.fields()` flattens a view to the names a delta uses: `rect`, `visible`, `interactive`,
`background`, `icon_color`, `name_color`, `state_color` and the subclass's own fields.
`diff_fields(old, new)` returns the changed names with their new values, in a fixed order.
`CardDelta(path, changes)` holds those as a tuple of (name, value) pairs so the frame stays
immutable all the way down. `CardTree` lists every card of a frame as three parallel tuples:
paths, types and parent paths (a section path for a top-level card).

The `dimmed` flag and the card-mod `text` colour of `CardStyle` are not view fields. The tile's
name and state colours are (D40): off and unavailable draw both in disabled-text-color, other
states use primary-text-color and secondary-text-color, all from the theme.
"""

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any, Final

from hapanel.engine.format import clean_text, state_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.icons import glyph_for, icon_for
from hapanel.engine.importer.cards import REGISTRY
from hapanel.engine.importer.model import CardNode
from hapanel.engine.theme import ThemeTokens, card_style
from hapanel.engine.translations import Translations

TILE_TYPE: Final = "tile"
PLACEHOLDER_TYPE: Final = "placeholder"
UNSUPPORTED_TYPE: Final = "unsupported type"
REASON_NOT_DRAWN: Final = "not drawn in this build"
UNAVAILABLE: Final = "unavailable"
MAX_NAME: Final = 64
MAX_REASON: Final = 120
_BASE_FIELDS: Final = frozenset({"path", "type"})


@dataclass(frozen=True, slots=True)
class Rect:
    x: float
    y: float
    width: float
    height: float


NO_RECT: Final = Rect(0.0, 0.0, 0.0, 0.0)


@dataclass(frozen=True, slots=True)
class ViewStyle:
    """The colours that change with an entity state; the rest comes from the theme."""

    background: str
    icon_color: str
    name_color: str
    state_color: str


@dataclass(frozen=True, slots=True)
class CardView:
    path: str
    type: str  # the component key: "tile" or "placeholder"
    rect: Rect
    visible: bool
    interactive: bool
    style: ViewStyle

    def fields(self) -> dict[str, Any]:
        """The flat field names a delta uses, with their current values."""
        out: dict[str, Any] = {}
        for item in fields(self):
            if item.name in _BASE_FIELDS:
                continue
            value = getattr(self, item.name)
            if isinstance(value, ViewStyle):
                out["background"] = value.background
                out["icon_color"] = value.icon_color
                out["name_color"] = value.name_color
                out["state_color"] = value.state_color
            else:
                out[item.name] = value
        return out


@dataclass(frozen=True, slots=True)
class TileView(CardView):
    icon: str  # the resolved "mdi:" name from icon_for, or "" for none
    icon_glyph: str  # its one-character glyph, or "" when the table has no such name
    name: str
    state_text: str
    feature_count: int  # drawn inert


@dataclass(frozen=True, slots=True)
class PlaceholderView(CardView):
    type_name: str  # a registry key or "unsupported type"
    reason: str  # the model's fixed reason, cleaned and capped


@dataclass(frozen=True, slots=True)
class CardDelta:
    path: str
    changes: tuple[tuple[str, Any], ...]  # changed field names with their new values


@dataclass(frozen=True, slots=True)
class CardTree:
    paths: tuple[str, ...]
    types: tuple[str, ...]
    parents: tuple[str, ...]


def safe_type(node_type: object) -> str:
    """The node's type if it is a registry key, else "unsupported type"."""
    return node_type if isinstance(node_type, str) and node_type in REGISTRY else UNSUPPORTED_TYPE


def diff_fields(old: CardView, new: CardView) -> tuple[tuple[str, Any], ...]:
    """The fields of `new` that differ from `old`, in the view's field order."""
    before = old.fields()
    return tuple((name, value) for name, value in new.fields().items() if before.get(name) != value)


def merge_deltas(
    first: tuple[CardDelta, ...], second: tuple[CardDelta, ...]
) -> tuple[CardDelta, ...]:
    """Deltas in order of first appearance; a later value of the same field wins."""
    merged: dict[str, dict[str, Any]] = {}
    for delta in (*first, *second):
        target = merged.setdefault(delta.path, {})
        target.update(delta.changes)
    return tuple(CardDelta(path, tuple(changes.items())) for path, changes in merged.items())


def _tile_name(node: CardNode, state: EntityState | None, entity_id: str) -> str:
    configured = node.fields.get("name")
    if isinstance(configured, str) and configured.strip():
        return clean_text(configured.strip(), MAX_NAME)
    friendly = state.attributes.get("friendly_name") if state is not None else None
    if isinstance(friendly, str) and friendly.strip():
        return clean_text(friendly.strip(), MAX_NAME)
    return clean_text(entity_id, MAX_NAME)


def tile_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store_state: EntityState | None,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
) -> TileView:
    """The view of a tile. A missing entity reads as unavailable and inert."""
    entity = node.fields.get("entity")
    entity_id = entity if isinstance(entity, str) else ""
    if store_state is None:
        style = card_style(UNAVAILABLE, tokens)
        text = "Unavailable"
    else:
        style = card_style(store_state, tokens)
        text = state_text(store_state, registries.entities.get(entity_id), translations)
    configured = node.fields.get("icon")
    icon = icon_for(
        configured if isinstance(configured, str) else None,
        store_state,
        registries.entities.get(entity_id),
        entity_id,
    )
    features = node.fields.get("features")
    return TileView(
        path=node.path,
        type=TILE_TYPE,
        rect=rect,
        visible=visible,
        interactive=style.interactive,
        style=ViewStyle(style.background, style.icon, style.name_text, style.state_text),
        icon=icon,
        icon_glyph=glyph_for(icon, codepoints or {}),
        name=_tile_name(node, store_state, entity_id),
        state_text=text,
        feature_count=len(features) if isinstance(features, list | tuple) else 0,
    )


def placeholder_view(
    node: CardNode, rect: Rect, visible: bool, tokens: ThemeTokens
) -> PlaceholderView:
    """The view of any card that is not drawn natively yet, or whose config is invalid."""
    name = safe_type(node.type)
    reason = node.reason if isinstance(node.reason, str) and node.reason else REASON_NOT_DRAWN
    return PlaceholderView(
        path=node.path,
        type=PLACEHOLDER_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(
            tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
        ),
        type_name=name,
        reason=clean_text(reason, MAX_REASON),
    )
