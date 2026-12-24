"""Entity store fed by subscribe_entities (PLAN.md 4.4; ha-protocol.md 4.1).

Applies the compressed `a` (add or snapshot), `r` (remove) and `c` (change) events. Each entity is
an immutable EntityState; every apply builds a new record and returns the Changes it caused. The
store keeps Home Assistant's snapshot order, which `for_each` without `sort_by` follows.

Everything in an event is untrusted. Values are type-checked; a malformed entity record or delta is
logged (entity id only) and skipped, and the rest of the event is still applied.

Scrubbing at ingest (C35), for `a`, snapshots and `+` deltas alike: the `access_token` attribute of
camera entities is dropped, and an `entity_picture` that carries a query string is removed and
replaced by the flag attribute ENTITY_PICTURE_FLAG set to True. The picture address of a media
player is never kept, whatever its form: ENTITY_PICTURE_DIGEST takes its place, a value that
changes with it. `redact` renders an event or record
for log lines with entity ids and state lengths only.
"""

import enum
import hashlib
import logging
import math
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any

log = logging.getLogger(__name__)

ENTITY_PICTURE_FLAG = "entity_picture_has_token"
ENTITY_PICTURE_DIGEST = "entity_picture_digest"  # of a media player
_PICTURE_ATTRIBUTES = ("entity_picture", "entity_picture_local")  # a player's; both hold a token
_ENTITY_ID = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
_MAX_ID_LEN = 255
_UNSET = object()


class _Malformed(Exception):
    """An untrusted value had the wrong shape; the message is a fixed reason, never a value."""


def _freeze(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({str(k): _freeze(v) for k, v in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(v) for v in value)
    return value


@dataclass(frozen=True, slots=True)
class EntityState:
    entity_id: str
    state: str
    # Kept out of repr so a formatted record never prints attribute values, and out of hash
    # because a MappingProxyType is unhashable; equality still compares it.
    attributes: Mapping[str, Any] = field(default_factory=dict, repr=False, hash=False)
    context_id: str | None = None
    last_changed: float = 0.0
    last_updated: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "attributes", _freeze(dict(self.attributes)))


class ChangeKind(enum.Enum):
    ADDED = "added"
    CHANGED = "changed"
    REMOVED = "removed"


@dataclass(frozen=True, slots=True)
class Change:
    entity_id: str
    kind: ChangeKind
    changed_attribute_keys: frozenset[str] = frozenset()


def _safe_id(value: object) -> str:
    """An entity id that is safe to log; anything else prints as a fixed placeholder."""
    if isinstance(value, str) and len(value) <= _MAX_ID_LEN and _ENTITY_ID.fullmatch(value):
        return value
    return "<invalid-id>"


def redact(event: object) -> str:
    """Render an event or EntityState for a log line: ids and state lengths, no attribute values."""
    if isinstance(event, EntityState):
        return f"{event.entity_id}(state_len={len(event.state)})"
    if not isinstance(event, Mapping):
        return f"<{type(event).__name__}>"
    parts: list[str] = []
    added = event.get("a")
    if isinstance(added, Mapping):
        items = []
        for eid, rec in added.items():
            state = rec.get("s") if isinstance(rec, Mapping) else None
            length = len(state) if isinstance(state, str) else "?"
            items.append(f"{_safe_id(eid)}(state_len={length})")
        parts.append("a=[" + ", ".join(items) + "]")
    removed = event.get("r")
    if isinstance(removed, list):
        parts.append("r=[" + ", ".join(_safe_id(e) for e in removed) + "]")
    changed = event.get("c")
    if isinstance(changed, Mapping):
        items = []
        for eid, diff in changed.items():
            add = diff.get("+") if isinstance(diff, Mapping) else None
            state = add.get("s") if isinstance(add, Mapping) else None
            suffix = f"(state_len={len(state)})" if isinstance(state, str) else ""
            items.append(f"{_safe_id(eid)}{suffix}")
        parts.append("c=[" + ", ".join(items) + "]")
    return " ".join(parts) or "<empty>"


def _is_number(value: object) -> bool:
    """A finite int or float; NaN would never compare equal and make every diff a change."""
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _number(value: object, what: str) -> float:
    if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value):
        return float(value)
    raise _Malformed(what)


def _valid_id(value: object) -> str:
    if isinstance(value, str) and _safe_id(value) == value:
        return value
    raise _Malformed("entity id")


def _scrub(entity_id: str, attributes: Mapping[str, Any]) -> dict[str, Any]:
    """Copy untrusted attributes, dropping the camera token, flagging a tokenised picture and
    keeping only a digest of a media player's."""
    out: dict[str, Any] = {}
    is_camera = entity_id.startswith("camera.")
    is_player = entity_id.startswith("media_player.")
    for key, value in attributes.items():
        if not isinstance(key, str) or key in (ENTITY_PICTURE_FLAG, ENTITY_PICTURE_DIGEST):
            continue
        if is_camera and key == "access_token":
            continue
        if is_player and key in _PICTURE_ATTRIBUTES:
            if key == "entity_picture" and isinstance(value, str) and value:
                raw = value.encode("utf-8", "surrogatepass")
                out[ENTITY_PICTURE_DIGEST] = hashlib.blake2b(raw, digest_size=8).hexdigest()
            continue
        if key == "entity_picture":
            if isinstance(value, str) and "?" in value:
                out[ENTITY_PICTURE_FLAG] = True
                continue
            if value is not None and not isinstance(value, str):
                continue
        out[key] = value
    return out


def _context_id(raw: object) -> str | None:
    if raw is None:
        return None
    if isinstance(raw, str):
        return raw
    if isinstance(raw, Mapping):
        cid = raw.get("id")
        if cid is None or isinstance(cid, str):
            return cid
    raise _Malformed("context")


def _iso_seconds(value: object, what: str) -> float:
    """An ISO 8601 time string as epoch seconds; a time with no offset is read as UTC."""
    if not isinstance(value, str):
        raise _Malformed(what)
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise _Malformed(what) from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return _number(moment.timestamp(), what)


def _parse_full_state(raw: object) -> EntityState:
    if not isinstance(raw, Mapping):
        raise _Malformed("record")
    entity_id = _valid_id(raw.get("entity_id"))
    state, attrs = raw.get("state"), raw.get("attributes", {})
    if not isinstance(state, str) or not isinstance(attrs, Mapping):
        raise _Malformed("record fields")
    last_changed = _iso_seconds(raw.get("last_changed"), "last_changed")
    last_updated = (
        last_changed
        if raw.get("last_updated") is None
        else _iso_seconds(raw.get("last_updated"), "last_updated")
    )
    return EntityState(
        entity_id=entity_id,
        state=state,
        attributes=_scrub(entity_id, attrs),
        context_id=_context_id(raw.get("context")),
        last_changed=last_changed,
        last_updated=last_updated,
    )


def states_from_get_states(payload: object) -> Mapping[str, EntityState]:
    """Parse the full `get_states` result (a list of state objects) into EntityStates by id.

    Ids are checked as the compressed parser does and attributes are scrubbed the same way (C35).
    A malformed entry is skipped and logged by entity id only; a payload that is not a list gives
    an empty mapping.
    """
    if not isinstance(payload, list):
        log.warning("store: get_states payload is not a list, skipped")
        return {}
    out: dict[str, EntityState] = {}
    for raw in payload:
        try:
            state = _parse_full_state(raw)
        except (_Malformed, RecursionError) as exc:
            entity_id = raw.get("entity_id") if isinstance(raw, Mapping) else None
            log.warning("store: malformed state for %s skipped (%s)", _safe_id(entity_id), exc)
            continue
        out[state.entity_id] = state
    return out


def _parse_record(entity_id: str, raw: object) -> EntityState:
    if not isinstance(raw, Mapping):
        raise _Malformed("record")
    state, attrs = raw.get("s"), raw.get("a", {})
    if not isinstance(state, str) or not isinstance(attrs, Mapping):
        raise _Malformed("record fields")
    lc = _number(raw.get("lc"), "lc")
    lu = _number(raw.get("lu", lc), "lu")
    return EntityState(
        entity_id=entity_id,
        state=state,
        attributes=_scrub(entity_id, attrs),
        context_id=_context_id(raw.get("c")),
        last_changed=lc,
        last_updated=lu,
    )


def _apply_delta(old: EntityState, diff: object) -> EntityState:
    if not isinstance(diff, Mapping):
        raise _Malformed("delta")
    plus, minus = diff.get("+", {}), diff.get("-", {})
    if not isinstance(plus, Mapping) or not isinstance(minus, Mapping):
        raise _Malformed("delta parts")
    state, last_changed, last_updated = old.state, old.last_changed, old.last_updated
    context_id = old.context_id
    if "s" in plus:
        if not isinstance(plus["s"], str):
            raise _Malformed("s")
        state = plus["s"]
    if "lc" in plus:
        if not _is_number(plus["lc"]):
            raise _Malformed("lc")
        last_changed = last_updated = float(plus["lc"])
    elif "lu" in plus:
        if not _is_number(plus["lu"]):
            raise _Malformed("lu")
        last_updated = float(plus["lu"])
    if "c" in plus:
        raw = plus["c"]
        if isinstance(raw, str):
            context_id = raw
        elif isinstance(raw, Mapping):
            if "id" in raw:
                if not isinstance(raw["id"], str):
                    raise _Malformed("context id")
                context_id = raw["id"]
        else:
            raise _Malformed("context")
    attrs = dict(old.attributes)
    removed = minus.get("a", [])
    if not isinstance(removed, list) or not all(isinstance(k, str) for k in removed):
        raise _Malformed("removed attributes")
    for key in removed:
        attrs.pop(key, None)
        if key == "entity_picture":
            attrs.pop(ENTITY_PICTURE_FLAG, None)
            attrs.pop(ENTITY_PICTURE_DIGEST, None)
    added = plus.get("a", {})
    if not isinstance(added, Mapping):
        raise _Malformed("attributes")
    scrubbed = _scrub(old.entity_id, added)
    if "entity_picture" in added:
        attrs.pop(ENTITY_PICTURE_DIGEST, None)
    if "entity_picture" in scrubbed:
        attrs.pop(ENTITY_PICTURE_FLAG, None)
    if ENTITY_PICTURE_FLAG in scrubbed:
        attrs.pop("entity_picture", None)
    attrs.update(scrubbed)
    return EntityState(old.entity_id, state, attrs, context_id, last_changed, last_updated)


def _diff_keys(old: Mapping[str, Any], new: Mapping[str, Any]) -> frozenset[str]:
    keys = set(old) | set(new)
    return frozenset(k for k in keys if old.get(k, _UNSET) != new.get(k, _UNSET))


class EntityStore:
    """Current state of every visible entity, in Home Assistant's order."""

    def __init__(self) -> None:
        self._states: dict[str, EntityState] = {}

    def __len__(self) -> int:
        return len(self._states)

    def __contains__(self, entity_id: object) -> bool:
        return entity_id in self._states

    def __iter__(self) -> Iterator[str]:
        return iter(self._states)

    def get(self, entity_id: str) -> EntityState | None:
        return self._states.get(entity_id)

    def states(self) -> list[EntityState]:
        return list(self._states.values())

    def _set(self, new: EntityState) -> Change | None:
        old = self._states.get(new.entity_id)
        if old is None:
            self._states[new.entity_id] = new
            return Change(new.entity_id, ChangeKind.ADDED, frozenset(new.attributes))
        if old == new:
            return None
        self._states[new.entity_id] = new
        return Change(new.entity_id, ChangeKind.CHANGED, _diff_keys(old.attributes, new.attributes))

    def apply(self, event: object) -> list[Change]:
        """Apply one subscribe_entities event and return the changes it caused."""
        if not isinstance(event, Mapping):
            log.warning("store: event is not an object, skipped")
            return []
        changes: list[Change] = []
        added = event.get("a")
        if isinstance(added, Mapping):
            for entity_id, raw in added.items():
                change = self._ingest(entity_id, raw)
                if change is not None:
                    changes.append(change)
        elif added is not None:
            log.warning("store: malformed 'a' skipped: %s", redact(event))
        changed = event.get("c")
        if isinstance(changed, Mapping):
            for entity_id, diff in changed.items():
                change = self._change(entity_id, diff)
                if change is not None:
                    changes.append(change)
        elif changed is not None:
            log.warning("store: malformed 'c' skipped: %s", redact(event))
        removed = event.get("r")
        if isinstance(removed, list):
            for entity_id in removed:
                if isinstance(entity_id, str) and self._states.pop(entity_id, None) is not None:
                    changes.append(Change(entity_id, ChangeKind.REMOVED))
                else:
                    log.warning("store: remove of unknown entity %s ignored", _safe_id(entity_id))
        elif removed is not None:
            log.warning("store: malformed 'r' skipped: %s", redact(event))
        return changes

    def _ingest(self, entity_id: object, raw: object) -> Change | None:
        try:
            return self._set(_parse_record(_valid_id(entity_id), raw))
        except (_Malformed, RecursionError) as exc:
            log.warning("store: malformed record for %s skipped (%s)", _safe_id(entity_id), exc)
            return None

    def _change(self, entity_id: object, diff: object) -> Change | None:
        old = self._states.get(entity_id) if isinstance(entity_id, str) else None
        if old is None:
            log.warning("store: change for unknown entity %s ignored", _safe_id(entity_id))
            return None
        try:
            return self._set(_apply_delta(old, diff))
        except (_Malformed, RecursionError) as exc:
            log.warning("store: malformed delta for %s skipped (%s)", _safe_id(entity_id), exc)
            return None

    def replace(self, snapshot: object) -> list[Change]:
        """Swap in a new snapshot (the `a` object of the first event); return only what differs.

        Entities missing from the snapshot are removed. The new snapshot's order becomes the
        store's order. A snapshot that is not an object is logged and leaves the store unchanged.
        """
        if not isinstance(snapshot, Mapping):
            log.warning("store: snapshot is not an object, skipped")
            return []
        old = self._states
        new: dict[str, EntityState] = {}
        for entity_id, raw in snapshot.items():
            try:
                new[_valid_id(entity_id)] = _parse_record(entity_id, raw)
            except (_Malformed, RecursionError) as exc:
                log.warning("store: malformed record for %s skipped (%s)", _safe_id(entity_id), exc)
        changes: list[Change] = []
        for entity_id, state in new.items():
            before = old.get(entity_id)
            if before is None:
                changes.append(Change(entity_id, ChangeKind.ADDED, frozenset(state.attributes)))
            elif before != state:
                keys = _diff_keys(before.attributes, state.attributes)
                changes.append(Change(entity_id, ChangeKind.CHANGED, keys))
        changes.extend(Change(e, ChangeKind.REMOVED) for e in old if e not in new)
        self._states = new
        return changes
