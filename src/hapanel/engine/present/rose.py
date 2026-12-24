"""Wind bins and clamped rose geometry for the degraded windrose card (GUI-DESIGN.md M3.10, C56).

Pure, no store and no Qt. `bin_wind` counts direction samples into 16 compass directions and
Beaufort classes 0 to 12, matching direction first as the fork's default does: every direction
sample takes the speed in force at its time and counts once; a gap (`None`, or a value that is not
a number) on either side is not counted. `rose_geometry` turns the bins into rings, N E S W labels
and thick arcs (centre, mid radius, stroke width, start angle, sweep, colour), so the QML needs no
fill and the triangulator never runs on Home Assistant data. Every number is finite, rounded to
0.01 px and clamped inside the box.

A speed entity's `output_speed_unit` (mps, kph, mph, fps or knots as in the card; mps when absent
or anything else) says which Beaufort table applies. For mps the sensor's speed is turned into m/s
with the panel's own factors. For another output unit it is converted with the card's factors and
compared with that unit's table. A speed bar with `speed_range_beaufort: false` counts into step
ranges of the output unit instead (`count_ranges`, the card's `generateStepMax`), from
`speed_range_step` and `speed_range_max` when both are usable, else the unit's defaults. Both
numbers must be a finite int or float above 0 and are capped at `MAX_SPEED_RANGE_VALUE` (1000),
and there are at most `MAX_SPEED_RANGES` (40) ranges, the last one open. When that entity is the
one the rose is drawn from, the rose is counted into the same ranges (as the card does): range 0
is the centre, as Beaufort 0 is, and a leaf has at most 39 arcs, so a rose at most
`MAX_STEP_SEGMENTS` (624). The ranges are coloured from the card's ramp of
`floor(max / step) + 1` colours, never fewer than the ranges drawn, in the bar and in the rose.
Custom and dynamic speed ranges are not built: an entity that asks for them (`custom_ranges`) is
Beaufort by the m/s table, whatever its output unit, in the rose as in its bar.

Angles are in the Qt Shape convention: degrees, 0 at 3 o'clock, positive clockwise on screen, so
north is -90.
"""

import colorsys
import math
from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass

from hapanel.engine.present.charts import COORD_DECIMALS, ChartBox, sane_box

DIRECTIONS = 16  # compass points, centred on north (the fork's default)
BEAUFORT_CLASSES = 13  # classes 0 to 12; class 0 is calm
MAX_ROSE_SAMPLES = 40000  # newest samples kept per series (default, open to change)
MAX_SPEED_RANGES = 40  # ranges of a step bar, the open last one included
MAX_SPEED_RANGE_VALUE = 1000.0  # `speed_range_step` and `speed_range_max` are capped here
DEFAULT_OUTPUT_UNIT = "mps"  # the card's (GlobalConfig.ts)
MAX_RINGS = 6  # rings drawn (the fork's calculateCirclePercentages gives at most 6)
MAX_SEGMENTS = DIRECTIONS * (BEAUFORT_CLASSES - 1)  # 192, the arcs of a Beaufort rose
MAX_STEP_SEGMENTS = DIRECTIONS * (MAX_SPEED_RANGES - 1)  # 624, the arcs of a rose of step ranges
ROSE_LABEL_PAD = 20.0  # px reserved for the N E S W labels (UNVERIFIED)
ROSE_HOLE = 0.16  # the calm centre's share of the rose radius (UNVERIFIED)
ROSE_PETAL_DEG = 15.5  # angular width of a petal, of 22.5 available (the fork's calcLeaveArc)
ROSE_BAR_UNIT = "Beaufort"
ROSE_BAR_NUMBER = 6.5  # px a digit of a class number needs (UNVERIFIED)
ROSE_RING_LABEL_GAP = 15.0  # px of radius between two labelled rings (UNVERIFIED)
ROSE_BAR_DIGIT = 8.0  # px a character of a bar's percentage needs (UNVERIFIED)
ROSE_EDGE = 0.01  # px kept between the outermost arc and the box edge
_STEP = 10.0**-COORD_DECIMALS
_SPEED_BOUND = 1e12  # a speed beyond this is class 12 in any unit
_RAMP_BOUND = 1e9  # `max / step` of a step scale is cut here (1000 / 5e-324 is inf)

# Beaufort lower limits in m/s for classes 1 to 12 (the fork's table; a limit belongs to the class
# above it).
_BEAUFORT_MS = (0.5, 1.6, 3.4, 5.5, 8.0, 10.8, 13.9, 17.2, 20.8, 24.5, 28.5, 32.7)

# To metres per second; None marks the Beaufort scale itself.
_UNIT_TO_MS: dict[str, float | None] = {
    "m/s": 1.0,
    "mps": 1.0,
    "km/h": 1 / 3.6,
    "kph": 1 / 3.6,
    "kmh": 1 / 3.6,
    "mph": 0.44704,
    "mi/h": 0.44704,
    "ft/s": 0.3048,
    "fps": 0.3048,
    "kn": 1852 / 3600,
    "kt": 1852 / 3600,
    "kts": 1852 / 3600,
    "knot": 1852 / 3600,
    "knots": 1852 / 3600,
    "bft": None,
    "beaufort": None,
}


@dataclass(frozen=True)
class _CardUnit:
    name: str  # the card's name of the unit, also the label of its step bar
    per_ms: float  # the card's factor from m/s (its mph factor is not the panel's)
    step: float  # the defaults of a step bar
    max: float
    beaufort: tuple[float, ...]  # lower limits of classes 1 to 12


# The card's output units (SpeedUnits.ts and SpeedRangeFactory.ts).
_CARD_UNITS = {
    "mps": _CardUnit("m/s", 1.0, 5.0, 30.0, _BEAUFORT_MS),
    "kph": _CardUnit("km/h", 3.6, 10.0, 100.0,
                     (1, 6, 12, 20, 29, 39, 50, 62, 75, 89, 103, 118)),
    "mph": _CardUnit("m/h", 2.2369, 10.0, 70.0,
                     (1, 4, 8, 13, 19, 25, 32, 39, 47, 55, 64, 73)),
    "fps": _CardUnit("ft/s", 3.2808399, 10.0, 100.0,
                     (1.6, 5.2, 11.2, 18, 26.2, 35.4, 45.6, 56.4, 68.2, 80.4, 93.5, 107)),
    "knots": _CardUnit("knots", 1.9438444924406, 5.0, 60.0,
                       (1, 4, 7, 11, 17, 22, 28, 34, 41, 48, 56, 64)),
}
# The card's unit of each speed unit of a sensor (a Beaufort sensor has none).
_SENSOR_UNIT = {
    "m/s": "mps", "mps": "mps", "km/h": "kph", "kph": "kph", "kmh": "kph", "mph": "mph",
    "mi/h": "mph", "ft/s": "fps", "fps": "fps", "kn": "knots", "kt": "knots", "kts": "knots",
    "knot": "knots", "knots": "knots",
}  # fmt: skip
# The card's speed in m/s of each Beaufort number (SpeedUnits.ts).
_BFT_MS = (0.0, 0.9, 2.45, 4.4, 6.7, 9.35, 12.3, 15.5, 18.95, 22.6, 26.45, 30.55, 35.0)

COMPASS = (
    "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
    "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
)  # fmt: skip
_LETTER_DEG = {name: i * 22.5 for i, name in enumerate(COMPASS)}
_SKIPPED = frozenset({"CALM", "VRB"})


@dataclass(frozen=True)
class RoseBins:
    counts: tuple[tuple[int, ...], ...]  # [direction][Beaufort class], 16 x 13
    total: int  # every counted sample, calm included
    calm: int  # samples of Beaufort class 0


def empty_bins() -> RoseBins:
    return RoseBins(tuple((0,) * BEAUFORT_CLASSES for _ in range(DIRECTIONS)), 0, 0)


def _number(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)  # type: ignore[arg-type]
    except (OverflowError, TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _degrees(value: object) -> float | None:
    """Degrees for a number or a numeric string, or the centre of an English compass letter."""
    if isinstance(value, str):
        text = value.strip().upper()
        if text in _SKIPPED:
            return None
        if text in _LETTER_DEG:
            return _LETTER_DEG[text]
    return _number(value)


def direction_index(degrees: float) -> int:
    """The 0..15 direction of finite `degrees`: north spans 348.75 to 11.25, an upper edge
    belongs to the lower direction (the fork's `checkDirection`)."""
    deg = degrees % 360.0
    return math.ceil((deg - 11.25) / 22.5) % DIRECTIONS


def card_output_unit(value: object) -> str:
    """The card's `output_speed_unit` (mps, kph, mph, fps or knots), else its default."""
    return value if isinstance(value, str) and value in _CARD_UNITS else DEFAULT_OUTPUT_UNIT


def _card_speed(value: float, unit: str, output: str) -> float:
    """`value` of a sensor in the known `unit` as the card converts it to `output`: through m/s,
    unless the sensor's unit is the card's own name of the output unit (WindSpeedConverter.ts)."""
    sensor = unit.strip().lower()
    to = _CARD_UNITS[output]
    if sensor == to.name:
        return value
    if _UNIT_TO_MS[sensor] is None:
        ms = _BFT_MS[max(0, min(12, round(value)))]
    else:
        ms = value / _CARD_UNITS[_SENSOR_UNIT[sensor]].per_ms
    return ms * to.per_ms


def beaufort_class(
    speed: object, unit: str | None, *, output_unit: object = DEFAULT_OUTPUT_UNIT
) -> int | None:
    """Beaufort 0 to 12 for a speed in `unit` by the table of `output_unit`, or None for an
    unknown unit or a speed that is missing, negative or not finite. A sensor in Beaufort gives
    the class itself."""
    if not known_unit(unit):
        return None
    factor = _UNIT_TO_MS[unit.strip().lower()]  # type: ignore[union-attr]
    value = _number(speed)
    if value is None or value < 0:
        return None
    value = min(value, _SPEED_BOUND)
    if factor is None:
        return max(0, min(12, round(value)))
    output = card_output_unit(output_unit)
    if output == DEFAULT_OUTPUT_UNIT:
        return bisect_right(_BEAUFORT_MS, value * factor)
    return bisect_right(
        _CARD_UNITS[output].beaufort, _card_speed(value, unit, output)  # type: ignore[arg-type]
    )


def known_unit(unit: object) -> bool:
    return isinstance(unit, str) and unit.strip().lower() in _UNIT_TO_MS


def _series(samples: Sequence[tuple[float, object]]) -> list[tuple[float, object]]:
    rows = [(t, v) for t, v in ((_number(s[0]), s[1]) for s in samples) if t is not None]
    rows.sort(key=lambda row: row[0])
    return rows[-MAX_ROSE_SAMPLES:]


def _matched(
    direction: Sequence[tuple[float, object]],
    speed: Sequence[tuple[float, object]],
    compensation: float,
) -> Iterator[tuple[float, object]]:
    """(degrees, speed in force) of each direction sample that has both: direction first."""
    comp = _number(compensation) or 0.0
    speeds = _series(speed)
    times = [t for t, _ in speeds]
    for t, raw_dir in _series(direction):
        deg = _degrees(raw_dir)
        if deg is None or not math.isfinite(deg + comp):
            continue
        at = bisect_right(times, t) - 1
        if at >= 0:
            yield deg + comp, speeds[at][1]


def bin_wind(
    direction: Sequence[tuple[float, object]],
    speed: Sequence[tuple[float, object]],
    unit: str | None,
    compensation: float = 0.0,
    *,
    output_unit: object = DEFAULT_OUTPUT_UNIT,
) -> RoseBins | None:
    """Count direction samples `(t, value)` into direction and Beaufort bins.

    Each direction sample takes the newest speed sample at or before its time. A direction that is
    `None`, CALM, VRB or not a number, or a speed in force that is `None` or not usable, is not
    counted. `compensation` degrees are added to every direction and the sum wrapped.
    `output_unit` chooses the Beaufort table (`beaufort_class`). Returns None when `unit` is not a
    known speed unit (never a guess); empty input gives empty bins."""
    if not known_unit(unit):
        return None
    counts = [[0] * BEAUFORT_CLASSES for _ in range(DIRECTIONS)]
    total = calm = 0
    for deg, value in _matched(direction, speed, compensation):
        klass = beaufort_class(value, unit, output_unit=output_unit)
        if klass is None:
            continue
        counts[direction_index(deg)][klass] += 1
        total += 1
        calm += klass == 0
    return RoseBins(tuple(tuple(row) for row in counts), total, calm)


@dataclass(frozen=True)
class SpeedScale:
    """What a speed entity asks its speed to be counted in: the Beaufort classes of its output
    unit, or, with a `step` above 0, step ranges up to `max` in that unit."""

    unit: str = DEFAULT_OUTPUT_UNIT  # mps, kph, mph, fps or knots
    step: float = 0.0
    max: float = 0.0


def _range_setting(value: object) -> float | None:
    """A step or maximum of the config: a finite int or float above 0, capped; else None."""
    number = _number(value) if isinstance(value, int | float) else None
    if number is None or number <= 0:
        return None
    return min(number, MAX_SPEED_RANGE_VALUE)


def custom_ranges(config: Mapping[str, object]) -> bool:
    """True for a `windspeed_entities` item with `speed_range_beaufort: false` and a non-empty
    `speed_ranges` or `dynamic_speed_ranges`. Neither is built, so the item is read as before:
    Beaufort by the m/s table, under the word Beaufort."""
    return config.get("speed_range_beaufort") is False and any(
        isinstance(ranges, list | tuple) and len(ranges) > 0
        for ranges in (config.get("speed_ranges"), config.get("dynamic_speed_ranges"))
    )


def speed_scale(config: object) -> SpeedScale:
    """The scale a `windspeed_entities` item asks for. Only `speed_range_beaufort: false` leaves
    Beaufort; without a usable step and maximum the output unit's defaults apply. An item with
    `custom_ranges` gets the default scale."""
    if not isinstance(config, Mapping) or custom_ranges(config):
        return SpeedScale()
    unit = card_output_unit(config.get("output_speed_unit"))
    if config.get("speed_range_beaufort") is not False:
        return SpeedScale(unit)
    step = _range_setting(config.get("speed_range_step"))
    top = _range_setting(config.get("speed_range_max"))
    if step is None or top is None:
        step, top = _CARD_UNITS[unit].step, _CARD_UNITS[unit].max
    return SpeedScale(unit, step, top)


@dataclass(frozen=True)
class RangeCounts:
    unit: str  # the output unit
    lowers: tuple[float, ...]  # the lower speed of each range; the last range is open
    counts: tuple[int, ...]
    total: int
    by_direction: tuple[tuple[int, ...], ...]  # [direction][range], 16 rows
    colors: int  # places of the colour ramp: the card's, never fewer than the ranges


def count_ranges(
    direction: Sequence[tuple[float, object]],
    speed: Sequence[tuple[float, object]],
    unit: str | None,
    compensation: float,
    scale: SpeedScale,
) -> RangeCounts | None:
    """The samples `bin_wind` would count, in the step ranges of `scale` (its `step` above 0):
    `min <= speed < max` in the output unit. None when `unit` is not a known speed unit."""
    if not known_unit(unit):
        return None
    # The card's generateStepMax, stopped at MAX_SPEED_RANGES.
    lowers: list[float] = []
    lower = 0.0
    while lower <= scale.max - scale.step and len(lowers) < MAX_SPEED_RANGES - 1:
        lowers.append(lower)
        lower += scale.step
    lowers.append(lower)
    # The card makes this many colours and gives range i colour i (its loop can end a range
    # early, and it has no bound on the ranges).
    colors = max(len(lowers), math.floor(min(_RAMP_BOUND, scale.max / scale.step)) + 1)
    rows = [[0] * len(lowers) for _ in range(DIRECTIONS)]
    for deg, raw in _matched(direction, speed, compensation):
        value = _number(raw)
        if value is None or value < 0:
            continue
        converted = _card_speed(min(value, _SPEED_BOUND), unit, scale.unit)  # type: ignore[arg-type]
        rows[direction_index(deg)][bisect_right(lowers, converted) - 1] += 1
    counts = tuple(sum(row[k] for row in rows) for k in range(len(lowers)))
    return RangeCounts(
        scale.unit, tuple(lowers), counts, sum(counts), tuple(tuple(row) for row in rows), colors
    )


def _ramp(index: int, count: int) -> str:
    """`#rrggbb` for place `index` of `count`: hue 240 (blue) to 0 (red), 100% saturation, 60%
    lightness (the fork's `getColorArray`). A single place is blue."""
    hue = (240.0 - (240.0 / (count - 1) * index if count > 1 else 0.0)) / 360.0
    r, g, b = colorsys.hls_to_rgb(hue, 0.6, 1.0)
    return f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}"


def beaufort_color(klass: int) -> str:
    """The colour of class 0 to 12 (the fork's colour array of 13)."""
    return _ramp(max(0, min(BEAUFORT_CLASSES - 1, klass)), BEAUFORT_CLASSES)


@dataclass(frozen=True)
class RoseRing:
    radius: float
    percent: float  # share of all samples the ring stands for


@dataclass(frozen=True)
class RoseLabel:
    text: str
    x: float  # centre of the text in card pixels
    y: float


@dataclass(frozen=True)
class RoseSegment:
    """One Beaufort class or speed range of one direction, drawn as a stroked arc."""

    cx: float
    cy: float
    radius: float  # mid radius of the stroke
    width: float  # stroke width, the radial thickness
    start: float  # degrees, Qt Shape convention
    sweep: float
    color: str


@dataclass(frozen=True)
class RoseGeometry:
    cx: float = 0.0
    cy: float = 0.0
    radius: float = 0.0  # the outer edge of the rose
    hole: float = 0.0  # radius of the calm centre
    calm_percent: float = 0.0  # the share of Beaufort 0, or of range 0
    rings: tuple[RoseRing, ...] = ()
    labels: tuple[RoseLabel, ...] = ()
    segments: tuple[RoseSegment, ...] = ()
    ring_labels: tuple[RoseLabel, ...] = ()  # each ring's percentage, to the south east


@dataclass(frozen=True)
class RoseBarCell:
    """One Beaufort class or speed range of a speed bar."""

    x: float
    width: float
    color: str
    text_color: str
    label: str  # the class number, or the range's lower speed
    percent: str  # `38%`, "" when the class has no sample or the text does not fit


@dataclass(frozen=True)
class RoseBar:
    name: str
    unit: str
    x: float
    y: float
    width: float
    cells: tuple[RoseBarCell, ...]


def text_color_on(color: str) -> str:
    """Black or white, whichever is easier to read on `color` (`#rrggbb`): WCAG luminance."""
    parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
    return "#000000" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.179 else "#ffffff"


def rose_bar(
    bins: RoseBins, name: str, x: float, y: float, width: float, full: bool = True,
    scale: str = "windspeed_relative", *, output_unit: object = DEFAULT_OUTPUT_UNIT,
    unit_label: str = "",
) -> RoseBar:
    """The speed bar of `bins`: every Beaufort class (or, without `full`, up to the highest one
    seen) with its share of the samples. `scale` is the fork's `bar_render_scale`: a class is as
    wide as its range of speeds in `output_unit` (the default), as its share, or as every other
    (`absolute`). `unit_label` replaces the word Beaufort."""
    return _speed_bar(
        [sum(row[k] for row in bins.counts) for k in range(BEAUFORT_CLASSES)], bins.total,
        (0.0, *_CARD_UNITS[card_output_unit(output_unit)].beaufort),
        [str(k) for k in range(BEAUFORT_CLASSES)], BEAUFORT_CLASSES,
        name, unit_label or ROSE_BAR_UNIT, x, y, width, full, scale,
    )


def step_bar(
    ranges: RangeCounts, name: str, x: float, y: float, width: float, full: bool = True,
    scale: str = "windspeed_relative", *, unit_label: str = "",
) -> RoseBar:
    """The speed bar of step `ranges`, as `rose_bar`; a cell carries its range's lower speed
    (rounded as the fork's `Math.round`) and `unit_label` replaces the output unit's name."""
    return _speed_bar(
        ranges.counts, ranges.total, ranges.lowers,
        [str(math.floor(lower + 0.5)) for lower in ranges.lowers], ranges.colors,
        name, unit_label or _CARD_UNITS[ranges.unit].name, x, y, width, full, scale,
    )


def _speed_bar(
    counts: Sequence[int], total: int, lowers: Sequence[float], labels: Sequence[str],
    colors: int, name: str, unit: str, x: float, y: float, width: float, full: bool, scale: str,
) -> RoseBar:
    """A bar of the ranges that start at `lowers`, the last of them open, in the first colours
    of a ramp of `colors`."""
    ranges = len(lowers)
    shares = [100.0 * n / total if total > 0 else 0.0 for n in counts]
    count = ranges
    if not full and any(shares):
        count = 1 + max(k for k, share in enumerate(shares) if share > 0)
    shares = shares[:count]
    if scale == "absolute":
        widths = [width / count] * count
    elif scale == "percentage_relative":
        empty = sum(share == 0 for share in shares)
        # A range without samples takes a twentieth (the fork's). From 20 of them on, that would
        # leave the others nothing or less than nothing, so each takes an even share instead.
        least = width / (20 if empty < 20 else count)
        rest = width - least * empty
        widths = [rest * share / 100 if share > 0 else least for share in shares]
    else:
        # The open last range has no upper limit, so it takes an even share.
        last = width / count if count == ranges else 0.0
        top = lowers[min(count, ranges - 1)]
        widths = [
            (lowers[k + 1] - lowers[k]) * (width - last) / top if k + 1 < ranges else last
            for k in range(count)
        ]
    cells: list[RoseBarCell] = []
    at = x
    clear = -math.inf  # where the last number ends; one that would touch it is left out
    for k, (share, wide) in enumerate(zip(shares, widths, strict=True)):
        color = _ramp(k, colors)
        text = f"{round(share)}%" if share > 0 else ""
        fits = len(text) * ROSE_BAR_DIGIT <= wide
        half = len(labels[k]) * ROSE_BAR_NUMBER / 2
        number = labels[k] if at + wide / 2 - half >= clear else ""
        if number:
            clear = at + wide / 2 + half
        cells.append(RoseBarCell(
            _r2(at), _r2(wide), color, text_color_on(color), number, text if fits else ""
        ))
        at += wide
    return RoseBar(name, unit, _r2(x), _r2(y), _r2(width), tuple(cells))


def circle_percentages(max_direction_percent: float) -> tuple[int, int]:
    """(rings, percent per ring) as the fork's `calculateCirclePercentages`, with the total
    already folded into `max_direction_percent`."""
    peak = max(0.0, min(100.0, max_direction_percent))
    if peak == 0:
        return 4, 25
    if peak <= 30:
        per = math.ceil(peak / 6)
        return min(MAX_RINGS, math.ceil(peak / per)), per
    return 5, math.ceil(peak / 5)


def _r2(value: float) -> float:
    return round(value, COORD_DECIMALS)


def rose_geometry(bins: RoseBins | RangeCounts, box: ChartBox) -> RoseGeometry:
    """Rings, labels and arcs for `bins` inside `box`; nothing for empty bins or a box too small.

    Beaufort 0 is not a petal: it is the calm share, shown in the centre (`calm_percent`). A
    petal's length is proportional to its share of all samples on the ring scale. Step ranges
    are drawn the same way, range 0 in the centre, each range in its bar's colour; at most
    `MAX_SPEED_RANGES` of them are read, so a petal has at most 39 arcs."""
    if isinstance(bins, RangeCounts):
        rows, calm, places = bins.by_direction, bins.counts[0], bins.colors
        classes = min(len(bins.lowers), MAX_SPEED_RANGES)
    else:
        rows, calm, places, classes = bins.counts, bins.calm, BEAUFORT_CLASSES, BEAUFORT_CLASSES
    if bins.total <= 0 or len(rows) != DIRECTIONS:
        return RoseGeometry()
    x, y, w, h = sane_box(box)
    side = min(w, h)
    pad = min(ROSE_LABEL_PAD, side / 4)
    radius = side / 2 - pad - ROSE_EDGE
    if radius < _STEP:
        return RoseGeometry()
    cx, cy = _r2(x + w / 2), _r2(y + h / 2)
    outer = max(0.0, math.floor(radius * 50) / 50)
    hole = _r2(outer * ROSE_HOLE)
    span = outer - hole
    total = float(bins.total)

    stacks = [[max(0, rows[d][k]) for k in range(1, classes)] for d in range(DIRECTIONS)]
    peak = max(sum(s) for s in stacks) / total * 100.0
    n_rings, per = circle_percentages(peak)
    scale = float(n_rings * per)

    rings = tuple(
        RoseRing(_r2(hole + span * i / n_rings), float(i * per)) for i in range(1, n_rings + 1)
    )
    segments: list[RoseSegment] = []
    sweep = ROSE_PETAL_DEG
    for d, stack in enumerate(stacks):
        start = _r2(d * 22.5 - 90.0 - sweep / 2)
        acc = 0.0
        for k, count in enumerate(stack, start=1):
            if count <= 0:
                continue
            lo_pct, acc = acc, acc + count / total * 100.0
            inner = hole + span * min(1.0, lo_pct / scale)
            top = hole + span * min(1.0, acc / scale)
            # Both ends on the 0.02 grid, so the mid radius and the width land on 0.01 and the
            # outer edge (mid + width / 2) is exactly `top`.
            lo = math.ceil(inner * 50 - 1e-9) / 50
            hi = min(outer, math.floor(top * 50 + 1e-9) / 50)
            if hi <= lo:
                continue
            segments.append(
                RoseSegment(
                    cx, cy, _r2((lo + hi) / 2), _r2(hi - lo), start, sweep, _ramp(k, places)
                )
            )
    lab = radius + pad / 2
    marks = (("N", 0.0, -lab), ("E", lab, 0.0), ("S", 0.0, lab), ("W", -lab, 0.0))
    labels = tuple(
        RoseLabel(
            text,
            max(x, min(x + w, _r2(cx + dx))),
            max(y, min(y + h, _r2(cy + dy))),
        )
        for text, dx, dy in marks
    )
    # The outer ring keeps its label, and only as many others as have room.
    every = math.ceil(ROSE_RING_LABEL_GAP * n_rings / span)
    ring_labels = tuple(
        RoseLabel(
            f"{ring.percent:g}%",
            _r2(cx + ring.radius * math.sqrt(0.5)), _r2(cy + ring.radius * math.sqrt(0.5)),
        )
        for i, ring in enumerate(rings, start=1) if (n_rings - i) % every == 0
    )
    return RoseGeometry(
        cx, cy, outer, hole, round(calm / total * 100.0, 1), rings, labels, tuple(segments),
        ring_labels,
    )
