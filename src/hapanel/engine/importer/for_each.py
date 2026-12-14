"""Structural `for_each` expansion, a port of the fork's for-each.ts and registry-lookup.ts.

`match_entities(spec, registries, states)` resolves a `for_each` selector against the registries
and the entity states. `expand_for_each(...)` then builds one card per match from a template, and
groups the cards.

Matching (for-each.ts, registry-lookup.ts):

- Candidates are the entity ids in `states`, in the order of `states`.
- Filters are `area`, `floor`, `label`, `domain`, `device_class`, `exclude` and `exclude_states`.
  Fields are ANDed; the values inside one field are ORed. A field given as an empty list matches
  nothing. `area`, `floor` and `label` hold ids, not names.
- An entity's area is its own `area_id`, else its device's (only when the entity has a registry
  entry that names a device). The floor is the resolved area's `floor_id`. Labels are the union of
  the entity's, its device's and its area's.
- `device_class` is read from the state's attributes; a state without one never matches.
- `exclude` is `/x/` (longer than one character: an unanchored regular expression search) or a
  glob: `. + ^ $ { } ( ) | [ ] \\` are escaped, `*` becomes `.*`, and `?` is left as a regular
  expression quantifier (a quirk of the fork, kept), the whole anchored.
- `exclude_states` skips an entity whose state is non-empty and listed.

Variables (`entity`, `name`, `area`, `floor`, `label`, `domain`): the name is the first of the
registry name, the state's `friendly_name`, the registry `original_name`, the device's
`name_by_user`, the device's `name` and the entity id that is not None (JavaScript `??`; an empty
string stops the chain). Which rule supplied it is recorded (the rule only, never the value). `area`
and `floor` default to an empty string; `label` is the names of the found labels joined by ", ".

Sorting follows for-each.ts: `sort_by` name, area or state, stable, compared as
`String.prototype.localeCompare` does in an en-US browser. That is emulated by `collation_key`
(documented there). Grouping follows cards/decluttering-card.ts: with `group_by: area` the groups
are the area name, else "Ungrouped", in the order first seen; without it there is one group with
the label "".

Expansion runs in two phases. Explicit variables beat the match variables, which beat the
template's defaults. Phase one runs the fork's text engine (`expand_template`) once, with the
explicit variables and the defaults, leaving alone every token of a match variable that no explicit
variable names. Template-authored text (defaults, explicit variables, fallbacks) is therefore
expanded exactly as the fork does, quirks included. It runs only when there is at least one match,
as the fork never expands a template for zero matches. Phase two inserts the match values
structurally (C17), per match: the result of phase one is already parsed, and the remaining
`[[key]]` tokens of the match variables are replaced inside its strings and its map keys, one pass,
so a device-supplied value holding quotes, braces or another token adds no keys and is not expanded
again. Every map is rebuilt as JSON.parse would build it: a key that repeats after filling keeps its
first place with the last value, and integer-like keys come first. A template-authored value that
holds a match token text (a default of `[[name]]`) is filled in phase two whatever the fork's token
order would have done.

Unknown `sort_by` or `group_by` values are ignored as the fork ignores them (unsorted, one group),
and noted in `ForEachExpansion.notes`. Cards expanded here are not walked for nested decluttering
cards; the caller does that.

Differences from the fork, deliberate: `exclude_states` given as one string counts as a list of one
(the fork would take its characters); a selector field of another type is an ExpansionError, as is
a regular expression that does not compile (the dialects differ: Python's `re`, not JavaScript's).
"""

import copy
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.decluttering import (
    _TOKEN,
    ExpansionError,
    _content,
    _entries,
    _js_object,
    _js_string,
    expand_template,
)

UNGROUPED = "Ungrouped"
MATCH_VARIABLES = ("entity", "name", "area", "floor", "label", "domain")
SORT_KEYS = ("name", "area", "state")
NOTE_SORT_BY = "for_each.sort_by is not name, area or state; ignored"
NOTE_GROUP_BY = "for_each.group_by is not area; ignored"

RULE_REGISTRY_NAME = "registry_name"
RULE_FRIENDLY_NAME = "friendly_name"
RULE_ORIGINAL_NAME = "original_name"
RULE_DEVICE_NAME_BY_USER = "device_name_by_user"
RULE_DEVICE_NAME = "device_name"
RULE_ENTITY_ID = "entity_id"

# ICU root order of the ASCII punctuation and symbols, between whitespace and digits.
_ASCII_ORDER = "_-,;:!?.'\"()[]{}@*/\\&#%`^+<=>|~$"
_GLOB_SPECIAL = frozenset(".+^${}()|[]\\")


@dataclass(frozen=True, slots=True)
class ForEachMatch:
    """One entity that passed every filter, with the variables it provides."""

    entity_id: str
    variables: Mapping[str, str]
    group_label: str
    name_rule: str


@dataclass(frozen=True, slots=True)
class ForEachCard:
    entity_id: str
    name_rule: str
    config: Any


@dataclass(frozen=True, slots=True)
class ForEachGroup:
    label: str
    cards: tuple[ForEachCard, ...]


@dataclass(frozen=True, slots=True)
class ForEachExpansion:
    """Cards in sorted order, the same cards in groups (first-seen order), and fixed-text notes."""

    cards: tuple[ForEachCard, ...]
    groups: tuple[ForEachGroup, ...]
    notes: tuple[str, ...] = ()


# --- selector ---------------------------------------------------------------------------------


def _as_list(spec: Mapping[str, Any], key: str) -> list[str] | None:
    value = spec.get(key)
    if value is None:
        return None
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        raise ExpansionError(f"for_each.{key} must be a string or a list of strings")
    return list(items)


def glob_or_regex(pattern: str) -> re.Pattern[str]:
    """globOrRegexToRegExp: /x/ is a regex search, else an anchored glob ('?' is a quantifier)."""
    try:
        if pattern.startswith("/") and pattern.endswith("/") and len(pattern) > 1:
            return re.compile(pattern[1:-1])
        body = "".join(
            "\\" + ch if ch in _GLOB_SPECIAL else ".*" if ch == "*" else ch for ch in pattern
        )
        return re.compile(f"\\A(?:{body})\\Z")
    except re.error:
        raise ExpansionError("for_each.exclude is not a valid regular expression") from None


# --- resolution -------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Context:
    entity_id: str
    domain: str
    name: str
    name_rule: str
    area_id: str | None
    area_name: str | None
    floor_id: str | None
    floor_name: str | None
    label_ids: tuple[str, ...]
    label_names: tuple[str, ...]


def _text(value: Any) -> str:
    return value if isinstance(value, str) else _js_string(value)


def _resolve(entity_id: str, registries: Registries, state: EntityState) -> _Context:
    entity = registries.entity(entity_id)
    device = registries.device(entity.device_id) if entity and entity.device_id else None
    area_id = entity.area_id if entity and entity.area_id is not None else None
    if area_id is None and device is not None:
        area_id = device.area_id
    area = registries.area(area_id) if area_id else None
    floor_id = area.floor_id if area else None
    floor = registries.floor(floor_id) if floor_id else None

    ids: list[str] = []
    for source in (entity, device, area):
        for label_id in source.labels if source else ():
            if label_id not in ids:
                ids.append(label_id)
    names = []
    for label_id in ids:
        label = registries.label(label_id)
        if label and label.name:
            names.append(label.name)

    friendly = state.attributes.get("friendly_name")
    candidates: list[tuple[Any, str]] = [
        (entity.name if entity else None, RULE_REGISTRY_NAME),
        (friendly, RULE_FRIENDLY_NAME),
        (entity.original_name if entity else None, RULE_ORIGINAL_NAME),
        (device.name_by_user if device else None, RULE_DEVICE_NAME_BY_USER),
        (device.name if device else None, RULE_DEVICE_NAME),
    ]
    name, rule = entity_id, RULE_ENTITY_ID
    for value, candidate_rule in candidates:
        if value is not None:
            name, rule = _text(value), candidate_rule
            break

    return _Context(
        entity_id=entity_id,
        domain=entity_id.split(".", 1)[0],
        name=name,
        name_rule=rule,
        area_id=area_id,
        area_name=area.name if area else None,
        floor_id=floor_id,
        floor_name=floor.name if floor else None,
        label_ids=tuple(ids),
        label_names=tuple(names),
    )


def collation_key(text: str) -> tuple[Any, ...]:
    """A sort key that emulates localeCompare in an en-US browser (ICU root collation, simplified).

    Primary: characters in the classes whitespace, punctuation, symbols, digits, letters (in that
    order; ASCII punctuation in ICU's order), compared case-insensitively and without accents,
    character by character (digits are not read as numbers). Secondary: accents. Tertiary:
    lowercase before uppercase. Other ICU
    rules (contractions, script order beyond code point order) are not emulated.
    """
    primary: list[tuple[int, int, str]] = []
    secondary: list[str] = []
    tertiary: list[int] = []
    for ch in unicodedata.normalize("NFD", text):
        category = unicodedata.category(ch)
        if category.startswith("M"):
            secondary.append(ch)
            continue
        if category[0] == "Z" or ch in "\t\n\v\f\r":
            rank = 0
        elif category[0] == "P":
            rank = 1
        elif category[0] in "SC":
            rank = 2
        elif category[0] == "N":
            rank = 3
        else:
            rank = 4
        place = _ASCII_ORDER.find(ch)
        primary.append((rank, place if place >= 0 else len(_ASCII_ORDER), ch.casefold()))
        secondary.append("")
        tertiary.append(1 if ch != ch.lower() else 0)
    return (primary, secondary, tertiary)


def match_entities(
    spec: Mapping[str, Any], registries: Registries, states: Mapping[str, EntityState]
) -> list[ForEachMatch]:
    """Resolve a `for_each` selector; returns the matches sorted when `sort_by` says so."""
    area = _as_list(spec, "area")
    label = _as_list(spec, "label")
    domain = _as_list(spec, "domain")
    device_class = _as_list(spec, "device_class")
    floor = _as_list(spec, "floor")
    exclude_states = frozenset(_as_list(spec, "exclude_states") or [])
    exclude = spec.get("exclude")
    if exclude is not None and not isinstance(exclude, str):
        raise ExpansionError("for_each.exclude must be a string")
    exclude_rx = glob_or_regex(exclude) if exclude else None

    found: list[tuple[_Context, EntityState]] = []
    for entity_id, state in states.items():
        ctx = _resolve(entity_id, registries, state)
        if domain is not None and ctx.domain not in domain:
            continue
        if area is not None and not (ctx.area_id and ctx.area_id in area):
            continue
        if floor is not None and not (ctx.floor_id and ctx.floor_id in floor):
            continue
        if label is not None and not any(wanted in ctx.label_ids for wanted in label):
            continue
        if device_class is not None:
            dc = state.attributes.get("device_class")
            if not dc or dc not in device_class:
                continue
        if exclude_rx is not None and exclude_rx.search(entity_id) is not None:
            continue
        if exclude_states and state.state and state.state in exclude_states:
            continue
        found.append((ctx, state))

    sort_by = spec.get("sort_by")
    if sort_by == "name":
        found.sort(key=lambda pair: collation_key(pair[0].name))
    elif sort_by == "area":
        found.sort(key=lambda pair: collation_key(pair[0].area_name or ""))
    elif sort_by == "state":
        found.sort(key=lambda pair: collation_key(pair[1].state))

    return [
        ForEachMatch(
            entity_id=ctx.entity_id,
            variables={
                "entity": ctx.entity_id,
                "name": ctx.name,
                "area": ctx.area_name or "",
                "floor": ctx.floor_name or "",
                "label": ", ".join(ctx.label_names),
                "domain": ctx.domain,
            },
            group_label=ctx.area_name if ctx.area_name is not None else UNGROUPED,
            name_rule=ctx.name_rule,
        )
        for ctx, _state in found
    ]


# --- structural insertion ---------------------------------------------------------------------


def _fill_text(text: str, values: Mapping[str, Any]) -> str:
    """Tokens of `values` inside a longer string (or a key) take a string or null value."""

    def one(match: re.Match[str]) -> str:
        key = match.group(1)
        if key in values:
            value = values[key]
            return _js_string(value) if isinstance(value, str) or value is None else match.group(0)
        return match.group(0)

    return _TOKEN.sub(one, text)


def _fill_string(text: str, values: Mapping[str, Any]) -> Any:
    whole = _TOKEN.fullmatch(text)
    if whole is not None and whole.group(1) in values:
        value = values[whole.group(1)]
        if isinstance(value, str) or value is None:
            return _js_string(value)
        return copy.deepcopy(value)
    return _fill_text(text, values)


def fill_structurally(node: Any, values: Mapping[str, Any]) -> Any:
    """A copy of `node` with the tokens of `values` filled in its strings and map keys.

    Tokens of other keys are left as they are. Maps are rebuilt as JSON.parse builds them.
    """
    if isinstance(node, str):
        return _fill_string(node, values)
    if isinstance(node, list):
        return [fill_structurally(item, values) for item in node]
    if isinstance(node, Mapping):
        return _js_object(
            [
                (
                    _fill_text(key, values) if isinstance(key, str) else key,
                    fill_structurally(item, values),
                )
                for key, item in node.items()
            ]
        )
    return copy.deepcopy(node)


def expand_for_each(
    spec: Mapping[str, Any],
    template: Mapping[str, Any],
    registries: Registries,
    states: Mapping[str, EntityState],
    variables: Sequence[Any] | None = None,
) -> ForEachExpansion:
    """Expand `template` once per match of `spec`; `variables` are the card's explicit ones."""
    if _content(template) is None:
        raise ExpansionError("template has no card, row or element content")
    notes: list[str] = []
    sort_by = spec.get("sort_by")
    if sort_by is not None and sort_by not in SORT_KEYS:
        notes.append(NOTE_SORT_BY)
    group_by = spec.get("group_by")
    if group_by is not None and group_by != "area":
        notes.append(NOTE_GROUP_BY)
    matches = match_entities(spec, registries, states)
    if not matches:
        return ForEachExpansion((), (), tuple(notes))

    explicit = list(variables or [])
    keep = set(MATCH_VARIABLES) - {key for key, _ in _entries(explicit)}
    base = expand_template(template, explicit, keep=keep)

    cards: list[ForEachCard] = []
    labels: list[str] = []
    members: dict[str, list[ForEachCard]] = {}
    for match in matches:
        values = {key: match.variables[key] for key in keep}
        card = ForEachCard(match.entity_id, match.name_rule, fill_structurally(base, values))
        cards.append(card)
        label = match.group_label if group_by == "area" else ""
        if label not in members:
            members[label] = []
            labels.append(label)
        members[label].append(card)
    groups = tuple(ForEachGroup(label, tuple(members[label])) for label in labels)
    return ForEachExpansion(tuple(cards), groups, tuple(notes))
