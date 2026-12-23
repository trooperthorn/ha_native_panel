"""Wind bins and clamped rose geometry for the degraded windrose card (GUI-DESIGN.md M3.10, C56).

Pure, no store and no Qt. `bin_wind` counts direction samples into 16 compass directions and
Beaufort classes 0 to 12, matching direction first as the fork's default does: every direction
sample takes the speed in force at its time and counts once; a gap (`None`, or a value that is not
a number) on either side is not counted. `rose_geometry` turns the bins into rings, N E S W labels
and thick arcs (centre, mid radius, stroke width, start angle, sweep, colour), so the QML needs no
fill and the triangulator never runs on Home Assistant data. Every number is finite, rounded to
0.01 px and clamped inside the box.

Angles are in the Qt Shape convention: degrees, 0 at 3 o'clock, positive clockwise on screen, so
north is -90.
"""

import colorsys
import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from hapanel.engine.present.charts import COORD_DECIMALS, ChartBox, sane_box

DIRECTIONS = 16  # compass points, centred on north (the fork's default)
BEAUFORT_CLASSES = 13  # classes 0 to 12; class 0 is calm
MAX_ROSE_SAMPLES = 40000  # newest samples kept per series (default, open to change)
MAX_RINGS = 6  # rings drawn (the fork's calculateCirclePercentages gives at most 6)
MAX_SEGMENTS = DIRECTIONS * (BEAUFORT_CLASSES - 1)  # 192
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


def beaufort_class(speed: object, unit: str | None) -> int | None:
    """Beaufort 0 to 12 for a speed in `unit`, or None for an unknown unit or a speed that is
    missing, negative or not finite."""
    if not known_unit(unit):
        return None
    factor = _UNIT_TO_MS[unit.strip().lower()]  # type: ignore[union-attr]
    value = _number(speed)
    if value is None or value < 0:
        return None
    value = min(value, _SPEED_BOUND)
    if factor is None:
        return max(0, min(12, round(value)))
    return bisect_right(_BEAUFORT_MS, value * factor)


def known_unit(unit: object) -> bool:
    return isinstance(unit, str) and unit.strip().lower() in _UNIT_TO_MS


def _series(samples: Sequence[tuple[float, object]]) -> list[tuple[float, object]]:
    rows = [(t, v) for t, v in ((_number(s[0]), s[1]) for s in samples) if t is not None]
    rows.sort(key=lambda row: row[0])
    return rows[-MAX_ROSE_SAMPLES:]


def bin_wind(
    direction: Sequence[tuple[float, object]],
    speed: Sequence[tuple[float, object]],
    unit: str | None,
    compensation: float = 0.0,
) -> RoseBins | None:
    """Count direction samples `(t, value)` into direction and Beaufort bins.

    Each direction sample takes the newest speed sample at or before its time. A direction that is
    `None`, CALM, VRB or not a number, or a speed in force that is `None` or not usable, is not
    counted. `compensation` degrees are added to every direction and the sum wrapped. Returns None
    when `unit` is not a known speed unit (never a guess); empty input gives empty bins."""
    if not known_unit(unit):
        return None
    comp = _number(compensation) or 0.0
    speeds = _series(speed)
    times = [t for t, _ in speeds]
    counts = [[0] * BEAUFORT_CLASSES for _ in range(DIRECTIONS)]
    total = calm = 0
    for t, raw_dir in _series(direction):
        deg = _degrees(raw_dir)
        if deg is None or not math.isfinite(deg + comp):
            continue
        at = bisect_right(times, t) - 1
        if at < 0:
            continue
        klass = beaufort_class(speeds[at][1], unit)
        if klass is None:
            continue
        counts[direction_index(deg + comp)][klass] += 1
        total += 1
        calm += klass == 0
    return RoseBins(tuple(tuple(row) for row in counts), total, calm)


def beaufort_color(klass: int) -> str:
    """`#rrggbb` for class 0 to 12: hue 240 (blue) to 0 (red), 100% saturation, 60% lightness
    (the fork's colour array)."""
    k = max(0, min(BEAUFORT_CLASSES - 1, klass))
    hue = (240.0 - 20.0 * k) / 360.0
    r, g, b = colorsys.hls_to_rgb(hue, 0.6, 1.0)
    return f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}"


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
    """One Beaufort class of one direction, drawn as a stroked arc."""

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
    calm_percent: float = 0.0
    rings: tuple[RoseRing, ...] = ()
    labels: tuple[RoseLabel, ...] = ()
    segments: tuple[RoseSegment, ...] = ()
    ring_labels: tuple[RoseLabel, ...] = ()  # each ring's percentage, to the south east


@dataclass(frozen=True)
class RoseBarCell:
    """One Beaufort class of a speed bar."""

    x: float
    width: float
    color: str
    text_color: str
    label: str  # the class number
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
    scale: str = "windspeed_relative",
) -> RoseBar:
    """The speed bar of `bins`: every Beaufort class (or, without `full`, up to the highest one
    seen) with its share of the samples. `scale` is the fork's `bar_render_scale`: a class is as
    wide as its range of speeds (the default), as its share, or as every other (`absolute`)."""
    shares = [
        100.0 * sum(row[k] for row in bins.counts) / bins.total if bins.total > 0 else 0.0
        for k in range(BEAUFORT_CLASSES)
    ]
    count = BEAUFORT_CLASSES
    if not full and any(shares):
        count = 1 + max(k for k, share in enumerate(shares) if share > 0)
    shares = shares[:count]
    if scale == "absolute":
        widths = [width / count] * count
    elif scale == "percentage_relative":
        least = width / 20  # a class without samples
        rest = width - least * sum(share == 0 for share in shares)
        widths = [rest * share / 100 if share > 0 else least for share in shares]
    else:
        limits = (0.0, *_BEAUFORT_MS)
        # Class 12 has no upper limit, so it takes an even share.
        last = width / count if count == BEAUFORT_CLASSES else 0.0
        top = limits[min(count, BEAUFORT_CLASSES - 1)]
        widths = [
            (limits[k + 1] - limits[k]) * (width - last) / top if k + 1 < len(limits) else last
            for k in range(count)
        ]
    cells: list[RoseBarCell] = []
    at = x
    clear = -math.inf  # where the last class number ends; one that would touch it is left out
    for k, (share, wide) in enumerate(zip(shares, widths, strict=True)):
        color = beaufort_color(k)
        text = f"{round(share)}%" if share > 0 else ""
        fits = len(text) * ROSE_BAR_DIGIT <= wide
        half = len(str(k)) * ROSE_BAR_NUMBER / 2
        number = str(k) if at + wide / 2 - half >= clear else ""
        if number:
            clear = at + wide / 2 + half
        cells.append(RoseBarCell(
            _r2(at), _r2(wide), color, text_color_on(color), number, text if fits else ""
        ))
        at += wide
    return RoseBar(name, ROSE_BAR_UNIT, _r2(x), _r2(y), _r2(width), tuple(cells))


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


def rose_geometry(bins: RoseBins, box: ChartBox) -> RoseGeometry:
    """Rings, labels and arcs for `bins` inside `box`; nothing for empty bins or a box too small.

    Beaufort 0 is not a petal: it is the calm share, shown in the centre (`calm_percent`). A
    petal's length is proportional to its share of all samples on the ring scale."""
    if bins.total <= 0 or len(bins.counts) != DIRECTIONS:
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

    stacks = [
        [max(0, bins.counts[d][k]) for k in range(1, BEAUFORT_CLASSES)] for d in range(DIRECTIONS)
    ]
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
                    cx, cy, _r2((lo + hi) / 2), _r2(hi - lo), start, sweep, beaufort_color(k)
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
        cx, cy, outer, hole, round(bins.calm / total * 100.0, 1), rings, labels, tuple(segments),
        ring_labels,
    )
