"""Node values, flows and geometry of the power flow card (GUI-DESIGN.md M3.10, C56).

Pure, no clock, no Qt. `read_flow` reads the options of a `custom:power-flow-card-plus` card (grid,
solar, battery, home and the `individual` list) and gives at most `4 + MAX_FLOW_INDIVIDUALS` nodes
and the flows between them. The rules were read from the card's v0.6.1 release and its README
(flixlix/power-flow-card-plus, MIT), those of `display_zero_state`, `display_zero_lines` and a
blank `name` from the released v0.6.2 bundle:

* One grid or battery entity: a positive value flows towards the home (import, discharge), a
  negative one away from it (export, charge); `invert_state` swaps the two. In a map,
  `consumption` is the flow towards the home, `production` the flow away; a negative side is 0.
* Solar is never below 0: a negative reading counts as 0, with `invert_state` a positive one does.
* A device counts by its size, whatever its sign. One at 0 is left out unless `display_zero`.
* A size below `display_zero_tolerance` is 0.
* The sources are split over the uses in the fixed order of `_SPLIT`. Home is what the flows bring
  it, minus the devices when `subtract_individual` is true, never below 0; or its own entity when
  `override_state` is true.
* W, kW and MW (or Wh, kWh, MWh) are shown in the unit that fits the size.
* Solar at 0 has no value when its `display_zero_state` is false.
* With `display_zero_lines.mode` hide, a flow at 0 has no line; the line from the grid to home stays
  while the grid imports.
* A `name` that is only blanks stays empty, so nothing is written; an empty or missing one gives the
  default. (That Home Assistant's formatEntityName returns a blank name unchanged is UNVERIFIED.)

Differences, on purpose: a needed value that is unavailable, not a number, without a power or energy
unit, or of the other kind makes home `Unknown` and stops the dots of the source split (the card
counts it as 0); in mode hide a line at 0 stays when its size is not a known 0, in two cases: the
reading of its own source (for a line to a device, of that device) is not usable, or the split is
not made and its source gives more than 0 (a source that reads 0 then has no line); devices keep
their configured order, so they do not swap places; the flow between grid and battery is counted
but not drawn; every flow rate model is read as `duration`, so `use_new_flow_rate_model` is not
read; a unit or dot speed option written as text is not used, so the default applies (the card
converts some of them). Not built: the `display_zero_lines` modes `transparency`, `grey_out` and
`custom`, which are drawn as `show`. Not read: `state_of_charge`, `secondary_info`, `visibility`,
`clickable_entities` and the `display_zero_state` of a device and of `fossil_fuel_percentage` (the
card honours both; here only solar's is read, and the fossil fuel node is not drawn).

`grid.power_outage` (its options are in the README; what the card draws is UNVERIFIED): while its
`entity` is in `state_alert` ("on"), nothing flows to or from the grid but what `entity_generator`
gives, and the grid has `icon_alert`, `color_alert` and, without a generator, `label_alert`.

`flow_geometry` places the nodes in a box (solar on top, grid, home and battery in the middle, the
devices along the bottom; without a battery home is on the right) and joins them with straight lines
that run in the direction of the flow. Every number is finite, rounded to 0.01 px and clamped into
the box. Sizes are UNVERIFIED against the real card.
"""

import math
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from hapanel.engine.format import MAX_TEXT, clean_text, measure_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.present.charts import COORD_DECIMALS, ChartBox, sane_box
from hapanel.engine.present.items import MAX_NAME, entity_name
from hapanel.engine.theme import parse_colour

MAX_FLOW_INDIVIDUALS: Final = 8  # individual device nodes drawn (default, open to change)
MAX_SCANNED_INDIVIDUALS: Final = 64  # list items looked at; a longer list is cut
MAX_ENTITY_ID: Final = 255
NODE_WIDTH: Final = 112.0  # px: the room of a name (UNVERIFIED)
CIRCLE: Final = 80.0  # px across (UNVERIFIED)
NAME_HEIGHT: Final = 16.0  # px, above the solar circle and below every other one (UNVERIFIED)
INDIVIDUAL_GAP: Final = 8.0  # px between two individual nodes (UNVERIFIED)
MIN_INDIVIDUAL_WIDTH: Final = 24.0  # px (UNVERIFIED)
FIT_MARGIN: Final = 0.05  # px kept free so rounded neighbours never touch
WORD_UNAVAILABLE: Final = "Unavailable"  # fixed words, like the next one
WORD_UNKNOWN: Final = "Unknown"

_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_FACTORS: Final = {
    "W": ("power", 1.0), "kW": ("power", 1e3), "MW": ("power", 1e6),
    "Wh": ("energy", 1.0), "kWh": ("energy", 1e3), "MWh": ("energy", 1e6),
}
# Home Assistant's energy colours, and the card's own for devices.
COLOR_SOLAR: Final = "#ff9800"
COLOR_IMPORT: Final = "#488fc2"
COLOR_EXPORT: Final = "#8353d1"
COLOR_DISCHARGE: Final = "#4db6ac"
COLOR_CHARGE: Final = "#f06292"
DEVICE_COLORS: Final = ("#d0cc5b", "#964cb5", "#b54c9d", "#5bd0cc")
REFERENCE_LENGTH: Final = 175.0  # px: the line length the card's flow rates are given for
MIN_SECONDS: Final = 0.5
MAX_SECONDS: Final = 30.0
SECONDS_STEP: Final = 0.25  # a coarse step, so a small change of power does not restart the dots
MAX_DECIMALS: Final = 5
# The order in which sources are given to uses; the first line only takes grid power that the home
# cannot use.
_SPLIT: Final = (
    ("grid", "battery"), ("solar", "battery"), ("solar", "grid"), ("battery", "grid"),
    ("grid", "battery"), ("solar", "home"), ("battery", "home"), ("grid", "home"),
)
OUTAGE_ICON: Final = "mdi:transmission-tower-off"
OUTAGE_LABEL: Final = "Power outage"
_DEFAULT_NAMES: Final = {"grid": "Grid", "solar": "Solar", "battery": "Battery", "home": "Home"}


@dataclass(frozen=True, slots=True)
class FlowNode:
    key: str  # grid, solar, battery, home or individual0 and up
    name: str
    value_text: str
    extra_text: str  # the second direction of a grid or battery that has both, else ""
    available: bool  # false draws the disabled look (D40)
    x: float = 0.0  # the node's rectangle in card pixels, set by `flow_geometry`
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    name_color: str = ""  # set by the view from the theme
    value_color: str = ""
    icon_color: str = ""
    icon_glyph: str = ""  # set by the view; "" when unknown
    color: str = ""  # the circle's colour
    icon: str = ""  # the configured icon name, "" without one


@dataclass(frozen=True, slots=True)
class Flow:
    source: str  # node keys
    target: str
    color: str
    amount: float  # W or Wh, 0 when nothing flows or the size is not known


@dataclass(frozen=True, slots=True)
class FlowEdge:
    points: tuple[float, float, float, float]  # circle centre to circle centre, along the flow
    color: str
    active: bool  # something flows
    seconds: float  # how long a dot takes along the line, 0 without a dot


@dataclass(frozen=True, slots=True)
class FlowData:
    nodes: tuple[FlowNode, ...]
    cut: bool  # individual devices were left out, by a bound or because they cannot be read
    flows: tuple[Flow, ...] = ()


@dataclass(frozen=True, slots=True)
class _Reading:
    text: str
    available: bool
    amount: float | None  # in W or Wh; None when not a usable number with a power or energy unit
    kind: str  # "power" or "energy", "" without an amount
    unit: str  # the entity's unit, "" without one


def _entity_id(value: object) -> str | None:
    if isinstance(value, str) and value and len(value) <= MAX_ENTITY_ID:
        return value
    return None


def _read(entity_id: str, store: EntityStore, registries: Registries) -> _Reading:
    state: EntityState | None = store.get(entity_id)
    if state is None or state.state == "unavailable":
        return _Reading(WORD_UNAVAILABLE, False, None, "", "")
    if state.state == "unknown":
        return _Reading(WORD_UNKNOWN, False, None, "", "")
    unit_raw = state.attributes.get("unit_of_measurement")
    unit = unit_raw.strip() if isinstance(unit_raw, str) else ""
    entry = registries.entities.get(entity_id)
    precision = entry.display_precision if entry is not None else None
    text = measure_text(state.state, unit, precision)
    if not text:
        return _Reading(clean_text(state.state, MAX_TEXT), True, None, "", unit)
    factor = _FACTORS.get(unit)
    raw = state.state.strip()
    if factor is None or not _NUMBER.fullmatch(raw) or len(raw) > MAX_TEXT:
        return _Reading(text, True, None, "", unit)
    amount = float(raw) * factor[1]
    if not math.isfinite(amount):
        return _Reading(text, True, None, "", unit)
    return _Reading(text, True, amount, factor[0], unit)


def _name(config: Mapping[str, Any], default: str) -> str:
    raw = config.get("name")
    if isinstance(raw, str) and raw.isspace():
        return ""  # how a card hides a name
    cleaned = clean_text(raw.strip(), MAX_NAME).strip() if isinstance(raw, str) else ""
    return cleaned or default


def _number(value: object, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return default
    if not abs(value) <= sys.float_info.max:  # NaN, infinity or an integer no float can hold
        return default
    return float(value)


def _color(value: object, default: str) -> str:
    if isinstance(value, list | tuple) and len(value) == 3:
        parts = [_number(part, -1.0) for part in value]
        if all(0 <= part <= 255 for part in parts):
            return "#" + "".join(f"{int(part):02x}" for part in parts)
        return default
    return parse_colour(value, default)


def _icon(config: Mapping[str, Any]) -> str:
    raw = config.get("icon")
    return raw if isinstance(raw, str) and len(raw) <= MAX_NAME else ""


@dataclass(frozen=True, slots=True)
class _Units:
    """How sizes are written, from the card's options (the older names count too)."""

    kilo: float
    mega: float
    decimals: tuple[int, int, int]

    @staticmethod
    def of(fields: Mapping[str, Any]) -> "_Units":
        def places(names: tuple[str, ...], default: int) -> int:
            raw = next((fields[n] for n in names if fields.get(n) is not None), default)
            return int(min(max(_number(raw, default), 0), MAX_DECIMALS))

        kilo = fields.get("kilo_threshold", fields.get("watt_threshold"))
        return _Units(
            _number(kilo, 1e3), _number(fields.get("mega_threshold"), 1e6),
            (places(("base_decimals", "w_decimals"), 0),
             places(("kilo_decimals", "kw_decimals"), 1), places(("mega_decimals",), 2)),
        )

    def text(self, amount: float, kind: str) -> str:
        step = 2 if amount >= self.mega else 1 if amount >= self.kilo else 0
        unit = ("", "k", "M")[step] + ("Wh" if kind == "energy" else "W")
        return f"{amount / 1000.0**step:.{self.decimals[step]}f} {unit}"


_BROKEN: Final = _Reading(WORD_UNKNOWN, False, None, "", "")  # a configured source we cannot read


def _tolerated(amount: float, config: Mapping[str, Any]) -> float:
    return amount if amount >= _number(config.get("display_zero_tolerance"), 0.0) else 0.0


def _sides(
    raw: object, store: EntityStore, registries: Registries
) -> tuple[_Reading | None, _Reading | None, bool] | None:
    """The readings of an entity option: (consumption, production, True) of a map, (reading, None,
    False) of one entity. None when nothing can be read: a map needs at least one entity id and
    every side given must be one."""
    if not isinstance(raw, Mapping):
        ident = _entity_id(raw)
        return None if ident is None else (_read(ident, store, registries), None, False)
    sides: list[_Reading | None] = []
    for side in ("consumption", "production"):
        value = raw.get(side)
        ident = _entity_id(value)
        if value is not None and ident is None:
            return None
        sides.append(None if ident is None else _read(ident, store, registries))
    return None if sides == [None, None] else (sides[0], sides[1], True)


@dataclass(slots=True)
class _Balance:
    """What was read of the sources: sizes in W or Wh, and whether any of them is not usable."""

    sources: dict[str, float]
    sinks: dict[str, float]
    kinds: set[str]
    unread: set[str]  # the sources with a reading of their own that is not usable
    broken: bool = False

    def take(self, key: str, reading: _Reading) -> float:
        if reading.amount is None:
            self.broken = True
            self.unread.add(key)
            return 0.0
        self.kinds.add(reading.kind)
        return reading.amount

    @property
    def usable(self) -> bool:
        return not self.broken and len(self.kinds) == 1

    def split(self) -> dict[tuple[str, str], float]:
        """How much each source gives each use."""
        have = dict(self.sources)
        home = max(sum(have.values()) - sum(self.sinks.values()), 0.0)
        need = {**self.sinks, "home": home}
        flows: dict[tuple[str, str], float] = {}
        for index, (source, sink) in enumerate(_SPLIT):
            cap = have.get(source, 0.0) - (home if index == 0 else 0.0)
            amount = max(0.0, min(cap, have.get(source, 0.0), need.get(sink, 0.0)))
            if amount > 0:
                have[source] -= amount
                need[sink] -= amount
                flows[source, sink] = flows.get((source, sink), 0.0) + amount
        return flows


def _source(
    key: str, config: Mapping[str, Any], store: EntityStore, registries: Registries,
    balance: _Balance, units: _Units,
) -> FlowNode | None:
    """The node of a grid, solar or battery entry; its sizes join `balance`."""
    raw = config.get("entity")
    if raw is None:
        return None  # not configured
    read = _sides(raw, store, registries)
    if read is None:
        balance.broken = True
        return None
    first, second, is_map = read
    readings = [reading for reading in (first, second) if reading is not None]
    invert = config.get("invert_state") is True and not is_map
    towards = away = 0.0
    if first is not None:
        value = balance.take(key, first) * (-1.0 if invert else 1.0)
        towards, away = max(value, 0.0), 0.0 if is_map else max(-value, 0.0)
    if second is not None:
        away = max(balance.take(key, second), 0.0)
    towards, away = _tolerated(towards, config), _tolerated(away, config)
    color = config.get("color")
    if key == "solar":
        away = 0.0
        shade = _color(color, COLOR_SOLAR)
    else:
        balance.sinks[key] = away
        shade = _source_colors(key, config)[1 if away > towards else 0]
    balance.sources[key] = towards
    name = _name(config, _DEFAULT_NAMES[key])
    bad = next((r for r in readings if r.amount is None), None)
    if bad is not None:
        return FlowNode(
            key, name, bad.text, "", all(r.available for r in readings), color=shade,
            icon=_icon(config),
        )
    kind = readings[0].kind
    into, out = (towards, away) if key == "grid" else (away, towards)  # as seen from the node
    texts = [
        f"{word} {units.text(size, kind)}" for word, size in (("In", into), ("Out", out)) if size
    ]
    if key == "solar" or not texts:
        texts = [units.text(towards, kind)]
    if key == "solar" and not towards and config.get("display_zero_state") is False:
        texts = [""]
    return FlowNode(
        key, name, texts[0], texts[1] if len(texts) > 1 else "", True, color=shade,
        icon=_icon(config),
    )


def _outage(
    config: Mapping[str, Any], store: EntityStore, registries: Registries,
    balance: _Balance, units: _Units,
) -> FlowNode | None:
    """The grid while its power is out, None at any other time."""
    options = config.get("power_outage")
    ident = _entity_id(options.get("entity")) if isinstance(options, Mapping) else None
    state = store.get(ident) if ident is not None else None
    if not isinstance(options, Mapping) or state is None:
        return None
    alert = options.get("state_alert", "on")
    if state.state != ("on" if alert is True else "off" if alert is False else alert):
        return None
    label = options.get("label_alert")
    text = clean_text(label.strip(), MAX_TEXT) if isinstance(label, str) else ""
    text = text or OUTAGE_LABEL
    power, available = 0.0, True
    balance.sinks["grid"] = 0.0
    generator = _entity_id(options.get("entity_generator"))
    if generator is not None:
        reading = _read(generator, store, registries)
        power, available = max(balance.take("grid", reading), 0.0), reading.available
        text = reading.text if reading.amount is None else units.text(power, reading.kind)
    balance.sources["grid"] = power
    icon = options.get("icon_alert")
    return FlowNode(
        "grid", _name(config, _DEFAULT_NAMES["grid"]), text, "", available,
        color=_color(options.get("color_alert"), _source_colors("grid", config)[0]),
        icon=icon if isinstance(icon, str) and 0 < len(icon) <= MAX_NAME else OUTAGE_ICON,
    )


def _source_colors(key: str, config: Mapping[str, Any]) -> tuple[str, str]:
    """The colours of a grid's or battery's flow towards the home and away from it."""
    raw = config.get("color")
    colors = raw if isinstance(raw, Mapping) else {}
    defaults = (
        (COLOR_IMPORT, COLOR_EXPORT) if key == "grid" else (COLOR_DISCHARGE, COLOR_CHARGE)
    )
    return (
        _color(colors.get("consumption"), defaults[0]),
        _color(colors.get("production"), defaults[1]),
    )


def _device(
    item: Mapping[str, Any], store: EntityStore, registries: Registries, units: _Units
) -> tuple[FlowNode, float | None, str] | None:
    """A device's node (without its key and colour), its size and its kind."""
    raw = item.get("entity")
    read = _sides(raw, store, registries)
    if read is None:
        return None
    readings = [reading for reading in read[:2] if reading is not None]
    ident = _entity_id(raw)
    if ident is None and isinstance(raw, Mapping):
        ident = _entity_id(raw.get("consumption")) or _entity_id(raw.get("production"))
    state = store.get(ident) if ident else None
    name = _name(item, entity_name(None, state, ident) if ident else "")
    icon = _icon(item) or (_icon(state.attributes) if state is not None else "")
    bad = next((r for r in readings if r.amount is None), None)
    if bad is None and len({r.kind for r in readings}) > 1:
        bad = _BROKEN
    if bad is not None:
        return FlowNode("", name, bad.text, "", bad.available, icon=icon), None, ""
    total = (read[0].amount or 0.0) if read[0] is not None else 0.0
    if read[1] is not None:
        total -= read[1].amount or 0.0
    size = _tolerated(abs(total), item)
    return (
        FlowNode("", name, units.text(size, readings[0].kind), "", True, icon=icon), size,
        readings[0].kind,
    )


def read_flow(fields: Mapping[str, Any], store: EntityStore, registries: Registries) -> FlowData:
    """The nodes and flows of a power flow card; never raises. Malformed options give fewer
    nodes."""
    entities = fields.get("entities")
    if not isinstance(entities, Mapping):
        return FlowData((), False)
    units = _Units.of(fields)
    balance = _Balance({}, {}, set(), set())
    nodes: dict[str, FlowNode] = {}
    for key in ("grid", "solar", "battery"):
        config = entities.get(key)
        if config is None:
            continue
        if not isinstance(config, Mapping):
            balance.broken = True  # configured but not an option map
            continue
        node = _outage(config, store, registries, balance, units) if key == "grid" else None
        node = node or _source(key, config, store, registries, balance, units)
        if node is not None:
            nodes[key] = node

    if nodes and not balance.kinds and not balance.broken:
        balance.kinds.add("power")  # an outage with nothing else to read: the home has 0 W

    listed = entities.get("individual")
    unread = listed is not None and not isinstance(listed, list | tuple)  # a model freezes lists
    items = listed if isinstance(listed, list | tuple) else ()
    over = len(items) > MAX_SCANNED_INDIVIDUALS
    lost = unread or over  # some device's size is not known
    used = 0.0
    used_kinds: set[str] = set()
    devices: list[tuple[FlowNode, float | None]] = []  # None: the size is not known
    for item in items[:MAX_SCANNED_INDIVIDUALS]:
        made = _device(item, store, registries, units) if isinstance(item, Mapping) else None
        if made is None:
            unread = lost = True
            continue
        node, size, kind = made
        if size is None:
            lost = True
        else:
            used += size
            used_kinds.add(kind)
            if size == 0 and item.get("display_zero") is not True:
                continue
        index = len(devices)
        shade = _color(item.get("color"), DEVICE_COLORS[index % len(DEVICE_COLORS)])
        devices.append((replace(node, key=f"individual{index}", color=shade), size))
    cut = over or unread or len(devices) > MAX_FLOW_INDIVIDUALS
    devices = devices[:MAX_FLOW_INDIVIDUALS]

    home_raw = entities.get("home")
    home: Mapping[str, Any] = home_raw if isinstance(home_raw, Mapping) else {}
    own = _entity_id(home.get("entity"))
    if not nodes and not devices and not items and own is None and not (balance.broken or unread):
        return FlowData((), False)  # nothing usable was configured: no card to draw
    split = balance.split() if balance.usable else {}
    colors = {"solar": nodes["solar"].color if "solar" in nodes else ""}
    away: dict[str, str] = {}
    for key in ("grid", "battery"):
        if key in nodes:
            colors[key], away[key] = _source_colors(key, entities[key])
    text, available = WORD_UNKNOWN, False
    if home.get("override_state") is True and own is not None:
        reading = _read(own, store, registries)
        text, available = reading.text, reading.available
        if reading.amount is not None:
            text = units.text(max(reading.amount, 0.0), reading.kind)
    elif balance.usable:
        total = sum(size for (_source_key, sink), size in split.items() if sink == "home")
        if home.get("subtract_individual") is not True:
            text, available = units.text(total, min(balance.kinds)), True
        elif not lost and used_kinds <= balance.kinds:
            text, available = units.text(max(total - used, 0.0), min(balance.kinds)), True
    main = max(colors, key=lambda key: split.get((key, "home"), 0.0))
    shade = colors[main] if split.get((main, "home")) else COLOR_IMPORT
    nodes["home"] = FlowNode(
        "home", _name(home, _DEFAULT_NAMES["home"]), text, "", available, color=shade,
        icon=_icon(home),
    )

    flows = [
        Flow(key, "home", colors[key], split.get((key, "home"), 0.0))
        for key in ("grid", "solar", "battery") if key in nodes
    ]
    for key in ("grid", "battery"):
        if "solar" in nodes and key in nodes:
            size = split.get(("solar", key), 0.0)
            if size or key == "battery":  # an idle line to the grid says nothing
                flows.append(Flow("solar", key, away[key] if key == "grid" else colors["solar"],
                                  size))
    flows.extend(Flow("home", node.key, node.color, size or 0.0) for node, size in devices)
    lines = fields.get("display_zero_lines")
    if isinstance(lines, Mapping) and lines.get("mode") == "hide":
        unsized = {node.key for node, size in devices if size is None}
        imports = balance.sources.get("grid", 0.0) > 0
        flows = [
            flow for flow in flows
            if flow.amount > 0
            # the reading of its own source or device is not usable, so its size is not a known 0
            or flow.source in balance.unread or flow.target in unsized
            # nor is it while the split is not made and its source gives something
            or (not balance.usable and balance.sources.get(flow.source, 0.0) > 0)
            or (imports and (flow.source, flow.target) == ("grid", "home"))  # as the card does
        ]
    order = [nodes[k] for k in ("grid", "solar", "battery", "home") if k in nodes]
    return FlowData(tuple(order) + tuple(node for node, _size in devices), cut, tuple(flows))


def _px(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, round(value, COORD_DECIMALS)))


def dot_seconds(amount: float, length: float, fields: Mapping[str, Any]) -> float:
    """How long a dot takes along a line (the card's `duration` model), 0 without a dot."""
    if amount <= 0 or length <= 0 or fields.get("disable_dots") is True:
        return 0.0
    fast = _number(fields.get("min_flow_rate"), 0.75)
    slow = _number(fields.get("max_flow_rate"), 6.0)
    low = _number(fields.get("min_expected_power"), 0.01)
    high = _number(fields.get("max_expected_power"), 2000.0)
    share = min(max((amount - low) / (high - low), 0.0), 1.0) if high > low else 1.0
    seconds = (slow + (fast - slow) * share) * math.sqrt(length / REFERENCE_LENGTH)
    if not math.isfinite(seconds):
        return MAX_SECONDS
    seconds = min(max(seconds, MIN_SECONDS), MAX_SECONDS)  # first, so the division stays finite
    return round(seconds / SECONDS_STEP) * SECONDS_STEP


def flow_geometry(
    nodes: tuple[FlowNode, ...],
    box: ChartBox,
    flows: tuple[Flow, ...] = (),
    fields: Mapping[str, Any] | None = None,
) -> tuple[tuple[FlowNode, ...], tuple[FlowEdge, ...]]:
    """The nodes placed in `box` and a straight line per flow. Without devices the middle row moves
    to the bottom, and without a battery home takes its place, so no third of the card is empty."""
    bx, by, bw, bh = sane_box(box)
    # three columns and three rows must fit, so a small box shrinks the nodes (never overlaps)
    width = max(0.0, min(NODE_WIDTH, bw / 3 - FIT_MARGIN))
    height = max(0.0, min(CIRCLE + NAME_HEIGHT, bh / 3 - FIT_MARGIN))
    count = sum(1 for node in nodes if node.key.startswith("individual"))
    left, right = bx, bx + bw - width
    middle_x = bx + (bw - width) / 2
    bottom = by + bh - height
    middle_y = by + (bh - height) / 2 if count else bottom
    fixed = {
        "solar": (middle_x, by),
        "grid": (left, middle_y),
        "home": (middle_x if any(n.key == "battery" for n in nodes) else right, middle_y),
        "battery": (right, middle_y),
    }
    slot = bw / count if count else 0.0
    # always inside its own slot, so two neighbours never overlap
    narrow = min(width, max(slot - INDIVIDUAL_GAP, min(MIN_INDIVIDUAL_WIDTH, slot * 0.9)))
    placed: list[FlowNode] = []
    index = 0
    for node in nodes:
        if node.key in fixed:
            x, y = fixed[node.key]
            w = width
        else:
            w = narrow
            x, y = bx + slot * index + (slot - w) / 2, bottom
            index += 1
        placed.append(replace(
            node, x=_px(x, bx, bx + bw), y=_px(y, by, by + bh),
            width=_px(w, 0.0, bw), height=_px(height, 0.0, bh),
        ))

    def centre(node: FlowNode) -> tuple[float, float]:
        """The centre of the node's circle: the name is above it for solar, else below it."""
        circle = max(0.0, node.height - NAME_HEIGHT)
        top = node.y + (NAME_HEIGHT if node.key == "solar" else 0.0)
        return (
            _px(node.x + node.width / 2, bx, bx + bw), _px(top + circle / 2, by, by + bh),
        )

    centres = {node.key: centre(node) for node in placed}
    edges: list[FlowEdge] = []
    for flow in flows:
        if flow.source in centres and flow.target in centres:
            start, end = centres[flow.source], centres[flow.target]
            seconds = dot_seconds(flow.amount, math.dist(start, end), fields or {})
            edges.append(FlowEdge((*start, *end), flow.color, flow.amount > 0, seconds))
    return tuple(placed), tuple(edges)
