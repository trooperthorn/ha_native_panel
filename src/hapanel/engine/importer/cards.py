"""Card registry: exact type keys, classes and a typed schema mechanism (PLAN.md 5.1, 5.3, 5.4).

`REGISTRY` is keyed by the exact `type` string of a card config (`tile`, `custom:bubble-card`).
Each entry holds one class, the stated gap for a degraded card, an optional field schema and an
optional `classify` hook that refines the class from the validated fields.

`EXPANDED` is not a class. Expansion leaves a failed card in place unchanged, so a
`custom:decluttering-card` that is still present after expansion (failed, repeat, unexpanded) is a
PLACEHOLDER whose reason is its ExpansionError reason.

`validate_card(config)` checks a card against a hand-written schema (no dependency). `fields`
holds only the schema-validated known fields; `unknown_key_paths` holds key paths and never
values, so a new frontend option cannot change behaviour silently and no value leaks into a
report. A wrong type on a known key is recorded in `errors` and makes the card a PLACEHOLDER;
on a `lenient` key the value is only left out and its path listed with the unknown ones.
A type without a schema (a custom card whose schema a later slice adds) validates the common keys
only and records no unknown keys.

Field names come from frontend 20261125.5 `src/panels/lovelace/cards/types.ts`. `card_mod` is not
a card type: the key is recorded as dropped (the theme rule is PLAN.md 5.7).
"""

from __future__ import annotations

import enum
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from hapanel.engine.ha.store import _freeze

REASON_UNSUPPORTED_TYPE = "unsupported type"
REASON_MISSING_TYPE = "missing or non-string type"
REASON_NOT_EXPANDED = "decluttering card not expanded"


class CardClass(enum.Enum):
    NATIVE = "native"
    DEGRADED = "degraded"
    PLACEHOLDER = "placeholder"
    DROPPED = "dropped"


@dataclass(frozen=True)
class FieldSpec:
    """One field: accepted Python types, optional allowed strings and an optional nested schema.

    `strings` restricts every str value; when `str` is not in `types` the listed strings are
    still accepted (so `columns` is an int or "full"). bool is never an int or a number.
    `item` validates a list one element at a time (`sub_button[2].tap_action`).
    """

    types: tuple[type, ...]
    strings: tuple[str, ...] = ()
    sub: Mapping[str, FieldSpec] | None = None
    required: bool = False
    item: Mapping[str, FieldSpec] | None = None  # each list element is a map with this schema
    templated: bool = False  # the text is a Jinja template that Home Assistant renders
    scalar_items: bool = False  # a non-map element of an `item` list is kept as it is
    lenient: bool = False  # a wrong type leaves the value out instead of failing the card


STR = FieldSpec((str,))
BOOL = FieldSpec((bool,))
INT = FieldSpec((int,))
NUM = FieldSpec((int, float))
MAP = FieldSpec((dict,))
LIST = FieldSpec((list,))
STR_OR_LIST = FieldSpec((str, list))
TEMPLATED_STR = FieldSpec((str,), templated=True)
NAME = FieldSpec((str, dict, list))  # string, EntityNameItem or a list of them
ANY = FieldSpec((object,))
ENTITY = FieldSpec((str,), required=True)
CARDS = FieldSpec((list,), required=True)


def _req(spec: FieldSpec) -> FieldSpec:
    return FieldSpec(
        spec.types, spec.strings, spec.sub, True, spec.item, spec.templated, spec.scalar_items,
        spec.lenient,
    )


# An action map and a visibility condition have a schema of known keys, so the value of an unknown
# key is a key path in the side table and never reaches model.json. `data`, `service_data` and
# `target` stay free-form: the keys under them are the service's own.
_CONFIRMATION = FieldSpec((bool, dict), sub={"text": STR, "exemptions": LIST})
_ACTION_KEYS: Mapping[str, FieldSpec] = {
    "action": STR, "entity": STR, "navigation_path": STR, "perform_action": STR, "service": STR,
    "data": MAP, "service_data": MAP, "target": MAP, "confirmation": _CONFIRMATION,
    "url_path": STR,
}
ACTION = FieldSpec((dict,), sub=_ACTION_KEYS)


def _condition_schema(depth: int) -> Mapping[str, FieldSpec]:
    """Condition keys; `conditions` nests `depth` more levels, below that it is an unknown key."""
    keys: dict[str, FieldSpec] = {
        "condition": STR, "entity": STR, "entity_id": STR, "state": ANY, "state_not": ANY,
        "above": ANY, "below": ANY, "attribute": STR, "media_query": STR, "users": LIST,
        "after": ANY, "before": ANY, "weekdays": LIST, "min": ANY, "max": ANY,
    }
    if depth:
        nested = _condition_schema(depth - 1)
        keys["conditions"] = FieldSpec((list, dict), sub=nested, item=nested)
    return keys


VISIBILITY = FieldSpec((list,), item=_condition_schema(3))


_CONDITION_SCHEMA = _condition_schema(3)


def clean_visibility(items: list[Any], path: str) -> tuple[tuple[Any, ...], list[str]]:
    """Known-key visibility conditions (frozen) and the key paths of everything dropped from them
    (unknown keys and wrong types), so the caller can tell that a condition is not whole."""
    unknown: list[str] = []
    errors: list[str] = []
    kept = _check_items(items, _CONDITION_SCHEMA, path, unknown, errors)
    return _freeze(kept), unknown + [error.partition(": ")[0] for error in errors]


GRID_OPTIONS = FieldSpec(
    (dict,),
    sub={
        "columns": FieldSpec((int,), strings=("full",)),
        "rows": FieldSpec((int, float), strings=("auto",)),
        "min_columns": NUM,
        "max_columns": NUM,
        "min_rows": NUM,
        "max_rows": NUM,
    },
)

LAYOUT_OPTIONS = FieldSpec(
    (dict,),
    sub={
        "grid_columns": FieldSpec((int,), strings=("full",)),
        "grid_rows": FieldSpec((int, float), strings=("auto",)),
        "grid_min_columns": NUM,
        "grid_max_columns": NUM,
        "grid_min_rows": NUM,
        "grid_max_rows": NUM,
    },
)

COMMON_SCHEMA: Mapping[str, FieldSpec] = {
    "type": _req(STR),
    "grid_options": GRID_OPTIONS,
    "layout_options": LAYOUT_OPTIONS,
    "visibility": VISIBILITY,
    "disabled": BOOL,
}
DROPPED_KEYS = frozenset({"card_mod"})

_ACTIONS: Mapping[str, FieldSpec] = {
    "tap_action": ACTION,
    "hold_action": ACTION,
    "double_tap_action": ACTION,
}
_HEADING_BADGE: Mapping[str, FieldSpec] = {
    "type": STR, "entity": STR, "name": NAME, "icon": STR, "color": STR, "text": STR,
    "show_state": BOOL, "show_icon": BOOL, "state_content": STR_OR_LIST,
    "visibility": VISIBILITY, **_ACTIONS,
}
# A legacy heading `entities` row can be a bare entity id; the other elements are badge maps.
_HEADING_BADGES = FieldSpec((list,), item=_HEADING_BADGE, scalar_items=True)
# A view badge (frontend data/lovelace/config/badge.ts, panels/lovelace/badges/types.ts).
BADGE_SCHEMA: Mapping[str, FieldSpec] = {
    "type": STR, "entity": STR, "name": NAME, "icon": STR, "color": STR, "show_name": BOOL,
    "show_state": BOOL, "show_icon": BOOL, "show_entity_picture": BOOL,
    "state_content": STR_OR_LIST, "visibility": VISIBILITY, **_ACTIONS,
}
_STACK: Mapping[str, FieldSpec] = {"cards": CARDS, "title": STR}
# The panel's own card: the Homescape plan as `present.home` built it, never a frontend card.
HOME_CARD = "custom:hapanel-home"
_HOME_BOX: Mapping[str, FieldSpec] = {
    "x": NUM, "y": NUM, "z": NUM, "sx": NUM, "sy": NUM, "sz": NUM, "color": STR,
}
_HOME_ROOM: Mapping[str, FieldSpec] = {
    "id": STR, "area": STR, "name": STR, "climate": LIST, "x": NUM, "z": NUM, "w": NUM,
    "d": NUM,
}
_HOME_DEVICE: Mapping[str, FieldSpec] = {
    "kind": STR, "room": STR, "entities": LIST, "wall": BOOL, "x": NUM, "y": NUM, "z": NUM,
    "rot": NUM, "len": NUM,
}


def _schema(**extra: FieldSpec) -> Mapping[str, FieldSpec]:
    return dict(extra)


# power-flow-card-plus options that the card itself does not insist on (it converts or ignores
# another type), so a wrong type must not fail the card. `transparency` and `grey_color` belong to
# line modes that are not built, so they stay unknown keys.
_FLOW_NUM = FieldSpec((int, float), lenient=True)
_FLOW_ZERO_LINES = FieldSpec(
    (dict,), sub={"mode": FieldSpec((str,), lenient=True)}, lenient=True
)

SCHEMAS: Mapping[str, Mapping[str, FieldSpec]] = {
    "tile": _schema(
        entity=ENTITY, name=NAME, hide_state=BOOL, state_content=STR_OR_LIST, icon=STR, color=STR,
        show_entity_picture=BOOL, vertical=BOOL, features=LIST, features_position=STR,
        time_format=STR, icon_tap_action=ACTION, icon_hold_action=ACTION,
        icon_double_tap_action=ACTION, **_ACTIONS,
    ),
    "heading": _schema(
        heading_style=STR, heading=STR, icon=STR, badges=_HEADING_BADGES,
        entities=_HEADING_BADGES, tap_action=ACTION,
    ),
    "clock": _schema(
        title=STR, clock_style=STR, clock_size=STR, show_seconds=BOOL, seconds_motion=STR,
        time_format=STR, time_zone=STR, no_background=BOOL, date_format=STR_OR_LIST, border=BOOL,
        ticks=STR, face_style=STR,
    ),
    "conditional": _schema(card=_req(MAP), conditions=_req(LIST)),
    "glance": _schema(
        show_name=BOOL, show_state=BOOL, show_icon=BOOL, title=STR, theme=STR,
        entities=_req(LIST), columns=INT, state_color=BOOL, color=STR,
    ),
    "weather-forecast": _schema(
        entity=ENTITY, name=NAME, show_current=BOOL, show_forecast=BOOL, forecast_type=STR,
        forecast_slots=INT, secondary_info_attribute=STR, round_temperature=BOOL, theme=STR,
        **_ACTIONS,
    ),
    "horizontal-stack": _schema(**_STACK),
    "vertical-stack": _schema(**_STACK),
    "grid": _schema(columns=INT, square=BOOL, **_STACK),
    "gauge": _schema(
        entity=ENTITY, attribute=STR, name=NAME, unit=STR, min=NUM, max=NUM, severity=MAP,
        color=STR, theme=STR, needle=BOOL, segments=LIST, **_ACTIONS,
    ),
    "picture-glance": _schema(
        entities=_req(LIST), title=STR, image=FieldSpec((str, dict)), image_entity=STR,
        camera_image=STR, camera_view=STR, state_image=MAP, state_filter=LIST, aspect_ratio=STR,
        fit_mode=STR, entity=STR, show_state=BOOL, theme=STR, **_ACTIONS,
    ),
    "entities": _schema(
        show_header_toggle=BOOL, title=STR, entities=_req(LIST), theme=STR, icon=STR, header=MAP,
        footer=MAP, state_color=BOOL, color=STR,
    ),
    "markdown": _schema(
        content=_req(TEMPLATED_STR), text_only=BOOL, title=STR, card_size=NUM,
        entity_ids=STR_OR_LIST, theme=STR, show_empty=BOOL, **_ACTIONS,
    ),
    "picture-entity": _schema(
        entity=ENTITY, show_entity_picture=BOOL, name=NAME, image=FieldSpec((str, dict)),
        camera_image=STR, camera_view=STR, state_image=MAP, state_filter=LIST, aspect_ratio=STR,
        fit_mode=STR, show_name=BOOL, show_state=BOOL, theme=STR, **_ACTIONS,
    ),
    "statistics-graph": _schema(
        collection_key=STR, entities=_req(LIST), unit=STR, days_to_show=NUM, period=STR,
        stat_types=STR_OR_LIST, chart_type=STR, min_y_axis=NUM, max_y_axis=NUM, fit_y_data=BOOL,
        hide_legend=BOOL, logarithmic_scale=BOOL, energy_date_selection=BOOL, expand_legend=BOOL,
        title=STR,
    ),
    "energy-usage-graph": _schema(
        collection_key=STR, title=STR, show_legend=BOOL, expand_legend=BOOL, combine_sources=BOOL,
    ),
    "alarm-panel": _schema(entity=ENTITY, name=NAME, states=LIST, theme=STR),
    # The frontend's hui-map-card options (UNVERIFIED against its source); only the first of
    # `entities` is drawn.
    "map": _schema(
        entities=LIST, title=STR, aspect_ratio=STR, default_zoom=NUM, hours_to_show=NUM,
        theme_mode=STR, dark_mode=BOOL, auto_fit=BOOL, fit_zones=BOOL,
        geo_location_sources=LIST, cluster=BOOL,
    ),
    "calendar": _schema(
        entities=_req(LIST), initial_view=STR, title=STR, theme=STR, show_add_event=BOOL,
        add_event_style=STR, add_event_size=STR,
    ),
    "thermostat": _schema(
        entity=ENTITY, theme=STR, name=NAME, show_current_as_primary=BOOL, features=LIST,
    ),
    "humidifier": _schema(
        entity=ENTITY, theme=STR, name=NAME, show_current_as_primary=BOOL, features=LIST,
    ),
    # Custom cards (PLAN.md 5.4). Each schema holds only the fields the release 1 rendering and
    # the entity and action extractors read; every other key is an unknown key path.
    #
    # bubble-card: the base schema holds `card_type` only. The fields per card_type are in
    # BUBBLE_SCHEMAS below and come from the local fork ha_card_bubble (src/), file:line there.
    "custom:bubble-card": _schema(card_type=STR),
    HOME_CARD: _schema(
        boxes=FieldSpec((list,), item=_HOME_BOX), rooms=FieldSpec((list,), item=_HOME_ROOM),
        devices=FieldSpec((list,), item=_HOME_DEVICE), note=STR, focus=STR,
    ),
    # vertical-stack-in-card, auto-entities, mini-media-player, universal-remote-card, alarmo-card,
    # horizon-card and power-flow-card-plus have no local fork (frontend-and-cards.md Part A, B9).
    # Every field name below is UNVERIFIED: it was read from the public README of the tag named
    # (the latest release when this was written), not from the card's source code.
    #
    # UNVERIFIED: ofekashery/vertical-stack-in-card README at v1.1.4; keys cards, title,
    # horizontal. `styles` is card CSS, which the panel does not render, so it is an unknown key.
    "custom:vertical-stack-in-card": _schema(horizontal=BOOL, **_STACK),
    # UNVERIFIED: thomasloven/lovelace-auto-entities README at v1.16.1; keys card, card_param,
    # filter, sort, show_empty. `card` is optional upstream (it defaults to an entities card).
    # `unique` is not documented in that README; it is read from dashboard-inventory.md 1.3 only.
    # `filter` and `sort` stay maps because the classify hook names the first unsupported key
    # inside them, which makes the card a PLACEHOLDER (dashboard-inventory.md 1.3).
    "custom:auto-entities": _schema(
        card=MAP, card_param=STR, filter=MAP, sort=MAP, show_empty=BOOL,
        unique=FieldSpec((bool, str)),
    ),
    # UNVERIFIED: flixlix/power-flow-card-plus README at v0.6.1 (the resource URL,
    # dashboard-inventory.md section 5); keys title, entities, clickable_entities. `disable_dots`
    # is not in that README; it is set by the Overview today card (frontend-and-cards.md B5). The
    # unit, dot speed and zero line options are those present.flow reads; their names were
    # confirmed in the released v0.6.2 bundle (power-flow-card-plus.js at the tag). The older
    # names watt_threshold, w_decimals and kw_decimals stay unknown keys: in that bundle only the
    # card's editor renames them, the card itself does not read them.
    "custom:power-flow-card-plus": _schema(
        title=STR, entities=_req(MAP), clickable_entities=BOOL, disable_dots=BOOL,
        kilo_threshold=_FLOW_NUM, mega_threshold=_FLOW_NUM, base_decimals=_FLOW_NUM,
        kilo_decimals=_FLOW_NUM, mega_decimals=_FLOW_NUM, min_flow_rate=_FLOW_NUM,
        max_flow_rate=_FLOW_NUM, min_expected_power=_FLOW_NUM, max_expected_power=_FLOW_NUM,
        display_zero_lines=_FLOW_ZERO_LINES,
    ),
    # Local fork repos/ha_card_weatherwise, src/types.ts:33-68 (WeatherWiseConfig). The placeholder
    # reads only the hourly strip settings and the location.
    "custom:weatherwise-card": _schema(
        title=STR, latitude=NUM, longitude=NUM, view=STR, show_hourly=BOOL, hourly_count=INT,
    ),
    # Local fork repos/ha_card_windrose, src/card/CardConfig.ts:15-44 (CardConfig),
    # src/config/CardConfigWrapper.ts:138-142 (data_period, refresh_interval, entities).
    "custom:windrose-card": _schema(
        title=STR, data_period=MAP, refresh_interval=NUM, wind_direction_entity=_req(MAP),
        windspeed_entities=LIST,
    ),
    # UNVERIFIED: rejuvenate/lovelace-horizon-card README at v1.5.3; keys title, moon,
    # refresh_period, elevation, fields (a map of names, or false for none).
    "custom:horizon-card": _schema(
        title=STR, moon=BOOL, refresh_period=NUM, elevation=NUM, fields=FieldSpec((dict, bool)),
    ),
    # UNVERIFIED: kalkih/mini-media-player README at v1.17.0 (resource URL,
    # dashboard-inventory.md section 5); keys entity, name (string or list), icon, artwork,
    # source, sound_mode, volume_step, min_volume, max_volume, group, toggle_power,
    # hide and the three actions.
    "custom:mini-media-player": _schema(
        entity=ENTITY, name=STR_OR_LIST, icon=STR, artwork=STR, source=STR, sound_mode=STR,
        volume_step=NUM, min_volume=NUM, max_volume=NUM, group=BOOL, toggle_power=BOOL, hide=MAP,
        **_ACTIONS,
    ),
    # UNVERIFIED: Nerwyn/android-tv-card, the repository of universal-remote-card, README at
    # 4.12.6; keys platform, remote_id, media_player_id, keyboard_id, rows, custom_actions (a
    # list). The README does not document custom_keys or custom_sources, so they are unknown key
    # paths. `styles` is card CSS and is an unknown key.
    "custom:universal-remote-card": _schema(
        platform=STR, remote_id=STR, media_player_id=STR, keyboard_id=STR, rows=LIST,
        custom_actions=LIST,
    ),
    # UNVERIFIED: nielsfaber/alarmo-card README at v1.6.9; keys entity, name, button_scale_actions,
    # button_scale_keypad, and states, a map from an arm mode to {hide, button_label,
    # button_icon, state_label, color, button_order} (`armed_night` is hidden on Overview).
    "custom:alarmo-card": _schema(
        entity=ENTITY, name=STR, states=MAP, button_scale_actions=NUM, button_scale_keypad=NUM,
    ),
    # Local fork repos/ha_card_HTML-Jinja2-Template, src/types.ts:1-18 (HtmlTemplateCardConfig).
    # The card is dropped and rebuilt natively; only the template text and entities are read.
    "custom:html-template-card": _schema(
        content=_req(TEMPLATED_STR), title=STR, entities=LIST, variables=MAP,
    ),
}

_SUB_BUTTON: Mapping[str, FieldSpec] = _schema(
    # Local fork ha_card_bubble: src/components/sub-button/utils.js:23-57 (entity, name, icon,
    # show_name, show_icon, attribute), :287-289 (visibility), :238-240 (the three actions);
    # src/tools/state-content.js:49,88-90 (show_state, show_attribute, show_last_changed).
    entity=STR, name=STR, icon=STR, show_name=BOOL, show_icon=BOOL, show_state=BOOL,
    show_attribute=BOOL, attribute=STR, show_last_changed=BOOL, show_last_updated=BOOL,
    state_content=STR_OR_LIST, visibility=VISIBILITY, **_ACTIONS,
)
_BUBBLE_BUTTON_ACTION = FieldSpec((dict,), sub=_ACTIONS)
_SUB_BUTTONS = FieldSpec((list,), item=_SUB_BUTTON)
# The fork also accepts a sectioned map {main, bottom, main_layout, bottom_layout}
# (src/components/sub-button/create.js:28-32, changes.js:28-31).
_SUB_BUTTONS_ANY = FieldSpec(
    (list, dict),
    item=_SUB_BUTTON,
    sub={
        "main": _SUB_BUTTONS, "bottom": _SUB_BUTTONS, "main_layout": STR, "bottom_layout": STR,
    },
)

# bubble-card fields per card_type, from the local fork ha_card_bubble (src/):
#   button, slider: src/cards/button/helpers.js:4-13 (button_type), create.js:58-78
#     (button_action.hold_action, tap_to_slide), changes.js:45 (use_accent_color);
#     icon_color is a key Overview uses and the fork does not read it by that name in src/
#     (a module style hook), so it is accepted but not interpreted.
#   pop-up: src/bubble-card.js:166,512 and src/cards/pop-up/create.js:20-21,90,162 (hash, entity,
#     name, icon, sub_button), create.js:188-220 (button_type, button_action),
#     src/tools/state-content.js:88-90 (show_state, show_attribute, show_last_changed).
#   media-player: src/cards/media-player/changes.js:172 (show_icon), :613-620
#     (hide.play_pause_button, volume_button, next_button, previous_button, power_button),
#     create.js:141 (entity), src/components/slider/helpers.js:134,144 (min_volume and max_volume,
#     in percent), and
#     src/tools/utils.js:1036,1070 (card_layout).
#   button, slider, pop-up: the top-level tap_action, hold_action and double_tap_action are the
#     icon actions (src/components/base-card/create.js:138-143, src/tools/tap-actions.js:286-288,
#     src/cards/pop-up/create.js:189-191); button_action holds the background actions
#     (base-card/create.js:148-153).
#   pop-up `cards` holds the child cards (src/bubble-card.js:171,
#     src/cards/pop-up/cards/create.js:120).
_BUBBLE_STATE = _schema(
    show_state=BOOL, show_attribute=BOOL, attribute=STR, show_last_changed=BOOL,
    show_last_updated=BOOL, state_content=STR_OR_LIST,
)
_BUBBLE_HIDE = FieldSpec(
    (dict,),
    sub={
        "play_pause_button": BOOL, "volume_button": BOOL, "next_button": BOOL,
        "previous_button": BOOL, "power_button": BOOL,
    },
)
_BUBBLE_BUTTON: Mapping[str, FieldSpec] = _schema(
    card_type=STR, entity=STR, name=STR, icon=STR, button_type=STR, show_name=BOOL, show_icon=BOOL,
    button_action=_BUBBLE_BUTTON_ACTION, tap_to_slide=BOOL, use_accent_color=BOOL, icon_color=STR,
    sub_button=_SUB_BUTTONS_ANY, columns=NUM, rows=NUM, **_ACTIONS, **_BUBBLE_STATE,
)
BUBBLE_SCHEMAS: Mapping[str, Mapping[str, FieldSpec]] = {
    "button": _BUBBLE_BUTTON,
    "slider": _BUBBLE_BUTTON,
    "pop-up": _schema(
        card_type=STR, hash=_req(STR), entity=STR, name=STR, icon=STR, button_type=STR,
        button_action=_BUBBLE_BUTTON_ACTION, sub_button=_SUB_BUTTONS_ANY, cards=LIST,
        **_ACTIONS, **_BUBBLE_STATE,
    ),
    "media-player": _schema(
        card_type=STR, entity=STR, name=STR, icon=STR, show_icon=BOOL, card_layout=STR,
        hide=_BUBBLE_HIDE, sub_button=_SUB_BUTTONS_ANY, columns=NUM, rows=NUM,
        min_volume=NUM, max_volume=NUM,
    ),
}


@dataclass(frozen=True)
class CardValidation:
    """Result of validate_card. Holds key paths and messages, never values of unknown keys."""

    fields: Mapping[str, Any] = field(default_factory=dict)
    unknown_key_paths: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    dropped_keys: tuple[str, ...] = ()


def _type_names(spec: FieldSpec) -> str:
    names = {str: "string", bool: "boolean", int: "integer", float: "number", dict: "map",
             list: "list", object: "any value"}
    out = [names.get(t, t.__name__) for t in spec.types]
    if "number" in out and "integer" in out:
        out.remove("integer")
    out.extend(f'"{s}"' for s in spec.strings if str not in spec.types)
    return " or ".join(out)


def _type_ok(spec: FieldSpec, value: Any) -> bool:
    if object in spec.types:
        return True
    if isinstance(value, str):
        if str not in spec.types and not spec.strings:
            return False
        return not spec.strings or value in spec.strings
    if isinstance(value, bool):
        return bool in spec.types
    if isinstance(value, float) and not math.isfinite(value):
        return False
    return isinstance(value, tuple(t for t in spec.types if t is not bool and t is not str))


def _check_items(
    items: list[Any],
    schema: Mapping[str, FieldSpec],
    path: str,
    unknown: list[str],
    errors: list[str],
    scalar: bool = False,
) -> list[Any]:
    out: list[Any] = []
    for index, element in enumerate(items):
        where = f"{path}[{index}]"
        if scalar and not isinstance(element, dict):
            out.append(element)
            continue
        if not isinstance(element, dict):
            errors.append(f"{where}: expected map")
            continue
        sub_fields: dict[str, Any] = {}
        _check_map(element, schema, f"{where}.", sub_fields, unknown, errors, True)
        out.append(sub_fields)
    return out


def _check_map(
    value: Mapping[Any, Any],
    schema: Mapping[str, FieldSpec],
    prefix: str,
    fields: dict[str, Any],
    unknown: list[str],
    errors: list[str],
    record_unknown: bool,
) -> None:
    for key, item in value.items():
        name = str(key)
        path = f"{prefix}{name}"
        spec = schema.get(name) if isinstance(key, str) else None
        if spec is None:
            if record_unknown and name not in COMMON_SCHEMA and name not in DROPPED_KEYS:
                unknown.append(path)
            continue
        if not _type_ok(spec, item):
            if spec.lenient:
                unknown.append(path)
            else:
                errors.append(f"{path}: expected {_type_names(spec)}")
            continue
        if spec.item is not None and isinstance(item, list):
            fields[name] = _check_items(
                item, spec.item, path, unknown, errors, spec.scalar_items
            )
        elif spec.sub is not None and isinstance(item, dict):
            sub_fields: dict[str, Any] = {}
            _check_map(item, spec.sub, f"{path}.", sub_fields, unknown, errors, True)
            fields[name] = sub_fields
        else:
            fields[name] = item
    for name, spec in schema.items():
        if spec.required and name not in value:
            errors.append(f"{prefix}{name}: required")


def schema_for(config: Mapping[str, Any]) -> Mapping[str, FieldSpec] | None:
    """The schema for a card config: by `type`, and for a bubble-card also by `card_type`."""
    card_type = config.get("type")
    if not isinstance(card_type, str):
        return None
    if card_type == "custom:bubble-card":
        sub_type = config.get("card_type")
        if isinstance(sub_type, str) and sub_type in BUBBLE_SCHEMAS:
            return BUBBLE_SCHEMAS[sub_type]
    return SCHEMAS.get(card_type)


def validate_card(config: Mapping[str, Any]) -> CardValidation:
    """Validate one card config against its schema. Never raises on a bad config."""
    schema = schema_for(config)
    fields: dict[str, Any] = {}
    unknown: list[str] = []
    errors: list[str] = []
    _check_map(config, COMMON_SCHEMA, "", fields, unknown, errors, False)
    if schema is not None:
        _check_map(config, schema, "", fields, unknown, errors, True)
    dropped = tuple(sorted(k for k in config if isinstance(k, str) and k in DROPPED_KEYS))
    return CardValidation(fields, tuple(unknown), tuple(errors), dropped)


def validate_badge(config: Mapping[str, Any]) -> CardValidation:
    """Validate one view badge map. The caller records top-level unknown keys."""
    fields: dict[str, Any] = {}
    unknown: list[str] = []
    errors: list[str] = []
    _check_map(config, BADGE_SCHEMA, "", fields, unknown, errors, False)
    return CardValidation(fields, tuple(unknown), tuple(errors))


Classify = Callable[[Mapping[str, Any]], tuple[CardClass, str]]


@dataclass(frozen=True)
class RegistryEntry:
    type: str
    card_class: CardClass
    gap_text: str = ""
    # For custom:bubble-card this is the base schema (card_type only); use schema_for() to get
    # the per-card_type schema.
    schema: Mapping[str, FieldSpec] | None = None
    classify: Classify | None = None


_BUBBLE_CLASSES: Mapping[str, tuple[CardClass, str]] = {
    "button": (CardClass.NATIVE, ""),
    "slider": (CardClass.NATIVE, ""),
    "pop-up": (CardClass.NATIVE, ""),
    "media-player": (CardClass.DEGRADED, "play, pause, volume and source only"),
}


def _classify_bubble(fields: Mapping[str, Any]) -> tuple[CardClass, str]:
    card_type = fields.get("card_type")
    if isinstance(card_type, str) and card_type in _BUBBLE_CLASSES:
        return _BUBBLE_CLASSES[card_type]
    return CardClass.PLACEHOLDER, "unsupported bubble-card card_type"


def _classify_remote(_fields: Mapping[str, Any]) -> tuple[CardClass, str]:
    return CardClass.PLACEHOLDER, "universal-remote-card is a placeholder in release 1"


# Filter keys auto-entities may use (dashboard-inventory.md 1.3).
_AE_ENTRY_KEYS = frozenset(
    {"domain", "integration", "attributes", "state", "entity_id", "not", "options"}
)
_AE_ATTRIBUTE_KEYS = frozenset({"device_class"})
_AE_SORT_METHODS = frozenset({"name", "state"})
_AE_CARD_PARAMS = frozenset({"cards", "entities", "badges"})
# Deepest `not` nesting a filter entry may have; deeper is a PLACEHOLDER, not a RecursionError.
AE_MAX_NOT_DEPTH = 8


def _unsupported_entry_key(entry: Any, path: str, depth: int = 0) -> str | None:
    if depth > AE_MAX_NOT_DEPTH:
        return f"{path} (too deep)"
    if not isinstance(entry, dict):
        return f"{path} (not a map)"
    for key, value in entry.items():
        name = str(key)
        if name not in _AE_ENTRY_KEYS:
            return f"{path}.{name}"
        if name == "attributes":
            if not isinstance(value, dict):
                return f"{path}.attributes"
            for attr in value:
                if str(attr) not in _AE_ATTRIBUTE_KEYS:
                    return f"{path}.attributes.{attr}"
        elif name == "not":
            bad = _unsupported_entry_key(value, f"{path}.not", depth + 1)
            if bad is not None:
                return bad
    return None


def _first_unsupported_auto_entities_key(fields: Mapping[str, Any]) -> str | None:
    param = fields.get("card_param")
    if param is not None and param not in _AE_CARD_PARAMS:
        return "card_param"
    sort = fields.get("sort")
    if isinstance(sort, dict):
        for key in sort:
            if str(key) not in {"method", "numeric", "reverse", "ignore_case"}:
                return f"sort.{key}"
        method = sort.get("method")
        if method is not None and method not in _AE_SORT_METHODS:
            return "sort.method"
    flt = fields.get("filter")
    if isinstance(flt, dict):
        for key, entries in flt.items():
            name = str(key)
            if name not in ("include", "exclude"):
                return f"filter.{name}"
            if not isinstance(entries, list):
                return f"filter.{name}"
            for i, entry in enumerate(entries):
                bad = _unsupported_entry_key(entry, f"filter.{name}[{i}]")
                if bad is not None:
                    return bad
    return None


def _classify_auto_entities(fields: Mapping[str, Any]) -> tuple[CardClass, str]:
    bad = _first_unsupported_auto_entities_key(fields)
    if bad is not None:
        return CardClass.PLACEHOLDER, f"unsupported auto-entities key: {bad}"
    return CardClass.NATIVE, ""


def _entry(
    card_type: str, card_class: CardClass, gap: str = "", classify: Classify | None = None
) -> RegistryEntry:
    return RegistryEntry(card_type, card_class, gap, SCHEMAS.get(card_type), classify)


_N, _D, _P, _X = CardClass.NATIVE, CardClass.DEGRADED, CardClass.PLACEHOLDER, CardClass.DROPPED

_ENTRIES: tuple[RegistryEntry, ...] = (
    # Built-ins verified in frontend 20261125.5 create-card-element.ts:20-114.
    _entry("tile", _N),
    _entry("heading", _N),
    _entry("clock", _N),
    _entry("conditional", _N),
    _entry("glance", _N),
    _entry("weather-forecast", _N),
    _entry("horizontal-stack", _N),
    _entry("vertical-stack", _N),
    _entry("grid", _N),
    _entry("gauge", _N),
    _entry("picture-glance", _N),
    _entry("entities", _N),
    _entry("markdown", _N),
    _entry("picture-entity", _N),
    _entry("statistics-graph", _N),
    _entry("energy-usage-graph", _N),
    _entry("calendar", _D, "week list without the view switcher"),
    _entry("map", _D, "one map tile around the first entity, no pan or zoom"),
    _entry("alarm-panel", _N),
    _entry("thermostat", _D, "set-point steppers and mode list instead of the round control"),
    _entry("humidifier", _D, "set-point steppers and mode list instead of the round control"),
    # Custom cards (PLAN.md 5.4).
    _entry("custom:decluttering-card", _P, REASON_NOT_EXPANDED),
    _entry("custom:decluttering-template", _X, "template definition only"),
    _entry("custom:bubble-card", _N, classify=_classify_bubble),
    _entry("custom:vertical-stack-in-card", _N),
    _entry("custom:auto-entities", _N, classify=_classify_auto_entities),
    _entry("custom:power-flow-card-plus", _D, "static node diagram, no animated flows"),
    _entry("custom:weatherwise-card", _P, "radar not available on this display"),
    _entry("custom:windrose-card", _D, "simplified rose and labels"),
    _entry("custom:horizon-card", _D, "simple arc from sun.sun"),
    _entry("custom:mini-media-player", _D, "play, pause, volume and source only"),
    _entry("custom:universal-remote-card", _P, "placeholder in release 1", _classify_remote),
    _entry("custom:html-template-card", _X, "dropped and rebuilt as a native widget"),
    _entry("custom:alarmo-card", _D, "arm modes and keypad"),
    _entry(HOME_CARD, _D, "the Homescape plan as boxes with its devices' states, one level"),
)

REGISTRY: Mapping[str, RegistryEntry] = {e.type: e for e in _ENTRIES}


@dataclass(frozen=True)
class CardClassification:
    card_class: CardClass
    reason: str
    validation: CardValidation


def classify_card(
    config: Mapping[str, Any], expansion_reason: str | None = None
) -> CardClassification:
    """Class and reason for one card config.

    `expansion_reason` is the ExpansionError reason of a decluttering card that expansion left in
    place. A wrong type on a known key is a PLACEHOLDER naming the first error.
    """
    card_type = config.get("type")
    validation = validate_card(config)
    if not isinstance(card_type, str):
        return CardClassification(_P, REASON_MISSING_TYPE, validation)
    entry = REGISTRY.get(card_type)
    if entry is None:
        return CardClassification(_P, REASON_UNSUPPORTED_TYPE, validation)
    if card_type == "custom:decluttering-card":
        return CardClassification(_P, expansion_reason or entry.gap_text, validation)
    if validation.errors:
        return CardClassification(_P, f"invalid config: {validation.errors[0]}", validation)
    if entry.classify is not None:
        card_class, reason = entry.classify(validation.fields)
        return CardClassification(card_class, reason, validation)
    return CardClassification(entry.card_class, entry.gap_text, validation)
