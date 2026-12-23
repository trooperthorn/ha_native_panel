"""The drawing and the texts of the horizon card (horizon-card v1.5.3), in card pixels.

Pure: `sky` takes the moment, the place and the box and gives polygons, discs and text cells; the
QML draws them as they are. The rules follow the real card: the sun runs along a fixed curve by the
share of the day since solar noon (measured along the curve), the curve is flattened and shifted so
that sunrise and sunset fall on the horizon line, the part of the day and of the night already past
is filled, and the moon stands at its azimuth, its height a logarithm of its altitude. Differences:
no mirrored picture south of the equator, no moon spots, no tilt of the phase icon.
"""

import colorsys
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, time, timedelta, tzinfo
from typing import Any, Final

from hapanel.engine.clocktext import time_text
from hapanel.engine.present.astro import (
    Moon,
    Place,
    SunDay,
    moon_at,
    moon_times,
    phase_of,
    sun_day,
    sun_position,
)
from hapanel.engine.present.charts import COORD_DECIMALS, ChartBox, Polyline

STEP_SECONDS: Final = 300  # the card moves every five minutes, whatever `refresh_period` says
# The real card's drawing units: the graph is 550 wide, the horizon at 84, the curve from 146 to 20.
UNITS_WIDE: Final = 550.0
UNITS_HIGH: Final = 164.0  # room for the moon at its lowest
_HORIZON: Final = 84.0
_TOP, _BOTTOM = 20.0, 146.0
_LEFT, _RIGHT = 5.0, 545.0
_SUN_RADIUS, _MOON_RADIUS = 17.0, 14.0
_CURVE_STEPS: Final = 48  # per half
_ARC_STEPS: Final = 16
LINE: Final = "#5a5a5a"  # the real card's #464646 is hard to see from across a room
DAY_PAST: Final = "#8ebeeb"
NIGHT_PAST: Final = "#393b78"
MOON_SHADOW: Final = "#3b4653"
MOON_OUTLINE: Final = "#6b7789"
HEADER_HEIGHT: Final = 48.0
ROW_HEIGHT: Final = 48.0
TALL_ROW_HEIGHT: Final = 66.0  # a row whose cells hold a sun and a moon value
NO_TIME: Final = "-"


@dataclass(frozen=True, slots=True)
class SkyShape:
    points: Polyline
    fill: str  # "" for a line
    stroke: str  # "" for a filled area


@dataclass(frozen=True, slots=True)
class SkyDisc:
    x: float
    y: float
    radius: float
    color: str
    border: str  # "" without an outline


@dataclass(frozen=True, slots=True)
class SkyCell:
    x: float
    y: float
    width: float
    height: float
    label: str
    value: str
    second: str  # a second value below the first, or ""
    icon: str  # "mdi:..." above the value instead of the label, or ""


@dataclass(frozen=True, slots=True)
class Sky:
    shapes: tuple[SkyShape, ...]
    discs: tuple[SkyDisc, ...]
    lit: tuple[SkyShape, ...]  # the lit part of the moon, above its disc
    cells: tuple[SkyCell, ...]


def sky_fields(raw: object) -> dict[str, bool]:
    """The `fields` option with the real card's defaults; `false` hides them all."""
    names = ("sunrise", "sunset", "dawn", "noon", "dusk", "moonrise", "moonset", "moon_phase")
    if raw is False:
        return dict.fromkeys((*names, *(f"{b}_{f}" for b in ("sun", "moon")
                                        for f in ("azimuth", "elevation"))), False)
    given: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    out = {name: given.get(name, index < 5) is True for index, name in enumerate(names)}
    for name in ("azimuth", "elevation"):
        for body in ("sun", "moon"):
            out[f"{body}_{name}"] = given.get(f"{body}_{name}", given.get(name)) is True
    return out


def sky_rows(fields: Mapping[str, bool]) -> tuple[float, tuple[float, ...]]:
    """The height of the header above the graph (0 without one) and of each row below it."""
    header = HEADER_HEIGHT if fields["sunrise"] or fields["sunset"] else 0.0
    rows = []
    if fields["dawn"] or fields["noon"] or fields["dusk"]:
        rows.append(ROW_HEIGHT)
    both = any(fields[f"sun_{n}"] and fields[f"moon_{n}"] for n in ("azimuth", "elevation"))
    if both:
        rows.append(TALL_ROW_HEIGHT)
    elif any(fields[f"{b}_{n}"] for b in ("sun", "moon") for n in ("azimuth", "elevation")):
        rows.append(ROW_HEIGHT)
    if fields["moonrise"] or fields["moon_phase"] or fields["moonset"]:
        rows.append(ROW_HEIGHT)
    return header, tuple(rows)


def sky_height(raw_fields: object, width: float) -> float:
    """The height of the header, the graph and the rows for a content `width`."""
    header, rows = sky_rows(sky_fields(raw_fields))
    return header + max(0.0, width) * UNITS_HIGH / UNITS_WIDE + sum(rows)


def step_of(now: datetime) -> datetime:
    """`now` rounded down to the card's step, so that a clock tick rarely changes the card."""
    return now - timedelta(seconds=now.timestamp() % STEP_SECONDS)


def _curve(scale: float) -> list[tuple[float, float]]:
    """The real card's two Bezier halves as points from left to right."""
    out: list[tuple[float, float]] = []
    for x0, x1, x2, x3, y0, y3 in (
        (5.0, 103.334, 176.666, 275.0, _BOTTOM, _TOP),
        (275.0, 373.334, 446.666, 545.0, _TOP, _BOTTOM),
    ):
        for i in range(0 if not out else 1, _CURVE_STEPS + 1):
            t = i / _CURVE_STEPS
            a, b, c, d = (1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t**3
            out.append((a * x0 + b * x1 + c * x2 + d * x3, scale * ((a + b) * y0 + (c + d) * y3)))
    return out


def _along(curve: list[tuple[float, float]], share: float) -> tuple[float, float]:
    """The point at `share` (0 to 1) of the curve's length."""
    steps = [math.dist(p, q) for p, q in zip(curve, curve[1:], strict=False)]
    left = min(max(share, 0.0), 1.0) * sum(steps)
    for (p, q), step in zip(zip(curve, curve[1:], strict=False), steps, strict=True):
        if left <= step:
            t = left / step if step else 0.0
            return p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])
        left -= step
    return curve[-1]


def _clamp(value: float, low: float, high: float) -> float:
    return min(max(value, low), high)


def _faded(altitude: float, low: float, high: float, amount: float) -> float:
    """`amount` at or below `low` degrees, 0 at or above `high`."""
    return (1 - (_clamp(altitude, low, high) - low) / (high - low)) * amount


def _hsl(hue: float, saturation: float, lightness: float) -> str:
    rgb = colorsys.hls_to_rgb(hue / 360, lightness / 100, saturation / 100)
    return "#" + "".join(f"{round(c * 255):02x}" for c in rgb)


def _solar_day(now: datetime, place: Place, zone: tzinfo) -> SunDay:
    """The sun's times of the local day, or of the day before until its midnight has passed."""
    noon = datetime.combine(now.astimezone(zone).date(), time(12), zone)
    before = sun_day(noon - timedelta(days=1), place)
    return before if now - before.noon < timedelta(hours=12) else sun_day(noon, place)


def _moon_y(altitude: float, scale: float) -> float:
    span = (_HORIZON - _MOON_RADIUS) * scale * math.log(abs(altitude) / 2 + 1) / math.log(46)
    return _HORIZON - math.copysign(span, altitude)


def _lit(moon: Moon, x: float, y: float) -> list[tuple[float, float]]:
    """The outline of the lit part: half the limb and the terminator, turned to the sun."""
    bulge = 2 * moon.fraction - 1
    outline = []
    for i in range(2 * _ARC_STEPS):
        a = math.pi * i / _ARC_STEPS
        outline.append((-math.cos(a), -math.sin(a) * (1 if i <= _ARC_STEPS else bulge)))
    turn = math.radians(-moon.zenith_angle)
    c, s = math.cos(turn), math.sin(turn)
    r = _MOON_RADIUS
    return [(x + r * (px * c - py * s), y + r * (px * s + py * c)) for px, py in outline]


def _cells(
    fields: Mapping[str, bool], day: SunDay, sun: tuple[float, float], moon: Moon,
    rises: tuple[datetime | None, datetime | None], box: ChartBox, zone: tzinfo,
) -> tuple[SkyCell, ...]:
    def when(at: datetime | None) -> str:
        # To the nearest minute, as almanacs give them.
        return NO_TIME if at is None else time_text((at + timedelta(seconds=30)).astimezone(zone))

    def both(name: str, index: int) -> tuple[str, str] | None:
        shown = [
            (word, f"{value:.1f}\u00b0") for word, body, value in
            (("Sun", "sun", sun[index]), ("Moon", "moon", (moon.azimuth, moon.altitude)[index]))
            if fields[f"{body}_{name}"]
        ]
        if len(shown) == 2:
            return f"{shown[0][0]} {shown[0][1]}", f"{shown[1][0]} {shown[1][1]}"
        return (shown[0][1], "") if shown else None

    phase, icon = phase_of(moon.phase)
    header, heights = sky_rows(fields)
    lines: list[list[tuple[str, str, str, str]]] = [
        [(label, when(at), "", "") for name, label, at in part if fields[name]] for part in (
            (("sunrise", "Sunrise", day.sunrise), ("sunset", "Sunset", day.sunset)),
            (("dawn", "Dawn", day.dawn), ("noon", "Noon", day.noon), ("dusk", "Dusk", day.dusk)),
        )
    ]
    lines.append([
        (label, value[0], value[1], "")
        for label, value in (("Azimuth", both("azimuth", 0)), ("Elevation", both("elevation", 1)))
        if value is not None
    ])
    lines.append([
        *([("Moonrise", when(rises[0]), "", "")] if fields["moonrise"] else []),
        *([("", phase, "", f"mdi:{icon}")] if fields["moon_phase"] else []),
        *([("Moonset", when(rises[1]), "", "")] if fields["moonset"] else []),
    ])
    out = []
    y = box.y
    graph = box.width * UNITS_HIGH / UNITS_WIDE
    tall = iter(heights)
    for index, line in enumerate(lines):
        if not line:
            if index == 0:
                y += graph
            continue
        height = header if index == 0 else next(tall)
        width = box.width / len(line)
        for i, (label, value, second, glyph) in enumerate(line):
            out.append(SkyCell(
                round(box.x + i * width, 2), round(y, 2), round(width, 2), height,
                label, value, second, glyph,
            ))
        y += height + (graph if index == 0 else 0.0)
    return tuple(out)


def sky(
    now: datetime, place: Place, zone: tzinfo, box: ChartBox, raw_fields: object = None,
    show_moon: bool = True,
) -> Sky:
    """The card's drawing for `now` in `box` (left, top, width, height of the content)."""
    now = step_of(now)
    fields = sky_fields(raw_fields)
    day = _solar_day(now, place, zone)
    sun, moon = sun_position(now, place), moon_at(now, place)

    def share(at: datetime) -> float:
        return 0.5 + (at - day.noon) / timedelta(hours=24)

    # Without a sunrise the horizon touches the curve's top (polar night) or its bottom (polar day).
    rise = share(day.sunrise) if day.sunrise else 0.5 if sun_position(day.noon, place)[1] < 0 else 0
    middle = (_BOTTOM - _TOP) / 2
    scale = middle / (abs(_along(_curve(1.0), rise)[1] - _TOP - middle) + middle)
    curve = _curve(scale)
    shift = _HORIZON - _along(curve, rise)[1]
    curve = [(x, y + shift) for x, y in curve]
    sx, sy = _along(curve, share(now))

    unit = max(0.0, box.width) / UNITS_WIDE
    top = box.y + sky_rows(fields)[0]

    def place_all(points: Iterable[tuple[float, float]]) -> Polyline:
        flat: list[float] = []
        for x, y in points:
            flat.append(round(box.x + _clamp(x, 0, UNITS_WIDE) * unit, COORD_DECIMALS))
            flat.append(round(top + _clamp(y, 0, UNITS_HIGH) * unit, COORD_DECIMALS))
        return Polyline(tuple(flat))

    shapes = []

    def fill(start: float, end: float, color: str) -> None:
        """The area between the curve and the horizon from `start` to `end`."""
        if end - start < 0.5:
            return
        inside = [(x, y) for x, y in curve if start <= x < end]
        shapes.append(SkyShape(
            place_all([(start, _HORIZON), *inside, *([(sx, sy)] if end == sx else []),
                       (end, _HORIZON)]), color, "",
        ))

    if day.sunrise is not None and day.sunset is not None:
        up, down = _along(curve, rise)[0], _along(curve, share(day.sunset))[0]
        fill(_LEFT, min(sx, up), NIGHT_PAST)
        fill(up, min(sx, down), DAY_PAST)
        fill(down, sx, NIGHT_PAST)
        shapes += [SkyShape(place_all([(x, 3), (x, 72)]), "", LINE) for x in (up, down)]
    else:
        fill(_LEFT, sx, NIGHT_PAST if rise else DAY_PAST)
    shapes += [
        SkyShape(place_all(curve), "", LINE),
        SkyShape(place_all([(_LEFT, _HORIZON), (_RIGHT, _HORIZON)]), "", LINE),
        SkyShape(place_all([(535, _HORIZON - 5), (_RIGHT, _HORIZON), (535, _HORIZON + 5)]),
                 "", LINE),
    ]

    def disc(x: float, y: float, radius: float, color: str, border: str) -> SkyDisc:
        at = place_all([(x, y)]).points
        return SkyDisc(at[0], at[1], round(radius * unit, COORD_DECIMALS), color, border)

    discs = [disc(sx, sy, _SUN_RADIUS, _hsl(
        44 - _faded(sun[1], -10, 10, 15), 93 - _faded(sun[1], -23, 10, 50),
        67 - _faded(sun[1], -10, 10, 12),
    ), "")]
    lit = []
    if show_moon:
        side = _LEFT + _MOON_RADIUS
        mx = side + (UNITS_WIDE - 2 * side) * moon.azimuth / 360
        my = min(_moon_y(moon.altitude, scale), UNITS_HIGH - _MOON_RADIUS)
        discs.append(disc(mx, my, _MOON_RADIUS, MOON_SHADOW, MOON_OUTLINE))
        lit.append(SkyShape(place_all(_lit(moon, mx, my)), _hsl(
            42, max(0.0, 47 - _faded(moon.altitude, -33, 10, 60)),
            82 - _faded(moon.altitude, -10, 0, 15),
        ), ""))
    rises: tuple[datetime | None, datetime | None] = (None, None)
    if fields["moonrise"] or fields["moonset"]:
        midnight = datetime.combine(now.astimezone(zone).date(), time(), zone)
        rises = moon_times(midnight, place)
    return Sky(tuple(shapes), tuple(discs), tuple(lit),
               _cells(fields, day, sun, moon, rises, box, zone))
