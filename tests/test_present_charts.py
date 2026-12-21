"""E20 chart points (C56): every coordinate finite and inside the box, bounds hold."""

import math
from datetime import datetime, timedelta, tzinfo
from zoneinfo import ZoneInfo

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hapanel.engine.present import charts
from hapanel.engine.present.charts import (
    MAX_ABS_VALUE,
    MAX_CHART_POINTS,
    MAX_POLYLINES,
    MAX_TICKS,
    ChartBox,
    StatPoint,
    series_polylines,
    time_ticks,
    y_range,
)

BOX = ChartBox(10.0, 20.0, 300.0, 120.0)
T = (1000.0, 2000.0)
NAN = math.nan
INF = math.inf


def _inside(lines, box=BOX) -> None:
    for line in lines:
        assert len(line.points) % 2 == 0
        for x, y in zip(line.points[0::2], line.points[1::2], strict=True):
            assert math.isfinite(x) and math.isfinite(y)
            assert box.x <= x <= box.x + box.width
            assert box.y <= y <= box.y + box.height


def _pts(values, t0=1000.0, dt=1.0):
    return [StatPoint(t0 + i * dt, v) for i, v in enumerate(values)]


@pytest.mark.parametrize(
    "values",
    [
        [NAN, 1.0, 2.0],
        [INF, 1.0, -INF],
        [1e308, -1e308, 0.0],
        [MAX_ABS_VALUE * 1.0000001, -MAX_ABS_VALUE * 1.0000001, 5.0],
        [3.0],
        [7.0, 7.0, 7.0],
        [None, 1.0, None, 2.0],
        [],
    ],
)
def test_coordinates_inside_box(values) -> None:
    span = y_range(values)
    lines = series_polylines(_pts(values), T, span, BOX)
    _inside(lines)


def test_nonfinite_dropped_and_gaps_split() -> None:
    lines = series_polylines(_pts([1.0, 2.0, NAN, 3.0, INF, 4.0, None, 5.0]), T, (0.0, 6.0), BOX)
    assert [len(line.points) // 2 for line in lines] == [2, 1, 1, 1]


def test_huge_values_clamped_not_dropped() -> None:
    lines = series_polylines(_pts([1e308, -1e308]), T, y_range([1e308, -1e308]), BOX)
    assert sum(len(line.points) // 2 for line in lines) == 2
    _inside(lines)


def test_empty_series() -> None:
    assert series_polylines([], T, (0.0, 1.0), BOX) == ()


def test_time_edges() -> None:
    points = [
        StatPoint(999.0, 1.0),
        StatPoint(1000.0, 1.0),
        StatPoint(2000.0, 2.0),
        StatPoint(2001.0, 3.0),
    ]
    lines = series_polylines(points, T, (0.0, 3.0), BOX)
    assert len(lines) == 1 and len(lines[0].points) == 4
    assert lines[0].points[0] == BOX.x and lines[0].points[2] == BOX.x + BOX.width
    _inside(lines)


@pytest.mark.parametrize("t_range", [(1000.0, 1000.0), (2000.0, 1000.0), (NAN, 5.0), (0.0, INF)])
def test_odd_time_ranges(t_range) -> None:
    _inside(series_polylines(_pts([1.0, 2.0]), t_range, (0.0, 3.0), BOX))


@pytest.mark.parametrize(
    "span",
    [(5.0, 5.0), (5.0, 1.0), (NAN, 1.0), (0.0, INF), (-INF, INF), (1e308, 1e309), (NAN, NAN)],
)
def test_odd_y_spans(span) -> None:
    _inside(series_polylines(_pts([1.0, 2.0, 1e300]), T, span, BOX))


@pytest.mark.parametrize(
    "box",
    [
        ChartBox(0.0, 0.0, 0.0, 0.0),
        ChartBox(5.0, 5.0, -10.0, NAN),
        ChartBox(NAN, INF, 100.0, 50.0),
    ],
)
def test_odd_boxes_stay_finite(box) -> None:
    for line in series_polylines(_pts([1.0, 2.0]), T, (0.0, 3.0), box):
        assert all(math.isfinite(c) for c in line.points)


def test_rounded_to_hundredth() -> None:
    lines = series_polylines(_pts([1.0, 2.0, 3.0], dt=333.0), T, (0.0, 7.0), BOX)
    for c in lines[0].points:
        assert round(c, 2) == c


def test_downsample_bound() -> None:
    n = 100000
    points = [StatPoint(1000.0 + i * 1000.0 / n, float(i % 17)) for i in range(n)]
    lines = series_polylines(points, T, (0.0, 17.0), ChartBox(0.0, 0.0, 5000.0, 100.0))
    assert sum(len(line.points) // 2 for line in lines) <= MAX_CHART_POINTS
    assert lines[-1].points[-2] <= 5000.0
    small = series_polylines(points, T, (0.0, 17.0), ChartBox(0.0, 0.0, 50.0, 100.0))
    assert sum(len(line.points) // 2 for line in small) <= 50
    _inside(small, ChartBox(0.0, 0.0, 50.0, 100.0))


def test_polyline_cap() -> None:
    values = [1.0, NAN] * (MAX_POLYLINES * 3)
    lines = series_polylines(_pts(values), (1000.0, 1000.0 + len(values)), (0.0, 2.0), BOX)
    assert len(lines) == MAX_POLYLINES


def test_y_range_rules() -> None:
    assert y_range([NAN, INF, 2.0, 4.0], fit=True) == (2.0, 4.0)
    assert y_range([2.0, 4.0]) == (2.0, 4.0)  # a line chart does not include 0
    assert y_range([2.0, 4.0], include_zero=True) == (0.0, 4.0)  # bar charts do
    assert y_range([2.0, 4.0], min_y=1.0, include_zero=True) == (1.0, 4.0)  # a bound disables it
    assert y_range([5.0, 5.0], fit=True) == (4.0, 6.0)
    assert y_range([1.0, 9.0], min_y=-5.0, max_y=20.0) == (-5.0, 20.0)
    assert y_range([1.0, 9.0], min_y=3.0, max_y=6.0) == (3.0, 6.0)  # clips without fit
    assert y_range([1.0, 9.0], min_y=3.0, max_y=6.0, fit=True) == (1.0, 9.0)  # fit widens
    assert y_range([1.0, 9.0], min_y=-5.0, max_y=20.0, fit=True) == (-5.0, 20.0)
    assert y_range([1.0, 9.0], min_y=NAN, max_y=INF, fit=True) == (1.0, 9.0)
    assert y_range([1.0, 9.0], min_y=1e300, fit=True) == (1.0, 9.0)
    lo, hi = y_range([1.0], min_y=5.0, max_y=3.0)
    assert lo < hi
    lo, hi = y_range([], None, None)
    assert lo < hi
    lo, hi = y_range([1e308, -1e308], fit=True)
    assert (lo, hi) == (-MAX_ABS_VALUE, MAX_ABS_VALUE)


@pytest.mark.parametrize(
    ("min_y", "max_y"),
    [(5.0, 5.0), (5.0, 1.0), (NAN, 1.0), (1.0, INF), (-INF, INF), (NAN, NAN), (1e300, None)],
)
@pytest.mark.parametrize("fit", [False, True])
def test_bounds_through_y_range_stay_inside(min_y, max_y, fit) -> None:
    values = [1.0, 2.0, 1e300, NAN]
    span = y_range(values, min_y, max_y, fit)
    assert math.isfinite(span[0]) and math.isfinite(span[1]) and span[0] < span[1]
    _inside(series_polylines(_pts(values), T, span, BOX))


def test_huge_ints_dropped_not_raised() -> None:
    big = 10**400
    assert y_range([big, 2.0, 4.0]) == (2.0, 4.0)
    assert y_range([1.0, 9.0], min_y=big, max_y=-big) == (1.0, 9.0)
    lines = series_polylines(
        [StatPoint(big, 1.0), StatPoint(1500.0, big), StatPoint(1600.0, 2.0)], T, (0.0, big), BOX
    )
    _inside(lines)
    _inside(series_polylines(_pts([1.0, 2.0]), (0.0, big), (0.0, 3.0), BOX))
    assert time_ticks((0.0, big), BOX, "UTC") == ()


@pytest.mark.parametrize(
    "box",
    [
        ChartBox(1e308, 1e308, 1e308, 1e308),
        ChartBox(-1e308, -1e308, 1e308, 1e308),
        ChartBox(1e308, 0.0, 1e308, 1.0),
    ],
)
def test_huge_boxes_stay_finite(box) -> None:
    for line in series_polylines(_pts([1.0, 2.0]), T, (0.0, 3.0), box):
        assert all(math.isfinite(c) for c in line.points)
    for x, _text in time_ticks((0.0, 6 * 3600.0), box, "UTC"):
        assert math.isfinite(x)


def test_ticks_hours_and_weekdays() -> None:
    hour = time_ticks((0.0, 6 * 3600.0), BOX, "UTC")
    assert [t for _, t in hour][:3] == ["00:00", "01:00", "02:00"]
    days = time_ticks((0.0, 20 * 86400.0), BOX, "UTC")
    assert days and all(t in {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"} for _, t in days)
    assert days[0][1] == "Thu"  # 1970-01-01 was a Thursday


class _Chicago2026(tzinfo):
    """US Central time for 2026 only, so the DST tests need no tz database."""

    _SPRING = datetime(2026, 3, 8, 3, 0)  # wall clock, first moment of CDT
    _FALL = datetime(2026, 11, 1, 2, 0)  # wall clock, first moment of CST again

    def utcoffset(self, dt):
        naive = dt.replace(tzinfo=None)
        dst = self._SPRING <= naive < self._FALL
        if datetime(2026, 11, 1, 1, 0) <= naive < self._FALL:
            dst = dt.fold == 0
        return timedelta(hours=-5 if dst else -6)

    def dst(self, dt):
        return timedelta(hours=1) if self.utcoffset(dt) == timedelta(hours=-5) else timedelta(0)

    def tzname(self, dt):
        return "CDT" if self.dst(dt) else "CST"

    def fromutc(self, dt):
        naive = dt.replace(tzinfo=None)
        spring = datetime(2026, 3, 8, 8, 0)
        fall = datetime(2026, 11, 1, 7, 0)
        if spring <= naive < fall:
            return (naive + timedelta(hours=-5)).replace(tzinfo=self)
        out = (naive + timedelta(hours=-6)).replace(tzinfo=self)
        return out.replace(fold=1) if naive >= fall and naive < fall + timedelta(hours=1) else out


@pytest.fixture
def chicago(monkeypatch):
    zone = _Chicago2026()
    monkeypatch.setattr(charts, "_zone", lambda tz: zone)
    return zone


def test_day_ticks_survive_dst_fall_back(chicago) -> None:
    start = datetime(2026, 10, 28, tzinfo=chicago).timestamp()  # 00:00 CDT, a Wednesday
    ticks = time_ticks((start, start + 7 * 86400.0), BOX, "x")
    assert [t for _, t in ticks] == ["Wed", "Thu", "Fri", "Sat", "Sun", "Mon", "Tue"]
    xs = [x for x, _ in ticks]
    assert xs == sorted(set(xs))


def test_hour_ticks_survive_dst_spring_forward(chicago) -> None:
    start = datetime(2026, 3, 8, tzinfo=chicago).timestamp()  # 00:00 CST
    ticks = time_ticks((start, start + 12 * 3600.0), BOX, "x")
    labels = [t for _, t in ticks]
    assert labels == ["00:00", "03:00", "04:00", "06:00", "08:00", "10:00", "12:00"]


def test_long_spans_cover_the_axis() -> None:
    ticks = time_ticks((0.0, 400 * 86400.0), BOX, "UTC")
    assert len(ticks) >= MAX_TICKS - 1
    assert ticks[-1][0] > BOX.x + BOX.width * 0.8


@pytest.mark.parametrize("tz", ["UTC", "", "No/Such_Zone", "../etc", "x" * 5000])
def test_ticks_bounded_and_inside(tz) -> None:
    for t_range in [(0.0, 3600.0), (0.0, 1e7), (1.7e9, 1.7e9 + 86400.0), (0.0, 1e10)]:
        ticks = time_ticks(t_range, BOX, tz)
        assert len(ticks) <= MAX_TICKS
        for x, text in ticks:
            assert BOX.x <= x <= BOX.x + BOX.width
            assert 0 < len(text) <= 5


@pytest.mark.parametrize(
    "t_range", [(NAN, 1.0), (0.0, INF), (5.0, 5.0), (9.0, 1.0), (-1e300, 1e300)]
)
def test_ticks_bad_ranges(t_range) -> None:
    assert time_ticks(t_range, BOX, "UTC") == ()


def test_ticks_follow_zone() -> None:
    try:
        ZoneInfo("Asia/Kolkata")
        expected = "06:00"  # 05:30 local start, first full hour
    except Exception:  # no tz database here: the UTC fallback applies
        expected = "00:00"
    assert time_ticks((0.0, 4 * 3600.0), BOX, "Asia/Kolkata")[0][1] == expected


def test_constants_exist() -> None:
    assert charts.MAX_CHART_POINTS == 1024


_special = st.sampled_from([NAN, INF, -INF, 1e308, -1e308, 0.0, MAX_ABS_VALUE, -MAX_ABS_VALUE])
_value = st.none() | _special | st.floats(allow_nan=True, allow_infinity=True)
_time = _special | st.floats(min_value=900.0, max_value=2100.0)


@pytest.mark.nightly
@settings(max_examples=200, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(
    data=st.lists(st.tuples(_time, _value), max_size=60),
    min_y=st.none() | _value,
    max_y=st.none() | _value,
    fit=st.booleans(),
)
def test_nightly_always_finite_and_inside(data, min_y, max_y, fit) -> None:
    points = [StatPoint(t, v) for t, v in data]
    span = y_range([p.value for p in points], min_y, max_y, fit)
    assert math.isfinite(span[0]) and math.isfinite(span[1]) and span[0] < span[1]
    _inside(series_polylines(points, T, span, BOX))
    _inside(series_polylines(points, T, (min_y or 0.0, max_y or 0.0), BOX))
