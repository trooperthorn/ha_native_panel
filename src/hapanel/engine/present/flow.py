"""Node values and fixed geometry of the static power flow card (GUI-DESIGN.md M3.10, C56).

Pure, no clock, no Qt. `read_flow` reads the `entities` option of a `custom:power-flow-card-plus`
card (grid, solar, battery, home and the `individual` list) and gives at most
`4 + MAX_FLOW_INDIVIDUALS` nodes. A node's value is the entity's own state text with its unit and
registry precision (`measure_text`): no rescaling, no flow split, no direction. A grid or battery
given as one entity shows its signed value as it is; given as a `{consumption, production}` map it
shows both texts.

The home node is the entity's own state when `override_state` is true, else a balance: grid in +
solar + battery out - grid out - battery in, minus the individual devices when
`subtract_individual` is true, never below 0. Any needed value that is unavailable, not a number,
without a power or energy unit, or of the other kind (power against energy) makes the home value
`Unknown`: never a partial sum. W, kW and MW (or Wh, kWh and MWh) are converted for the sum only,
and the sum is shown in the unit of the first value that went into it.

Every rule below was read from the card's README (flixlix/power-flow-card-plus), not from its
source: UNVERIFIED. For a single grid entity a positive value is import; for a single battery
entity a positive value is discharge; in a map, `consumption` is the flow into the home (grid
import, battery discharge) and `production` the flow out of it (grid export, battery charge)
(default, open to change). Not read: `state_of_charge`, `secondary_info`, the power outage, colour
and threshold options and `clickable_entities`.

`flow_geometry` places the nodes at fixed positions in a box (solar on top, grid, home and battery
in the middle, the individual devices along the bottom) and joins every other node to the home node
with a straight edge. Every number is finite, rounded to 0.01 px and clamped into the box. Node
sizes are UNVERIFIED against the real card. Edges carry no direction and no animation.
"""

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from hapanel.engine.format import MAX_TEXT, clean_text, measure_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.present.charts import COORD_DECIMALS, ChartBox, Polyline, sane_box
from hapanel.engine.present.items import MAX_NAME, entity_name

MAX_FLOW_INDIVIDUALS: Final = 8  # individual device nodes drawn (default, open to change)
MAX_SCANNED_INDIVIDUALS: Final = 64  # list items looked at; a longer list is cut
MAX_ENTITY_ID: Final = 255
NODE_WIDTH: Final = 112.0  # px (UNVERIFIED)
NODE_HEIGHT: Final = 48.0  # px (UNVERIFIED)
INDIVIDUAL_GAP: Final = 8.0  # px between two individual nodes (UNVERIFIED)
MIN_INDIVIDUAL_WIDTH: Final = 24.0  # px (UNVERIFIED)
WORD_UNAVAILABLE: Final = "Unavailable"  # fixed words; HA's text never reaches a node
WORD_UNKNOWN: Final = "Unknown"

_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_FACTORS: Final = {
    "W": ("power", 1.0), "kW": ("power", 1e3), "MW": ("power", 1e6),
    "Wh": ("energy", 1.0), "kWh": ("energy", 1e3), "MWh": ("energy", 1e6),
}
_DEFAULT_NAMES: Final = {"grid": "Grid", "solar": "Solar", "battery": "Battery", "home": "Home"}


@dataclass(frozen=True, slots=True)
class FlowNode:
    key: str  # grid, solar, battery, home or individual0 and up
    name: str
    value_text: str  # the entity's state text; for a map, the `consumption` text
    extra_text: str  # the `production` text of a map entity, else ""
    available: bool  # false draws the disabled look (D40)
    x: float = 0.0  # the node's rectangle in card pixels, set by `flow_geometry`
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0
    name_color: str = ""  # set by the view from the theme
    value_color: str = ""
    icon_color: str = ""


@dataclass(frozen=True, slots=True)
class FlowData:
    nodes: tuple[FlowNode, ...]
    cut: bool  # individual devices were left out by a bound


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
    if isinstance(raw, str) and raw.strip():
        return clean_text(raw.strip(), MAX_NAME)
    return default


Term = tuple[float, _Reading]  # the sign a reading has in the home balance, and the reading


def _node(
    key: str,
    config: Mapping[str, Any],
    store: EntityStore,
    registries: Registries,
    terms: list[Term],
) -> FlowNode | None:
    """The node of a grid, solar or battery entry; its share of the home balance joins `terms`."""
    raw = config.get("entity")
    name = _name(config, _DEFAULT_NAMES[key])
    if isinstance(raw, Mapping):
        if key == "solar":
            return None
        into = _entity_id(raw.get("consumption"))
        out = _entity_id(raw.get("production"))
        if into is None and out is None:
            return None
        readings = [(sign, _read(ident, store, registries))
                    for sign, ident in ((1.0, into), (-1.0, out)) if ident is not None]
        terms.extend(readings)
        texts = [reading.text for _, reading in readings]
        return FlowNode(
            key, name, texts[0], texts[1] if len(texts) > 1 else "",
            any(reading.available for _, reading in readings),
        )
    ident = _entity_id(raw)
    if ident is None:
        return None
    reading = _read(ident, store, registries)
    terms.append((1.0, reading))
    return FlowNode(key, name, reading.text, "", reading.available)


def _sum(terms: list[Term]) -> _Reading | None:
    """The signed sum in the first unit, or None when it is not a clean sum of one kind."""
    if not terms or any(reading.amount is None for _, reading in terms):
        return None
    if len({reading.kind for _, reading in terms}) != 1:
        return None
    total = max(0.0, sum(sign * (reading.amount or 0.0) for sign, reading in terms))
    unit = terms[0][1].unit
    divisor = _FACTORS[unit][1]
    text = measure_text(f"{total / divisor:.6f}", unit, 0 if divisor == 1.0 else 2)
    return _Reading(text, True, total, terms[0][1].kind, unit) if text else None


def read_flow(fields: Mapping[str, Any], store: EntityStore, registries: Registries) -> FlowData:
    """The nodes of a power flow card; never raises. Malformed options give fewer nodes."""
    entities = fields.get("entities")
    if not isinstance(entities, Mapping):
        return FlowData((), False)
    nodes: dict[str, FlowNode] = {}
    terms: list[Term] = []
    for key in ("grid", "solar", "battery"):
        config = entities.get(key)
        node = _node(key, config, store, registries, terms) if isinstance(config, Mapping) else None
        if node is not None:
            nodes[key] = node
    individuals: list[FlowNode] = []
    subtracted: list[Term] = []
    listed = entities.get("individual")
    listed = listed if isinstance(listed, list | tuple) else ()  # a model freezes lists
    over = len(listed) > MAX_SCANNED_INDIVIDUALS
    count = 0
    for item in listed[:MAX_SCANNED_INDIVIDUALS]:
        ident = _entity_id(item.get("entity")) if isinstance(item, Mapping) else None
        if ident is None:
            continue
        seen = _read(ident, store, registries)
        subtracted.append((-1.0, seen))
        if count < MAX_FLOW_INDIVIDUALS:
            state = store.get(ident)
            fallback = entity_name(None, state, ident)
            individuals.append(FlowNode(
                f"individual{count}", _name(item, fallback), seen.text, "", seen.available
            ))
        count += 1
    cut = over or count > MAX_FLOW_INDIVIDUALS
    home_raw = entities.get("home")
    home: Mapping[str, Any] = home_raw if isinstance(home_raw, Mapping) else {}
    own = _entity_id(home.get("entity"))
    name = _name(home, _DEFAULT_NAMES["home"])
    if not nodes and not individuals and own is None:
        return FlowData((), False)  # nothing usable was configured: no card to draw
    if home.get("override_state") is True and own is not None:
        balance: _Reading | None = _read(own, store, registries)
    else:
        if home.get("subtract_individual") is True:
            terms.extend(subtracted)
        balance = None if over and home.get("subtract_individual") is True else _sum(terms)
    if balance is None:
        nodes["home"] = FlowNode("home", name, WORD_UNKNOWN, "", False)
    else:
        nodes["home"] = FlowNode("home", name, balance.text, "", balance.available)
    order = [nodes[k] for k in ("grid", "solar", "battery", "home") if k in nodes]
    return FlowData(tuple(order) + tuple(individuals), cut)


def _px(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, round(value, COORD_DECIMALS)))


def flow_geometry(
    nodes: tuple[FlowNode, ...], box: ChartBox
) -> tuple[tuple[FlowNode, ...], tuple[Polyline, ...]]:
    """The nodes placed in `box` and a straight edge from each other node to the home node."""
    bx, by, bw, bh = sane_box(box)
    width, height = min(NODE_WIDTH, bw), min(NODE_HEIGHT, bh)
    left, right = bx, bx + bw - width
    middle_x = bx + (bw - width) / 2
    rows = (by, by + (bh - height) / 2, by + bh - height)
    fixed = {
        "solar": (middle_x, rows[0]),
        "grid": (left, rows[1]),
        "home": (middle_x, rows[1]),
        "battery": (right, rows[1]),
    }
    count = sum(1 for node in nodes if node.key.startswith("individual"))
    slot = bw / count if count else 0.0
    narrow = min(width, max(MIN_INDIVIDUAL_WIDTH, slot - INDIVIDUAL_GAP))
    placed: list[FlowNode] = []
    index = 0
    for node in nodes:
        if node.key in fixed:
            x, y = fixed[node.key]
            w = width
        else:
            w = min(narrow, bw)
            x, y = bx + slot * index + (slot - w) / 2, rows[2]
            index += 1
        placed.append(replace(
            node, x=_px(x, bx, bx + bw), y=_px(y, by, by + bh),
            width=_px(w, 0.0, bw), height=_px(height, 0.0, bh),
        ))

    def centre(node: FlowNode) -> tuple[float, float]:
        return (
            _px(node.x + node.width / 2, bx, bx + bw),
            _px(node.y + node.height / 2, by, by + bh),
        )

    home = next((n for n in placed if n.key == "home"), None)
    edges = () if home is None else tuple(
        Polyline((*centre(n), *centre(home))) for n in placed if n.key != "home"
    )
    return tuple(placed), edges
