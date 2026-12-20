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
from zoneinfo import ZoneInfo

MAX_ABS_VALUE = 1e12  # a value beyond this is clamped to it (default, open to change)
MAX_CHART_POINTS = 1024  # points per series after downsampling (default, open to change)
MAX_POLYLINES = 64  # polylines per series; the most recent are kept (default, open to change)
MAX_TICKS = 8  # time labels per axis (default, open to change)
Y_PAD = 1.0  # half-width given to a degenerate y range (default, open to change)
COORD_DECIMALS = 2  # coordinates are rounded to 0.01 px (default, open to change)
MAX_TICK_EPOCH = 1e11  # seconds; time ticks are skipped for ranges outside +-this (UNVERIFIED)
MAX_BOX_PX = 1e6  # a box origin or size is clamped to +-this so sums stay finite (UNVERIFIED)
_DEFAULT_Y = (0.0, 1.0)  # the range when there is no usable data and no bound

_HOUR = 3600.0
_DAY = 86400.0
_TICK_STEPS = (_HOUR, 2 * _HOUR, 3 * _HOUR, 6 * _HOUR, 12 * _HOUR, _DAY, 2 * _DAY, 7 * _DAY)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_EPOCH_ORDINAL = 719163  # date(1970, 1, 1).toordinal()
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


def _num(value: object) -> float | None:
    """A finite float, or None for None, NaN, infinities, non-numbers and too-big ints."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)  # type: ignore[arg-type]
    except (OverflowError, TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _clamp_value(value: float) -> float:
    return max(-MAX_ABS_VALUE, min(MAX_ABS_VALUE, value))


def _bound(value: object) -> float | None:
    """A configured bound, or None when it is missing, non-finite or huge."""
    out = _num(value)
    if out is None or abs(out) > MAX_ABS_VALUE:
        return None
    return out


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
    include_zero: bool = False,
) -> tuple[float, float]:
    """The y axis span, following the frontend's statistics chart (hass_frontend 20260930.5).

    Non-finite values are ignored and huge ones clamped. A usable configured bound is the axis
    limit; with `fit` (fit_y_data) it is widened to cover the data instead, so the data is never
    clipped. The data span includes 0 only when `include_zero` is set (bar charts) and no bound is
    configured; line charts do not include 0, with or without `fit`."""
    data = [_clamp_value(v) for v in map(_num, values) if v is not None]
    cfg_lo, cfg_hi = _bound(min_y), _bound(max_y)
    data_lo, data_hi = (min(data), max(data)) if data else (None, None)
    lo, hi = (data_lo, data_hi) if data_lo is not None and data_hi is not None else _DEFAULT_Y
    if data and include_zero and cfg_lo is None and cfg_hi is None:
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    if cfg_lo is not None:
        lo = cfg_lo if not fit or data_lo is None else min(data_lo, cfg_lo)
    if cfg_hi is not None:
        hi = cfg_hi if not fit or data_hi is None else max(data_hi, cfg_hi)
    if cfg_lo is not None and cfg_hi is None and hi <= lo:
        hi = lo + 2 * Y_PAD
    if cfg_hi is not None and cfg_lo is None and lo >= hi:
        lo = hi - 2 * Y_PAD
    return _widen(lo, hi)


def _unit(ratio: float) -> float:
    if math.isnan(ratio):
        return 0.0
    return max(0.0, min(1.0, ratio))


def _finite(value: object) -> float:
    out = _num(value)
    return 0.0 if out is None else max(-MAX_BOX_PX, min(MAX_BOX_PX, out))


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
    rt0, rt1 = _num(t_range[0]), _num(t_range[1])
    if rt0 is None or rt1 is None or rt1 < rt0:
        return ()
    t0, t1 = rt0, rt1
    bx, by, bw, bh = _sane_box(box)
    rlo, rhi = _num(y_span[0]), _num(y_span[1])
    lo, hi = _DEFAULT_Y if rlo is None or rhi is None else (rlo, rhi)
    lo, hi = _clamp_value(lo), _clamp_value(hi)
    lo, hi = _widen(lo, hi)
    t_span = t1 - t0

    runs: list[list[tuple[float, float]]] = []
    current: list[tuple[float, float]] | None = None
    clean = [(_num(p.t), _num(p.value)) for p in points]
    ordered = sorted(clean, key=lambda tv: math.inf if tv[0] is None else tv[0])
    for t, v in ordered:
        if t is None or v is None:
            current = None
            continue
        if t < t0 or t > t1:
            continue
        value = _clamp_value(v)
        fx = (t - t0) / t_span if t_span > 0 else 0.0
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


def _local(t: float, zone: tzinfo) -> datetime:
    return (_EPOCH + timedelta(seconds=t)).astimezone(zone)


def _wall_ts(naive: datetime, zone: tzinfo) -> float:
    return naive.replace(tzinfo=zone).timestamp()


def time_ticks(
    t_range: tuple[float, float], box: ChartBox, tz: str
) -> tuple[tuple[float, str], ...]:
    """At most `MAX_TICKS` (x, label) pairs. Steps under a day (spans up to 4 days) give `HH:00`
    labels; longer spans give the weekday. Ticks sit on local wall-clock hour or day boundaries of
    zone `tz` (UTC when unknown), computed per tick so a DST change does not shift them. A span
    over `MAX_TICKS` weeks uses a step of whole weeks so the ticks still cover the axis."""
    rt0, rt1 = _num(t_range[0]), _num(t_range[1])
    if rt0 is None or rt1 is None or rt1 <= rt0:
        return ()
    t0, t1 = rt0, rt1
    if abs(t0) > MAX_TICK_EPOCH or abs(t1) > MAX_TICK_EPOCH:
        return ()
    bx, _by, bw, _bh = _sane_box(box)
    span = t1 - t0
    step = next(
        (s for s in _TICK_STEPS if span / s <= MAX_TICKS),
        math.ceil(span / MAX_TICKS / _TICK_STEPS[-1]) * _TICK_STEPS[-1],
    )
    zone = _zone(tz)
    out: list[tuple[float, str]] = []
    last = -math.inf
    try:
        local0 = _local(t0, zone)
        if step < _DAY:
            hours = round(step / _HOUR)
            base = local0.replace(minute=0, second=0, microsecond=0, tzinfo=None)
            base = base.replace(hour=base.hour - base.hour % hours)
            first, delta = base, timedelta(hours=hours)
        else:
            days = round(step / _DAY)
            k = math.ceil((local0.toordinal() - _EPOCH_ORDINAL) / days) * days + _EPOCH_ORDINAL
            first, delta = datetime.fromordinal(k), timedelta(days=days)
        for i in range(MAX_TICKS + 3):
            naive = first + i * delta
            tick = _wall_ts(naive, zone)
            if tick < t0 or tick <= last:
                continue
            if tick > t1:
                break
            local = _local(tick, zone)
            label = f"{local.hour:02d}:00" if step < _DAY else _WEEKDAYS[local.weekday()]
            x = _px(bx + _unit((tick - t0) / span) * bw, bx, bx + bw)
            out.append((x, label))
            last = tick
            if len(out) >= MAX_TICKS:
                break
    except (OverflowError, OSError, ValueError):
        return tuple(out)
    return tuple(out)
