"""Chart points in card pixels (GUI-DESIGN.md E20, C56; pure, no Qt).

Statistics series are turned into polylines the GUI draws with `PathPolyline`. Nothing here trusts
the data: NaN, infinities and `None` are dropped (each starts a new polyline, so a gap stays a gap),
values past `MAX_ABS_VALUE` are clamped, and every coordinate is clamped into the axis box and
rounded to 0.01 px, so a hostile or broken series cannot draw outside its card or produce a
non-finite path element. The number of points and polylines is bounded.
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import TypeGuard
from zoneinfo import ZoneInfo

MAX_ABS_VALUE = 1e12  # a value beyond this is clamped to it (default, open to change)
MAX_CHART_POINTS = 1024  # points per series after downsampling (default, open to change)
MAX_POLYLINES = 64  # polylines per series; the most recent are kept (default, open to change)
MAX_TICKS = 8  # time labels per axis (default, open to change)
Y_PAD = 1.0  # half-width given to a degenerate y range (default, open to change)
COORD_DECIMALS = 2  # coordinates are rounded to 0.01 px (default, open to change)
MAX_TICK_EPOCH = 1e11  # seconds; time ticks are skipped for ranges outside +-this (UNVERIFIED)
_DEFAULT_Y = (0.0, 1.0)  # the range when there is no usable data and no bound

_HOUR = 3600.0
_DAY = 86400.0
_TICK_STEPS = (_HOUR, 2 * _HOUR, 3 * _HOUR, 6 * _HOUR, 12 * _HOUR, _DAY, 2 * _DAY, 7 * _DAY)
_WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


@dataclass(frozen=True)
class StatPoint:
    t: float  # seconds since the epoch
    value: float | None


@dataclass(frozen=True)
class ChartBox:
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True)
class Polyline:
    points: tuple[float, ...]  # flat x, y pairs in card pixels


def _usable(value: float | None) -> TypeGuard[float]:
    return value is not None and math.isfinite(value)


def _clamp_value(value: float) -> float:
    return max(-MAX_ABS_VALUE, min(MAX_ABS_VALUE, value))


def _bound(value: float | None) -> float | None:
    """A configured bound, or None when it is missing, non-finite or huge."""
    if value is None or not math.isfinite(value) or abs(value) > MAX_ABS_VALUE:
        return None
    return float(value)


def _widen(lo: float, hi: float) -> tuple[float, float]:
    if lo < hi:
        return lo, hi
    mid = (lo + hi) / 2
    return mid - Y_PAD, mid + Y_PAD


def y_range(
    values: "list[float | None] | tuple[float | None, ...]",
    min_y: float | None = None,
    max_y: float | None = None,
    fit: bool = False,
) -> tuple[float, float]:
    """The y axis span. Non-finite values are ignored and huge ones clamped; a usable configured
    bound wins over the data; without `fit` the data span includes 0 (default, open to change)."""
    data = [_clamp_value(float(v)) for v in values if _usable(v)]
    if data:
        lo, hi = min(data), max(data)
        if not fit:
            lo, hi = min(lo, 0.0), max(hi, 0.0)
    else:
        lo, hi = _DEFAULT_Y
    cfg_lo, cfg_hi = _bound(min_y), _bound(max_y)
    if cfg_lo is not None:
        lo = cfg_lo
    if cfg_hi is not None:
        hi = cfg_hi
    if cfg_lo is not None and cfg_hi is None and hi <= lo:
        hi = lo + 2 * Y_PAD
    if cfg_hi is not None and cfg_lo is None and lo >= hi:
        lo = hi - 2 * Y_PAD
    return _widen(lo, hi)


def _unit(ratio: float) -> float:
    if math.isnan(ratio):
        return 0.0
    return max(0.0, min(1.0, ratio))


def _finite(value: float) -> float:
    return float(value) if math.isfinite(value) else 0.0


def _sane_box(box: ChartBox) -> tuple[float, float, float, float]:
    return (
        _finite(box.x),
        _finite(box.y),
        max(0.0, _finite(box.width)),
        max(0.0, _finite(box.height)),
    )


def _px(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, round(value, COORD_DECIMALS)))


def series_polylines(
    points: "list[StatPoint] | tuple[StatPoint, ...]",
    t_range: tuple[float, float],
    y_span: tuple[float, float],
    box: ChartBox,
) -> tuple[Polyline, ...]:
    """Polylines for one series, every coordinate finite and inside `box`."""
    t0, t1 = t_range
    if not (math.isfinite(t0) and math.isfinite(t1)) or t1 < t0:
        return ()
    bx, by, bw, bh = _sane_box(box)
    lo, hi = y_span
    if not (math.isfinite(lo) and math.isfinite(hi)) or lo >= hi:
        lo, hi = (
            _widen(_finite(lo), _finite(hi))
            if math.isfinite(lo) and math.isfinite(hi)
            else _DEFAULT_Y
        )
    lo, hi = _clamp_value(lo), _clamp_value(hi)
    lo, hi = _widen(lo, hi)
    t_span = t1 - t0

    runs: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] | None = None
    for p in sorted(points, key=lambda s: s.t if math.isfinite(s.t) else math.inf):
        if not math.isfinite(p.t) or not _usable(p.value):
            current = None
            continue
        if p.t < t0 or p.t > t1:
            continue
        value = _clamp_value(float(p.value))
        fx = (p.t - t0) / t_span if t_span > 0 else 0.0
        fy = (value - lo) / (hi - lo)
        x = _px(bx + _unit(fx) * bw, bx, bx + bw)
        y = _px(by + bh - _unit(fy) * bh, by, by + bh)
        if current is None:
            current = []
            runs.append(current)
        current.append((x, y))
    runs = runs[-MAX_POLYLINES:]

    limit = max(2, min(MAX_CHART_POINTS, int(bw)))
    total = sum(len(r) for r in runs)
    if total > limit:
        stride = math.ceil(total / limit)
        picked: set[int] = set(range(0, total, stride)) | {total - 1}
        keep = sorted(picked)
        if len(keep) > limit:
            keep = keep[: limit - 1] + [total - 1]
        picked = set(keep)
        trimmed: list[list[tuple[float, float]]] = []
        index = 0
        for run in runs:
            kept = [pt for i, pt in enumerate(run, start=index) if i in picked]
            index += len(run)
            if kept:
                trimmed.append(kept)
        runs = trimmed
    return tuple(Polyline(tuple(c for pt in run for c in pt)) for run in runs)


def _zone(tz: str) -> tzinfo:
    try:
        return ZoneInfo(tz)
    except Exception:  # unknown key, empty or malformed name, or no tz database
        return UTC


def time_ticks(
    t_range: tuple[float, float], box: ChartBox, tz: str
) -> tuple[tuple[float, str], ...]:
    """At most `MAX_TICKS` (x, label) pairs: `HH:00` for spans under a day and a half, else the
    weekday. Ticks sit on local hour or day boundaries of zone `tz` (UTC when unknown)."""
    t0, t1 = t_range
    if not (math.isfinite(t0) and math.isfinite(t1)) or t1 <= t0:
        return ()
    if abs(t0) > MAX_TICK_EPOCH or abs(t1) > MAX_TICK_EPOCH:
        return ()
    bx, _by, bw, _bh = _sane_box(box)
    span = t1 - t0
    step = next((s for s in _TICK_STEPS if span / s <= MAX_TICKS), _TICK_STEPS[-1])
    zone = _zone(tz)
    try:
        offset = datetime.fromtimestamp(t0, zone).utcoffset() or timedelta(0)
    except (OverflowError, OSError, ValueError):
        return ()
    off = offset.total_seconds()
    tick = math.ceil((t0 + off) / step) * step - off
    out: list[tuple[float, str]] = []
    while tick <= t1 and len(out) < MAX_TICKS:
        try:
            local = datetime.fromtimestamp(tick, zone)
        except (OverflowError, OSError, ValueError):
            break
        label = f"{local.hour:02d}:00" if step < _DAY else _WEEKDAYS[local.weekday()]
        x = _px(bx + _unit((tick - t0) / span) * bw, bx, bx + bw)
        out.append((x, label))
        tick += step
    return tuple(out)
