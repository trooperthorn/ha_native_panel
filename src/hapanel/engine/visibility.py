"""Runtime visibility evaluator (GUI-DESIGN.md E12).

`evaluate(conditions, host, store, ctx)` answers whether a card, badge or row is shown. The grammar
is the one `importer.entities` extracts and follows the frontend's common/validate-condition.ts
and the check functions beside it: `state`, `state_not`, `numeric_state`, `and`, `or`, `not`, the
legacy condition-less {entity, state, state_not}, and the client conditions `screen` (min-width and
max-width in px against the viewport width) and `user`.

The input is the frozen form from `importer.cards.clean_visibility` (tuples and mappingproxy) or
plain lists and dicts. An empty list is true. A conditional row has no host, so a state condition
with no entity and `host=None` reads 'unknown'.

Anything E12 does not list (`time`, `view_columns`, `template`, `sun`, `zone`, `device`,
`location`, an unknown kind, any other media feature, a malformed condition, a tree past the depth
bound) raises the internal `Unsupported` signal; `evaluate` turns it into 'visible' for the whole
list, which is today's behaviour for those cards. It logs the kind once per kind and never a value.
Children are evaluated without short-circuiting, so an unsupported kind anywhere in the list gives
the same answer whatever the states are.

Pure and read-only: no I/O, no service call, no Qt.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from hapanel.engine.ha.session import validate_entity_ids
from hapanel.engine.ha.store import EntityStore

log = logging.getLogger(__name__)

MAX_DEPTH = 32  # as importer.entities._MAX_DEPTH
UNKNOWN = "unknown"

_KNOWN_UNSUPPORTED = frozenset(
    {"time", "view_columns", "template", "sun", "zone", "device", "location"}
)
_logged: set[str] = set()


@dataclass(frozen=True)
class EvalContext:
    viewport_width: float
    user_id: str | None = field(default=None, repr=False)  # never in a repr or log


class Unsupported(Exception):
    """A condition E12 does not evaluate. `kind` is a fixed label, never a config value."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


def _is_seq(value: Any) -> bool:
    return isinstance(value, (list, tuple))


def _as_list(value: Any) -> list[Any]:
    return list(value) if _is_seq(value) else [value]


# JavaScript Number() on a string: trimmed, empty is 0, decimal with optional exponent, signed
# Infinity, and unsigned 0x/0o/0b integers; no underscores, no 'nan', no 'inf'.
_JS_SPACE = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008" \
    "\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_RADIX = re.compile(r"0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)")
_INFINITY = re.compile(r"[+-]?Infinity")
_BASES = {"x": 16, "o": 8, "b": 2}


def js_number(value: Any) -> float | None:
    """Number(value) as a float, or None where JavaScript gives NaN (or the type is not scalar)."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except OverflowError:  # an int beyond a double: JavaScript gives Infinity
            return math.inf if value > 0 else -math.inf
        return None if math.isnan(number) else number
    if not isinstance(value, str):
        return None
    text = value.strip(_JS_SPACE)
    if not text:
        return 0.0
    try:
        if _DECIMAL.fullmatch(text):
            return float(text)
        if _RADIX.fullmatch(text):
            return float(int(text[2:], _BASES[text[1].lower()]))
    except (ValueError, OverflowError):
        return None
    if _INFINITY.fullmatch(text):
        return -math.inf if text[0] == "-" else math.inf
    return None


def _entity_ref(value: Any) -> str | None:
    """A string that is a valid entity id and not a number (the extractor's rule), lowercased."""
    if not isinstance(value, str):
        return None
    try:
        float(value)
    except ValueError:
        pass
    else:
        return None
    try:
        (entity_id,) = validate_entity_ids([value])
    except ValueError:
        return None
    return entity_id


def _same(left: Any, right: Any) -> bool:
    """JavaScript includes(): a boolean never equals a number (Python has True == 1)."""
    if isinstance(left, bool) != isinstance(right, bool):
        return False
    return bool(left == right)


def _condition_entity(cond: Mapping[str, Any], host: str | None) -> str | None:
    entity = cond.get("entity", cond.get("entity_id"))
    if entity is None:
        entity = host
    return entity.lower() if isinstance(entity, str) else None


def _state_condition(cond: Mapping[str, Any], host: str | None, store: EntityStore) -> bool:
    if cond.get("state") is not None:
        wanted, negate = cond["state"], False
    elif cond.get("state_not") is not None:
        wanted, negate = cond["state_not"], True
    else:
        return False
    current: Any = UNKNOWN
    entity_id = _condition_entity(cond, host)
    entity = store.get(entity_id) if entity_id is not None else None
    if entity is not None:
        attribute = cond.get("attribute")
        current = entity.attributes.get(attribute) if isinstance(attribute, str) else entity.state
        if current is None:
            current = UNKNOWN
    matched = False
    for item in _as_list(wanted):
        if _same(item, current):
            matched = True
        ref = _entity_ref(item)
        other = store.get(ref) if ref is not None else None
        if other is not None and _same(other.state, current):
            matched = True
    return not matched if negate else matched


def _limit(raw: Any, store: EntityStore) -> float | None:
    """A numeric limit: a number, a numeric string, or an entity id (its state); else None."""
    ref = _entity_ref(raw)
    if ref is not None:
        other = store.get(ref)
        return js_number(other.state) if other is not None else None
    return js_number(raw)


def _numeric_condition(cond: Mapping[str, Any], host: str | None, store: EntityStore) -> bool:
    entity_id = _condition_entity(cond, host)
    entity = store.get(entity_id) if entity_id is not None else None
    if entity is None:
        return False
    attribute = cond.get("attribute")
    raw = entity.attributes.get(attribute) if isinstance(attribute, str) else entity.state
    value = js_number(raw)
    if value is None:
        return False
    above = _limit(cond["above"], store) if cond.get("above") is not None else None
    below = _limit(cond["below"], store) if cond.get("below") is not None else None
    if above is not None and not value > above:
        return False
    return not (below is not None and not value < below)


_MEDIA_PART = re.compile(r"\(\s*(min|max)-width\s*:\s*([0-9]+(?:\.[0-9]+)?)px\s*\)", re.IGNORECASE)
_AND = re.compile(r"\s+and\s+", re.IGNORECASE)


def _screen_condition(cond: Mapping[str, Any], ctx: EvalContext) -> bool:
    query = cond.get("media_query")
    if not isinstance(query, str):
        raise Unsupported("screen")
    parts = _AND.split(query.strip())
    if parts and parts[0].strip().lower() in ("screen", "all"):
        parts = parts[1:]
    if not parts:
        raise Unsupported("screen")
    width = ctx.viewport_width
    result = True
    for part in parts:
        match = _MEDIA_PART.fullmatch(part.strip())
        if match is None:
            raise Unsupported("screen")
        limit = float(match.group(2))
        if match.group(1).lower() == "min":
            result = result and width >= limit
        else:
            result = result and width <= limit
    return result


def _user_condition(cond: Mapping[str, Any], ctx: EvalContext) -> bool:
    users = cond.get("users")
    if not isinstance(users, (list, tuple)):
        raise Unsupported("user")
    return ctx.user_id is not None and ctx.user_id in users


def _children(cond: Mapping[str, Any], host: str | None, store: EntityStore, ctx: EvalContext,
              depth: int) -> list[bool] | None:
    """Results of every child (no short-circuit), or None when `conditions` is absent."""
    inner = cond.get("conditions")
    if inner is None:
        return None
    items = list(inner) if _is_seq(inner) else [inner]
    return [_one(item, host, store, ctx, depth + 1) for item in items]


def _one(cond: Any, host: str | None, store: EntityStore, ctx: EvalContext, depth: int) -> bool:
    if depth > MAX_DEPTH:
        raise Unsupported("depth")
    if not isinstance(cond, Mapping):
        raise Unsupported("malformed")
    kind = cond.get("condition")
    if kind is None:
        return _state_condition(cond, host, store)  # legacy form: neither key is false
    if not isinstance(kind, str):
        raise Unsupported("malformed")
    if kind == "state":
        return _state_condition(cond, host, store)
    if kind == "numeric_state":
        return _numeric_condition(cond, host, store)
    if kind in ("and", "or", "not"):
        results = _children(cond, host, store, ctx, depth)
        if results is None:
            return True
        if kind == "and":
            return all(results)
        if kind == "or":
            return any(results)
        return not all(results)
    if kind == "screen":
        return _screen_condition(cond, ctx)
    if kind == "user":
        return _user_condition(cond, ctx)
    raise Unsupported(kind if kind in _KNOWN_UNSUPPORTED else "unknown")


def evaluate(
    conditions: Any, host: str | None, store: EntityStore, ctx: EvalContext
) -> bool:
    """True when every condition holds; True for an empty list and for any unsupported kind."""
    if not conditions:
        return True
    items = list(conditions) if isinstance(conditions, Sequence) and not isinstance(
        conditions, (str, bytes)
    ) else [conditions]
    try:
        return all([_one(item, host, store, ctx, 0) for item in items])
    except Unsupported as signal:
        if signal.kind not in _logged:
            _logged.add(signal.kind)
            log.warning("visibility: condition kind %s is not evaluated; card stays visible",
                        signal.kind)
        return True
