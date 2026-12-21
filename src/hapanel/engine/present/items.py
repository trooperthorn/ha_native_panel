"""The shared entity item view and its text (GUI-DESIGN.md M3.4 part 2, pure engine).

`ItemView` is what any entity-backed item draws: a name, a state line, an icon (the resolved
"mdi:" name and its glyph) and three colours, as plain strings, plus one `active` flag. An empty
string means the field is not drawn. `kind` is a fixed word; "entity" is the only one here.
`entity_item` builds it from an entity id or a map with `entity`, `name`, `icon` and
`state_content`, reusing the tile's rules: `format.state_text`, `icons.icon_for`,
`icons.glyph_for` and `theme.card_style` (D40: off and unavailable use disabled-text-color and
state-icon-color, never red). A missing entity reads "Unavailable" with the unavailable colours.
`entity_name` is the name rule the tile uses too: configured name, else `friendly_name`, else the
entity id, cleaned and capped.

`state_content_text` joins the `state`, `name` and scalar attribute keys of a `state_content`
(a string or a list) with a middle dot. A key it cannot format (`last_changed`, `last_updated`,
a map or list attribute) is skipped and its fixed kind is logged once, never its value; a key
whose attribute is absent or empty is skipped quietly. Booleans read "On" and "Off" (UNVERIFIED
against the frontend, which translates attributes). An empty result falls back to the state text.

`visible_items` drops each item whose own `visibility` is false (`visibility.evaluate`, host =
the item's entity). The count is bounded by `MAX_ITEMS`.
"""

import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from hapanel.engine.format import MAX_TEXT, clean_text, state_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.icons import glyph_for, icon_for
from hapanel.engine.present.controls import ControlView
from hapanel.engine.theme import ThemeTokens, card_style
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext, evaluate

log = logging.getLogger(__name__)

KIND_ENTITY: Final = "entity"
MAX_NAME: Final = 64
MAX_ITEMS: Final = 200
MAX_CONTENT_KEYS: Final = 8
SEPARATOR: Final = " \u00b7 "
UNAVAILABLE: Final = "unavailable"
UNAVAILABLE_TEXT: Final = "Unavailable"
_INACTIVE: Final = frozenset({"off", "unavailable"})
_UNFORMATTABLE: Final = {"last_changed": "timestamp", "last_updated": "timestamp"}
_logged: set[str] = set()


@dataclass(frozen=True, slots=True)
class ItemView:
    kind: str
    name: str
    state_text: str
    icon: str  # the resolved "mdi:" name, or "" for none
    icon_glyph: str  # its one-character glyph, or "" when the table has no such name
    icon_color: str
    name_color: str
    state_color: str
    active: bool
    controls: tuple[ControlView, ...] = ()  # an entities row's own


def entity_name(configured: object, state: EntityState | None, entity_id: str) -> str:
    """The configured name, else the friendly name, else the entity id; cleaned and capped."""
    if isinstance(configured, str) and configured.strip():
        return clean_text(configured.strip(), MAX_NAME)
    friendly = state.attributes.get("friendly_name") if state is not None else None
    if isinstance(friendly, str) and friendly.strip():
        return clean_text(friendly.strip(), MAX_NAME)
    return clean_text(entity_id, MAX_NAME)


def _log_once(kind: str) -> None:
    if kind not in _logged:
        _logged.add(kind)
        log.warning("items: state_content key kind %s is not formatted; skipped", kind)


def _attribute_text(value: object) -> str | None:
    if isinstance(value, bool):
        return "On" if value else "Off"
    if isinstance(value, int):
        return clean_text(str(value), MAX_TEXT)
    if isinstance(value, float):
        return clean_text(format(value, "g"), MAX_TEXT) if math.isfinite(value) else None
    if isinstance(value, str) and value.strip():
        return clean_text(value.strip(), MAX_TEXT)
    return None


def state_content_text(
    state: EntityState,
    state_content: object,
    registries: Registries,
    translations: Translations | None = None,
    name: str | None = None,
) -> str:
    """The state line for a `state_content` string or list; the state text when nothing formats."""
    entry = registries.entities.get(state.entity_id)
    plain = state_text(state, entry, translations)
    if isinstance(state_content, str):
        keys: Sequence[object] = (state_content,)
    elif isinstance(state_content, list | tuple):
        keys = state_content[:MAX_CONTENT_KEYS]
    else:
        return plain
    parts: list[str] = []
    for key in keys:
        if not isinstance(key, str):
            _log_once("key")
            continue
        if key == "state":
            parts.append(plain)
        elif key == "name":
            parts.append(name if name is not None else entity_name(None, state, state.entity_id))
        elif key in _UNFORMATTABLE:
            _log_once(_UNFORMATTABLE[key])
        else:
            value = state.attributes.get(key)
            if isinstance(value, Mapping | list | tuple):
                _log_once("structure")
                continue
            text = _attribute_text(value)
            if text is not None:
                parts.append(text)
    return clean_text(SEPARATOR.join(parts), MAX_TEXT) if parts else plain


def _field(config: object, key: str) -> object:
    return config.get(key) if isinstance(config, Mapping) else None


def entity_item(
    config: object,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None,
    codepoints: Mapping[str, int] | None,
    *,
    show_name: bool = True,
    show_state: bool = True,
    show_icon: bool = True,
) -> ItemView:
    """The view of one entity item from an entity id or a map; a missing entity is unavailable."""
    entity = config if isinstance(config, str) else _field(config, "entity")
    entity_id = entity if isinstance(entity, str) else ""
    state = store.get(entity_id) if entity_id else None
    entry = registries.entities.get(entity_id)
    name = entity_name(_field(config, "name"), state, entity_id)
    if state is None:
        style = card_style(UNAVAILABLE, tokens)
        text = UNAVAILABLE_TEXT
    else:
        style = card_style(state, tokens)
        content = _field(config, "state_content")
        if content is None:
            text = state_text(state, entry, translations)
        else:
            text = state_content_text(state, content, registries, translations, name)
    configured = _field(config, "icon")
    icon = icon_for(configured if isinstance(configured, str) else None, state, entry, entity_id)
    return ItemView(
        kind=KIND_ENTITY,
        name=name if show_name else "",
        state_text=text if show_state else "",
        icon=icon if show_icon else "",
        icon_glyph=glyph_for(icon, codepoints or {}) if show_icon else "",
        icon_color=style.icon,
        name_color=style.name_text,
        state_color=style.state_text,
        active=state is not None and state.state not in _INACTIVE,
    )


def visible_items(
    configs: Iterable[object], store: EntityStore, ctx: EvalContext
) -> tuple[object, ...]:
    """The items whose own `visibility` holds, in order; at most `MAX_ITEMS` are considered."""
    kept: list[object] = []
    for index, config in enumerate(configs):
        if index >= MAX_ITEMS:
            break
        conditions = _field(config, "visibility")
        entity = config if isinstance(config, str) else _field(config, "entity")
        host = entity if isinstance(entity, str) else None
        if evaluate(conditions, host, store, ctx):
            kept.append(config)
    return tuple(kept)


__all__ = [
    "ItemView",
    "entity_item",
    "entity_name",
    "state_content_text",
    "visible_items",
]
