"""Entities card rows (GUI-DESIGN.md M3.4 part 2, pure engine).

`build_rows` turns the `entities` list of an entities card into `ItemView`s, one per drawn row, in
order, at most `MAX_ITEMS` elements considered. Row kinds (the `ItemView.kind` field):

- "entity": an entity id or a map with `entity` (and `name`, `icon`), drawn as `items.entity_item`
  does (name, state text, icon, D40 colours). A domain in `TOGGLE_DOMAINS` whose state is on, off,
  unavailable or unknown (or missing) is drawn with an on/off control instead: kind "toggle", with
  `active` true only for "on"; any other state of such a domain stays text.
  fan, valve and group rows also draw the control under their own rules (see the comment at
  `TOGGLE_DOMAINS`). Every other domain stays text only. An id that is not a valid entity id, as a
  string element or in a map, makes the element malformed. The domain list and the state rule come
  from hass_frontend 20260930.5 (older than the pinned build; not checked against the pinned one).
- "attribute": `type: attribute` with `entity` and `attribute`; name plus the attribute value
  between `prefix` and `suffix` (a dash replaces the value when the attribute is missing or not a
  scalar; prefix and suffix stay, joined by single spaces as the frontend does).
- "divider": `type: divider`, no text. "section": `type: section` with an optional `label`.
- `type: conditional`: `conditions` go through `visibility.evaluate` with host None (a state
  condition on no host reads unknown; a condition that cannot be evaluated keeps the row), then
  the inner `row` is built, recursing up to `MAX_DEPTH` conditional rows. A false condition gives
  no row. A missing or malformed `row`, or one past the bound, gives an unsupported row.
- Any other `type` (buttons, button, call-service, perform-action, weblink, cast, text, custom
  rows) and any malformed element give one inert row of kind "unsupported" with the fixed text
  `UNSUPPORTED_TEXT`; no config value, name or entity reaches it. Nothing here raises.

A row carries the controls `controls` holds for its entity (`controls.row_controls`): a toggle is
then a switch to tap, and the others are drawn in place of the state text. A tap beside them is the
row's own (`present.taps`): `names` holds the name of each element that takes one, by its place in
the list, and that place becomes the row's `index`.
"""

import logging
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from types import MappingProxyType
from typing import Final

from hapanel.engine.format import MAX_TEXT, clean_text
from hapanel.engine.ha.digest import is_entity_id
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.icons import glyph_for, icon_for
from hapanel.engine.present.controls import Control
from hapanel.engine.present.items import (
    _INACTIVE,
    MAX_ITEMS,
    MAX_NAME,
    ItemView,
    attribute_text,
    entity_item,
    entity_name,
    state_content_text,
)
from hapanel.engine.theme import ThemeTokens, card_style
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext, evaluate

RowControls = Mapping[str, tuple[Control, ...]]

log = logging.getLogger(__name__)

# Their state is the time of the last press; the row has a key instead (hui-button-entity-row,
# hui-scene-entity-row).
PRESS_DOMAINS: Final = frozenset({"button", "input_button", "scene"})
KIND_TOGGLE: Final = "toggle"
KIND_ATTRIBUTE: Final = "attribute"
KIND_DIVIDER: Final = "divider"
KIND_SECTION: Final = "section"
KIND_UNSUPPORTED: Final = "unsupported"
UNSUPPORTED_TEXT: Final = "Not supported"
MISSING_ATTRIBUTE: Final = "-"
MAX_DEPTH: Final = 4
# The entities-row type map of hass_frontend 20260930.5 (older than the pinned 20261125.5; read in
# frontend_latest/58992.*.js) sends these domains to the "toggle" row. Not checked against the
# pinned build. Three more domains have their own row element that also draws an ha-entity-toggle
# (same build), each under its own rule, handled in `_toggle_active`: fan (hui-fan-entity-row:
# supports TURN_ON or TURN_OFF and the state is on, off, unavailable or unknown; the slider fan
# without those features stays text here), valve (hui-valve-entity-row: open, closed, unavailable
# or unknown) and group (hui-group-entity-row: a member, nested groups included, is in
# `_GROUP_TOGGLE_DOMAINS`, whatever the group state). humidifier has its own row and stays text.
TOGGLE_DOMAINS: Final = frozenset(
    {"alert", "automation", "input_boolean", "light", "remote", "siren", "switch", "vacuum"}
)
# hui-toggle-entity-row (same build) draws the control only in these states, text otherwise.
_TOGGLE_STATES: Final = frozenset({"on", "off", "unavailable", "unknown"})
_VALVE_STATES: Final = frozenset({"open", "closed", "unavailable", "unknown"})
# The frontend's can-toggle domain set (60666 module, same build).
_GROUP_TOGGLE_DOMAINS: Final = frozenset(
    {"fan", "input_boolean", "light", "switch", "group", "automation", "humidifier", "valve"}
)
_FAN_TURN_OFF: Final = 16
_FAN_TURN_ON: Final = 32
_GROUP_DEPTH: Final = 4
_GROUP_MEMBERS: Final = 200
_logged: set[str] = set()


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
    translations: Translations | None,
    codepoints: Mapping[str, int] | None,
) -> ItemView:
    entity_id = _entity_id(config)
    attribute = config.get("attribute")
    state = store.get(entity_id) if entity_id else None
    value = None
    if state is not None and isinstance(attribute, str):
        value = attribute_text(  # a suffix of its own takes the place of the unit
            state, attribute, registries, translations, unit=not config.get("suffix")
        )
    if value is None:
        value = MISSING_ATTRIBUTE
    prefix = config.get("prefix")
    suffix = config.get("suffix")
    # hui-attribute-row: prefix, value (or a dash) and suffix, separated by whitespace.
    parts = (
        prefix if isinstance(prefix, str) else "",
        value,
        suffix if isinstance(suffix, str) else "",
    )
    text = clean_text(" ".join(" ".join(parts).split()), MAX_TEXT)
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
        name=entity_name(config.get("name"), state, entity_id, registries),
        state_text=text,
        icon=icon,
        icon_glyph=glyph_for(icon, codepoints or {}),
        icon_color=style.icon,
        name_color=style.name_text,
        state_color=style.state_text,
        active=state is not None and state.state not in _INACTIVE,
    )


def _group_can_toggle(store: EntityStore, entity_id: str, depth: int, seen: set[str]) -> bool:
    """Each group is read once, so groups that name each other cannot multiply the work."""
    if entity_id in seen:
        return False
    seen.add(entity_id)
    state = store.get(entity_id)
    members = state.attributes.get("entity_id") if state is not None else None
    if depth > _GROUP_DEPTH or not isinstance(members, list | tuple):
        return False
    for member in members[:_GROUP_MEMBERS]:
        if not isinstance(member, str):
            continue
        domain = member.partition(".")[0]
        if domain == "group":
            if _group_can_toggle(store, member, depth + 1, seen):
                return True
        elif domain in _GROUP_TOGGLE_DOMAINS:
            return True
    return False


def _toggle_active(store: EntityStore, entity_id: str) -> bool | None:
    """None: drawn as text. Otherwise whether the on/off control reads on."""
    domain = entity_id.partition(".")[0]
    state = store.get(entity_id)
    raw = state.state if state is not None else "unavailable"
    if domain in TOGGLE_DOMAINS:
        return raw == "on" if raw in _TOGGLE_STATES else None
    if state is None:
        return None
    if domain == "fan":
        features = state.attributes.get("supported_features")
        if not isinstance(features, int) or isinstance(features, bool):
            return None
        if not features & (_FAN_TURN_ON | _FAN_TURN_OFF):
            return None
        return raw == "on" if raw in _TOGGLE_STATES else None
    if domain == "valve":
        return raw == "open" if raw in _VALVE_STATES else None
    if domain == "group":
        return raw == "on" if _group_can_toggle(store, entity_id, 0, set()) else None
    return None


# entity-secondary-info-config.ts SUBSTITUTIONS: the older words for a second line.
_SECONDARY: Final = {
    "position": "current_position", "tilt-position": "current_tilt_position",
    "area": "area_name", "none": "",
}


def _secondary(
    config: object, name: str, store: EntityStore, registries: Registries,
    translations: Translations | None, now: datetime | None,
) -> str:
    """The second line of a row, as hui-generic-entity-row: its `secondary_info` is read like a
    `state_content`, so one that names nothing shows the state; "" when there is none."""
    wanted = config.get("secondary_info") if isinstance(config, Mapping) else None
    state = store.get(_entity_id(config))
    if isinstance(wanted, str):
        wanted = _SECONDARY.get(wanted, wanted)
    if state is None or not isinstance(wanted, str | list | tuple) or wanted == "":
        return ""
    return state_content_text(state, wanted, registries, translations, name, now)


def _entity_row(
    config: object,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None,
    codepoints: Mapping[str, int] | None,
    controls: RowControls,
    now: datetime | None,
) -> ItemView:
    item = entity_item(config, store, registries, tokens, translations, codepoints, now=now)
    own = controls.get(_entity_id(config), ())
    item = replace(
        item,
        controls=tuple(control.view for control in own),
        secondary=_secondary(config, item.name, store, registries, translations, now),
    )
    state = store.get(_entity_id(config))
    if own and _entity_id(config).partition(".")[0] in PRESS_DOMAINS and (
        state is not None and state.state != "unavailable"
    ):
        item = replace(item, state_text="")  # its key stands there
    active = _toggle_active(store, _entity_id(config))
    if active is None:
        return item
    return replace(item, kind=KIND_TOGGLE, active=active)


def _row(
    config: object,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    ctx: EvalContext,
    translations: Translations | None,
    codepoints: Mapping[str, int] | None,
    controls: RowControls,
    depth: int,
    now: datetime | None,
) -> ItemView | None:
    if isinstance(config, str):
        if not is_entity_id(config):
            return _unsupported(tokens)
        return _entity_row(
            config, store, registries, tokens, translations, codepoints, controls, now
        )
    if not isinstance(config, Mapping):
        return _unsupported(tokens)
    kind = config.get("type")
    if kind is None or kind == "entity":
        if is_entity_id(_entity_id(config)):
            return _entity_row(
                config, store, registries, tokens, translations, codepoints, controls, now
            )
        return _unsupported(tokens)
    if kind == "attribute":
        if is_entity_id(_entity_id(config)):
            item = _attribute_row(config, store, registries, tokens, translations, codepoints)
            return replace(item, secondary=_secondary(
                config, item.name, store, registries, translations, now
            ))
        return _unsupported(tokens)
    if kind == "divider":
        return _plain(KIND_DIVIDER, "", tokens)
    if kind == "section":
        return _plain(KIND_SECTION, _text(config, "label", MAX_NAME), tokens)
    if kind == "conditional":
        conditions = config.get("conditions")
        # Not a list: the importer cut it short and indexed nothing, so the row stays visible.
        if isinstance(conditions, list | tuple) and not evaluate(conditions, None, store, ctx):
            return None
        if depth >= MAX_DEPTH or not isinstance(config.get("row"), Mapping | str):
            return _unsupported(tokens)
        return _row(
            config["row"], store, registries, tokens, ctx, translations, codepoints, controls,
            depth + 1, now,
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
    controls: RowControls = MappingProxyType({}),
    now: datetime | None = None,
    names: Mapping[int, str] = MappingProxyType({}),
) -> tuple[ItemView, ...]:
    """The rows of an entities card, in order; a non-list gives no rows. Never raises."""
    if not isinstance(entities, list | tuple):
        return ()
    rows: list[ItemView] = []
    if len(entities) > MAX_ITEMS and "bound" not in _logged:
        _logged.add("bound")
        log.warning("rows: entities list over the bound; extra elements dropped")
    for index, config in enumerate(entities[:MAX_ITEMS]):
        row = _row(
            config, store, registries, tokens, ctx, translations, codepoints, controls, 0, now
        )
        if row is not None:
            if index in names:
                row = replace(row, index=index, label=names[index])
            rows.append(row)
    return tuple(rows)


__all__ = ["MAX_DEPTH", "TOGGLE_DOMAINS", "UNSUPPORTED_TEXT", "build_rows"]
