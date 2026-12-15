"""Entities card rows (GUI-DESIGN.md M3.4 part 2, pure engine).

`build_rows` turns the `entities` list of an entities card into `ItemView`s, one per drawn row, in
order, at most `MAX_ITEMS` elements considered. Row kinds (the `ItemView.kind` field):

- "entity": an entity id or a map with `entity` (and `name`, `icon`), drawn as `items.entity_item`
  does (name, state text, icon, D40 colours). A domain in `TOGGLE_DOMAINS` is drawn with an on/off
  control instead: kind "toggle", with `active` set from the state (inert, read only). Every other
  domain stays text only. The toggle domain list follows the frontend's DOMAINS_TOGGLE from memory;
  it was not checked against the pinned frontend (UNVERIFIED).
- "attribute": `type: attribute` with `entity` and `attribute`; name plus the attribute value
  between `prefix` and `suffix`, or a dash when the attribute is missing or not a scalar.
- "divider": `type: divider`, no text. "section": `type: section` with an optional `label`.
- `type: conditional`: `conditions` go through `visibility.evaluate` with host None (a state
  condition on no host reads unknown; a condition that cannot be evaluated keeps the row), then
  the inner `row` is built, recursing up to `MAX_DEPTH` conditional rows. A false condition gives
  no row. A missing or malformed `row`, or one past the bound, gives an unsupported row.
- Any other `type` (buttons, button, call-service, perform-action, weblink, cast, text, custom
  rows) and any malformed element give one inert row of kind "unsupported" with the fixed text
  `UNSUPPORTED_TEXT`; no config value, name or entity reaches it. Nothing here raises.

Rows are inert: there is no action, and a toggle does not call a service.
"""

from collections.abc import Mapping
from dataclasses import replace
from typing import Final

from hapanel.engine.format import MAX_TEXT, clean_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.icons import glyph_for, icon_for
from hapanel.engine.present.items import (
    _INACTIVE,
    MAX_ITEMS,
    MAX_NAME,
    ItemView,
    _attribute_text,
    entity_item,
    entity_name,
)
from hapanel.engine.theme import ThemeTokens, card_style
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext, evaluate

KIND_TOGGLE: Final = "toggle"
KIND_ATTRIBUTE: Final = "attribute"
KIND_DIVIDER: Final = "divider"
KIND_SECTION: Final = "section"
KIND_UNSUPPORTED: Final = "unsupported"
UNSUPPORTED_TEXT: Final = "Not supported"
MISSING_ATTRIBUTE: Final = "-"
MAX_DEPTH: Final = 4
# UNVERIFIED: the frontend's DOMAINS_TOGGLE, written from memory.
TOGGLE_DOMAINS: Final = frozenset(
    {"automation", "fan", "group", "humidifier", "input_boolean", "light", "switch"}
)


def _unsupported(tokens: ThemeTokens) -> ItemView:
    return ItemView(
        kind=KIND_UNSUPPORTED,
        name=UNSUPPORTED_TEXT,
        state_text="",
        icon="",
        icon_glyph="",
        icon_color=tokens.disabled_text,
        name_color=tokens.disabled_text,
        state_color=tokens.disabled_text,
        active=False,
    )


def _plain(kind: str, name: str, tokens: ThemeTokens) -> ItemView:
    return ItemView(
        kind=kind,
        name=name,
        state_text="",
        icon="",
        icon_glyph="",
        icon_color=tokens.state_icon,
        name_color=tokens.primary_text if kind == KIND_SECTION else tokens.secondary_text,
        state_color=tokens.secondary_text,
        active=False,
    )


def _text(config: Mapping[str, object], key: str, limit: int) -> str:
    value = config.get(key)
    return clean_text(value.strip(), limit) if isinstance(value, str) else ""


def _entity_id(config: object) -> str:
    entity = config if isinstance(config, str) else None
    if isinstance(config, Mapping):
        entity = config.get("entity")
    return entity if isinstance(entity, str) else ""


def _attribute_row(
    config: Mapping[str, object],
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    codepoints: Mapping[str, int] | None,
) -> ItemView:
    entity_id = _entity_id(config)
    attribute = config.get("attribute")
    state = store.get(entity_id) if entity_id else None
    value = None
    if state is not None and isinstance(attribute, str):
        value = _attribute_text(state.attributes.get(attribute))
    if value is None:
        text = MISSING_ATTRIBUTE
    else:
        prefix = config.get("prefix")
        suffix = config.get("suffix")
        text = clean_text(
            f"{prefix if isinstance(prefix, str) else ''}{value}"
            f"{suffix if isinstance(suffix, str) else ''}",
            MAX_TEXT,
        )
    style = card_style(state if state is not None else "unavailable", tokens)
    configured = config.get("icon")
    icon = icon_for(
        configured if isinstance(configured, str) else None,
        state,
        registries.entities.get(entity_id),
        entity_id,
    )
    return ItemView(
        kind=KIND_ATTRIBUTE,
        name=entity_name(config.get("name"), state, entity_id),
        state_text=text,
        icon=icon,
        icon_glyph=glyph_for(icon, codepoints or {}),
        icon_color=style.icon,
        name_color=style.name_text,
        state_color=style.state_text,
        active=state is not None and state.state not in _INACTIVE,
    )


def _entity_row(
    config: object,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None,
    codepoints: Mapping[str, int] | None,
) -> ItemView:
    item = entity_item(config, store, registries, tokens, translations, codepoints)
    domain = _entity_id(config).partition(".")[0]
    if domain in TOGGLE_DOMAINS and "." in _entity_id(config):
        return replace(item, kind=KIND_TOGGLE)
    return item


def _row(
    config: object,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    ctx: EvalContext,
    translations: Translations | None,
    codepoints: Mapping[str, int] | None,
    depth: int,
) -> ItemView | None:
    if isinstance(config, str):
        return _entity_row(config, store, registries, tokens, translations, codepoints)
    if not isinstance(config, Mapping):
        return _unsupported(tokens)
    kind = config.get("type")
    if kind is None:
        if isinstance(config.get("entity"), str):
            return _entity_row(config, store, registries, tokens, translations, codepoints)
        return _unsupported(tokens)
    if kind == "entity":
        if isinstance(config.get("entity"), str):
            return _entity_row(config, store, registries, tokens, translations, codepoints)
        return _unsupported(tokens)
    if kind == "attribute":
        if isinstance(config.get("entity"), str):
            return _attribute_row(config, store, registries, tokens, codepoints)
        return _unsupported(tokens)
    if kind == "divider":
        return _plain(KIND_DIVIDER, "", tokens)
    if kind == "section":
        return _plain(KIND_SECTION, _text(config, "label", MAX_NAME), tokens)
    if kind == "conditional":
        if not evaluate(config.get("conditions"), None, store, ctx):
            return None
        if depth >= MAX_DEPTH or not isinstance(config.get("row"), Mapping | str):
            return _unsupported(tokens)
        return _row(
            config["row"], store, registries, tokens, ctx, translations, codepoints, depth + 1
        )
    return _unsupported(tokens)


def build_rows(
    entities: object,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    ctx: EvalContext,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
) -> tuple[ItemView, ...]:
    """The rows of an entities card, in order; a non-list gives no rows. Never raises."""
    if not isinstance(entities, list | tuple):
        return ()
    rows: list[ItemView] = []
    for config in entities[:MAX_ITEMS]:
        row = _row(config, store, registries, tokens, ctx, translations, codepoints, 0)
        if row is not None:
            rows.append(row)
    return tuple(rows)


__all__ = ["MAX_DEPTH", "TOGGLE_DOMAINS", "UNSUPPORTED_TEXT", "build_rows"]
