"""auto-entities filter evaluation, a port of the semantics of lovelace-auto-entities.

Semantics of github.com/thomasloven/lovelace-auto-entities, tag v1.16.1 (MIT, LICENSE.txt). Read
at that tag: src/main.ts (`sort`, then `unique`, then the card merge) and src/sort.ts (`compare`,
`get_sorter`). The include/exclude combination order and the filter rules follow the card's README
and dashboard-inventory.md 1.3 (src/filter.ts and src/match.ts were not read). Only the semantics
are ported; no code is copied, so the licence does not constrain this module.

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

Items are `{"entity": id, **options}` (options deep-copied per item). The result card is
`{"type": "entities", card_param: items, **card}` as in main.ts, so every key of the configured
`card` wins, including an `entities` list it already holds; `card_param` is `entities` by default,
or `cards` or `badges`. `sort` by `name` (friendly name, else the object id after the dot) or by
`state` follows sort.ts `compare`: `ignore_case` lower-cases first; strings are compared (en-US
collation, as `localeCompare`) unless `sort.numeric` is set, which compares `parseFloat` values,
puts a non-number after a number, and orders two non-numbers by code point (`<`); `reverse`
negates the whole comparison, so non-numbers come first. `unique: true` drops an item only when
its entity id and options both equal an earlier item;
`unique: "entity"` keeps the first item per entity id.
`show_empty: false` with no member gives no card. The result card is plain config the
model validates against the registry like any other card (C17).

Live evaluation: `template_fields(card)` is the part of the configured `card` the model keeps on
`CardNode.auto_template` (transient, never saved or hashed): the keys the card schema knows
(validated, with the type `entities` assumed when the card names none, as `evaluate` does), plus
any key with a wrong type, at any depth, so the child is still a placeholder. Known limit: live
children are built with no dashboard and only the outer card's candidate states, so a nested
decluttering for_each or auto-entities card differs from the import. `live_child(node, registries,
store)` re-runs `evaluate` over the candidate ids that are in the store, in `matched` order, and
builds the child through the importer's own card builder, so nested cards of a stack, grid or
conditional template are rebuilt too; every node it returns has no actions. A node with no
template (loaded from model.json) or a placeholder node keeps its imported child.
`is_live(node)` says whether a node carries its template, `matched_ids(node)` gives its candidate
ids, and `empty_child(node, registries)` builds the template card with an empty list for the
presenter, which keeps a wrapper with no member in the tree while `show_empty: false` hides it.

Subscription rule (PLAN.md 4.2 step 8): `candidate_ids` are the entities in `states` that pass
every rule that does not read state (domain, integration, entity_id, attributes.device_class,
including inside `not`), after dropping those that a state-free `exclude` entry removes in any
state. They are what the panel subscribes to. Candidates are drawn from the current `states`
only, so a registry entity with no state is not a candidate, and the set refreshes when the card
is re-imported. `attributes.device_class` is read from the live state attributes, not the
registry, so it too refreshes only at re-import. `not` nests at most `AE_MAX_NOT_DEPTH` (8)
levels; a deeper filter is a PLACEHOLDER naming `filter...not (too deep)`.
`member_ids` are the current result and are always a
subset of them. State comparisons stay live: a change of state moves an entity in or out of
`member_ids` with no new subscription.
"""

import copy
import dataclasses
import functools
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.cards import (
    AE_MAX_NOT_DEPTH,
    CardClass,
    _first_unsupported_auto_entities_key,
    validate_card,
)
from hapanel.engine.importer.for_each import collation_key

if TYPE_CHECKING:
    from hapanel.engine.ha.store import EntityStore
    from hapanel.engine.importer.model import CardNode, Provenance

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


def _reads_state(entry: Mapping[str, Any], depth: int = 0) -> bool:
    if depth > AE_MAX_NOT_DEPTH:
        raise _BadFilter("not nesting too deep")
    for key, value in entry.items():
        if str(key) == "state":
            return True
        if str(key) == "not" and isinstance(value, Mapping) and _reads_state(value, depth + 1):
            return True
    return False


def _entry_matches(
    entry: Mapping[str, Any],
    entity_id: str,
    state: EntityState,
    registries: Registries,
    *,
    ignore_state: bool,
    depth: int = 0,
) -> bool:
    """True when every rule passes. With ignore_state, a rule that reads state passes."""
    if depth > AE_MAX_NOT_DEPTH:
        raise _BadFilter("not nesting too deep")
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
            if ignore_state and _reads_state(value, depth + 1):
                ok = True
            else:
                ok = not _entry_matches(
                    value, entity_id, state, registries, ignore_state=ignore_state, depth=depth + 1
                )
        else:  # pragma: no cover - the classify check rejects other keys first
            raise _BadFilter(f"unsupported auto-entities key: {key}")
        if not ok:
            return False
    return True


def _name(entity_id: str, state: EntityState) -> str:
    friendly = state.attributes.get("friendly_name")
    if isinstance(friendly, str) and friendly:
        return friendly
    return entity_id.partition(".")[2]


def _sort_key(
    method: str, sort: Mapping[str, Any], states: Mapping[str, EntityState]
) -> Callable[[str, str], int]:
    numeric = sort.get("numeric") is True
    ignore_case = sort.get("ignore_case") is True

    def value(entity_id: str) -> str:
        state = states[entity_id]
        return _name(entity_id, state) if method == "name" else state.state

    def prepared(entity_id: str) -> str:
        text = value(entity_id)
        return text.lower() if ignore_case else text

    def compare(a_id: str, b_id: str) -> int:
        a, b = prepared(a_id), prepared(b_id)
        if not numeric:
            ka, kb = collation_key(a), collation_key(b)
            return -1 if ka < kb else 1 if ka > kb else 0
        na, nb = _parse_float(a), _parse_float(b)
        if na is None and nb is None:
            # sort.ts keeps two non-numbers as strings and orders them with `<` (code points)
            return 0 if a == b else -1 if a < b else 1
        if na is None:
            return 1
        if nb is None:
            return -1
        return 0 if na == nb else -1 if na < nb else 1

    return compare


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
        compare = _sort_key(str(sort["method"]), sort, states)
        sign = -1 if sort.get("reverse") else 1

        def order(x: tuple[str, Any], y: tuple[str, Any]) -> int:
            return sign * compare(x[0], y[0])

        items.sort(key=functools.cmp_to_key(order))
    unique = fields.get("unique")
    if unique == "entity" or unique is True:
        kept: list[tuple[str, Mapping[str, Any]]] = []
        seen: set[str] = set()
        by_id: dict[str, list[Mapping[str, Any]]] = {}
        for item in items:
            if unique is True:
                same_id = by_id.setdefault(item[0], [])
                duplicate = any(item[1] == earlier for earlier in same_id)
                if not duplicate:
                    same_id.append(item[1])
            else:
                duplicate = item[0] in seen
                seen.add(item[0])
            if not duplicate:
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
    card: dict[str, Any] = {
        "type": "entities",
        str(param): generated,
        **(copy.deepcopy(dict(card_in)) if isinstance(card_in, Mapping) else {}),
    }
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


def template_fields(card: Any) -> dict[str, Any]:
    """The schema-known keys of a configured `card`, validated (a nested unknown key is pruned),
    plus any key with a wrong type so the child is still a placeholder; {} when absent.

    `evaluate` gives a card with no `type` the type `entities`, so the card is validated with
    that default, and `type` is kept only when the card names it."""
    if not isinstance(card, Mapping):
        return {}
    validation = validate_card({"type": "entities", **card})
    bad = {re.split(r"[.\[:]", error, maxsplit=1)[0] for error in validation.errors}
    out: dict[str, Any] = {}
    for key, value in card.items():
        name = str(key)
        if name in bad:
            out[name] = copy.deepcopy(value)
        elif name in validation.fields:
            out[name] = copy.deepcopy(validation.fields[name])
    return out


def _thaw(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _thaw(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_thaw(v) for v in value]
    return value


class _NoActions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def _without_actions(node: "CardNode") -> "CardNode":
    for_each = node.for_each
    if for_each is not None:
        for_each = dataclasses.replace(for_each, groups=tuple(
            dataclasses.replace(g, cards=tuple(_without_actions(c) for c in g.cards))
            for g in for_each.groups
        ))
    return dataclasses.replace(
        node, actions=(), for_each=for_each,
        children=tuple(_without_actions(c) for c in node.children),
    )


def _placeholder_node(path: str, reason: str, provenance: "Provenance") -> "CardNode":
    from hapanel.engine.importer.model import CardNode as Node
    from hapanel.engine.importer.model import GridOptions  # model imports this module

    return Node(
        path=path, type="", grid_options=GridOptions(), fields=MappingProxyType({}),
        children=(), entity_refs=(), candidate_sets=(), actions=(), visibility=(),
        disabled=False, card_class=CardClass.PLACEHOLDER, reason=reason,
        provenance=provenance,
    )


def template_visibility(node: "CardNode") -> Any:
    """The template card's `visibility` as plain lists and maps, which the extractor needs."""
    return _thaw(node.auto_template.get("visibility")) if node.auto_template is not None else None


def option_conditions(node: "CardNode") -> list[Any]:
    """Every `visibility` and `conditions` list in the options of the filter's include entries,
    at any depth, as plain lists and maps: what a member that joins later can name."""
    found: list[Any] = []

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("visibility", "conditions"):
                    found.append(item)
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    flt = _thaw(node.fields.get("filter"))
    for entry in (flt.get("include") or []) if isinstance(flt, dict) else []:
        walk(entry.get("options") if isinstance(entry, dict) else None)
    return found


def live_child(
    node: "CardNode", registries: Registries, store: "EntityStore"
) -> "CardNode | None":
    """The child of an auto-entities node from the live state; None when it has no card now.

    The child, nested cards included, is built by the importer's own card builder, so a stack,
    grid or conditional template keeps its generated member cards. No node has actions."""
    from hapanel.engine.importer.model import (  # model imports this module
        PolicyInputs,
        Provenance,
        _Builder,
    )

    if node.auto_template is None or node.card_class is CardClass.PLACEHOLDER:
        return node.children[0] if node.children else None
    matched: tuple[str, ...] = ()
    for candidate in node.candidate_sets:
        if candidate.source == SOURCE:
            matched = candidate.matched
    states: dict[str, EntityState] = {}
    for entity_id in matched:
        state = store.get(entity_id)
        if state is not None:
            states[entity_id] = state
    fields = _thaw(dict(node.fields))
    template = _thaw(node.auto_template)
    result = evaluate({**fields, "card": template}, registries, states)
    path = f"{node.path}.card"
    provenance = Provenance(wrapper_path=node.path, auto_entities=True)
    if result.card_class is CardClass.PLACEHOLDER:
        return _placeholder_node(path, result.reason, provenance)
    if result.card is None:
        return None
    builder = _Builder(
        registries, states, PolicyInputs(_NoActions()), frozenset(), {}, frozenset()
    )
    built = builder.cards([(result.card, path, provenance)], 1, ())
    return _without_actions(built[0]) if built else None


def is_live(node: "CardNode") -> bool:
    """True for a native auto-entities wrapper that carries its template: its generated child
    can be rebuilt from live state. A node loaded from model.json or a placeholder is not."""
    return (
        node.type == "custom:auto-entities"
        and node.auto_template is not None
        and node.card_class is not CardClass.PLACEHOLDER
    )


def matched_ids(node: "CardNode") -> tuple[str, ...]:
    """The candidate ids of the wrapper's own filter, in the order the importer found them."""
    matched: tuple[str, ...] = ()
    for candidate in node.candidate_sets:
        if candidate.source == SOURCE:
            matched = candidate.matched
    return matched


def empty_child(node: "CardNode", registries: Registries) -> "CardNode":
    """The child of a live wrapper that has no member: the template card with an empty list, built
    like `live_child` builds it. The presenter keeps it in the tree while `show_empty: false`
    hides it, so a membership change never needs a new tree. A template the builder makes no card
    from (a pop-up) gives a placeholder."""
    from hapanel.engine.importer.model import (  # model imports this module
        PolicyInputs,
        Provenance,
        _Builder,
    )

    param = node.fields.get("card_param")
    card: dict[str, Any] = {
        "type": "entities",
        param if isinstance(param, str) and param else _DEFAULT_PARAM: [],
        **_thaw(node.auto_template or {}),
    }
    path = f"{node.path}.card"
    builder = _Builder(registries, {}, PolicyInputs(_NoActions()), frozenset(), {}, frozenset())
    provenance = Provenance(wrapper_path=node.path, auto_entities=True)
    built = builder.cards([(card, path, provenance)], 1, ())
    if not built:
        return _placeholder_node(path, "template is not a card", provenance)
    return _without_actions(built[0])
