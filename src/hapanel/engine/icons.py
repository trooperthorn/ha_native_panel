"""Icon names and glyphs (GUI-DESIGN.md E15, M3.4).

icon_for(configured, state, entry) gives the "mdi:" name a card draws, or "" for none. Order:
the card config icon, the entity registry icon, the state's `icon` attribute, then the defaults.
Only names that match ICON_PATTERN pass; any other icon set ("phu:", "hue:") is skipped and the
next source is tried. The defaults follow the frontend (src/data/icons.ts getIconFromTranslations
and getIconFromRange): for the entity's domain pick the entry for its device class, else "_";
then the entry for the current state, else a numeric state in the range table (the highest key
at or below the value; a value below the lowest key, or no number, gives the entry default, as in
the documented icon-translations rule), else the entry default. The special cases are `sun`
(`above_horizon` draws the sun, any other state a moon) and `input_datetime` (date and time
attributes pick calendar, clock or both). Not implemented: the mirror's stateIcon also special-cases
`device_tracker` (source_type router or bluetooth) and `update` (not "on" draws mdi:package-down;
here off draws mdi:package from core's table); those two use the core table rows only.
A domain with no table gets "mdi:bookmark", the frontend's last fallback. The lock
table departs from core on purpose (D41): only "locked" draws the closed padlock, and a lock that
is unavailable, unknown or missing draws mdi:lock-question, so it never reads as locked.

Sources. DOMAIN_ICONS rows are copied from the `entity_component` blocks of
homeassistant/components/<domain>/icons.json in Home Assistant core 2026.12.0 (local clone
ha-core-reference, read with `git show`, as its working tree is sparse). The range rule is from
ha-developers-docs core/integration-quality-scale/rules/icon-translations.md. FALLBACK_DOMAIN_ICONS
takes the core value where core has an entity_component and otherwise the DOMAIN_FALLBACK_ICONS
table of the ha_card_bubble mirror of the frontend (commit f909d51), as is the `sun` and
`input_datetime` logic (its stateIcon); the frontend's own src/data/icons.ts and state_icon.ts are
not available locally, so those rest on the mirror. Every sensor and number device class of
core's table is present. Left out on purpose: domains the panel does not draw (for example ai_task,
conversation, tts, stt, wake_word, proximity, plant, template) fall to
"mdi:bookmark". The humidifier device classes and timer states are not in core, so the panel draws
one icon for each.

Not resolved: icons that a platform names through its own translation key (entity translations
in `icons`, for example a sensor whose integration ships a per-key icon). The panel does not
fetch the `icons` translation category, so such an entity shows the device class or domain icon.

Glyphs. The vendored upstream Material Design Icons v7.4.47 name list is read by
load_codepoints() with a strict per-line pattern (not an SCSS parser); glyph_for() turns a name
into one character of the vendored font (MDI_FONT_FAMILY).
"""

import logging
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Final

import hapanel
from hapanel.engine.ha.registries import EntityEntry
from hapanel.engine.ha.store import EntityState

log = logging.getLogger(__name__)

ICON_PATTERN: Final = re.compile(r"mdi:[a-z0-9-]{1,64}")
FALLBACK_ICON: Final = "mdi:bookmark"
MDI_FONT_FAMILY: Final = "Material Design Icons"
MDI_DIR: Final = Path(hapanel.__file__).resolve().parent / "assets" / "mdi"
MDI_FONT_PATH: Final = MDI_DIR / "materialdesignicons-webfont.ttf"
MDI_NAMES_PATH: Final = MDI_DIR / "_variables.scss"
MDI_LICENSE_PATH: Final = MDI_DIR / "LICENSE"

_MAX_STATE_LEN = 64
_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_ENTRY_LINE = re.compile(r'  "([a-z0-9]+(?:-[a-z0-9]+)*)": ([0-9A-F]{4,6}),?')
_MAX_NAME_LEN = 64
_MAX_CODEPOINT = 0x10FFFF
_MAX_FILE_BYTES = 1_000_000


@dataclass(frozen=True, slots=True)
class _Icons:
    default: str
    state: Mapping[str, str]
    range: tuple[tuple[float, str], ...]


def _E(  # noqa: N802 - a table row constructor, kept short
    default: str,
    state: Mapping[str, str] | None = None,
    range: tuple[tuple[float, str], ...] = (),  # noqa: A002
) -> _Icons:
    return _Icons(default, MappingProxyType(dict(state or {})), range)


# domain -> device class (or "_") -> icons
DOMAIN_ICONS: Final[Mapping[str, Mapping[str, _Icons]]] = {
    "light": {
        "_": _E("mdi:lightbulb", {"off": "mdi:lightbulb-off"}),
    },
    "switch": {
        "_": _E("mdi:toggle-switch-variant", {"off": "mdi:toggle-switch-variant-off"}),
        "outlet": _E("mdi:power-plug", {"off": "mdi:power-plug-off"}),
        "switch": _E("mdi:toggle-switch-variant", {"off": "mdi:toggle-switch-variant-off"}),
    },
    "cover": {
        "_": _E(
            "mdi:dock-top",
            {"closed": "mdi:card", "closing": "mdi:arrow-down-box", "opening": "mdi:arrow-up-box"},
        ),
        "awning": _E(
            "mdi:awning",
            {
                "closed": "mdi:awning-outline",
                "closing": "mdi:arrow-collapse-up",
                "opening": "mdi:arrow-expand-down",
            },
        ),
        "blind": _E(
            "mdi:blinds-horizontal",
            {
                "closed": "mdi:blinds-horizontal-closed",
                "closing": "mdi:arrow-down-box",
                "opening": "mdi:arrow-up-box",
            },
        ),
        "curtain": _E(
            "mdi:curtains",
            {
                "closed": "mdi:curtains-closed",
                "closing": "mdi:arrow-collapse-horizontal",
                "opening": "mdi:arrow-split-vertical",
            },
        ),
        "damper": _E("mdi:circle", {"closed": "mdi:circle-slice-8"}),
        "door": _E("mdi:door-open", {"closed": "mdi:door-closed"}),
        "garage": _E(
            "mdi:garage-open",
            {
                "closed": "mdi:garage",
                "closing": "mdi:arrow-down-box",
                "opening": "mdi:arrow-up-box",
            },
        ),
        "gate": _E(
            "mdi:gate-open",
            {
                "closed": "mdi:gate",
                "closing": "mdi:arrow-collapse-horizontal",
                "opening": "mdi:arrow-split-vertical",
            },
        ),
        "shade": _E(
            "mdi:roller-shade",
            {
                "closed": "mdi:roller-shade-closed",
                "closing": "mdi:arrow-down-box",
                "opening": "mdi:arrow-up-box",
            },
        ),
        "shutter": _E(
            "mdi:window-shutter-open",
            {
                "closed": "mdi:window-shutter",
                "closing": "mdi:arrow-down-box",
                "opening": "mdi:arrow-up-box",
            },
        ),
        "window": _E(
            "mdi:window-open-variant",
            {
                "closed": "mdi:window-closed-variant",
                "closing": "mdi:arrow-down-box",
                "opening": "mdi:arrow-up-box",
            },
        ),
    },
    "binary_sensor": {
        "_": _E("mdi:radiobox-blank", {"on": "mdi:checkbox-marked-circle"}),
        "battery": _E("mdi:battery", {"on": "mdi:battery-outline"}),
        "battery_charging": _E("mdi:battery", {"on": "mdi:battery-charging"}),
        "carbon_monoxide": _E("mdi:smoke-detector", {"on": "mdi:smoke-detector-alert"}),
        "cold": _E("mdi:thermometer", {"on": "mdi:snowflake"}),
        "connectivity": _E("mdi:close-network-outline", {"on": "mdi:check-network-outline"}),
        "door": _E("mdi:door-closed", {"on": "mdi:door-open"}),
        "garage_door": _E("mdi:garage", {"on": "mdi:garage-open"}),
        "gas": _E("mdi:check-circle", {"on": "mdi:alert-circle"}),
        "glass_break": _E("mdi:glass-fragile"),
        "heat": _E("mdi:thermometer", {"on": "mdi:fire"}),
        "light": _E("mdi:brightness-5", {"on": "mdi:brightness-7"}),
        "lock": _E("mdi:lock", {"on": "mdi:lock-open"}),
        "moisture": _E("mdi:water-off", {"on": "mdi:water"}),
        "motion": _E("mdi:motion-sensor-off", {"on": "mdi:motion-sensor"}),
        "moving": _E("mdi:octagon", {"on": "mdi:arrow-right"}),
        "occupancy": _E("mdi:home-outline", {"on": "mdi:home"}),
        "opening": _E("mdi:square", {"on": "mdi:square-outline"}),
        "plug": _E("mdi:power-plug-off", {"on": "mdi:power-plug"}),
        "power": _E("mdi:power-plug-off", {"on": "mdi:power-plug"}),
        "presence": _E("mdi:home-outline", {"on": "mdi:home"}),
        "problem": _E("mdi:check-circle", {"on": "mdi:alert-circle"}),
        "running": _E("mdi:stop", {"on": "mdi:play"}),
        "safety": _E("mdi:check-circle", {"on": "mdi:alert-circle"}),
        "smoke": _E("mdi:smoke-detector-variant", {"on": "mdi:smoke-detector-variant-alert"}),
        "sound": _E("mdi:music-note-off", {"on": "mdi:music-note"}),
        "tamper": _E("mdi:check-circle", {"on": "mdi:alert-circle"}),
        "update": _E("mdi:package", {"on": "mdi:package-up"}),
        "vibration": _E("mdi:crop-portrait", {"on": "mdi:vibrate"}),
        "window": _E("mdi:window-closed-variant", {"on": "mdi:window-open-variant"}),
    },
    "sensor": {
        "_": _E("mdi:eye"),
        "battery": _E(
            "mdi:battery-unknown",
            range=(
                (0, "mdi:battery-alert"),
                (10, "mdi:battery-10"),
                (20, "mdi:battery-20"),
                (30, "mdi:battery-30"),
                (40, "mdi:battery-40"),
                (50, "mdi:battery-50"),
                (60, "mdi:battery-60"),
                (70, "mdi:battery-70"),
                (80, "mdi:battery-80"),
                (90, "mdi:battery-90"),
                (100, "mdi:battery"),
            ),
        ),
        "carbon_dioxide": _E("mdi:molecule-co2"),
        "current": _E("mdi:current-ac"),
        "distance": _E("mdi:arrow-left-right"),
        "duration": _E("mdi:progress-clock"),
        "energy": _E("mdi:lightning-bolt"),
        "humidity": _E("mdi:water-percent"),
        "illuminance": _E("mdi:brightness-5"),
        "moisture": _E("mdi:water-percent"),
        "power": _E("mdi:flash"),
        "precipitation": _E("mdi:weather-rainy"),
        "pressure": _E("mdi:gauge"),
        "signal_strength": _E("mdi:wifi"),
        "speed": _E("mdi:speedometer"),
        "temperature": _E("mdi:thermometer"),
        "timestamp": _E("mdi:clock"),
        "voltage": _E("mdi:sine-wave"),
        "wind_direction": _E(
            "mdi:compass-rose",
            range=(
                (0, "mdi:arrow-down"),
                (22.5, "mdi:arrow-bottom-left"),
                (67.5, "mdi:arrow-left"),
                (112.5, "mdi:arrow-top-left"),
                (157.5, "mdi:arrow-up"),
                (202.5, "mdi:arrow-top-right"),
                (247.5, "mdi:arrow-right"),
                (292.5, "mdi:arrow-bottom-right"),
                (337.5, "mdi:arrow-down"),
            ),
        ),
        "wind_speed": _E("mdi:weather-windy"),
        "absolute_humidity": _E("mdi:water-opacity"),
        "apparent_power": _E("mdi:flash"),
        "aqi": _E("mdi:air-filter"),
        "area": _E("mdi:texture-box"),
        "atmospheric_pressure": _E("mdi:thermometer-lines"),
        "blood_glucose_concentration": _E("mdi:spoon-sugar"),
        "carbon_monoxide": _E("mdi:molecule-co"),
        "conductivity": _E("mdi:sprout-outline"),
        "data_rate": _E("mdi:transmission-tower"),
        "data_size": _E("mdi:database"),
        "date": _E("mdi:calendar"),
        "energy_storage": _E("mdi:car-battery"),
        "enum": _E("mdi:eye"),
        "frequency": _E("mdi:sine-wave"),
        "gas": _E("mdi:meter-gas"),
        "irradiance": _E("mdi:sun-wireless"),
        "monetary": _E("mdi:cash"),
        "nitrogen_dioxide": _E("mdi:molecule"),
        "nitrogen_monoxide": _E("mdi:molecule"),
        "nitrous_oxide": _E("mdi:molecule"),
        "ozone": _E("mdi:molecule"),
        "ph": _E("mdi:ph"),
        "pm1": _E("mdi:molecule"),
        "pm10": _E("mdi:molecule"),
        "pm25": _E("mdi:molecule"),
        "pm4": _E("mdi:molecule"),
        "power_factor": _E("mdi:angle-acute"),
        "precipitation_intensity": _E("mdi:weather-pouring"),
        "radon": _E("mdi:radioactive"),
        "reactive_energy": _E("mdi:lightning-bolt"),
        "reactive_power": _E("mdi:flash"),
        "sound_pressure": _E("mdi:ear-hearing"),
        "sulphur_dioxide": _E("mdi:molecule"),
        "temperature_delta": _E("mdi:thermometer"),
        "uptime": _E("mdi:clock-start"),
        "volatile_organic_compounds": _E("mdi:molecule"),
        "volatile_organic_compounds_parts": _E("mdi:molecule"),
        "volume": _E("mdi:car-coolant-level"),
        "volume_flow_rate": _E("mdi:pipe-valve"),
        "volume_storage": _E("mdi:storage-tank"),
        "water": _E("mdi:water"),
        "weight": _E("mdi:weight"),
    },
    "number": {
        "_": _E("mdi:ray-vertex"),
        "absolute_humidity": _E("mdi:water-opacity"),
        "apparent_power": _E("mdi:flash"),
        "aqi": _E("mdi:air-filter"),
        "area": _E("mdi:texture-box"),
        "atmospheric_pressure": _E("mdi:thermometer-lines"),
        "battery": _E("mdi:battery"),
        "blood_glucose_concentration": _E("mdi:spoon-sugar"),
        "carbon_dioxide": _E("mdi:molecule-co2"),
        "carbon_monoxide": _E("mdi:molecule-co"),
        "conductivity": _E("mdi:sprout-outline"),
        "current": _E("mdi:current-ac"),
        "data_rate": _E("mdi:transmission-tower"),
        "data_size": _E("mdi:database"),
        "distance": _E("mdi:arrow-left-right"),
        "duration": _E("mdi:progress-clock"),
        "energy": _E("mdi:lightning-bolt"),
        "energy_storage": _E("mdi:car-battery"),
        "frequency": _E("mdi:sine-wave"),
        "gas": _E("mdi:meter-gas"),
        "humidity": _E("mdi:water-percent"),
        "illuminance": _E("mdi:brightness-5"),
        "irradiance": _E("mdi:sun-wireless"),
        "moisture": _E("mdi:water-percent"),
        "monetary": _E("mdi:cash"),
        "nitrogen_dioxide": _E("mdi:molecule"),
        "nitrogen_monoxide": _E("mdi:molecule"),
        "nitrous_oxide": _E("mdi:molecule"),
        "ozone": _E("mdi:molecule"),
        "ph": _E("mdi:ph"),
        "pm1": _E("mdi:molecule"),
        "pm10": _E("mdi:molecule"),
        "pm25": _E("mdi:molecule"),
        "power": _E("mdi:flash"),
        "power_factor": _E("mdi:angle-acute"),
        "precipitation": _E("mdi:weather-rainy"),
        "precipitation_intensity": _E("mdi:weather-pouring"),
        "pressure": _E("mdi:gauge"),
        "radon": _E("mdi:radioactive"),
        "reactive_energy": _E("mdi:lightning-bolt"),
        "reactive_power": _E("mdi:flash"),
        "signal_strength": _E("mdi:wifi"),
        "sound_pressure": _E("mdi:ear-hearing"),
        "speed": _E("mdi:speedometer"),
        "sulfur_dioxide": _E("mdi:molecule"),
        "temperature": _E("mdi:thermometer"),
        "temperature_delta": _E("mdi:thermometer"),
        "volatile_organic_compounds": _E("mdi:molecule"),
        "volatile_organic_compounds_parts": _E("mdi:molecule"),
        "voltage": _E("mdi:sine-wave"),
        "volume": _E("mdi:car-coolant-level"),
        "volume_flow_rate": _E("mdi:pipe-valve"),
        "volume_storage": _E("mdi:storage-tank"),
        "water": _E("mdi:water"),
        "weight": _E("mdi:weight"),
        "wind_direction": _E("mdi:compass-rose"),
        "wind_speed": _E("mdi:weather-windy"),
    },
    "climate": {
        "_": _E("mdi:thermostat"),
    },
    "media_player": {
        "_": _E(
            "mdi:cast",
            {
                "off": "mdi:cast-off",
                "paused": "mdi:cast-connected",
                "playing": "mdi:cast-connected",
            },
        ),
        "projector": _E("mdi:projector", {"off": "mdi:projector-off"}),
        "receiver": _E("mdi:audio-video", {"off": "mdi:audio-video-off"}),
        "speaker": _E(
            "mdi:speaker",
            {
                "off": "mdi:speaker-off",
                "paused": "mdi:speaker-pause",
                "playing": "mdi:speaker-play",
            },
        ),
        "tv": _E(
            "mdi:television",
            {
                "off": "mdi:television-off",
                "paused": "mdi:television-pause",
                "playing": "mdi:television-play",
            },
        ),
    },
    "alarm_control_panel": {
        "_": _E(
            "mdi:shield",
            {
                "armed_away": "mdi:shield-lock",
                "armed_custom_bypass": "mdi:security",
                "armed_home": "mdi:shield-home",
                "armed_night": "mdi:shield-moon",
                "armed_vacation": "mdi:shield-airplane",
                "disarmed": "mdi:shield-off",
                "pending": "mdi:shield-outline",
                "triggered": "mdi:bell-ring",
            },
        ),
    },
    "automation": {
        "_": _E("mdi:robot", {"off": "mdi:robot-off", "unavailable": "mdi:robot-confused"}),
    },
    "script": {
        "_": _E("mdi:script-text", {"on": "mdi:script-text-play"}),
    },
    "button": {
        "_": _E("mdi:button-pointer"),
        "identify": _E("mdi:crosshairs-question"),
        "restart": _E("mdi:restart"),
        "update": _E("mdi:package-up"),
    },
    "weather": {
        "_": _E(
            "mdi:weather-partly-cloudy",
            {
                "clear-night": "mdi:weather-night",
                "cloudy": "mdi:weather-cloudy",
                "exceptional": "mdi:alert-circle-outline",
                "fog": "mdi:weather-fog",
                "hail": "mdi:weather-hail",
                "lightning": "mdi:weather-lightning",
                "lightning-rainy": "mdi:weather-lightning-rainy",
                "pouring": "mdi:weather-pouring",
                "rainy": "mdi:weather-rainy",
                "snowy": "mdi:weather-snowy",
                "snowy-rainy": "mdi:weather-snowy-rainy",
                "sunny": "mdi:weather-sunny",
                "windy": "mdi:weather-windy",
                "windy-variant": "mdi:weather-windy-variant",
            },
        ),
    },
    "device_tracker": {
        "_": _E("mdi:account", {"not_home": "mdi:account-arrow-right"}),
    },
    "update": {
        "_": _E("mdi:package-up", {"off": "mdi:package"}),
    },
    "select": {
        "_": _E("mdi:format-list-bulleted"),
    },
    "vacuum": {
        "_": _E("mdi:robot-vacuum"),
    },
    "calendar": {
        "_": _E("mdi:calendar", {"off": "mdi:calendar-blank", "on": "mdi:calendar-check"}),
    },
    "event": {
        "_": _E("mdi:eye-check"),
        "button": _E("mdi:gesture-tap-button"),
        "doorbell": _E("mdi:doorbell"),
        "motion": _E("mdi:motion-sensor"),
    },
    "text": {
        "_": _E("mdi:form-textbox"),
    },
    "water_heater": {
        "_": _E("mdi:water-boiler", {"off": "mdi:water-boiler-off"}),
    },
    "lock": {
        "_": _E(
            "mdi:lock-question",
            {
                "jammed": "mdi:lock-alert",
                "locked": "mdi:lock",
                "locking": "mdi:lock-clock",
                "open": "mdi:lock-open-variant",
                "opening": "mdi:lock-clock",
                "unlocked": "mdi:lock-open-variant",
                "unlocking": "mdi:lock-clock",
            },
        )
    },
    "fan": {"_": _E("mdi:fan", {"off": "mdi:fan-off"})},
    "camera": {"_": _E("mdi:video", {"off": "mdi:video-off"})},
    "humidifier": {"_": _E("mdi:air-humidifier", {"off": "mdi:air-humidifier-off"})},
    "input_boolean": {"_": _E("mdi:check-circle-outline", {"off": "mdi:close-circle-outline"})},
    "person": {"_": _E("mdi:account", {"not_home": "mdi:account-arrow-right"})},
    "valve": {
        "_": _E(
            "mdi:valve-open",
            {"closed": "mdi:valve-closed", "closing": "mdi:valve", "opening": "mdi:valve"},
        ),
        "gas": _E("mdi:meter-gas"),
        "water": _E(
            "mdi:valve-open",
            {"closed": "mdi:valve-closed", "closing": "mdi:valve", "opening": "mdi:valve"},
        ),
    },
    "remote": {"_": _E("mdi:remote", {"off": "mdi:remote-off"})},
}

# Domains whose icon does not depend on state or device class (number has its device-class rows in
# DOMAIN_ICONS). Core 2026.12.0 icons.json:
# scene, siren, todo, image, notify, date, time, datetime, lawn_mower. The rest are from the
# DOMAIN_FALLBACK_ICONS table of the ha_card_bubble mirror of the frontend (commit f909d51), the
# frontend source itself being absent locally. timer: that mirror (core's timer has no
# entity_component, so the panel draws the one icon whatever the state).
FALLBACK_DOMAIN_ICONS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "scene": "mdi:palette",
        "zone": "mdi:map-marker-radius",
        "counter": "mdi:counter",
        "group": "mdi:google-circles-communities",
        "input_button": "mdi:button-pointer",
        "input_number": "mdi:ray-vertex",
        "input_select": "mdi:format-list-bulleted",
        "input_text": "mdi:form-textbox",
        "input_datetime": "mdi:calendar-clock",
        "sun": "mdi:white-balance-sunny",
        "timer": "mdi:timer-outline",
        "siren": "mdi:bullhorn",
        "todo": "mdi:clipboard-list",
        "image": "mdi:image",
        "notify": "mdi:message",
        "date": "mdi:calendar",
        "time": "mdi:clock",
        "datetime": "mdi:calendar-clock",
        "lawn_mower": "mdi:robot-mower",
        "schedule": "mdi:calendar-clock",
        "alert": "mdi:alert",
    }
)

_SUN_BELOW = "mdi:weather-night"
_DATE_ONLY = "mdi:calendar"
_TIME_ONLY = "mdi:clock"


def clean_icon(value: object) -> str:
    """value if it is an "mdi:" name of the allowed shape, else ""."""
    if isinstance(value, str) and ICON_PATTERN.fullmatch(value):
        return value
    return ""


def _number(text: str) -> float | None:
    if len(text) > _MAX_STATE_LEN or not _NUMBER.fullmatch(text.strip()):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def _from_range(value: float, ranges: tuple[tuple[float, str], ...]) -> str:
    chosen = ""
    for key, icon in ranges:
        if value >= key:
            chosen = icon
    return chosen


def _from_entry(icons: _Icons, state: str) -> str:
    named = icons.state.get(state)
    if named is not None:
        return named
    if icons.range:
        value = _number(state)
        if value is not None:
            return _from_range(value, icons.range) or icons.default
    return icons.default


def _truthy(value: object) -> bool:
    return value is True


def _default_icon(entity_id: str, state: EntityState | None) -> str:
    domain = entity_id.partition(".")[0]
    raw = state.state if state is not None else ""
    attributes: Mapping[str, object] = state.attributes if state is not None else {}
    if domain == "sun":
        return FALLBACK_DOMAIN_ICONS["sun"] if raw == "above_horizon" else _SUN_BELOW
    if domain == "input_datetime":
        has_date = _truthy(attributes.get("has_date"))
        has_time = _truthy(attributes.get("has_time"))
        if has_date and not has_time:
            return _DATE_ONLY
        if has_time and not has_date:
            return _TIME_ONLY
        return FALLBACK_DOMAIN_ICONS["input_datetime"]
    by_class = DOMAIN_ICONS.get(domain)
    if by_class is None:
        return FALLBACK_DOMAIN_ICONS.get(domain, FALLBACK_ICON)
    device_class = attributes.get("device_class")
    icons = by_class.get(device_class) if isinstance(device_class, str) else None
    if icons is None:
        icons = by_class.get("_")
    if icons is None:
        return FALLBACK_DOMAIN_ICONS.get(domain, FALLBACK_ICON)
    return _from_entry(icons, raw)


def icon_for(
    configured: str | None,
    state: EntityState | None,
    entry: EntityEntry | None,
    entity_id: str | None = None,
) -> str:
    """The "mdi:" name to draw, or "" when there is no entity and no valid configured icon.

    entity_id names the domain when both state and entry are None; otherwise the state's or the
    entry's id is used.
    """
    for candidate in (
        configured,
        entry.icon if entry is not None else None,
        state.attributes.get("icon") if state is not None else None,
    ):
        name = clean_icon(candidate)
        if name:
            return name
    if state is not None:
        return _default_icon(state.entity_id, state)
    if entry is not None:
        return _default_icon(entry.entity_id, None)
    if entity_id:
        return _default_icon(entity_id, None)
    return ""


def load_codepoints(path: Path = MDI_NAMES_PATH) -> Mapping[str, int]:
    """name -> codepoint from the vendored `_variables.scss`; empty when absent or unusable.

    Only lines of the form `  "abacus": F16E0,` count. A name must be lowercase words joined by
    hyphens (at most 64 characters), the codepoint 4 to 6 upper-case hex digits in the Unicode
    range and not a surrogate. Other lines are ignored. Logs one line with the class name only.
    """
    try:
        if path.stat().st_size > _MAX_FILE_BYTES:
            raise ValueError
        text = path.read_text(encoding="ascii")
    except (OSError, ValueError) as err:
        log.warning("icon name list unreadable (%s)", type(err).__name__)
        return MappingProxyType({})
    table: dict[str, int] = {}
    skipped = 0
    inside = False
    for line in text.splitlines():
        if line.startswith("$mdi-icons:"):
            inside = True
            continue
        if not inside:
            continue
        if line.startswith(")"):
            break
        match = _ENTRY_LINE.fullmatch(line)
        code = int(match.group(2), 16) if match is not None else -1
        if (
            match is None
            or len(match.group(1)) > _MAX_NAME_LEN
            or code > _MAX_CODEPOINT
            or 0xD800 <= code <= 0xDFFF
            or code < 0x20
        ):
            if line.strip():
                skipped += 1
            continue
        table[match.group(1)] = code
    if not table:
        log.warning("icon name list has no valid entry")
    elif skipped:
        log.warning("icon name list: %d unusable lines skipped", skipped)
    return MappingProxyType(table)


def glyph_for(name: str, table: Mapping[str, int]) -> str:
    """The one-character glyph of an "mdi:" name, or "" when the name is unknown or invalid."""
    if not ICON_PATTERN.fullmatch(name):
        return ""
    code = table.get(name[4:])
    return chr(code) if code is not None else ""
