"""auto-entities filter evaluation, a port of the semantics of lovelace-auto-entities.

Source of the semantics: github.com/thomasloven/lovelace-auto-entities, tag v1.16.1, files
src/filter.ts and src/match.ts, read through a text summary on 2026-12-14. The upstream licence is
MIT (GitHub licence metadata; the tag has no LICENSE at the raw path that was tried, so the text
itself was not read: UNVERIFIED). Only the semantics are ported; no code is copied, so the licence
does not constrain this module. `include`/`exclude` combination, `sort` and `unique` follow the
card's README and dashboard-inventory.md 1.3, not a read of src/auto-entities.ts (404 at the path
tried): UNVERIFIED.

`evaluate(fields, registries, states)` takes `CardValidation.fields` of a `custom:auto-entities`
card. Supported filter rules: `domain`, `integration` (the registry `platform`; an entity with no
registry entry never matches), `attributes.device_class`, `state`, `entity_id` and `not` (a nested
entry), with `options` merged into each generated item. Any other key makes the card a PLACEHOLDER
naming it (`cards.classify_card` uses the same check). An entry's rules are ANDed; an entry with
no rules matches nothing; `include` entries are concatenated in order, then `exclude` entries
remove entities.

Value matching (match.ts): a pattern containing `*` is an anchored glob; `/x/` is a case-sensitive
regular expression search over a string (no flags); a leading `<=`, `>=`, `==`, `!=`, `<`, `>`, `!`
or `=` compares numerically with a lenient float parse (a non-numeric value fails every comparison
except `!` and `!=`, which pass); any pattern also matches by full string equality. Differences:
`.` in a glob is literal (upstream leaves it as a regex dot) and a bad regular expression makes the
card a PLACEHOLDER. Upstream also matches the formatted state; only the raw state exists here.

Items are `{"entity": id, **options}` (options deep-copied per item) placed in
`card[card_param]` (`entities` by default, or `cards` or `badges`) of a copy of `card` (default
`{"type": "entities"}`). `sort` by `name` (friendly name, else entity id, en-US collation) or by
`state` (numbers before other text), `reverse`. `unique` true or "entity" keeps the first item per
entity id. `show_empty: false` with no member gives no card. The result card is plain config the
model validates against the registry like any other card (C17).

Subscription rule (PLAN.md 4.2 step 8): `candidate_ids` are the entities in `states` that pass
every rule that does not read state (domain, integration, entity_id, attributes.device_class,
including inside `not`), after dropping those that a state-free `exclude` entry removes in any
state. They are what the panel subscribes to. `member_ids` are the current result and are always a
subset of them. State comparisons stay live: a change of state moves an entity in or out of
`member_ids` with no new subscription.
"""

import copy
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.cards import (
    CardClass,
    _first_unsupported_auto_entities_key,
)
from hapanel.engine.importer.for_each import collation_key

SOURCE = "auto-entities"
_GLOB_SPECIAL = frozenset(".+^${}()|[]\\?")
_OPERATORS = ("<=", ">=", "==", "!=", "<", ">", "!", "=")
_FLOAT = re.compile(r"\s*[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_DEFAULT_PARAM = "entities"


class _BadFilter(Exception):
    pass


@dataclass(frozen=True, slots=True)
class AutoEntitiesResult:
    card_class: CardClass  # NATIVE or PLACEHOLDER
    reason: str  # why it is a placeholder, else ""
    card: dict[str, Any] | None  # generated card config; None when placeholder or show_empty off
    candidate_ids: tuple[str, ...]
    member_ids: tuple[str, ...]


def _parse_float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str):
        return None
    found = _FLOAT.match(value)
    return float(found.group()) if found else None


def _compare(op: str, value: Any, param: str) -> bool:
    left = _parse_float(value)
    right = _parse_float(param)
    if op in ("!", "!="):
        return left is None or right is None or left != right
    if left is None or right is None:
        return False
    return {
        "<": left < right,
        ">": left > right,
        "<=": left <= right,
        ">=": left >= right,
        "=": left == right,
        "==": left == right,
    }[op]


def _glob(pattern: str) -> re.Pattern[str]:
    body = "".join(
        "\\" + ch if ch in _GLOB_SPECIAL else ".*" if ch == "*" else ch for ch in pattern
    )
    return re.compile(f"\\A(?:{body})\\Z", re.DOTALL)


def _matches(pattern: Any, value: Any) -> bool:
    if value is None:
        return False
    if not isinstance(pattern, str):
        return bool(pattern == value)
    if isinstance(value, str) and pattern == value:
        return True
    if len(pattern) > 1 and pattern.startswith("/") and pattern.endswith("/"):
        try:
            return isinstance(value, str) and re.search(pattern[1:-1], value) is not None
        except re.error:
            raise _BadFilter("invalid regular expression") from None
    if "*" in pattern:
        return isinstance(value, str) and _glob(pattern).search(value) is not None
    for op in _OPERATORS:
        if pattern.startswith(op):
            if _compare(op, value, pattern[len(op) :].strip()):
                return True
    return False


def _rules(entry: Mapping[str, Any]) -> list[str]:
    return [str(key) for key in entry if str(key) != "options"]


def _reads_state(entry: Mapping[str, Any]) -> bool:
    for key, value in entry.items():
        if str(key) == "state":
            return True
        if str(key) == "not" and isinstance(value, Mapping) and _reads_state(value):
            return True
    return False


def _entry_matches(
    entry: Mapping[str, Any],
    entity_id: str,
    state: EntityState,
    registries: Registries,
    *,
    ignore_state: bool,
) -> bool:
    """True when every rule passes. With ignore_state, a rule that reads state passes."""
    rules = _rules(entry)
    if not rules:
        return False
    for key in rules:
        value = entry[key]
        if key == "domain":
            ok = _matches(value, entity_id.partition(".")[0])
        elif key == "entity_id":
            ok = _matches(value, entity_id)
        elif key == "integration":
            reg = registries.entity(entity_id)
            ok = reg is not None and _matches(value, reg.platform)
        elif key == "attributes":
            ok = all(
                _matches(want, state.attributes.get(str(attr))) for attr, want in value.items()
            )
        elif key == "state":
            ok = ignore_state or _matches(value, state.state)
        elif key == "not":
            if ignore_state and _reads_state(value):
                ok = True
            else:
                ok = not _entry_matches(
                    value, entity_id, state, registries, ignore_state=ignore_state
                )
        else:  # pragma: no cover - the classify check rejects other keys first
            raise _BadFilter(f"unsupported auto-entities key: {key}")
        if not ok:
            return False
    return True


def _name(entity_id: str, state: EntityState) -> str:
    friendly = state.attributes.get("friendly_name")
    return friendly if isinstance(friendly, str) and friendly else entity_id


def _sort_key(method: str, states: Mapping[str, EntityState]) -> Callable[[str], Any]:
    def by_name(entity_id: str) -> Any:
        return collation_key(_name(entity_id, states[entity_id]))

    def by_state(entity_id: str) -> Any:
        raw = states[entity_id].state
        number = _parse_float(raw)
        if number is not None:
            return (0, number, ())
        return (1, 0.0, collation_key(raw))

    return by_name if method == "name" else by_state


def _placeholder(reason: str) -> AutoEntitiesResult:
    return AutoEntitiesResult(CardClass.PLACEHOLDER, reason, None, (), ())


def evaluate(
    fields: Mapping[str, Any],
    registries: Registries,
    states: Mapping[str, EntityState],
) -> AutoEntitiesResult:
    """Resolve one auto-entities card. Never raises on a bad filter."""
    bad = _first_unsupported_auto_entities_key(fields)
    if bad is None:
        unique = fields.get("unique")
        if unique is not None and unique is not True and unique is not False and unique != "entity":
            bad = "unique"
    if bad is not None:
        return _placeholder(f"unsupported auto-entities key: {bad}")
    flt = fields.get("filter")
    flt = flt if isinstance(flt, Mapping) else {}
    includes: list[Mapping[str, Any]] = list(flt.get("include") or [])
    excludes: list[Mapping[str, Any]] = list(flt.get("exclude") or [])
    try:
        candidates = _candidates(includes, excludes, registries, states)
        items = _members(includes, excludes, registries, states)
    except _BadFilter as exc:
        return _placeholder(f"invalid auto-entities filter: {exc}")

    sort = fields.get("sort")
    if isinstance(sort, Mapping) and sort.get("method") in ("name", "state"):
        key = _sort_key(str(sort["method"]), states)
        items.sort(key=lambda item: key(item[0]), reverse=bool(sort.get("reverse")))
    if fields.get("unique") in (True, "entity"):
        seen: set[str] = set()
        kept = []
        for item in items:
            if item[0] not in seen:
                seen.add(item[0])
                kept.append(item)
        items = kept

    member_ids = tuple(dict.fromkeys(item[0] for item in items))
    param = fields.get("card_param") or _DEFAULT_PARAM
    generated = []
    for entity_id, options in items:
        generated_item: dict[str, Any] = {"entity": entity_id}
        generated_item.update(copy.deepcopy(options))
        generated.append(generated_item)

    if not generated and fields.get("show_empty") is False:
        return AutoEntitiesResult(CardClass.NATIVE, "", None, candidates, member_ids)
    card_in = fields.get("card")
    card: dict[str, Any] = (
        copy.deepcopy(dict(card_in)) if isinstance(card_in, Mapping) else {"type": "entities"}
    )
    card[str(param)] = generated
    return AutoEntitiesResult(CardClass.NATIVE, "", card, candidates, member_ids)


def _options(entry: Mapping[str, Any]) -> Mapping[str, Any]:
    options = entry.get("options")
    return options if isinstance(options, Mapping) else {}


def _members(
    includes: list[Mapping[str, Any]],
    excludes: list[Mapping[str, Any]],
    registries: Registries,
    states: Mapping[str, EntityState],
) -> list[tuple[str, Mapping[str, Any]]]:
    out: list[tuple[str, Mapping[str, Any]]] = []
    for entry in includes:
        for entity_id, state in states.items():
            if _entry_matches(entry, entity_id, state, registries, ignore_state=False):
                out.append((entity_id, _options(entry)))
    return [
        (entity_id, options)
        for entity_id, options in out
        if not any(
            _entry_matches(ex, entity_id, states[entity_id], registries, ignore_state=False)
            for ex in excludes
        )
    ]


def _candidates(
    includes: list[Mapping[str, Any]],
    excludes: list[Mapping[str, Any]],
    registries: Registries,
    states: Mapping[str, EntityState],
) -> tuple[str, ...]:
    state_free = [ex for ex in excludes if not _reads_state(ex)]
    found: dict[str, None] = {}
    for entry in includes:
        for entity_id, state in states.items():
            if _entry_matches(entry, entity_id, state, registries, ignore_state=True):
                found[entity_id] = None
    return tuple(
        entity_id
        for entity_id in found
        if not any(
            _entry_matches(ex, entity_id, states[entity_id], registries, ignore_state=False)
            for ex in state_free
        )
    )
