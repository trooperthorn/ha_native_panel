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
    matched_axis,
    nice_axis,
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
    assert [t for _, t in hour][:3] == ["12 AM", "1 AM", "2 AM"]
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
    assert labels == ["12 AM", "3 AM", "4 AM", "6 AM", "8 AM", "10 AM", "12 PM"]


def test_a_narrow_chart_has_room_for_every_time_label() -> None:
    for width in (40.0, 60.0, 110.0, 150.0):
        ticks = time_ticks((0.0, 86400.0), ChartBox(0.0, 0.0, width, 100.0), "UTC")
        xs = [x for x, _ in ticks]
        room = charts.HOUR_TICK_PX if "M" in ticks[0][1] else charts.TICK_PX  # "12 AM" or "Thu"
        assert xs and all(b - a >= room for a, b in zip(xs, xs[1:], strict=False))


def test_midnight_names_the_day_when_the_chart_shows_several() -> None:
    labels = [t for _, t in time_ticks((0.0, 3 * 86400.0), BOX, "UTC")]
    assert labels == ["Thu", "12 PM", "Fri", "12 PM", "Sat", "12 PM", "Sun"]


@pytest.mark.parametrize(
    ("span", "ends", "texts"),
    [
        ((-14.77, 10300.0), (-5000.0, 15000.0), ["-5,000", "0", "5,000", "10,000", "15,000"]),
        ((49.92, 94.58), (40.0, 100.0), ["40", "60", "80", "100"]),
        ((-8.92, 1.654), (-10.0, 5.0), ["-10", "-5", "0", "5"]),
        ((0.0, 1.0), (0.0, 1.0), ["0.0", "0.5", "1.0"]),
        ((0.0, 4e6), (0.0, 4e6), ["0", "1M", "2M", "3M", "4M"]),
    ],
)
def test_the_y_axis_has_round_labels(span, ends, texts) -> None:
    got, labels = nice_axis(span)
    assert got == pytest.approx(ends)
    assert [text for _value, text in labels] == texts


def test_a_configured_end_of_the_y_axis_stays() -> None:
    (lo, hi), labels = nice_axis((3.0, 97.0), grow_lo=False, grow_hi=False)
    assert (lo, hi) == (3.0, 97.0)
    assert [text for _value, text in labels] == ["50"]


@pytest.mark.parametrize(
    "span", [(0.0, 5e-324), (1e12 - 1e-4, 1e12), (-1e12, 1e12), (0.0, 1e-8), (-1.0, 1.0)]
)
def test_the_y_axis_is_bounded_for_any_span(span) -> None:
    (lo, hi), labels = nice_axis(span)
    assert lo <= span[0] < span[1] <= hi
    assert 1 <= len(labels) <= charts.MAX_Y_LABELS
    assert all(math.isfinite(value) and "-0" != text for value, text in labels)


@pytest.mark.parametrize(
    ("span", "steps", "ends", "texts"),
    [
        ((0.0, 900.0), 4, (0.0, 1000.0), ["0", "250", "500", "750", "1,000"]),
        ((0.0, 900.0), 3, (0.0, 1500.0), ["0", "500", "1,000", "1,500"]),
        ((-5.0, 30.0), 4, (-10.0, 30.0), ["-10", "0", "10", "20", "30"]),
        ((30.0, 90.0), 3, (25.0, 100.0), ["25", "50", "75", "100"]),
        ((0.0, 1.0), 4, (0.0, 1.0), ["0.00", "0.25", "0.50", "0.75", "1.00"]),
        ((0.0, 4e6), 4, (0.0, 4e6), ["0", "1M", "2M", "3M", "4M"]),
        ((0.0, 900.0), 1, (0.0, 900.0), ["0", "900"]),
        ((0.0, 900.0), 0, (0.0, 900.0), ["0", "900"]),
    ],
)
def test_a_matched_axis_has_round_labels_in_the_given_number_of_steps(
    span, steps, ends, texts
) -> None:
    got, labels = matched_axis(span, steps)
    assert got == pytest.approx(ends)
    assert [text for _value, text in labels] == texts
    assert [value for value, _text in labels] == pytest.approx(
        [ends[0] + i * (ends[1] - ends[0]) / (len(texts) - 1) for i in range(len(texts))]
    )


@pytest.mark.parametrize(
    "span",
    [(0.0, 5e-324), (1e12 - 1e-4, 1e12), (-1e12, 1e12), (0.0, 1e-8), (-1.0, 1.0), (9.9, 10.1),
     (-0.001, 15000.0), (999.0, 1001.0), (-7.3, -7.1)],
)
def test_a_matched_axis_is_bounded_for_any_span(span) -> None:
    for steps in range(1, charts.MAX_Y_LABELS):
        (lo, hi), labels = matched_axis(span, steps)
        slack = 1e-6 * (hi - lo)
        assert lo - slack <= span[0] < span[1] <= hi + slack
        assert len(labels) == steps + 1
        assert all(math.isfinite(value) and "-0" != text for value, text in labels)
        if steps >= 2:  # the data keeps a fair share of the height
            assert (span[1] - span[0]) / (hi - lo) > 0.25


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
        expected = "6 AM"  # 05:30 local start, first full hour
    except Exception:  # no tz database here: the UTC fallback applies
        expected = "12 AM"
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


# --- stacked_bars (M3.9) ------------------------------------------------------------------------

HOUR_RANGE = (0.0, 24 * 3600.0)
BAR_BOX = ChartBox(10.0, 20.0, 240.0, 100.0)  # one hour is 10 px wide
EPS = 1e-6


def _bars_inside(bars, box=BAR_BOX) -> None:
    for bar in bars:
        assert math.isfinite(bar.x) and math.isfinite(bar.width) and bar.width >= 0
        assert box.x - EPS <= bar.x and bar.x + bar.width <= box.x + box.width + EPS
        assert bar.segments
        for seg in bar.segments:
            assert math.isfinite(seg.y) and math.isfinite(seg.height) and seg.height > 0
            assert box.y - EPS <= seg.y and seg.y + seg.height <= box.y + box.height + EPS
            assert round(seg.y, 2) == seg.y and round(seg.height, 2) == seg.height


def test_bars_stack_up_from_zero_and_negatives_go_below() -> None:
    buckets = [(3600.0, ((1.0, "#a"), (3.0, "#b"), (-2.0, "#c")))]
    (bar,) = charts.stacked_bars(buckets, HOUR_RANGE, (-2.0, 4.0), BAR_BOX)
    # y span 6 over 100 px: zero is at 20 + 100 * 4 / 6
    zero = 20 + 100 * 4 / 6
    a, b, c = bar.segments
    assert (a.color, b.color, c.color) == ("#a", "#b", "#c")
    assert a.y + a.height == pytest.approx(zero, abs=0.01)
    assert b.y + b.height == pytest.approx(a.y, abs=0.01)  # the second stacks on the first
    assert b.y == pytest.approx(20.0, abs=0.01)  # 1 + 3 reaches the top of the span
    assert c.y == pytest.approx(zero, abs=0.01)  # the negative one hangs below zero
    assert c.y + c.height == pytest.approx(120.0, abs=0.01)
    assert bar.x == pytest.approx(10 + 10 + 1.0, abs=0.01)  # slot 10 px, 80 % fill, centred
    assert bar.width == pytest.approx(8.0, abs=0.01)
    _bars_inside((bar,))


def test_bars_drop_bad_values_and_clamp_huge_ones() -> None:
    buckets = [(
        0.0,
        ((NAN, "#n"), (INF, "#i"), (None, "#o"), (-INF, "#m"), (0.0, "#z"), (1e300, "#big")),
    )]
    (bar,) = charts.stacked_bars(buckets, HOUR_RANGE, (0.0, 1e12), BAR_BOX)
    assert [s.color for s in bar.segments] == ["#big"]  # clamped to MAX_ABS_VALUE, the rest gone
    assert bar.segments[0].y == 20.0 and bar.segments[0].height == 100.0
    _bars_inside((bar,))


def test_bars_stay_inside_the_box_for_a_span_that_does_not_fit_the_data() -> None:
    buckets = [(t * 3600.0, ((50.0, "#a"), (-50.0, "#b"))) for t in range(24)]
    bars = charts.stacked_bars(buckets, HOUR_RANGE, (-1.0, 1.0), BAR_BOX)
    assert len(bars) == 24
    _bars_inside(bars)
    for bar in bars:  # the clamped segments fill exactly the two halves
        assert bar.segments[0].y == 20.0 and bar.segments[1].y + bar.segments[1].height == 120.0


def test_bars_drop_buckets_with_a_bad_or_out_of_range_time() -> None:
    seg = ((1.0, "#a"),)
    buckets = [(NAN, seg), (None, seg), (-3600.0, seg), (24 * 3600.0, seg), (7200.0, seg)]
    (bar,) = charts.stacked_bars(buckets, HOUR_RANGE, (0.0, 1.0), BAR_BOX)
    assert bar.x == pytest.approx(10 + 20 + 1.0, abs=0.01)


def test_bar_and_segment_bounds() -> None:
    many = [(float(i) * 60.0, ((1.0, "#a"),)) for i in range(charts.MAX_BARS + 30)]
    bars = charts.stacked_bars(many, (0.0, 1e6), (0.0, 1.0), BAR_BOX)
    assert len(bars) == charts.MAX_BARS
    tall = [(0.0, tuple((1.0, f"#{i}") for i in range(charts.MAX_SEGMENTS_PER_BAR + 5)))]
    (bar,) = charts.stacked_bars(tall, HOUR_RANGE, (0.0, 20.0), BAR_BOX)
    assert len(bar.segments) == charts.MAX_SEGMENTS_PER_BAR
    assert charts.MAX_BARS == 50 and charts.MAX_SEGMENTS_PER_BAR == 8


def test_the_newest_bars_are_kept() -> None:
    many = [(i * 3600.0, ((1.0, "#a"),)) for i in range(24)]
    bars = charts.stacked_bars(many, (0.0, 24 * 3600.0 * 3), (0.0, 1.0), BAR_BOX)
    assert len(bars) == 24  # all fit; a longer list would keep the newest
    longer = [(i * 3600.0, ((1.0, "#a"),)) for i in range(60)]
    kept = charts.stacked_bars(longer, (0.0, 60 * 3600.0), (0.0, 1.0), BAR_BOX)
    assert len(kept) == charts.MAX_BARS
    assert kept[-1].x > kept[0].x and kept[-1].x + kept[-1].width <= 250.0 + EPS


@pytest.mark.parametrize(
    "box",
    [
        ChartBox(0, 0, 0, 100), ChartBox(0, 0, 100, 0), ChartBox(0, 0, -5, 100),
        ChartBox(NAN, 0, 0, 0),
    ],
)
def test_a_degenerate_box_gives_no_bars(box) -> None:
    assert charts.stacked_bars([(0.0, ((1.0, "#a"),))], HOUR_RANGE, (0.0, 1.0), box) == ()


@pytest.mark.parametrize("t_range", [(5.0, 5.0), (9.0, 1.0), (NAN, 1.0), (0.0, INF)])
def test_bad_time_ranges_give_no_bars(t_range) -> None:
    assert charts.stacked_bars([(0.0, ((1.0, "#a"),))], t_range, (0.0, 1.0), BAR_BOX) == ()


def test_a_bad_y_span_falls_back_to_the_default() -> None:
    (bar,) = charts.stacked_bars([(0.0, ((1.0, "#a"),))], HOUR_RANGE, (NAN, 5.0), BAR_BOX)
    assert bar.segments[0].y == 20.0 and bar.segments[0].height == 100.0


def test_a_box_off_the_pixel_grid_keeps_every_coordinate_rounded_and_inside() -> None:
    box = ChartBox(10.004, 20.003, 240.007, 100.009)
    parts = ((9.0, "#a"), (-9.0, "#b"))  # past the span, so the bars reach both box edges
    buckets = [(h * 3600.0 + off, parts) for h in range(24) for off in (0.0, 1800.0)]
    bars = charts.stacked_bars(buckets, HOUR_RANGE, (-2.0, 4.0), box)
    assert bars
    for bar in bars:
        assert round(bar.x, 2) == bar.x and round(bar.width, 2) == bar.width
        assert box.x <= bar.x and bar.x + bar.width <= box.x + box.width
        for seg in bar.segments:
            assert round(seg.y, 2) == seg.y and round(seg.height, 2) == seg.height
            assert box.y <= seg.y and seg.y + seg.height <= box.y + box.height


@pytest.mark.parametrize("width", [260.0, 300.0, 348.0, 380.0, 420.0, 600.0])
def test_twelve_hour_labels_keep_apart(width: float) -> None:
    """At 11 px a label is about 6.4 px per character; the GUI keeps the first inside the plot."""
    ticks = time_ticks((0.0, 86400.0), ChartBox(60.0, 0.0, width, 100.0), "UTC")
    end = 0.0
    for x, text in ticks:
        half = len(text) * 6.4 / 2
        left = max(60.0, x - half)
        assert left > end + 2
        end = left + 2 * half
