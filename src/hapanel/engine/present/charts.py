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
TICK_PX = 36.0  # the least room for one weekday label (UNVERIFIED)
HOUR_TICK_PX = 48.0  # and for one like "12 AM", which starts at the left edge (UNVERIFIED)
Y_STEPS = 4  # the y axis aims for this many steps, and never has more labels than MAX_Y_LABELS
MAX_Y_LABELS = 12
MAX_TICKS = 8  # time labels per axis (default, open to change)
Y_PAD = 1.0  # half-width given to a degenerate y range (default, open to change)
COORD_DECIMALS = 2  # coordinates are rounded to 0.01 px (default, open to change)
MAX_TICK_EPOCH = 1e11  # seconds; time ticks are skipped for ranges outside +-this (UNVERIFIED)
MAX_BARS = 50  # bars per chart; a 25 h DST day fits (default, open to change)
MAX_SEGMENTS_PER_BAR = 8  # segments per bar; later ones are dropped (default, open to change)
BAR_FILL = 0.8  # the share of an hour's slot a bar fills (UNVERIFIED)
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


@dataclass(frozen=True)
class BarSegment:
    y: float  # top edge in card pixels
    height: float
    color: str


@dataclass(frozen=True)
class Bar:
    x: float  # left edge in card pixels
    width: float
    segments: tuple[BarSegment, ...]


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


def _axis_text(value: float, decimals: int) -> str:
    for size, letter in ((1e9, "B"), (1e6, "M")):
        if abs(value) >= size:
            return f"{value / size:g}{letter}"
    return f"{value + 0.0:,.{decimals}f}"  # + 0.0: never "-0"


def nice_axis(
    span: tuple[float, float], grow_lo: bool = True, grow_hi: bool = True
) -> tuple[tuple[float, float], tuple[tuple[float, str], ...]]:
    """The y span widened to round numbers and its labels, as (value, text) from the bottom up.
    An end the card configured is not moved (`grow_lo` or `grow_hi` false)."""
    lo, hi = span
    raw = (hi - lo) / Y_STEPS
    if raw <= 1e-9 * max(1.0, abs(lo), abs(hi)):  # too fine for round steps
        return span, ((lo, format(lo, ".4g")), (hi, format(hi, ".4g")))
    size = 10.0 ** math.floor(math.log10(raw))
    step = next(m * size for m in (1, 2, 5, 10) if raw <= m * size * (1 + 1e-9))
    if grow_lo:
        lo = math.floor(lo / step + 1e-9) * step
    if grow_hi:
        hi = math.ceil(hi / step - 1e-9) * step
    decimals = max(0, -math.floor(math.log10(step) + 1e-9))
    first, last = math.ceil(lo / step - 1e-9), math.floor(hi / step + 1e-9)
    labels = tuple(
        (i * step, _axis_text(round(i * step, decimals), decimals))
        for i in range(first, min(last + 1, first + MAX_Y_LABELS))
    )
    return (lo, hi), labels


def matched_axis(
    span: tuple[float, float], steps: int
) -> tuple[tuple[float, float], tuple[tuple[float, str], ...]]:
    """A round axis covering `span` in exactly `steps` equal steps (at least one) and its
    `steps + 1` labels from the bottom up, so its labels stand on another axis's grid lines.
    Steps are 1, 2, 2.5 or 5 times a power of ten. With one step, or a span too fine for round
    steps, the span is kept and split evenly."""
    lo, hi = span
    steps = max(1, steps)
    raw = (hi - lo) / steps
    if steps < 2 or raw <= 1e-9 * max(1.0, abs(lo), abs(hi)):
        return span, tuple((lo + i * raw, format(lo + i * raw, ".4g")) for i in range(steps + 1))
    size = 10.0 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10, 20):  # 20 always covers: it is over twice `raw`
        step = m * size
        base = math.floor(lo / step + 1e-9) * step
        if base + steps * step >= hi - 1e-9 * step:
            break
    decimals = max(0, (1 if m == 2.5 else 0) - math.floor(math.log10(step) + 1e-9))
    labels = tuple(
        (base + i * step, _axis_text(round(base + i * step, decimals), decimals))
        for i in range(steps + 1)
    )
    return (base, base + steps * step), labels


def _unit(ratio: float) -> float:
    if math.isnan(ratio):
        return 0.0
    return max(0.0, min(1.0, ratio))


def _finite(value: object) -> float:
    out = _num(value)
    return 0.0 if out is None else max(-MAX_BOX_PX, min(MAX_BOX_PX, out))


def sane_box(box: ChartBox) -> tuple[float, float, float, float]:
    return (
        _finite(box.x),
        _finite(box.y),
        max(0.0, _finite(box.width)),
        max(0.0, _finite(box.height)),
    )


def _px(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, round(value, COORD_DECIMALS)))


def _inward(lo: float, hi: float) -> tuple[float, float]:
    """`lo` and `hi` moved inward onto the 0.01 px grid, so a rounded coordinate between them
    stays between the exact edges."""
    step = 10.0**-COORD_DECIMALS
    a, b = round(lo, COORD_DECIMALS), round(hi, COORD_DECIMALS)
    if a < lo - 1e-9:
        a = round(a + step, COORD_DECIMALS)
    if b > hi + 1e-9:
        b = round(b - step, COORD_DECIMALS)
    return a, max(a, b)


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
    bx, by, bw, bh = sane_box(box)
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


def stacked_bars(
    buckets: "list[tuple[float, tuple[tuple[float | None, str], ...]]]"
    " | tuple[tuple[float, tuple[tuple[float | None, str], ...]], ...]",
    t_range: tuple[float, float],
    y_span: tuple[float, float],
    box: ChartBox,
) -> tuple[Bar, ...]:
    """Stacked hourly bars, every rect finite and inside `box`.

    A bucket is `(t, ((value, color), ...))`, `t` the start of its hour. Buckets with a bad or
    out-of-range `t` are dropped, as are non-finite values and zeros; a value past `MAX_ABS_VALUE`
    is clamped. Positive values stack up from zero and negative ones down, each in the order
    given. A bar keeps at most `MAX_SEGMENTS_PER_BAR` segments and a chart the newest `MAX_BARS`
    bars. A bar is `BAR_FILL` of its hour's slot, centred in it. Coordinates are rounded to
    0.01 px. An empty or degenerate box or range gives no bars."""
    rt0, rt1 = _num(t_range[0]), _num(t_range[1])
    if rt0 is None or rt1 is None or rt1 <= rt0:
        return ()
    bx, by, bw, bh = sane_box(box)
    if bw <= 0 or bh <= 0:
        return ()
    rlo, rhi = _num(y_span[0]), _num(y_span[1])
    lo, hi = _DEFAULT_Y if rlo is None or rhi is None else (rlo, rhi)
    lo, hi = _widen(_clamp_value(lo), _clamp_value(hi))
    slot = bw * _HOUR / (rt1 - rt0)
    inset = slot * (1 - BAR_FILL) / 2

    x0, x1 = _inward(bx, bx + bw)
    y0, y1 = _inward(by, by + bh)

    def edge(value: float) -> float:
        return _px(by + bh - _unit((value - lo) / (hi - lo)) * bh, y0, y1)

    timed = [(_num(t), parts) for t, parts in buckets]
    ordered = sorted(
        ((t, parts) for t, parts in timed if t is not None and rt0 <= t < rt1),
        key=lambda item: item[0],
    )
    bars: list[Bar] = []
    for t, parts in ordered[-MAX_BARS:]:
        up = down = 0.0
        segments: list[BarSegment] = []
        for raw, color in parts:
            value = _num(raw)
            if value is None or value == 0:
                continue
            value = _clamp_value(value)
            start = up if value > 0 else down
            end = _clamp_value(start + value)
            if value > 0:
                up = end
            else:
                down = end
            top, bottom = edge(max(start, end)), edge(min(start, end))
            height = round(bottom - top, COORD_DECIMALS)
            if height > 0 and len(segments) < MAX_SEGMENTS_PER_BAR:
                segments.append(BarSegment(top, height, str(color)))
        if not segments:
            continue
        x = _px(bx + _unit((t - rt0) / (rt1 - rt0)) * bw + inset, x0, x1)
        width = round(min(slot * BAR_FILL, x1 - x), COORD_DECIMALS)
        bars.append(Bar(x, max(0.0, width), tuple(segments)))
    return tuple(bars)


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
    """At most `MAX_TICKS` (x, label) pairs, fewer in a box too narrow for that many labels. Steps
    under a day give `2 PM` labels, with the weekday at midnight when the span is over a day;
    longer steps give the weekday. Ticks sit on local wall-clock hour or day boundaries of
    zone `tz` (UTC when unknown), computed per tick so a DST change does not shift them. A span
    over `MAX_TICKS` weeks uses a step of whole weeks so the ticks still cover the axis."""
    rt0, rt1 = _num(t_range[0]), _num(t_range[1])
    if rt0 is None or rt1 is None or rt1 <= rt0:
        return ()
    t0, t1 = rt0, rt1
    if abs(t0) > MAX_TICK_EPOCH or abs(t1) > MAX_TICK_EPOCH:
        return ()
    bx, _by, bw, _bh = sane_box(box)
    span = t1 - t0
    most = max(1, min(MAX_TICKS, int(bw / TICK_PX)))
    most_hours = max(1, min(MAX_TICKS, int(bw / HOUR_TICK_PX)))
    step = next(
        (s for s in _TICK_STEPS if span / s <= (most_hours if s < _DAY else most)),
        math.ceil(span / most / _TICK_STEPS[-1]) * _TICK_STEPS[-1],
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
            midnight = local.hour == 0 and span > 1.5 * _DAY
            by_day = step >= _DAY or midnight
            half = "AM" if local.hour < 12 else "PM"
            label = _WEEKDAYS[local.weekday()] if by_day else f"{local.hour % 12 or 12} {half}"
            x = _px(bx + _unit((tick - t0) / span) * bw, bx, bx + bw)
            out.append((x, label))
            last = tick
            if len(out) >= MAX_TICKS:
                break
    except (OverflowError, OSError, ValueError):
        return tuple(out)
    return tuple(out)
