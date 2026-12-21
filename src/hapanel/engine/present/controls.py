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

Each control has a place: `row`, `column` and `columns`. Neighbouring buttons share a row.
"""

import math
import re
from dataclasses import dataclass, replace

from hapanel.engine.actions.gate import field_options, field_range
from hapanel.engine.format import clean_text
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.actions import ActionSpec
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


def build_controls(node: CardNode, state: EntityState | None) -> tuple[Control, ...]:
    """The controls of `node` for its own entity, placed; empty without a usable state."""
    if state is None or state.state == "unavailable":
        return ()
    rows: list[list[Control]] = []
    joining = False
    for spec in control_specs(node):
        if spec.entity_id != state.entity_id:
            continue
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
