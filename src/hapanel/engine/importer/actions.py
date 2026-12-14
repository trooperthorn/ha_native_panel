"""Action extractor (PLAN.md 7.1, cards review CR2 and CR3).

`extract_actions(card_type, fields)` returns one `ActionEntry(path, spec)` per action slot of a
card: the explicit keys, and the frontend's implicit defaults where a key is absent.

Keys read: `tap_action`, `hold_action`, `double_tap_action`, `icon_tap_action`, `icon_hold_action`
and `icon_double_tap_action` (hui-tile-card.ts:321-325); bubble `button_action.*`; and
`sub_button[].*_action` (a list, or the sectioned map main and bottom). Heading badges are read
the same way, under `badges` and the legacy `entities` key the frontend migrates into it.

Action kinds (handle-action.ts:50-209):

- `toggle` acts on `config.entity` only (:167-168); without it the spec is refused,
  "toggle without entity". `services` holds the frontend's pair (toggle-entity.ts:9-10,
  common/const.ts:88, turn-on-off-entity.ts:21-26, get_toggle_action.ts:16-71): lock
  unlock/lock, cover open_cover/close_cover, valve open_valve/close_valve, button and
  input_button press, scene turn_on, group homeassistant.turn_on/turn_off, every other domain
  turn_on/turn_off. A one-service domain lists the service once. model-core classes each service.
- `more-info` takes `action.entity`, else `config.entity`, else `camera_image`, else
  `image_entity` (:110-114); with none the spec is refused, "more-info without entity".
- `perform-action` and `call-service`: `service` is `perform_action` or `service`; `data` is
  `data` when present, otherwise `service_data`, never merged (:180-196; action.ts:7-16).
- `navigate` keeps `navigation_path`; the model resolves it.
- `none` is kept. `url`, `fire-dom-event`, `assist` and any unknown action are refused, each
  with a reason.
- `confirmation` is a flag: any JavaScript-truthy value prompts (handle-action.ts:56-62;
  action.ts:53-63). The text map is not kept.

Targets (perform-action only): `target_entity_ids` is the union of `target.entity_id` and
`data.entity_id` (a string, a comma string or a list; stripped, lowercased, validated). A
`device_id`, `area_id`, `floor_id`, `label_id` or `exclude` key in `target` or `data`, or an entity
id of `all` or `none`, refuses the action with reason "non-entity target".

Implicit defaults, only when the key is absent and the card has an entity: tile tap is more-info
and icon tap is toggle for fan, input_boolean, light, switch, group, automation, humidifier,
valve, button, input_button and scene, none for other domains (tile-card-helpers.ts:10-25;
common/const.ts:102-111); a heading card's tap is none (hui-heading-card.ts:69-74); a heading
entity badge's tap, hold and double tap are none (hui-entity-heading-badge.ts:30-35); any other
card's tap is more-info (handle-action.ts:50-54). Hold and double tap are never implied.

Reasons name keys and kinds, never values. This module never raises on card content.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from hapanel.engine.ha.session import validate_entity_ids

_TILE_ICON_TOGGLE_DOMAINS = frozenset({
    "fan", "input_boolean", "light", "switch", "group", "automation", "humidifier", "valve",
    "button", "input_button", "scene",
})
_TOGGLE_PAIRS: dict[str, tuple[str, ...]] = {
    "lock": ("lock.unlock", "lock.lock"),
    "cover": ("cover.open_cover", "cover.close_cover"),
    "valve": ("valve.open_valve", "valve.close_valve"),
    "button": ("button.press",),
    "input_button": ("input_button.press",),
    "scene": ("scene.turn_on",),
    "group": ("homeassistant.turn_on", "homeassistant.turn_off"),
}
_NON_ENTITY_KEYS = ("device_id", "area_id", "floor_id", "label_id", "exclude")
_SLOTS = (
    "tap_action", "hold_action", "double_tap_action",
    "icon_tap_action", "icon_hold_action", "icon_double_tap_action",
)
_BADGE_SLOTS = ("tap_action", "hold_action", "double_tap_action")
_REFUSED_KINDS = {
    "url": "url action is not supported",
    "fire-dom-event": "fire-dom-event action is not supported",
    "assist": "assist action is not supported",
}


@dataclass(frozen=True)
class ActionSpec:
    kind: str  # toggle | more_info | navigate | perform_action | none | refused
    entity_id: str | None = None
    services: tuple[str, ...] = ()
    target_entity_ids: frozenset[str] = frozenset()
    data: Mapping[str, Any] | None = None
    confirmation: bool = False
    reason: str = ""
    # (service, class) pairs; the class type is defined in action-policy, filled by model-core.
    gate_classes: tuple[tuple[str, Any], ...] = ()
    navigation_path: str | None = None


@dataclass(frozen=True)
class ActionEntry:
    path: str
    spec: ActionSpec


def _refused(reason: str) -> ActionSpec:
    return ActionSpec("refused", reason=reason)


def _truthy(value: Any) -> bool:
    """JavaScript truthiness: a map or list is true even when empty."""
    if value is None or value is False:
        return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value == value and value != 0
    if isinstance(value, str):
        return value != ""
    return True


def _entity(raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw:
        return None
    try:
        (entity_id,) = validate_entity_ids([raw.strip()])
    except ValueError:
        return None
    return entity_id


def _toggle_services(entity_id: str) -> tuple[str, ...]:
    domain = entity_id.split(".", 1)[0]
    return _TOGGLE_PAIRS.get(domain, (f"{domain}.turn_on", f"{domain}.turn_off"))


def _target_ids(*sources: Any) -> frozenset[str] | None:
    """Union of entity_id values; None when a source holds a value that is not an entity."""
    out: set[str] = set()
    for source in sources:
        if source is None:
            continue
        parts = source if isinstance(source, list) else [source]
        for part in parts:
            if not isinstance(part, str):
                return None
            for piece in part.split(","):
                piece = piece.strip().lower()
                if not piece:
                    continue
                if piece in ("all", "none"):
                    return None
                try:
                    (entity_id,) = validate_entity_ids([piece])
                except ValueError:
                    return None
                out.add(entity_id)
    return frozenset(out)


def _perform(action: Mapping[str, Any], confirmation: bool) -> ActionSpec:
    service = action.get("perform_action")
    if service is None:
        service = action.get("service")
    if not isinstance(service, str) or service.count(".") != 1 or not all(
        service.split(".")
    ):
        return _refused("perform-action without a valid service")
    data = action.get("data")
    if data is None:
        data = action.get("service_data")
    if data is not None and not isinstance(data, dict):
        return _refused("perform-action data is not a map")
    target = action.get("target")
    if target is not None and not isinstance(target, dict):
        return _refused("perform-action target is not a map")
    for holder in (target, data):
        if holder and any(key in holder for key in _NON_ENTITY_KEYS):
            return _refused("non-entity target")
    ids = _target_ids(
        target.get("entity_id") if target else None,
        data.get("entity_id") if data else None,
    )
    if ids is None:
        return _refused("non-entity target")
    return ActionSpec(
        "perform_action", services=(service.lower(),), target_entity_ids=ids,
        data=dict(data) if data else {}, confirmation=confirmation,
    )


def _spec(action: Any, config: Mapping[str, Any]) -> ActionSpec:
    if not isinstance(action, dict):
        return _refused("action is not a map")
    confirmation = _truthy(action.get("confirmation"))
    kind = action.get("action")
    if kind == "none":
        return ActionSpec("none")
    if kind == "toggle":
        entity_id = _entity(config.get("entity"))
        if entity_id is None:
            return _refused("toggle without entity")
        return ActionSpec(
            "toggle", entity_id, _toggle_services(entity_id), confirmation=confirmation
        )
    if kind == "more-info":
        for raw in (
            action.get("entity"), config.get("entity"),
            config.get("camera_image"), config.get("image_entity"),
        ):
            entity_id = _entity(raw)
            if entity_id is not None:
                return ActionSpec("more_info", entity_id, confirmation=confirmation)
        return _refused("more-info without entity")
    if kind in ("perform-action", "call-service"):
        return _perform(action, confirmation)
    if kind == "navigate":
        path = action.get("navigation_path")
        if not isinstance(path, str) or not path:
            return _refused("navigate without navigation_path")
        return ActionSpec("navigate", navigation_path=path, confirmation=confirmation)
    if isinstance(kind, str) and kind in _REFUSED_KINDS:
        return _refused(_REFUSED_KINDS[kind])
    if not isinstance(kind, str):
        return _refused("action has no action key")
    return _refused("unknown action")


def _slots(
    out: list[ActionEntry], holder: Mapping[str, Any], config: Mapping[str, Any], path: str,
    slots: tuple[str, ...], defaults: Mapping[str, ActionSpec | None],
) -> None:
    for slot in slots:
        where = f"{path}{slot}"
        if slot in holder and holder[slot] is not None:
            out.append(ActionEntry(where, _spec(holder[slot], config)))
        else:
            default = defaults.get(slot)
            if default is not None:
                out.append(ActionEntry(where, default))


def _sub_buttons(
    out: list[ActionEntry], sub: Any, card: Mapping[str, Any], path: str
) -> None:
    if isinstance(sub, dict):
        for section in ("main", "bottom"):
            if section in sub:
                _sub_buttons(out, sub[section], card, f"{path}.{section}")
        return
    if not isinstance(sub, list):
        return
    for index, button in enumerate(sub):
        if not isinstance(button, dict):
            continue
        config = dict(card)
        if "entity" in button:
            config["entity"] = button["entity"]
        _slots(out, button, config, f"{path}[{index}].", _BADGE_SLOTS, {})


def _badges(out: list[ActionEntry], badges: Any, path: str) -> None:
    if not isinstance(badges, list):
        return
    none = ActionSpec("none")
    for index, badge in enumerate(badges):
        if not isinstance(badge, dict):
            continue
        is_entity = badge.get("type", "entity") == "entity"
        defaults = {slot: none for slot in _BADGE_SLOTS} if is_entity else {}
        _slots(out, badge, badge, f"{path}[{index}].", _BADGE_SLOTS, defaults)


def extract_actions(card_type: str, fields: Mapping[str, Any]) -> tuple[ActionEntry, ...]:
    """Every action slot of one card, explicit or implied, in a fixed order."""
    out: list[ActionEntry] = []
    has_entity = _entity(fields.get("entity")) is not None
    defaults: dict[str, ActionSpec | None] = {}
    if card_type == "heading":
        defaults["tap_action"] = ActionSpec("none")
    elif has_entity:
        defaults["tap_action"] = ActionSpec("more_info", _entity(fields.get("entity")))
        if card_type == "tile":
            domain = str(_entity(fields.get("entity"))).split(".", 1)[0]
            entity_id = str(_entity(fields.get("entity")))
            defaults["icon_tap_action"] = (
                ActionSpec("toggle", entity_id, _toggle_services(entity_id))
                if domain in _TILE_ICON_TOGGLE_DOMAINS
                else ActionSpec("none")
            )
    _slots(out, fields, fields, "", _SLOTS, defaults)
    button_action = fields.get("button_action")
    if isinstance(button_action, dict):
        _slots(out, button_action, fields, "button_action.", _BADGE_SLOTS, {})
    if "sub_button" in fields:
        _sub_buttons(out, fields["sub_button"], fields, "sub_button")
    if card_type == "heading":
        for key in ("entities", "badges"):
            if key in fields:
                _badges(out, fields[key], key)
    return tuple(out)
