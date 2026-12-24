"""The controls a card offers: sliders, buttons and options (M4.4, PLAN.md 7.1).

`build_controls(node, state)` turns the control specs the importer kept (`node.actions` under the
paths `controls[n]`) into `ControlView`s, for the card itself and for its more-info panel. The GUI
sends back a card path, an index into this list and a number; the engine finds the spec again, so
no service, entity or option text comes from the GUI.

A slider exists only when the gate can bound its variable on this entity (`gate.field_range`) and
the entity reports a value, except that a light or a fan that is off reads 0. So a climate entity
with one set point has one slider and one with a range has two. An option control becomes one
button per option, `MAX_OPTIONS` at most. A lock's or an alarm's `code` variable makes a plain
button: the code, where one is needed, is asked for separately. A missing or unavailable entity
has no controls.

`card_controls(node, store)` is the same for any card, by the index the GUI reports. For an
entities card that index is the control's place in the card's config, so it does not move when
another row appears or goes; `row_controls` gives them per entity, for the rows.

`is_control_card(node)` names the cards drawn with all their controls below their face
(`control_rows` counts them): thermostat and humidifier (`is_climate_card`), media player
(`is_media_card`), alarm panel and the bubble slider; the last two have a tile's face
(`present.faces` makes the others).

Each control has a place: `row`, `column` and `columns`. Neighbouring buttons share a row;
on a control card more than `OPTIONS_PER_ROW` options take several.

A media player has one key, play or pause by its state, and its volume between the card's own
limits. Its source is text on its face (`present.faces`) and not a control. `hidden_parts` is what
the card's `hide` leaves out.
"""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from hapanel.engine.actions.gate import field_options, field_range
from hapanel.engine.format import clean_text
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.actions import ActionSpec
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import CardNode

BUTTON, SLIDER, OPTION = "button", "slider", "option"
MAX_OPTIONS = 8
OPTIONS_PER_ROW = 4  # on a control card, which is as tall as its rows
MAX_CONTROLS = 40
MAX_LABEL = 40

VERBS = {
    "turn_on": "Turn on", "turn_off": "Turn off", "toggle": "Toggle", "press": "Press",
    "open_cover": "Open", "close_cover": "Close", "stop_cover": "Stop",
    "open_valve": "Open", "close_valve": "Close", "lock": "Lock", "unlock": "Unlock",
    "open": "Open door", "alarm_arm_home": "Arm home", "alarm_arm_away": "Arm away",
    "alarm_arm_night": "Arm night", "alarm_arm_vacation": "Arm vacation",
    "alarm_arm_custom_bypass": "Arm bypass", "alarm_disarm": "Disarm",
    "media_play": "Play", "media_pause": "Pause",
}
_SLIDER_LABELS = {
    "brightness_pct": "Brightness", "brightness": "Brightness", "percentage": "Speed",
    "position": "Position", "tilt_position": "Tilt", "temperature": "Temperature",
    "target_temp_low": "Heat to", "target_temp_high": "Cool to", "humidity": "Humidity",
    "volume_level": "Volume", "value": "Value",
}
_ICONS = {  # a service, a slider's variable, or variable:option
    "media_play": "mdi:play", "media_pause": "mdi:pause", "volume_level": "mdi:volume-high",
    "temperature": "mdi:thermometer", "target_temp_low": "mdi:thermometer-chevron-up",
    "target_temp_high": "mdi:thermometer-chevron-down", "humidity": "mdi:water-percent",
    "hvac_mode:off": "mdi:power", "hvac_mode:heat": "mdi:fire", "hvac_mode:cool": "mdi:snowflake",
    "hvac_mode:heat_cool": "mdi:sun-snowflake-variant", "hvac_mode:auto": "mdi:thermostat-auto",
    "hvac_mode:dry": "mdi:water-percent", "hvac_mode:fan_only": "mdi:fan",
    "fan_mode:on": "mdi:fan", "fan_mode:off": "mdi:fan-off", "fan_mode:auto": "mdi:fan-auto",
    "fan_mode:low": "mdi:fan-speed-1", "fan_mode:medium": "mdi:fan-speed-2",
    "fan_mode:high": "mdi:fan-speed-3",
    "alarm_arm_home": "mdi:shield-home", "alarm_arm_away": "mdi:shield-lock",
    "alarm_arm_night": "mdi:shield-moon", "alarm_arm_vacation": "mdi:shield-airplane",
    "alarm_arm_custom_bypass": "mdi:shield", "alarm_disarm": "mdi:shield-off",
}
_CURRENT = {"position": "current_position", "tilt_position": "current_tilt_position"}
_OPTION_NOW = {"fan_mode": "fan_mode", "mode": "mode"}
_PLAYING = frozenset({"playing", "buffering"})
CONTROL_CARDS = frozenset({
    "thermostat", "humidifier", "alarm-panel", "custom:alarmo-card", "custom:mini-media-player",
})
ALARM_CARDS = frozenset({"alarm-panel", "custom:alarmo-card"})
_PRESSED = frozenset({"button", "input_button", "scene"})
_ARM_FEATURES = {  # Home Assistant's AlarmControlPanelEntityFeature; 8 is TRIGGER
    "alarm_control_panel.alarm_arm_home": 1, "alarm_control_panel.alarm_arm_away": 2,
    "alarm_control_panel.alarm_arm_night": 4, "alarm_control_panel.alarm_arm_custom_bypass": 16,
    "alarm_control_panel.alarm_arm_vacation": 32,
}
_ROW_VERBS = {"script": "Run", "scene": "Activate"}
_PATH = re.compile(r"controls\[\d+\]")


@dataclass(frozen=True, slots=True)
class ControlView:
    kind: str  # button | slider | option
    label: str
    row: int = 0
    column: int = 0
    columns: int = 1
    active: bool = False  # an option that is the current one
    value: float = 0.0
    low: float = 0.0
    high: float = 0.0
    step: float = 0.0  # 0: continuous
    text: str = ""  # a slider's value as text
    index: int = -1  # what the GUI reports; -1 is its place in the list
    icon: str = ""  # an "mdi:" name; a card that draws icons fills in the glyph
    glyph: str = ""


@dataclass(frozen=True, slots=True)
class Control:
    """A `ControlView` with what the engine needs to run it."""

    view: ControlView
    spec: ActionSpec
    option: str = ""


def control_specs(node: CardNode) -> tuple[ActionSpec, ...]:
    return tuple(e.spec for e in node.actions if _PATH.fullmatch(e.path))


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _current(variable: str, state: EntityState) -> float | None:
    attributes = state.attributes
    if variable in ("brightness_pct", "brightness", "percentage") and state.state == "off":
        return 0.0
    if variable == "value":
        return _number(state.state)
    if variable == "brightness_pct":
        raw = _number(attributes.get("brightness"))
        return None if raw is None else round(raw / 255 * 100)
    return _number(attributes.get(_CURRENT.get(variable, variable)))


def _slider(spec: ActionSpec, variable: str, state: EntityState) -> ControlView | None:
    service = spec.services[0]
    limits = field_range(service, variable, state)
    value = _current(variable, state)
    if limits is None or value is None:
        return None
    low, high, step = limits
    if service == "light.turn_on":
        low = 1.0  # the light's own switch turns it off
    if step == 0 and variable != "volume_level":
        step = 1.0
    percent = {
        "brightness_pct": value, "brightness": value / 255 * 100, "percentage": value,
        "position": value, "tilt_position": value, "humidity": value,
        "volume_level": value * 100,
    }.get(variable)
    text = f"{round(percent)}%" if percent is not None else f"{value:g}"
    return ControlView(
        SLIDER, _SLIDER_LABELS.get(variable, "Value"),
        value=min(max(value, low), high), low=low, high=high, step=step, text=text,
        icon=_ICONS.get(variable, ""),
    )


def _of_spec(spec: ActionSpec, state: EntityState) -> list[Control]:
    if spec.kind not in ("toggle", "perform_action") or not spec.services:
        return []
    service = spec.services[0]
    variable = spec.variable
    if spec.kind == "toggle":
        return [Control(ControlView(BUTTON, "Toggle"), spec)]
    if variable is None or spec.variable_kind == "code":
        name = service.partition(".")[2]
        return [Control(
            ControlView(BUTTON, VERBS.get(name, "Run"), icon=_ICONS.get(name, "")), spec
        )]
    if spec.variable_kind == "option":
        now = state.attributes.get(_OPTION_NOW.get(variable, ""), state.state)
        return [
            Control(ControlView(OPTION, clean_text(
                option.replace("_", " ").capitalize(), MAX_LABEL
            ), active=option == now, icon=_ICONS.get(f"{variable}:{option}", "")), spec, option)
            for option in field_options(service, variable, state)[:MAX_OPTIONS]
        ]
    slider = _slider(spec, variable, state)
    return [] if slider is None else [Control(slider, spec)]


def is_bubble_slider(node: CardNode) -> bool:
    return node.type == "custom:bubble-card" and (
        node.fields.get("card_type") == "slider"
        or (node.fields.get("card_type"), node.fields.get("button_type")) == ("button", "slider")
    )


def is_climate_card(node: CardNode) -> bool:
    return node.type in ("thermostat", "humidifier") and is_control_card(node)


def is_media_card(node: CardNode) -> bool:
    return is_control_card(node) and (
        node.type == "custom:mini-media-player" or node.fields.get("card_type") == "media-player"
    )


def hidden_parts(node: CardNode) -> frozenset[str]:
    """The parts a media player's `hide` map turns off."""
    hide = node.fields.get("hide")
    if not isinstance(hide, Mapping):
        return frozenset()
    return frozenset(key for key, value in hide.items() if value is True)


def _player_controls(node: CardNode, state: EntityState, made: list[Control]) -> list[Control]:
    """What a media player keeps of one spec's controls: its volume, and the key for its state."""
    (control, *_) = made
    hide = hidden_parts(node)
    service = control.spec.services[0]
    if service == "media_player.volume_set":
        if hide & {"volume", "volume_button"}:
            return []
        view = control.view
        least, most = (_number(node.fields.get(key)) for key in ("min_volume", "max_volume"))
        low = view.low if least is None else max(view.low, least / 100)  # both are in percent
        high = view.high if most is None else min(view.high, most / 100)
        if low < high:
            view = replace(view, low=low, high=high, value=min(max(view.value, low), high))
        if "volume_level" in hide:
            view = replace(view, text="")
        return [replace(control, view=view)]
    key = "media_player.media_pause" if state.state in _PLAYING else "media_player.media_play"
    if service != key or hide & {"controls", "play_pause", "play_pause_button"}:
        return []
    return made


def is_control_card(node: CardNode) -> bool:
    if node.card_class is CardClass.PLACEHOLDER:
        return False
    return node.type in CONTROL_CARDS or is_bubble_slider(node) or (
        node.type == "custom:bubble-card" and node.fields.get("card_type") == "media-player"
    )


def control_rows(node: CardNode, state: EntityState | None) -> int:
    """The rows of controls below the name; a bubble slider's one control sits beside it."""
    if is_bubble_slider(node):
        return 0
    controls = build_controls(node, state)
    return controls[-1].view.row + 1 if controls else 0


def row_controls(node: CardNode, store: EntityStore) -> Mapping[str, tuple[Control, ...]]:
    """The controls of an entities card's rows, by entity id. An entity named twice has the
    controls of its first row on both."""
    found: dict[str, list[Control]] = {}
    seen: set[tuple[str, tuple[str, ...]]] = set()
    for index, spec in enumerate(control_specs(node)):
        entity_id = spec.entity_id
        state = store.get(entity_id) if entity_id is not None else None
        if entity_id is None or state is None or state.state == "unavailable":
            continue
        # A button or scene never used has no state yet, and is there to be used.
        if state.state == "unknown" and entity_id.partition(".")[0] not in _PRESSED:
            continue
        if (entity_id, spec.services) in seen:
            continue
        seen.add((entity_id, spec.services))
        domain = entity_id.partition(".")[0]
        if domain == "lock" and (spec.services == ("lock.unlock",)) != (state.state == "locked"):
            continue
        for control in _of_spec(spec, state)[:1]:
            label = _ROW_VERBS.get(domain, control.view.label)
            view = replace(control.view, label=label, index=index)
            found.setdefault(entity_id, []).append(replace(control, view=view))
    return {
        entity_id: tuple(
            replace(c, view=replace(c.view, column=column, columns=len(row)))
            for column, c in enumerate(row)
        )
        for entity_id, row in found.items()
    }


def card_controls(node: CardNode, store: EntityStore) -> Mapping[int, Control]:
    """Every control of a card by the index the GUI reports."""
    if node.type == "entities":
        return {c.view.index: c for row in row_controls(node, store).values() for c in row}
    entity = node.fields.get("entity")
    state = store.get(entity) if isinstance(entity, str) else None
    return dict(enumerate(build_controls(node, state)))


def _can_arm(spec: ActionSpec, state: EntityState) -> bool:
    """False for an arm mode the alarm does not list among its features. An alarm that lists no
    arm mode at all keeps them all: Home Assistant then decides."""
    features = state.attributes.get("supported_features")
    if not isinstance(features, int) or not features & sum(_ARM_FEATURES.values()):
        return True
    bit = _ARM_FEATURES.get(spec.services[0]) if spec.services else None
    return bit is None or bool(features & bit)


def build_controls(node: CardNode, state: EntityState | None) -> tuple[Control, ...]:
    """The controls of `node` for its own entity, placed; empty without a usable state."""
    if state is None or state.state == "unavailable":
        return ()
    rows: list[list[Control]] = []
    joining = False
    seen: set[tuple[tuple[str, ...], str | None]] = set()
    for spec in control_specs(node):
        key = (spec.services, spec.variable)  # a feature may repeat the card's own set point
        if spec.entity_id != state.entity_id or key in seen:
            continue
        seen.add(key)
        made = _of_spec(spec, state)
        if node.type in ALARM_CARDS:  # as Home Assistant: arm only from disarmed
            disarm = spec.services == ("alarm_control_panel.alarm_disarm",)
            if disarm == (state.state == "disarmed") or not _can_arm(spec, state):
                continue
        if made and is_media_card(node):
            made = _player_controls(node, state, made)
        if not made:
            continue
        button = made[0].view.kind == BUTTON
        if button and is_bubble_slider(node):  # the whole card is its slider
            continue
        if button and joining:
            rows[-1].extend(made)
        elif len(made) > OPTIONS_PER_ROW and is_control_card(node):
            wide = math.ceil(len(made) / math.ceil(len(made) / OPTIONS_PER_ROW))
            rows += [made[at : at + wide] for at in range(0, len(made), wide)]
        else:
            rows.append(made)
        joining = button
    columns = [len(members) for members in rows]
    for at in range(1, len(rows)):  # the last row of a wrapped list keeps the list's grid
        if rows[at][0].option and rows[at][0].spec is rows[at - 1][0].spec:
            columns[at] = columns[at - 1]
    placed = [
        replace(control, view=replace(
            control.view, row=row, column=column, columns=columns[row],
            # An option keeps its word beside the icon, which an arm mode needs.
            kind=OPTION if node.type in ALARM_CARDS else control.view.kind,
        ))
        for row, members in enumerate(rows)
        for column, control in enumerate(members)
    ]
    return tuple(placed[:MAX_CONTROLS])
