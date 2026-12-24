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
card's tap is more-info (handle-action.ts:50-54). Hold and double tap are never implied, except
that a bubble button's `button_action.*` has the fork's defaults (ha_card_bubble
cards/button/create.js): tap toggles for `switch` (the default type with an entity) and `slider`
and is more-info for `state`; hold is more-info for `switch` and `state`. `tap_to_slide` removes
them all.

`control_actions(card_type, fields, entity)` is the second entry point: one `ActionSpec` per
service that a card's own controls call, with no action key behind it (PLAN.md 7.1 last row;
dashboard-inventory.md 3.2). See that function for the table and its sources.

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
    """One action. Frozen, but not hashable: `data` is a mapping. The model freezes it."""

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
    # Control-driven calls only: the data field the touch control supplies and its kind, so the
    # gate can type and clamp it (PLAN.md 7.2). Both are None for a call with no variable.
    variable: str | None = None
    variable_kind: str | None = None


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
        # The first JS-truthy candidate wins; if it is not a valid entity there is no fallback.
        for raw in (
            action.get("entity"), config.get("entity"),
            config.get("camera_image"), config.get("image_entity"),
        ):
            if _truthy(raw):
                entity_id = _entity(raw)
                if entity_id is not None:
                    return ActionSpec("more_info", entity_id, confirmation=confirmation)
                break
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


def item_tap(config: Mapping[str, Any]) -> ActionSpec:
    """The tap of one item of a card (a badge, a glance cell, a row): its own `tap_action`, else
    more-info of its entity (handle-action.ts:50-54). For the session only: it is not part of the
    model, so an item adds nothing to the allowlist. The model's maps are read only, so a service
    with data or a target reads as refused here; the session allows neither."""
    action = config.get("tap_action")
    if action is None:
        action = {"action": "more-info"}
    return _spec(dict(action) if isinstance(action, Mapping) else action, config)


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


def _bubble_defaults(card_type: str, fields: Mapping[str, Any]) -> dict[str, ActionSpec | None]:
    entity_id = _entity(fields.get("entity"))
    if (
        card_type != "custom:bubble-card" or fields.get("card_type") != "button"
        or entity_id is None or _truthy(fields.get("tap_to_slide"))
    ):
        return {}
    info = ActionSpec("more_info", entity_id)
    toggle = ActionSpec("toggle", entity_id, _toggle_services(entity_id))
    button_type = fields.get("button_type") or "switch"
    if button_type == "switch":
        return {"tap_action": toggle, "hold_action": info}
    if button_type == "slider":
        return {"tap_action": info if entity_id.startswith("sensor.") else toggle}
    if button_type == "state":
        return {"tap_action": info, "hold_action": info}
    return {}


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
    if not isinstance(button_action, dict):
        button_action = {}
    _slots(
        out, button_action, fields, "button_action.", _BADGE_SLOTS,
        _bubble_defaults(card_type, fields),
    )
    if "sub_button" in fields:
        _sub_buttons(out, fields["sub_button"], fields, "sub_button")
    if card_type == "heading":
        for key in ("entities", "badges"):
            if key in fields:
                _badges(out, fields[key], key)
    return tuple(out)


# --- control-driven service calls -----------------------------------------------------------
#
# Each row is read from the pinned frontend (ha-frontend-src, src/panels/lovelace/) or the local
# ha_card_bubble source; the file is named beside it. A control whose service cannot be read from
# such a source is refused, never guessed.

VARIABLE_KINDS = frozenset({
    "brightness", "percentage", "position", "temperature", "humidity", "volume_level", "value",
    "code", "option",
})
_UNVERIFIED = "unverified control"
_NO_ENTITY = "control without entity"
_WRONG_DOMAIN = "control on the wrong domain"
# (service name, variable, kind).
_Control = tuple[str, str | None, str | None]
# feature type -> (host domains, controls). A service written "*.name" uses the host's domain
# (hui-numeric-input-card-feature.ts:100-102, hui-target-temperature-card-feature.ts:175-188,
# hui-target-humidity-card-feature.ts:125-130).
# The kind does not fix the range: the tile light-brightness feature sends `brightness_pct`
# (0-100) and the bubble slider sends `brightness` (0-255), so the gate reads `variable` too.
_FEATURES: dict[str, tuple[frozenset[str], tuple[_Control, ...]]] = {
    # hui-light-brightness-card-feature.ts:124
    "light-brightness": (
        frozenset({"light"}), (("light.turn_on", "brightness_pct", "brightness"),)
    ),
    # hui-fan-speed-card-feature.ts:195,205
    "fan-speed": (frozenset({"fan"}), (("fan.set_percentage", "percentage", "percentage"),)),
    # hui-cover-open-close-card-feature.ts:92-106
    "cover-open-close": (
        frozenset({"cover"}),
        (("cover.open_cover", None, None), ("cover.close_cover", None, None),
         ("cover.stop_cover", None, None)),
    ),
    # hui-cover-position-card-feature.ts:158
    "cover-position": (
        frozenset({"cover"}), (("cover.set_cover_position", "position", "position"),)
    ),
    # hui-lock-commands-card-feature.ts:116,124 and data/lock.ts:80-110: lock and unlock, with
    # a code only when the lock asks for one.
    "lock-commands": (
        frozenset({"lock"}), (("lock.lock", "code", "code"), ("lock.unlock", "code", "code"))
    ),
    # hui-lock-open-door-card-feature.ts:111 with data/lock.ts:23 (ProtectedLockService)
    # The frontend asks for a second tap first (_open(), buttonState "confirm"), so the spec
    # records confirmation=True.
    "lock-open-door": (frozenset({"lock"}), (("lock.open", "code", "code"),)),
    # hui-numeric-input-card-feature.ts:30-31,100-105
    "numeric-input": (
        frozenset({"input_number", "number"}), (("*.set_value", "value", "value"),)
    ),
    # hui-target-temperature-card-feature.ts:175-188
    "target-temperature": (
        frozenset({"climate", "water_heater"}),
        (("*.set_temperature", "temperature", "temperature"),),
    ),
    # hui-target-humidity-card-feature.ts:125-130
    "target-humidity": (
        frozenset({"humidifier", "climate"}), (("*.set_humidity", "humidity", "humidity"),)
    ),
    # hui-climate-hvac-modes-card-feature.ts:53-65, hui-climate-fan-modes-card-feature.ts:43-55,
    # hui-humidifier-modes-card-feature.ts:43-55 (base: hui-mode-select-card-feature-base.ts:248)
    "climate-hvac-modes": (
        frozenset({"climate"}), (("climate.set_hvac_mode", "hvac_mode", "option"),)
    ),
    "climate-fan-modes": (
        frozenset({"climate"}), (("climate.set_fan_mode", "fan_mode", "option"),)
    ),
    "humidifier-modes": (
        frozenset({"humidifier"}), (("humidifier.set_mode", "mode", "option"),)
    ),
    # hui-humidifier-toggle-card-feature.ts:117-123
    "humidifier-toggle": (
        frozenset({"humidifier"}),
        (("humidifier.turn_on", None, None), ("humidifier.turn_off", None, None)),
    ),
}
# Features that only display (no callService in the pinned source).
_DISPLAY_FEATURES = frozenset({
    "bar-gauge", "trend-graph", "temperature-forecast", "precipitation-forecast",
})
# data/alarm_control_panel.ts:47-52,72-100 and hui-alarm-panel-card.ts:36-46,
# ALARM_MODE_STATE_MAP: the `states` entries an alarm-panel card may hold.
_ALARM_ARM = {
    "arm_home": "alarm_control_panel.alarm_arm_home",
    "arm_away": "alarm_control_panel.alarm_arm_away",
    "arm_night": "alarm_control_panel.alarm_arm_night",
    "arm_vacation": "alarm_control_panel.alarm_arm_vacation",
    "arm_custom_bypass": "alarm_control_panel.alarm_arm_custom_bypass",
}
_ALARM_DISARM = "alarm_control_panel.alarm_disarm"
# alarmo-card `states` keys (arm mode names as the card README lists them, UNVERIFIED) to the
# same entity services; the Alarmo entity itself serves these (alarmo-reference
# alarm_control_panel.py:636-699 and core alarm_control_panel).
_ALARMO_MODES = {
    "armed_home": "arm_home", "armed_away": "arm_away", "armed_night": "arm_night",
    "armed_vacation": "arm_vacation", "armed_custom_bypass": "arm_custom_bypass",
}
# Media player controls offered by the degraded mini-media-player and bubble media-player
# (PLAN.md 5.4): the services are the media_player domain's own (ha-core-reference
# media_player/services.yaml) as ha_card_bubble sends them (cards/media-player/create.js:171-189,
# helpers.js:9, components/dropdown/helpers.js:251). Which of them mini-media-player's own code
# sends is UNVERIFIED (no local source); the specs allow no service beyond these four.
_MEDIA_CONTROLS: tuple[_Control, ...] = (
    ("media_player.media_play", None, None),
    ("media_player.media_pause", None, None),
    ("media_player.volume_set", "volume_level", "volume_level"),
    ("media_player.select_source", "source", "option"),
)


def _control(
    entity_id: str, service: str, variable: str | None = None, kind: str | None = None,
    confirmation: bool = False,
) -> ActionSpec:
    domain = entity_id.split(".", 1)[0]
    if service.startswith("*."):
        service = f"{domain}{service[1:]}"
    return ActionSpec(
        "perform_action", entity_id, (service,), frozenset({entity_id}), {},
        confirmation=confirmation, variable=variable, variable_kind=kind,
    )


def _toggle_control(entity_id: str) -> ActionSpec:
    return ActionSpec(
        "toggle", entity_id, _toggle_services(entity_id), frozenset({entity_id})
    )


def _controls(
    entity_id: str, controls: tuple[_Control, ...], confirmation: bool = False
) -> list[ActionSpec]:
    return [_control(entity_id, svc, var, kind, confirmation) for svc, var, kind in controls]


_CONFIRMED_FEATURES = frozenset({"lock-open-door"})


def _range_specs(entity_id: str) -> list[ActionSpec]:
    """Two set points: the frontend sends target_temp_low or target_temp_high to the same
    service (hui-target-temperature-card-feature.ts:175-188,
    ha-state-control-climate-temperature.ts:141-153)."""
    return [
        _control(entity_id, "climate.set_temperature", "target_temp_low", "temperature"),
        _control(entity_id, "climate.set_temperature", "target_temp_high", "temperature"),
    ]


def _feature_specs(features: Any, entity_id: str | None) -> list[ActionSpec]:
    if not isinstance(features, list):
        return []
    out: list[ActionSpec] = []
    for feature in features:
        kind = feature.get("type") if isinstance(feature, dict) else None
        if isinstance(kind, str) and kind in _DISPLAY_FEATURES:
            continue
        entry = _FEATURES.get(kind) if isinstance(kind, str) else None
        if entry is None:
            out.append(_refused(_UNVERIFIED))
        elif entity_id is None:
            out.append(_refused(_NO_ENTITY))
        elif entity_id.split(".", 1)[0] not in entry[0]:
            out.append(_refused(_WRONG_DOMAIN))
        else:
            out.extend(_controls(entity_id, entry[1], confirmation=kind in _CONFIRMED_FEATURES))
            if kind == "target-temperature" and entity_id.startswith("climate."):
                out.extend(_range_specs(entity_id))
    return out


_MAX_ROW_DEPTH = 8


def _row_specs(row: Any, depth: int = 0) -> list[ActionSpec]:
    """Controls of one `entities` row (entity-rows/types.ts:56-65; special-rows)."""
    if isinstance(row, str):
        row = {"entity": row}
    if not isinstance(row, dict):
        return []
    kind = row.get("type")
    if kind == "conditional":
        if depth >= _MAX_ROW_DEPTH:
            return [_refused("row nesting too deep")]
        return _row_specs(row.get("row"), depth + 1)
    confirmation = _truthy(row.get("confirmation"))
    if kind in ("call-service", "perform-action"):
        # hui-call-service-row.ts:22-32: a button row whose tap is perform-action, with the row
        # config spread after it, so an explicit tap_action replaces the service call and hold
        # and double-tap actions are added. The service is `action`, else `service`; `data`,
        # else `service_data`. The frontend does not read a row-level `confirmation` here;
        # honouring it only adds a prompt.
        out = []
        if row.get("tap_action") is None:
            service = row.get("action") if _truthy(row.get("action")) else row.get("service")
            data = row.get("data") if _truthy(row.get("data")) else row.get("service_data")
            action: dict[str, Any] = {"action": "perform-action", "perform_action": service}
            if data is not None:
                action["data"] = data
            out.append(_perform(action, confirmation))
        for slot in _BADGE_SLOTS:
            if row.get(slot) is not None:
                out.append(_spec(row[slot], row))
        return [s for s in out if s.kind in ("toggle", "perform_action", "refused")]
    if kind == "button":
        # hui-button-row.ts:27-45: tap toggles for the toggle domains, otherwise more-info;
        # only the toggle default and explicit actions call a service.
        out = []
        entity_id = _entity(row.get("entity"))
        for slot in _BADGE_SLOTS:
            if row.get(slot) is not None:
                out.append(_spec(row[slot], row))
            elif (
                slot == "tap_action" and entity_id is not None
                and entity_id.split(".", 1)[0] in _ROW_TOGGLE_DOMAINS
            ):
                out.append(_toggle_control(entity_id))
        return [s for s in out if s.kind in ("toggle", "perform_action", "refused")]
    entity_id = _entity(row.get("entity"))
    if entity_id is None:
        return []
    domain = entity_id.split(".", 1)[0]
    if domain in ("button", "input_button"):
        # hui-button-entity-row.ts:73-82 and hui-input-button-entity-row.ts:73-82, with the
        # row's own `confirmation`.
        return [_control(entity_id, f"{domain}.press", confirmation=confirmation)]
    if domain in _ROW_CONTROLS:
        return [
            _control(entity_id, service, variable, kind, confirmation)
            for service, variable, kind in _ROW_CONTROLS[domain]
        ]
    if domain in _ENTITY_ROW_TOGGLES:
        return [_toggle_control(entity_id)]
    return []


# The default row of each domain (hui-toggle-entity-row, hui-lock-entity-row,
# hui-script-entity-row, hui-scene-entity-row, hui-cover-entity-row, hui-number-entity-row and
# hui-input-number-entity-row by name; their code was not read again: UNVERIFIED). A lock's row
# shows the one of its two that applies.
_ROW_CONTROLS: dict[str, tuple[_Control, ...]] = {
    "lock": (("lock.lock", "code", "code"), ("lock.unlock", "code", "code")),
    "script": (("script.turn_on", None, None),),
    "scene": (("scene.turn_on", None, None),),
    "cover": (("cover.open_cover", None, None), ("cover.stop_cover", None, None),
              ("cover.close_cover", None, None)),
    "number": (("number.set_value", "value", "value"),),
    "input_number": (("input_number.set_value", "value", "value"),),
}
_ENTITY_ROW_TOGGLES = frozenset({
    "alert", "automation", "fan", "group", "input_boolean", "light", "remote", "siren", "switch",
    "valve",
})


# common/const.ts:102-111 (DOMAINS_TOGGLE)
_ROW_TOGGLE_DOMAINS = frozenset({
    "fan", "input_boolean", "light", "switch", "group", "automation", "humidifier", "valve",
})


def _media_specs(entity_id: str | None) -> list[ActionSpec]:
    if entity_id is None:
        return [_refused(_NO_ENTITY)]
    if not entity_id.startswith("media_player."):
        return [_refused(_WRONG_DOMAIN)]
    return _controls(entity_id, _MEDIA_CONTROLS)


def _alarm_specs(entity_id: str, modes: list[str]) -> list[ActionSpec]:
    if not entity_id.startswith("alarm_control_panel."):
        return [_refused(_WRONG_DOMAIN)]
    out = [_control(entity_id, svc, "code", "code") for svc in modes]
    out.append(_control(entity_id, _ALARM_DISARM, "code", "code"))
    return out


def _alarm_panel(fields: Mapping[str, Any], entity_id: str) -> list[ActionSpec]:
    states = fields.get("states")
    if states is None:
        states = ["arm_home", "arm_away"]  # hui-alarm-panel-card.ts:42-45 DEFAULT_STATES
    if not isinstance(states, list):
        return [_refused(_UNVERIFIED)]
    out: list[ActionSpec] = []
    services: list[str] = []
    for state in states:
        if isinstance(state, str) and state in _ALARM_ARM:
            services.append(_ALARM_ARM[state])
        else:
            out.append(_refused(_UNVERIFIED))
    return _alarm_specs(entity_id, services) + out


def _alarmo(fields: Mapping[str, Any], entity_id: str) -> list[ActionSpec]:
    states = fields.get("states")
    if states is None:
        states = {}
    if not isinstance(states, dict):
        return [_refused(_UNVERIFIED)]
    refused = [_refused(_UNVERIFIED) for key in states if key not in _ALARMO_MODES]
    hidden = {
        key for key, value in states.items()
        if isinstance(value, dict) and _truthy(value.get("hide"))
    }
    services = [
        _ALARM_ARM[mode] for key, mode in _ALARMO_MODES.items() if key not in hidden
    ]
    return _alarm_specs(entity_id, services) + refused


def _bubble_slider(fields: Mapping[str, Any], entity_id: str) -> list[ActionSpec]:
    """Slider services by entity domain: ha_card_bubble src/components/slider/changes.js:385-560."""
    domain = entity_id.split(".", 1)[0]
    if domain == "light":
        if fields.get("light_slider_type") in (None, "brightness"):
            return [_control(entity_id, "light.turn_on", "brightness", "brightness")]
        return [_refused("unsupported slider type")]  # hs_color and color_temp_kelvin sliders
    if domain == "media_player":
        return [_control(entity_id, "media_player.volume_set", "volume_level", "volume_level")]
    if domain == "cover":
        if fields.get("cover_slider_type") == "tilt_position":
            return [_control(
                entity_id, "cover.set_cover_tilt_position", "tilt_position", "position"
            )]
        return [_control(entity_id, "cover.set_cover_position", "position", "position")]
    if domain in ("input_number", "number"):
        return [_control(entity_id, f"{domain}.set_value", "value", "value")]
    if domain == "fan":
        return [_control(entity_id, "fan.set_percentage", "percentage", "percentage")]
    if domain == "climate":
        return [
            _control(entity_id, "climate.turn_on"),
            _control(entity_id, "climate.set_temperature", "temperature", "temperature"),
        ]
    return [_refused(_UNVERIFIED)]


def _bubble(fields: Mapping[str, Any], entity_id: str | None) -> list[ActionSpec]:
    card = fields.get("card_type")
    button_type = fields.get("button_type")
    if card == "slider" or (card == "button" and button_type == "slider"):
        if entity_id is None:
            return [_refused(_NO_ENTITY)]
        return _bubble_slider(fields, entity_id)
    if card == "media-player":
        return _media_specs(entity_id)
    if card == "pop-up" and button_type == "switch" and entity_id is not None:
        # The header background reuses the button module; its switch default taps toggle
        # (cards/button/create.js:21-28) and only `button_action.tap_action` replaces it
        # (base-card/create.js:146-153). The top-level `tap_action` is the icon's and does not
        # matter here (base-card/create.js:136-144). extract_actions reads the explicit one.
        button_action = fields.get("button_action")
        if not isinstance(button_action, dict) or button_action.get("tap_action") is None:
            return [_toggle_control(entity_id)]
    return []


def control_actions(
    card_type: str, fields: Mapping[str, Any], entity: str | None
) -> tuple[ActionSpec, ...]:
    """One ActionSpec per service a card's controls call, aimed at the host entity.

    `entity` is the card's host entity (None when it has none); `entities` rows carry their
    own. Each spec has `variable` and `variable_kind` when the control supplies a value (kinds
    in `VARIABLE_KINDS`). A control whose service is not read from local or pinned source is
    refused as "unverified control". Not covered: the climate, humidifier, media player, select,
    text, date and vacuum rows, which stay text.
    """
    entity_id = _entity(entity)
    out: list[ActionSpec] = []
    if card_type in ("tile", "thermostat", "humidifier"):
        out.extend(_feature_specs(fields.get("features"), entity_id))
        if card_type == "thermostat" and entity_id is not None:
            # hui-thermostat-card.ts:155 -> ha-state-control-climate-temperature.ts:141-153
            domain = entity_id.split(".", 1)[0]
            if domain == "climate":
                out.append(_control(
                    entity_id, "climate.set_temperature", "temperature", "temperature"
                ))
                out.extend(_range_specs(entity_id))
            else:
                out.append(_refused(_WRONG_DOMAIN))
        elif card_type == "thermostat":
            out.append(_refused(_NO_ENTITY))
        elif card_type == "humidifier" and entity_id is not None:
            # hui-humidifier-card.ts:146 -> ha-state-control-humidifier-humidity.ts:89-93
            if entity_id.startswith("humidifier."):
                out.append(_control(
                    entity_id, "humidifier.set_humidity", "humidity", "humidity"
                ))
            else:
                out.append(_refused(_WRONG_DOMAIN))
        elif card_type == "humidifier":
            out.append(_refused(_NO_ENTITY))
    elif card_type == "entities":
        rows = fields.get("entities")
        for row in rows if isinstance(rows, list) else []:
            out.extend(_row_specs(row))
    elif card_type == "alarm-panel":
        out.extend(_alarm_panel(fields, entity_id) if entity_id else [_refused(_NO_ENTITY)])
    elif card_type == "custom:alarmo-card":
        out.extend(_alarmo(fields, entity_id) if entity_id else [_refused(_NO_ENTITY)])
    elif card_type == "custom:mini-media-player":
        out.extend(_media_specs(entity_id))
    elif card_type == "custom:bubble-card":
        out.extend(_bubble(fields, entity_id))
    return tuple(out)
