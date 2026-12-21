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

`is_control_card(node)` names the cards drawn as a tile with all their controls below it
(`control_rows` counts them): thermostat, humidifier, alarm panel, media player and the bubble
slider.

Each control has a place: `row`, `column` and `columns`. Neighbouring buttons share a row.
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
_CURRENT = {"position": "current_position", "tilt_position": "current_tilt_position"}
_OPTION_NOW = {"fan_mode": "fan_mode", "mode": "mode", "source": "source"}
CONTROL_CARDS = frozenset({
    "thermostat", "humidifier", "alarm-panel", "custom:alarmo-card", "custom:mini-media-player",
})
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
    )


def _of_spec(spec: ActionSpec, state: EntityState) -> list[Control]:
    if spec.kind not in ("toggle", "perform_action") or not spec.services:
        return []
    service = spec.services[0]
    variable = spec.variable
    if spec.kind == "toggle":
        return [Control(ControlView(BUTTON, "Toggle"), spec)]
    if variable is None or spec.variable_kind == "code":
        verb = VERBS.get(service.partition(".")[2], "Run")
        return [Control(ControlView(BUTTON, verb), spec)]
    if spec.variable_kind == "option":
        now = state.attributes.get(_OPTION_NOW.get(variable, ""), state.state)
        return [
            Control(ControlView(OPTION, clean_text(
                option.replace("_", " ").capitalize() if variable != "source" else option, MAX_LABEL
            ), active=option == now), spec, option)
            for option in field_options(service, variable, state)[:MAX_OPTIONS]
        ]
    slider = _slider(spec, variable, state)
    return [] if slider is None else [Control(slider, spec)]


def is_bubble_slider(node: CardNode) -> bool:
    return node.type == "custom:bubble-card" and (
        node.fields.get("card_type") == "slider"
        or (node.fields.get("card_type"), node.fields.get("button_type")) == ("button", "slider")
    )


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
        if entity_id is None or state is None or state.state in ("unavailable", "unknown"):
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
        if not made:
            continue
        button = made[0].view.kind == BUTTON
        if button and joining:
            rows[-1].extend(made)
        else:
            rows.append(made)
        joining = button
    placed = [
        replace(control, view=replace(
            control.view, row=row, column=column, columns=len(members)
        ))
        for row, members in enumerate(rows)
        for column, control in enumerate(members)
    ]
    return tuple(placed[:MAX_CONTROLS])
