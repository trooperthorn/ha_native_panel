"""Sun times and the simple day arc of the degraded horizon card (GUI-DESIGN.md M3.10, E11, C56).

Pure, no clock, no Qt. `sun_times` reads `next_rising`, `next_setting` and `last_updated` of the
`sun.sun` state and reduces them to local times in Home Assistant's zone (UTC when unknown). The
card never reads the live clock: the marker stands where `last_updated` puts it, and `sun.sun`
updates every 2 to 20 minutes (core sun/entity.py), so an idle panel sends no extra frames and the
result does not depend on the real date.

Rules: a state that is missing, `unavailable` or `unknown`, an attribute key that is absent, a
timestamp that is not an ISO string with an offset (naive, garbage, out of range), an event more
than `MAX_EVENT_BEHIND` before `last_updated` (stale: the next event is never in the past) or a
`last_updated` that is not a usable epoch all make the data not available (None). An attribute
that is present but None, or an event more than `MAX_EVENT_AHEAD` after `last_updated` (the polar
case: the sun does not rise or set within about a day), is no event: its time is None, never a
wrong one.

`sun_arc` samples one local day, x = local wall-clock time of day (a DST day keeps the wall clock;
the arc is drawn on the clock the card shows). The day is a half sine above the horizon line from
sunrise to sunset and the night a smaller half sine below it from sunset to the next sunrise,
wrapping past midnight when the local day requires it. At most `ARC_POINTS` points in all, every
number finite, rounded to 0.01 px and clamped into the box, and the marker lies on the same
function as the polylines.
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Final

from hapanel.engine.ha.store import EntityState
from hapanel.engine.present.charts import COORD_DECIMALS, ChartBox, Polyline, sane_box

ARC_POINTS: Final = 97  # most points in the day and night polylines together
HORIZON_FRACTION: Final = 0.65  # the horizon line's height from the top of the box (UNVERIFIED)
MAX_EVENT_AHEAD: Final = timedelta(hours=26)  # a later event is the polar case, not drawn
MAX_EVENT_BEHIND: Final = timedelta(minutes=5)  # an event this far before `last_updated` is stale
MAX_TIMESTAMP_CHARS: Final = 64
MIN_DAY: Final = 0.01  # shortest and longest share of the day the arc draws
_SAMPLES: Final = ARC_POINTS - 2  # leaves room for the two points a midnight wrap adds
_DAY_SECONDS: Final = 86400.0
_UNAVAILABLE: Final = frozenset({"", "unavailable", "unknown"})


@dataclass(frozen=True)
class SunTimes:
    updated: datetime  # `last_updated`, in the zone; the marker's time
    rising: datetime | None  # the next sunrise in the zone, None for no event within a day
    setting: datetime | None  # the next sunset in the zone


@dataclass(frozen=True)
class SunArc:
    horizon: Polyline  # two points, left and right edge of the box
    day: tuple[Polyline, ...]  # above the horizon; two pieces when the day wraps past midnight
    night: tuple[Polyline, ...]  # below the horizon; two pieces when the night wraps
    marker: tuple[float, float] | None  # the sun on the curve, None without both events


def _instant(value: object) -> datetime | None:
    """An aware ISO timestamp as UTC, else None."""
    if not isinstance(value, str) or len(value) > MAX_TIMESTAMP_CHARS:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError, OSError):
        return None


def _updated(value: object) -> datetime | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return datetime.fromtimestamp(value, UTC)
    except (ValueError, OverflowError, OSError):
        return None


def sun_times(state: EntityState | None, zone: tzinfo | None) -> SunTimes | None:
    """The sun's next events and the update time in `zone`, or None when the data is not usable."""
    if state is None or state.state in _UNAVAILABLE:
        return None
    attributes = state.attributes
    if "next_rising" not in attributes or "next_setting" not in attributes:
        return None
    updated = _updated(state.last_updated)
    if updated is None:
        return None
    events: list[datetime | None] = []
    for key in ("next_rising", "next_setting"):
        raw = attributes[key]
        if raw is None:
            events.append(None)
            continue
        at = _instant(raw)
        if at is None:
            return None  # malformed: not a polar day
        if at - updated < -MAX_EVENT_BEHIND:
            return None  # stale: not a polar day either
        events.append(at if at - updated <= MAX_EVENT_AHEAD else None)
    local = zone or UTC
    try:
        return SunTimes(
            updated.astimezone(local),
            events[0].astimezone(local) if events[0] is not None else None,
            events[1].astimezone(local) if events[1] is not None else None,
        )
    except (ValueError, OverflowError, OSError):
        return None


def _fraction(moment: datetime) -> float:
    seconds = moment.hour * 3600 + moment.minute * 60 + moment.second + moment.microsecond / 1e6
    return max(0.0, min(seconds / _DAY_SECONDS, 1.0 - 1e-9))


def _px(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, round(value, COORD_DECIMALS)))


def sun_arc(times: SunTimes, box: ChartBox) -> SunArc:
    """The arc inside `box`. Without both events there is the horizon line only."""
    bx, by, bw, bh = sane_box(box)
    hy = by + bh * HORIZON_FRACTION
    up, down = hy - by, by + bh - hy
    horizon = Polyline((_px(bx, bx, bx + bw), _px(hy, by, by + bh),
                        _px(bx + bw, bx, bx + bw), _px(hy, by, by + bh)))
    if times.rising is None or times.setting is None:
        return SunArc(horizon, (), (), None)
    rise = _fraction(times.rising)
    day = min(max((_fraction(times.setting) - rise) % 1.0, MIN_DAY), 1.0 - MIN_DAY)

    def xy(x: float, y: float) -> tuple[float, float]:
        return _px(bx + x * bw, bx, bx + bw), _px(y, by, by + bh)

    def curve(phase: float) -> float:
        """The curve's y at `phase`, the share of the day after sunrise."""
        if phase <= day:
            return hy - up * math.sin(math.pi * phase / day)
        return hy + down * math.sin(math.pi * (phase - day) / (1.0 - day))

    def piece(start: float, length: float, count: int, sign: float, depth: float) -> list[Polyline]:
        raw = [(start + length * i / (count - 1), math.sin(math.pi * i / (count - 1)))
               for i in range(count)]
        end = start + length
        if end <= 1.0:
            return [Polyline(tuple(c for x, s in raw for c in xy(x, hy + sign * depth * s)))]
        cut = (1.0 - start) / length  # the share of the piece left of midnight
        edge = hy + sign * depth * math.sin(math.pi * cut)
        left = [xy(x, hy + sign * depth * s) for x, s in raw if x < 1.0] + [xy(1.0, edge)]
        right = [xy(0.0, edge)] + [xy(x - 1.0, hy + sign * depth * s) for x, s in raw if x > 1.0]
        return [Polyline(tuple(c for p in side for c in p)) for side in (left, right)]

    day_points = max(2, min(_SAMPLES - 2, round(_SAMPLES * day)))
    night_points = _SAMPLES - day_points
    marker = xy(_fraction(times.updated), curve((_fraction(times.updated) - rise) % 1.0))
    return SunArc(
        horizon,
        tuple(piece(rise, day, day_points, -1.0, up)),
        tuple(piece((rise + day) % 1.0, 1.0 - day, night_points, 1.0, down)),
        marker,
    )
