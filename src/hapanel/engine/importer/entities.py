"""Entity extractor and the visibility condition grammar (PLAN.md 4.2 step 8, 5.4).

`extract_entities(type, fields)` returns `EntityRefs(ids, candidate_sets, unsupported,
placeholder_reason)` for one card. `fields` is `CardValidation.fields` (schema-validated known
fields); for `custom:decluttering-card`, which has no schema, it is the raw config so that
`for_each` can be read.

What is read:

- `entity`, `entities` rows (a string or a map with `entity`, a `conditional` row with `conditions`
  and `row`, a `buttons` row with `entities`), `camera_image`, `image_entity`, `entity_ids`;
- heading `badges` and the legacy heading `entities` key, which the frontend migrates into
  `badges` (cards/hui-heading-card.ts:28-36);
- bubble-card `entity`, `sub_button[].entity` (a list, or the sectioned map main and bottom);
- per custom card: mini-media-player and alarmo-card `entity`, universal-remote-card
  `media_player_id`, `remote_id` and `keyboard_id`, windrose-card `wind_direction_entity.entity`
  and `windspeed_entities[].entity`, html-template-card `entities`, power-flow-card-plus every
  `entity` key under `entities` (a string, or a map such as {consumption, production});
- `visibility` conditions, and the `conditions` of a conditional card.

A `conditional` row has no host entity for its conditions, as in the frontend (the row's own entity
is not borrowed, conditional-listener-mixin.ts:58, hui-conditional-row.ts:15-37), so a state
condition without `entity` is recorded in `unsupported`; the visibility-evaluation slice must treat
it the same way. A row map with neither `type` nor `entity`, a non-map `sub_button` item, a non-list
`sub_button`, `features` or area-controls `controls` value is also recorded in `unsupported`.

What is not read: tile features add nothing, because they act on the tile's own entity
(card-features/types.ts:420-423); the one exception is `area-controls`, whose `controls[].entity_id`
ids are added. Entities named by actions are carried on ActionSpec by card-actions and added by
model-core, so no action key is read here. Child cards (`cards`, `card`) belong to the model.

`custom:auto-entities` and a decluttering `for_each` return a CandidateSet (the selector), never
ids; the auto-entities and model slices resolve them.

Ids are lowercased and checked with `validate_entity_ids`. A bad id, or a value of the wrong type
where an id belongs, is recorded in `unsupported` as a path (`entities[2].entity`) and never by
value, and never raises. In a condition's state, state_not, above and below values, a string is
an entity reference only when it is a valid entity id that is not a number (the frontend checks
`isValidEntityId`, which also accepts `1.5`); any other string is a literal and is not recorded.

The condition grammar follows common/validate-condition.ts:28-205: `state` and `numeric_state`
with `entity` (or `entity_id`) falling back to the host entity; `and`, `or` and `not` with
`conditions` as one item or a list; the legacy condition-less {entity, state, state_not}; and the
client conditions `screen`, `user`, `time` and `view_columns`, which hold no entity. Any other kind
(`template`, `sun`, `zone`, `device`, `location`, or an unknown name) sets `placeholder_reason`
to a text naming the kind (known kinds) or the path (unknown), never a value.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hapanel.engine.ha.session import validate_entity_ids

_MAX_DEPTH = 32
_CLIENT_CONDITIONS = frozenset({"screen", "user", "time", "view_columns"})
_LOGIC_CONDITIONS = frozenset({"and", "or", "not"})
_UNSUPPORTED_CONDITIONS = frozenset({"template", "sun", "zone", "device", "location"})


@dataclass(frozen=True)
class CandidateSet:
    """A selector whose matching entity ids are resolved later (auto-entities, for_each)."""

    source: str  # "auto-entities" or "for_each"
    selector: Mapping[str, Any]
    path: str
    matched: tuple[str, ...] = ()  # entity ids the selector matched, once resolved


@dataclass(frozen=True)
class EntityRefs:
    ids: tuple[str, ...] = ()
    candidate_sets: tuple[CandidateSet, ...] = ()
    unsupported: tuple[str, ...] = ()  # key paths, never values
    placeholder_reason: str = ""  # non-empty: the card is a PLACEHOLDER with this reason


class _Acc:
    def __init__(self) -> None:
        self.ids: list[str] = []
        self.candidates: list[CandidateSet] = []
        self.unsupported: list[str] = []
        self.reason = ""

    def bad(self, path: str) -> None:
        if path not in self.unsupported:
            self.unsupported.append(path)

    def add(self, raw: Any, path: str) -> None:
        if not isinstance(raw, str):
            self.bad(path)
            return
        try:
            (entity_id,) = validate_entity_ids([raw])
        except ValueError:
            self.bad(path)
            return
        if entity_id not in self.ids:
            self.ids.append(entity_id)

    def add_if_id(self, raw: Any) -> None:
        """A state or limit value: an entity reference only if it is an id and not a number."""
        if not isinstance(raw, str):
            return
        try:
            float(raw)
        except ValueError:
            pass
        else:
            return
        try:
            (entity_id,) = validate_entity_ids([raw])
        except ValueError:
            return
        if entity_id not in self.ids:
            self.ids.append(entity_id)

    def placeholder(self, reason: str) -> None:
        if not self.reason:
            self.reason = reason

    def result(self) -> EntityRefs:
        return EntityRefs(
            tuple(self.ids), tuple(self.candidates), tuple(self.unsupported), self.reason
        )


def _values(raw: Any) -> list[Any]:
    return list(raw) if isinstance(raw, list) else [raw]


def _condition(acc: _Acc, cond: Any, host: str | None, path: str, depth: int) -> None:
    if depth > _MAX_DEPTH:
        acc.bad(path)
        return
    if not isinstance(cond, dict):
        acc.bad(path)
        return
    kind = cond.get("condition")
    if kind is None:
        # Legacy condition-less form: {entity, state, state_not}.
        if "entity" in cond and ("state" in cond or "state_not" in cond):
            kind = "state"
        else:
            acc.bad(path)
            return
    if not isinstance(kind, str):
        acc.bad(f"{path}.condition")
        return
    if kind in ("state", "numeric_state"):
        entity = cond.get("entity", cond.get("entity_id"))
        if entity is None:
            entity = host
        if entity is None:
            acc.bad(f"{path}.entity")
        else:
            acc.add(entity, f"{path}.entity")
        keys = ("state", "state_not") if kind == "state" else ("above", "below")
        for key in keys:
            if key in cond:
                for value in _values(cond[key]):
                    acc.add_if_id(value)
    elif kind in _LOGIC_CONDITIONS:
        inner = cond.get("conditions")
        if isinstance(inner, dict):
            _condition(acc, inner, host, f"{path}.conditions", depth + 1)
        elif isinstance(inner, list):
            for index, item in enumerate(inner):
                _condition(acc, item, host, f"{path}.conditions[{index}]", depth + 1)
        else:
            acc.bad(f"{path}.conditions")
    elif kind in _CLIENT_CONDITIONS:
        pass
    elif kind in _UNSUPPORTED_CONDITIONS:
        acc.placeholder(f"unsupported condition kind: {kind}")
    else:
        acc.placeholder(f"unknown condition kind at {path}.condition")


def _conditions(acc: _Acc, conditions: Any, host: str | None, path: str) -> None:
    if not isinstance(conditions, list):
        acc.bad(path)
        return
    for index, cond in enumerate(conditions):
        _condition(acc, cond, host, f"{path}[{index}]", 0)


def extract_visibility(
    conditions: Any, host_entity: str | None = None, path: str = "visibility"
) -> EntityRefs:
    """Entities named by a visibility list (on a card, section or badge) or a conditions list."""
    acc = _Acc()
    _conditions(acc, conditions, host_entity if isinstance(host_entity, str) else None, path)
    return acc.result()


def _entity_of(node: Any) -> str | None:
    if isinstance(node, str):
        return node
    if isinstance(node, dict) and isinstance(node.get("entity"), str):
        return str(node["entity"])
    return None


def _row(acc: _Acc, row: Any, path: str, depth: int = 0) -> None:
    if depth > _MAX_DEPTH:
        acc.bad(path)
        return
    if isinstance(row, str):
        acc.add(row, path)
        return
    if not isinstance(row, dict):
        acc.bad(path)
        return
    row_type = row.get("type")
    if row_type == "conditional":
        inner = row.get("row")
        if "conditions" in row:
            _conditions(acc, row["conditions"], None, f"{path}.conditions")
        else:
            acc.bad(f"{path}.conditions")
        if inner is None:
            acc.bad(f"{path}.row")
        else:
            _row(acc, inner, f"{path}.row", depth + 1)
    elif row_type == "buttons":
        buttons = row.get("entities")
        if isinstance(buttons, list):
            for index, button in enumerate(buttons):
                _row(acc, button, f"{path}.entities[{index}]", depth + 1)
    elif "entity" in row:
        acc.add(row["entity"], f"{path}.entity")
    elif row_type is None:
        acc.bad(path)


def _rows(acc: _Acc, rows: Any, path: str) -> None:
    if not isinstance(rows, list):
        acc.bad(path)
        return
    for index, row in enumerate(rows):
        _row(acc, row, f"{path}[{index}]")


def _badges(acc: _Acc, badges: Any, path: str) -> None:
    """Heading badges and view badges: a string or a map with `entity` and `visibility`."""
    if not isinstance(badges, list):
        acc.bad(path)
        return
    for index, badge in enumerate(badges):
        where = f"{path}[{index}]"
        if isinstance(badge, str):
            acc.add(badge, where)
        elif isinstance(badge, dict):
            host = None
            if "entity" in badge:
                acc.add(badge["entity"], f"{where}.entity")
                host = _entity_of(badge)
            if "visibility" in badge:
                _conditions(acc, badge["visibility"], host, f"{where}.visibility")
        else:
            acc.bad(where)


def extract_view_badges(badges: Any, path: str = "badges") -> EntityRefs:
    """Entities named by a view's `badges` list (strings or maps, data/lovelace/config/badge.ts)."""
    acc = _Acc()
    _badges(acc, badges, path)
    return acc.result()


def _features(acc: _Acc, features: Any, path: str) -> None:
    if not isinstance(features, list):
        acc.bad(path)
        return
    for index, feature in enumerate(features):
        if not isinstance(feature, dict) or feature.get("type") != "area-controls":
            continue
        controls = feature.get("controls")
        if not isinstance(controls, list):
            acc.bad(f"{path}[{index}].controls")
            continue
        for c_index, control in enumerate(controls):
            if not isinstance(control, dict) or "entity_id" not in control:
                continue
            where = f"{path}[{index}].controls[{c_index}].entity_id"
            for value in _values(control["entity_id"]):
                acc.add(value, where)


def _sub_buttons(acc: _Acc, sub: Any, card_entity: str | None, path: str) -> None:
    if isinstance(sub, dict):
        for section in ("main", "bottom"):
            if section in sub:
                _sub_buttons(acc, sub[section], card_entity, f"{path}.{section}")
        return
    if not isinstance(sub, list):
        acc.bad(path)
        return
    for index, button in enumerate(sub):
        where = f"{path}[{index}]"
        if not isinstance(button, dict):
            acc.bad(where)
            continue
        host = card_entity
        if "entity" in button:
            acc.add(button["entity"], f"{where}.entity")
            host = _entity_of(button)
        if "visibility" in button:
            _conditions(acc, button["visibility"], host, f"{where}.visibility")


def _walk_entity_keys(acc: _Acc, node: Any, path: str, depth: int = 0) -> None:
    """Every `entity` key under a node; a map value (consumption, production) gives its strings."""
    if depth > _MAX_DEPTH:
        acc.bad(path)
        return
    if isinstance(node, dict):
        for key, value in node.items():
            where = f"{path}.{key}"
            if key == "entity" or (key == "entity_generator" and path.endswith("power_outage")):
                if isinstance(value, dict):
                    for sub_key, sub_value in value.items():
                        acc.add(sub_value, f"{where}.{sub_key}")
                else:
                    acc.add(value, where)
            else:
                _walk_entity_keys(acc, value, where, depth + 1)
    elif isinstance(node, list):
        for index, item in enumerate(node):
            _walk_entity_keys(acc, item, f"{path}[{index}]", depth + 1)


def _custom(acc: _Acc, card_type: str, fields: Mapping[str, Any]) -> None:
    if card_type == "custom:power-flow-card-plus":
        # UNVERIFIED: the card's source was not read; entity keys follow its README.
        _walk_entity_keys(acc, fields.get("entities"), "entities")
    elif card_type == "custom:windrose-card":
        wind = fields.get("wind_direction_entity")
        if isinstance(wind, dict) and "entity" in wind:
            acc.add(wind["entity"], "wind_direction_entity.entity")
        speeds = fields.get("windspeed_entities")
        if isinstance(speeds, list):
            for index, item in enumerate(speeds):
                if isinstance(item, dict) and "entity" in item:
                    acc.add(item["entity"], f"windspeed_entities[{index}].entity")
    elif card_type == "custom:universal-remote-card":
        for key in ("media_player_id", "remote_id", "keyboard_id"):
            if key in fields:
                acc.add(fields[key], key)
    elif card_type == "custom:hapanel-home":
        for key, name in (("rooms", "climate"), ("devices", "entities")):
            entries = fields.get(key)
            for index, item in enumerate(entries if isinstance(entries, list) else ()):
                ids = item.get(name) if isinstance(item, dict) else None
                for raw in ids if isinstance(ids, list) else ():
                    acc.add(raw, f"{key}[{index}].{name}")
    elif card_type == "custom:auto-entities":
        flt = fields.get("filter")
        selector = {"filter": flt} if isinstance(flt, dict) else {}
        acc.candidates.append(CandidateSet("auto-entities", selector, "filter"))
    elif card_type == "custom:decluttering-card":
        spec = fields.get("for_each")
        if isinstance(spec, dict):
            acc.candidates.append(CandidateSet("for_each", spec, "for_each"))
        elif "for_each" in fields:
            acc.bad("for_each")


def extract_entities(card_type: str, fields: Mapping[str, Any]) -> EntityRefs:
    """Entity ids, candidate sets and unsupported references of one card. Never raises."""
    acc = _Acc()
    host: str | None = None
    if "entity" in fields:
        # A card's own `entity` is the host of its visibility conditions.
        acc.add(fields["entity"], "entity")
        host = _entity_of(fields)
    if card_type == "heading":
        # The legacy `entities` key is migrated into `badges` by the frontend.
        if "entities" in fields:
            _badges(acc, fields["entities"], "entities")
        if "badges" in fields:
            _badges(acc, fields["badges"], "badges")
    elif card_type == "conditional":
        if "conditions" in fields:
            _conditions(acc, fields["conditions"], None, "conditions")
        else:
            acc.bad("conditions")
    elif card_type != "custom:power-flow-card-plus" and "entities" in fields:
        _rows(acc, fields["entities"], "entities")
    for key in ("camera_image", "image_entity"):
        if key in fields:
            acc.add(fields[key], key)
    if "entity_ids" in fields:
        for value in _values(fields["entity_ids"]):
            acc.add(value, "entity_ids")
    if "features" in fields:
        _features(acc, fields["features"], "features")
    if card_type == "custom:bubble-card" and "sub_button" in fields:
        _sub_buttons(acc, fields["sub_button"], host, "sub_button")
    _custom(acc, card_type, fields)
    if "visibility" in fields:
        _conditions(acc, fields["visibility"], host, "visibility")
    return acc.result()
