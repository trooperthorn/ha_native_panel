"""The shared entity item view and its text (GUI-DESIGN.md M3.4 part 2, pure engine).

`ItemView` is what any entity-backed item draws: a name, a state line, an icon (the resolved
"mdi:" name and its glyph) and three colours, as plain strings, plus one `active` flag. An empty
string means the field is not drawn. `kind` is a fixed word; "entity" is the only one here.
`entity_item` builds it from an entity id or a map with `entity`, `name`, `icon` and
`state_content`, reusing the tile's rules: `format.state_text`, `icons.icon_for`,
`icons.glyph_for` and `theme.card_style` (D40: off and unavailable use disabled-text-color and
state-icon-color, never red). A missing entity reads "Unavailable" with the unavailable colours.
`entity_name` is the name rule the tile uses too: configured name, else `friendly_name`, else the
entity id, cleaned and capped.

`state_content_text` joins the `state`, `name` and scalar attribute keys of a `state_content`
(a string or a list) with a middle dot. A key it cannot format (`last_changed`, `last_updated`,
a map or list attribute) is skipped and its fixed kind is logged once, never its value; a key
whose attribute is absent or empty is skipped quietly. Booleans read "On" and "Off" (UNVERIFIED
against the frontend, which translates attributes). A text attribute follows the rule of a state
for a zero: it is written without a minus sign. An empty result falls back to the state text.

`visible_items` drops each item whose own `visibility` is false (`visibility.evaluate`, host =
the item's entity). The count is bounded by `MAX_ITEMS`.
"""

import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from hapanel.engine.format import MAX_TEXT, clean_text, state_text, unsigned_zeros
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.icons import glyph_for, icon_for
from hapanel.engine.present.controls import ControlView
from hapanel.engine.theme import ThemeTokens, card_style, named_colour
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext, evaluate

log = logging.getLogger(__name__)

KIND_ENTITY: Final = "entity"
MAX_NAME: Final = 64
MAX_ITEMS: Final = 200
MAX_CONTENT_KEYS: Final = 8
SEPARATOR: Final = " \u00b7 "
UNAVAILABLE: Final = "unavailable"
UNAVAILABLE_TEXT: Final = "Unavailable"
_INACTIVE: Final = frozenset({"off", "unavailable"})
MAX_NAME_ITEMS: Final = 8
MAX_PLAIN_NUMBER: Final = 1e15
_AGES: Final = (("year", 31557600), ("month", 2629800), ("week", 604800), ("day", 86400))
_TIME_KEYS: Final = frozenset({
    "last_changed", "last_updated", "last-changed", "last-updated",
    "last_triggered", "last-triggered",
})
# const.ts TIMESTAMP_STATE_DOMAINS: the state is the time of the last use, shown as its age.
_TIME_DOMAINS: Final = frozenset({
    "ai_task", "button", "conversation", "event", "image", "infrared", "input_button", "notify",
    "radio_frequency", "scene", "stt", "tag", "tts", "wake_word", "datetime",
})
# state-display.ts: what the state line shows when nothing was asked for, and what it leaves out
# when it is zero. A timer's remaining time and an update's progress are not drawn: the state is.
DEFAULT_CONTENT: Final[Mapping[str, tuple[str, ...]]] = {
    "climate": ("state", "current_temperature"), "cover": ("state", "current_position"),
    "fan": ("percentage",), "humidifier": ("state", "current_humidity"),
    "light": ("brightness",), "valve": ("state", "current_position"),
}
_HIDDEN_ZERO: Final = frozenset({
    ("valve", "current_position"), ("cover", "current_position"), ("fan", "percentage"),
    ("light", "brightness"),
})
# entity_attributes.ts: the units of attributes. A temperature has the bare degree sign.
_PERCENT: Final = _HIDDEN_ZERO | frozenset({
    ("cover", "current_tilt_position"), ("media_player", "volume_level"),
    ("sensor", "battery_level"),
    *((domain, key) for domain in ("climate", "humidifier") for key in (
        "humidity", "current_humidity", "min_humidity", "max_humidity", "target_humidity_low",
        "target_humidity_high", "target_humidity_step",
    )),
    *(("weather", key) for key in ("humidity", "cloud_coverage", "precipitation_probability")),
})
_SCALE: Final = {("light", "brightness"): 100 / 255, ("media_player", "volume_level"): 100}
_DEGREES: Final = frozenset({
    "temperature", "current_temperature", "target_temperature", "target_temp_high",
    "target_temp_low", "target_temp_step", "min_temp", "max_temp", "azimuth", "elevation",
    "dew_point", "apparent_temperature",
})
_WEATHER_UNITS: Final = ("wind_speed", "pressure", "visibility", "precipitation")
_PLACE_KEYS: Final = {"device_name": "device", "area_name": "area", "floor_name": "floor"}
_TIME_FLAGS: Final = ("show_last_changed", "show_last_updated")
_MAX_SCAN_DEPTH: Final = 6
_logged: set[str] = set()


@dataclass(frozen=True, slots=True)
class ItemView:
    kind: str
    name: str
    state_text: str
    icon: str  # the resolved "mdi:" name, or "" for none
    icon_glyph: str  # its one-character glyph, or "" when the table has no such name
    icon_color: str
    name_color: str
    state_color: str
    active: bool
    controls: tuple[ControlView, ...] = ()  # an entities row's own
    secondary: str = ""  # the second line of an entities row (`secondary_info`)
    index: int = -1  # what the GUI reports for a tap (see present.taps); -1 takes no touch
    key: str = ""  # which item of the config it is (taps.item_key), reported with the index


def _own_name(name: str | None, device: str | None) -> str | None:
    """An entity's name without its device's name in front; None when they are the same."""
    if not name or not device:
        return name or None
    if name == device:
        return None
    for suffix in (" ", ": ", " - "):
        start = f"{device}{suffix}"
        if name.lower().startswith(start.lower()) and len(name) > len(start):
            rest = name[len(start):]
            return rest[0].upper() + rest[1:]
    return name


def _name_part(
    item: object, entity_id: str, registries: Registries, friendly: object, with_device: bool
) -> str | None:
    """One item of a `name` list, e.g. `{type: device}`; None when it names nothing. An entity
    without a name of its own takes its device's, unless the list names the device too."""
    if isinstance(item, str):
        return item
    kind = item.get("type") if isinstance(item, Mapping) else None
    entry = registries.entities.get(entity_id)
    device = registries.devices.get(entry.device_id or "") if entry is not None else None
    area_id = (entry.area_id if entry is not None else None) or (
        device.area_id if device is not None else None
    )
    area = registries.areas.get(area_id or "")
    if kind == "text" and isinstance(item, Mapping):
        text = item.get("text")
        return text if isinstance(text, str) else None
    if kind == "entity":
        if entry is None:
            return friendly if isinstance(friendly, str) else None
        device_name = (device.name_by_user or device.name) if device is not None else None
        own = _own_name(entry.name or entry.original_name, device_name)
        return own if own or with_device else device_name
    if kind == "device" and device is not None:
        return device.name_by_user or device.name
    if kind == "area" and area is not None:
        return area.name
    if kind == "floor" and area is not None:
        floor = registries.floors.get(area.floor_id or "")
        return floor.name if floor is not None else None
    return None


def entity_name(
    configured: object, state: EntityState | None, entity_id: str,
    registries: Registries | None = None,
) -> str:
    """The configured name (a text, or items such as `{type: device}` joined with a blank), else
    the friendly name, else the entity id; cleaned and capped."""
    if registries is not None and isinstance(configured, Mapping | list | tuple):
        items = [configured] if isinstance(configured, Mapping) else configured[:MAX_NAME_ITEMS]
        friendly = state.attributes.get("friendly_name") if state is not None else None
        with_device = any(isinstance(i, Mapping) and i.get("type") == "device" for i in items)
        parts = [_name_part(i, entity_id, registries, friendly, with_device) for i in items]
        configured = " ".join(part.strip() for part in parts if part and part.strip())
    if isinstance(configured, str) and configured.strip():
        return clean_text(configured.strip(), MAX_NAME)
    friendly = state.attributes.get("friendly_name") if state is not None else None
    if isinstance(friendly, str) and friendly.strip():
        return clean_text(friendly.strip(), MAX_NAME)
    return clean_text(entity_id, MAX_NAME)


def _log_once(kind: str) -> None:
    if kind not in _logged:
        _logged.add(kind)
        log.warning("items: state_content key kind %s is not formatted; skipped", kind)


def age_text(seconds: float) -> str:
    """A time in the past in words, e.g. "5 minutes ago"; under 59 seconds "Just now"."""
    # The frontend's select-unit.ts: minutes from 59 s, hours from 59 min and days from 22 h,
    # minutes and hours rounded as Math.round rounds the negative difference (half goes down).
    # From 22 h it counts calendar days ("yesterday"), which needs the local date; here whole
    # units stay, so 22 h up to 48 h is "1 day ago" (never "24 hours ago" or "0 days ago").
    if seconds >= 22 * 3600:
        whole = max(seconds, 86400)
        word, size = next((word, size) for word, size in _AGES if whole >= size)
        count = int(whole // size)
    elif seconds >= 59 * 60:
        word, count = "hour", math.ceil(seconds / 3600 - 0.5)
    elif seconds >= 59:
        word, count = "minute", math.ceil(seconds / 60 - 0.5)
    else:
        return "Just now"
    return f"{count} {word}{'' if count == 1 else 's'} ago"


def shows_age(value: object, depth: int = 0) -> bool:
    """True when a card config shows the age of something anywhere (`last_changed` and the like,
    or an entity whose state is a time), so that the card must be drawn again as time passes."""
    if depth > _MAX_SCAN_DEPTH:
        return False
    if isinstance(value, str):
        return value.partition(".")[0] in _TIME_DOMAINS and "." in value
    if isinstance(value, Mapping):
        if any(value.get(flag) is True for flag in _TIME_FLAGS):
            return True
        entity = value.get("entity")
        if isinstance(entity, str) and shows_age(entity, depth):
            return True
        for option in ("state_content", "secondary_info", "attribute"):
            content = value.get(option)
            keys = [content] if isinstance(content, str) else content
            if isinstance(keys, list | tuple) and any(
                isinstance(key, str) and key.strip() in _TIME_KEYS for key in keys
            ):
                return True
        return any(
            shows_age(item, depth + 1) for item in value.values()
            if isinstance(item, Mapping | list | tuple)
        )
    if isinstance(value, list | tuple):
        return any(shows_age(item, depth + 1) for item in value)
    return False


# state_active.ts: the states of a domain that are not active, besides off, unknown and unavailable.
_REST: Final[Mapping[str, frozenset[str]]] = {
    "alarm_control_panel": frozenset({"disarmed"}), "cover": frozenset({"closed"}),
    "valve": frozenset({"closed"}), "lock": frozenset({"locked"}),
    "device_tracker": frozenset({"not_home"}), "person": frozenset({"not_home"}),
    "media_player": frozenset({"standby"}), "lawn_mower": frozenset({"docked", "paused"}),
    "vacuum": frozenset({"idle", "docked", "paused"}), "camera": frozenset({"idle"}),
    "timer": frozenset({"idle", "paused"}), "plant": frozenset({"ok"}),
    "group": frozenset({"not_home", "closed", "unlocked", "ok"}),
}


def state_active(state: EntityState) -> bool:
    """Whether Home Assistant colours the entity as active."""
    domain = state.entity_id.partition(".")[0]
    if domain in _TIME_DOMAINS:
        return state.state != UNAVAILABLE
    if domain == "alert":  # "off" is an alert that was acknowledged
        return state.state not in ("idle", "unknown", UNAVAILABLE)
    if state.state in ("off", "unknown", UNAVAILABLE):
        return False
    return state.state not in _REST.get(domain, ())


def _since(value: object, now: datetime | None) -> str | None:
    """The age of an ISO time such as "2026-12-23T10:11:12+00:00"; None for any other value."""
    if now is None or not isinstance(value, str):
        return None
    try:
        then = datetime.fromisoformat(value)
    except ValueError:
        return None
    return age_text((now - then).total_seconds()) if then.tzinfo is not None else None


def _attribute_text(value: object) -> str | None:
    if isinstance(value, bool):
        return "On" if value else "Off"
    if isinstance(value, int | float):  # like the frontend: grouped, at most two decimals
        if not math.isfinite(value) or abs(value) >= MAX_PLAIN_NUMBER:
            return None
        text = f"{value:,.2f}".rstrip("0").rstrip(".")
        return "0" if text == "-0" else text
    if isinstance(value, str) and value.strip():
        return clean_text(unsigned_zeros(value.strip()), MAX_TEXT)
    return None


def attribute_text(
    state: EntityState, key: str, registries: Registries, translations: Translations | None,
    unit: bool = True,
) -> str | None:
    """An attribute with its unit, or in Home Assistant's words; None when there is no text."""
    value = state.attributes.get(key)
    domain = state.entity_id.partition(".")[0]
    if isinstance(value, int | float) and not isinstance(value, bool) and (
        abs(value) < MAX_PLAIN_NUMBER
    ):
        if (domain, key) == ("media_player", "media_duration"):
            minutes, seconds = divmod(int(max(value, 0)), 60)
            hours, minutes = divmod(minutes, 60)
            return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"
        scale = _SCALE.get((domain, key))
        text = _attribute_text(value if scale is None else math.floor(value * scale + 0.5))
        if text is None or not unit:
            return text
        if (domain, key) in _PERCENT:
            return text + "%"
        if domain == "light" and key.endswith("color_temp_kelvin"):
            return text + " K"
        own = state.attributes.get(f"{key}_unit")
        if domain == "weather" and key in _WEATHER_UNITS and isinstance(own, str):
            return clean_text(f"{text} {own}", MAX_TEXT)
        return text + "\u00b0" if key in _DEGREES else text
    if isinstance(value, str) and translations is not None:
        device_class = state.attributes.get("device_class")
        translated = translations.attribute(
            state.entity_id, registries.entities.get(state.entity_id),
            device_class if isinstance(device_class, str) else None, key, value,
        )
        if translated is not None:
            return clean_text(translated, MAX_TEXT)
    return _attribute_text(value)


def state_content_text(
    state: EntityState,
    state_content: object,
    registries: Registries,
    translations: Translations | None = None,
    name: str | None = None,
    now: datetime | None = None,
) -> str:
    """The state line for a `state_content` string or list; the state text when nothing formats.
    A time needs `now`: `last_changed` and the like are left out without it."""
    entry = registries.entities.get(state.entity_id)
    plain = state_text(state, entry, translations)
    domain = state.entity_id.partition(".")[0]
    if domain in _TIME_DOMAINS:
        plain = _since(state.state, now) or plain
    if isinstance(state_content, str):
        keys: Sequence[object] = (state_content,)
    elif isinstance(state_content, list | tuple):
        keys = state_content[:MAX_CONTENT_KEYS]
    else:
        return plain
    parts: list[str] = []
    for key in keys:
        if not isinstance(key, str):
            _log_once("key")
            continue
        if key == "state":
            parts.append(plain)
        elif key == "entity-id":
            parts.append(state.entity_id)
        elif key == "name":
            parts.append(name if name is not None else entity_name(None, state, state.entity_id))
        elif key in _PLACE_KEYS:
            place = _name_part(
                {"type": _PLACE_KEYS[key]}, state.entity_id, registries, None, False
            )
            if place:
                parts.append(place)
        elif key.endswith("triggered") and key in _TIME_KEYS:
            triggered = _since(state.attributes.get("last_triggered"), now)
            if triggered is not None:
                parts.append(triggered)
        elif key in _TIME_KEYS:
            stamp = state.last_changed if key.endswith("changed") else state.last_updated
            if now is not None and stamp > 0:
                parts.append(age_text(now.timestamp() - stamp))
        else:
            value = state.attributes.get(key)
            if isinstance(value, Mapping | list | tuple):
                _log_once("structure")
                continue
            if (domain, key) in _HIDDEN_ZERO and not value:
                continue
            text = attribute_text(state, key, registries, translations)
            if text is not None:
                parts.append(text)
    if parts:
        return clean_text(SEPARATOR.join(parts), MAX_TEXT)
    return plain


def _field(config: object, key: str) -> object:
    return config.get(key) if isinstance(config, Mapping) else None


def entity_item(
    config: object,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None,
    codepoints: Mapping[str, int] | None,
    *,
    show_name: bool = True,
    show_state: bool = True,
    show_icon: bool = True,
    now: datetime | None = None,
    defaults: bool = False,
) -> ItemView:
    """The view of one entity item from an entity id or a map; a missing entity is unavailable.
    `defaults`: without a `state_content` the state line is that of `DEFAULT_CONTENT`."""
    entity = config if isinstance(config, str) else _field(config, "entity")
    entity_id = entity if isinstance(entity, str) else ""
    state = store.get(entity_id) if entity_id else None
    entry = registries.entities.get(entity_id)
    name = entity_name(_field(config, "name"), state, entity_id, registries)
    if state is None:
        style = card_style(UNAVAILABLE, tokens)
        text = UNAVAILABLE_TEXT
    else:
        style = card_style(state, tokens)
        content = _field(config, "state_content")
        if content is None and defaults:
            content = DEFAULT_CONTENT.get(entity_id.partition(".")[0])
        text = state_content_text(state, content, registries, translations, name, now)
    configured = _field(config, "icon")
    icon = icon_for(configured if isinstance(configured, str) else None, state, entry, entity_id)
    active = state is not None and state.state not in _INACTIVE
    colour = named_colour(_field(config, "color"), tokens) if active else None
    return ItemView(
        kind=KIND_ENTITY,
        name=name if show_name else "",
        state_text=text if show_state else "",
        icon=icon if show_icon else "",
        icon_glyph=glyph_for(icon, codepoints or {}) if show_icon else "",
        icon_color=colour or style.icon,
        name_color=style.name_text,
        state_color=style.state_text,
        active=active,
    )


def visible_items(
    configs: Iterable[object], store: EntityStore, ctx: EvalContext
) -> tuple[object, ...]:
    """The items whose own `visibility` holds, in order; at most `MAX_ITEMS` are considered."""
    kept: list[object] = []
    for index, config in enumerate(configs):
        if index >= MAX_ITEMS:
            break
        conditions = _field(config, "visibility")
        entity = config if isinstance(config, str) else _field(config, "entity")
        host = entity if isinstance(entity, str) else None
        if evaluate(conditions, host, store, ctx):
            kept.append(config)
    return tuple(kept)


__all__ = [
    "ItemView",
    "age_text",
    "attribute_text",
    "entity_item",
    "entity_name",
    "shows_age",
    "state_content_text",
    "visible_items",
]
