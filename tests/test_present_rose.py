"""Wind bins and clamped rose geometry (M3.10 rose-geometry, C56)."""

import math
import re

import pytest

from hapanel.engine.present import rose
from hapanel.engine.present.charts import ChartBox
from hapanel.engine.present.rose import (
    BEAUFORT_CLASSES,
    COMPASS,
    DIRECTIONS,
    MAX_RINGS,
    MAX_SEGMENTS,
    RoseBins,
    beaufort_class,
    beaufort_color,
    bin_wind,
    circle_percentages,
    direction_index,
    empty_bins,
    rose_bar,
    rose_geometry,
)

BOX = ChartBox(10.0, 20.0, 300.0, 240.0)
HEX = re.compile(r"^#[0-9a-f]{6}$")


def _bins(pairs, unit="m/s", comp=0.0):
    """Direction samples at t = 1, 2, ... each with its own speed sample at the same time."""
    d = [(float(i + 1), p[0]) for i, p in enumerate(pairs)]
    s = [(float(i + 1), p[1]) for i, p in enumerate(pairs)]
    return bin_wind(d, s, unit, comp)


def _count(bins, direction, klass):
    return bins.counts[direction][klass]


def test_hand_worked_table():
    # N at 6 m/s (class 4), NE at 0.2 (calm), E at 12 (class 6), N again at 6.
    b = _bins([(0, 6), (45, 0.2), (90, 12), (359, 6)])
    assert b.total == 4 and b.calm == 1
    assert _count(b, 0, 4) == 2
    assert _count(b, 2, 0) == 1
    assert _count(b, 4, 6) == 1
    assert sum(map(sum, b.counts)) == 4


@pytest.mark.parametrize(
    ("deg", "idx"),
    [(0, 0), (360, 0), (11.25, 0), (11.26, 1), (33.75, 1), (348.75, 15), (348.76, 0),
     (359.99, 0), (180, 8), (270, 12)],
)  # fmt: skip
def test_direction_boundaries(deg, idx):
    assert direction_index(deg) == idx


def test_wrap_and_negative_and_huge():
    assert direction_index(-90) == 12
    assert direction_index(720 + 90) == 4
    assert 0 <= direction_index(1e300) < DIRECTIONS
    b = _bins([(-90, 6), (450, 6)])
    assert _count(b, 12, 4) == 1 and _count(b, 4, 4) == 1


def test_letters_case_and_skipped():
    pairs = [(name, 6) for name in COMPASS] + [("calm", 6), ("VRB", 6), ("xyz", 6), ("w", 6)]
    b = _bins(pairs)
    assert b.total == 17
    assert all(_count(b, i, 4) == (2 if i == 12 else 1) for i in range(DIRECTIONS))


def test_numeric_string_direction():
    assert _count(_bins([("90.0", 6)]), 4, 4) == 1


def test_compensation_wraps():
    b = _bins([(350, 6), (10, 6)], comp=20)
    assert _count(b, 0, 4) == 1  # 370 -> 10
    assert _count(b, 1, 4) == 1  # 30
    assert _count(_bins([(10, 6)], comp=-30), 15, 4) == 1  # -20 -> 340
    assert _count(_bins([(10, 6)], comp=math.nan), 0, 4) == 1


def test_gaps_not_counted():
    d = [(1.0, 0), (2.0, None), (3.0, 90), (4.0, 90), (5.0, 90)]
    s = [(1.0, 6), (3.5, None), (4.5, 6)]
    b = bin_wind(d, s, "m/s")
    assert b is not None
    # t=1 counts; t=2 gap direction; t=3 speed 5 in force; t=4 speed gap; t=5 speed 5 again.
    assert b.total == 3
    assert _count(b, 0, 4) == 1 and _count(b, 4, 4) == 2


def test_no_speed_yet_is_not_counted():
    b = bin_wind([(1.0, 0)], [(2.0, 5)], "m/s")
    assert b is not None and b.total == 0


def test_speed_in_force_uses_latest_at_or_before():
    b = bin_wind([(10.0, 0)], [(1.0, 1), (10.0, 9), (11.0, 20)], "m/s")
    assert b is not None and _count(b, 0, 5) == 1


def test_unsorted_input_and_junk_times():
    b = bin_wind([(2.0, 0), (math.nan, 0), (1.0, 0)], [(2.0, 5), (1.0, 5), ("x", 5)], "m/s")  # type: ignore[list-item]
    assert b is not None and b.total == 2


MS_LIMITS = (0.5, 1.6, 3.4, 5.5, 8, 10.8, 13.9, 17.2, 20.8, 24.5, 28.5, 32.7)


@pytest.mark.parametrize(
    ("unit", "factor"),
    [("m/s", 1.0), ("km/h", 3.6), ("mph", 2.2369362920544), ("ft/s", 3.280839895),
     ("kn", 1.9438444924406), ("KN", 1.9438444924406), (" kph ", 3.6)],
)  # fmt: skip
def test_units_against_beaufort_limits(unit, factor):
    assert beaufort_class(0, unit) == 0
    for k, limit in enumerate(MS_LIMITS, start=1):
        assert beaufort_class(limit * factor * 1.001, unit) == k
        assert beaufort_class(limit * factor * 0.999, unit) == k - 1
    assert beaufort_class(1000 * factor, unit) == 12


def test_beaufort_unit_is_the_class():
    assert [beaufort_class(v, "Beaufort") for v in (0, 3, 3.4, 12, 15, -0.0)] == [
        0,
        3,
        3,
        12,
        12,
        0,
    ]
    assert beaufort_class(7, "bft") == 7


@pytest.mark.parametrize("unit", [None, "", "furlongs/fortnight", "m", 5, "ms"])
def test_unknown_unit_is_not_usable(unit):
    assert beaufort_class(5, unit) is None
    assert bin_wind([(1.0, 0)], [(1.0, 5)], unit) is None  # type: ignore[arg-type]


@pytest.mark.parametrize("speed", [None, math.nan, math.inf, -1, "fast", True, "unavailable"])
def test_bad_speed_not_counted(speed):
    assert beaufort_class(speed, "m/s") is None
    b = bin_wind([(1.0, 0)], [(1.0, speed)], "m/s")
    assert b is not None and b.total == 0


def test_empty_input():
    b = bin_wind([], [], "m/s")
    assert b == empty_bins() and b.total == 0 and b.calm == 0
    assert len(b.counts) == DIRECTIONS and len(b.counts[0]) == BEAUFORT_CLASSES


def test_calm_share():
    b = _bins([(0, 0.1), (90, 0.2), (180, 0.3), (270, 9)])
    assert b.calm == 3 and b.total == 4
    g = rose_geometry(b, BOX)
    assert g.calm_percent == 75.0
    assert len(g.segments) == 1  # calm is not a petal


def test_sample_bound():
    n = rose.MAX_ROSE_SAMPLES + 10
    d = [(float(i), 0) for i in range(n)]
    s = [(0.0, 5)]
    b = bin_wind(d, s, "m/s")
    assert b is not None and b.total == rose.MAX_ROSE_SAMPLES


# Geometry


def _outer(seg):
    return seg.radius + seg.width / 2


def _check(g, box):
    assert len(g.segments) <= MAX_SEGMENTS
    assert len(g.rings) <= MAX_RINGS
    nums = [g.cx, g.cy, g.radius, g.hole, g.calm_percent]
    for r in g.rings:
        nums += [r.radius, r.percent]
        assert r.radius <= g.radius + 1e-9
    for lab in g.labels:
        nums += [lab.x, lab.y]
        assert box.x <= lab.x <= box.x + box.width and box.y <= lab.y <= box.y + box.height
    for s in g.segments:
        nums += [s.cx, s.cy, s.radius, s.width, s.start, s.sweep]
        assert HEX.match(s.color)
        assert s.width > 0 and s.radius - s.width / 2 >= -1e-9
        assert _outer(s) <= g.radius + 1e-9
        assert s.cx - _outer(s) >= box.x - 1e-9 and s.cx + _outer(s) <= box.x + box.width + 1e-9
        assert s.cy - _outer(s) >= box.y - 1e-9 and s.cy + _outer(s) <= box.y + box.height + 1e-9
    assert all(math.isfinite(v) for v in nums)


@pytest.mark.parametrize(
    "box",
    [ChartBox(0, 0, 0, 0), ChartBox(0, 0, 0.5, 0.5), ChartBox(5, 5, 3, 3), ChartBox(0, 0, 40, 400),
     ChartBox(-50, -50, 1e9, 1e9), ChartBox(1e300, -1e300, 1e300, 1e300), ChartBox(0, 0, -5, 80),
     ChartBox(math.nan, 0, 100, 100), ChartBox(0, 0, math.inf, 100), ChartBox(0, 0, 100, math.nan),
     BOX, ChartBox(0.123, 0.456, 99.987, 123.321)],
)  # fmt: skip
def test_arcs_inside_any_box(box):
    b = _bins([(i * 22.5, v) for i in range(16) for v in (1, 4, 9, 15, 40)])
    _check(rose_geometry(b, box), ChartBox(*rose.sane_box(box)))


def test_empty_bins_make_nothing():
    assert rose_geometry(empty_bins(), BOX) == rose.RoseGeometry()
    g = rose_geometry(empty_bins(), BOX)
    assert not g.rings and not g.segments and not g.labels


def test_petal_length_proportional_to_share():
    # North: 3 calls at class 4; east: 1 call at class 4 (total 4 samples).
    b = _bins([(0, 6), (0, 6), (0, 6), (90, 6)])
    g = rose_geometry(b, BOX)
    north = [s for s in g.segments if math.isclose(s.start, -97.75)]
    east = [s for s in g.segments if math.isclose(s.start, -7.75)]
    assert len(north) == 1 and len(east) == 1
    len_n = north[0].width
    len_e = east[0].width
    assert len_n == pytest.approx(3 * len_e, abs=0.08)  # both ends on a 0.02 px grid
    assert north[0].radius - north[0].width / 2 == pytest.approx(g.hole, abs=0.03)


def test_stack_order_and_colours():
    b = _bins([(0, 2), (0, 6), (0, 25)])
    g = rose_geometry(b, BOX)
    assert [s.color for s in g.segments] == [
        beaufort_color(2),
        beaufort_color(4),
        beaufort_color(10),
    ]
    radii = [s.radius for s in g.segments]
    assert radii == sorted(radii)
    # each segment starts where the one below ends
    for lo, hi in zip(g.segments, g.segments[1:], strict=False):
        assert hi.radius - hi.width / 2 == pytest.approx(lo.radius + lo.width / 2, abs=0.03)


def test_ring_table():
    assert circle_percentages(0) == (4, 25)
    assert circle_percentages(5) == (5, 1)
    assert circle_percentages(12) == (6, 2)
    assert circle_percentages(30) == (6, 5)
    assert circle_percentages(31) == (5, 7)
    assert circle_percentages(100) == (5, 20)
    assert circle_percentages(250) == (5, 20)
    for peak in range(0, 101):
        n, per = circle_percentages(peak)
        assert 1 <= n <= MAX_RINGS and n * per >= peak


def test_rings_in_geometry():
    b = _bins([(0, 6), (0, 6), (90, 6), (180, 6)])  # peak 50 percent
    g = rose_geometry(b, BOX)
    assert [r.percent for r in g.rings] == [10.0, 20.0, 30.0, 40.0, 50.0]
    assert g.rings[-1].radius == pytest.approx(g.radius, abs=0.02)
    assert [r.radius for r in g.rings] == sorted(r.radius for r in g.rings)


def test_all_calm_has_rings_and_no_petals():
    g = rose_geometry(_bins([(0, 0.1)]), BOX)
    assert g.segments == () and len(g.rings) == 4 and g.calm_percent == 100.0


def test_labels_nesw():
    g = rose_geometry(_bins([(0, 6)]), BOX)
    assert [lab.text for lab in g.labels] == ["N", "E", "S", "W"]
    n, e, s, w = g.labels
    assert n.x == s.x == g.cx and e.y == w.y == g.cy
    assert n.y < g.cy < s.y and w.x < g.cx < e.x


def test_segment_bound_full_rose():
    speeds = (0.1, 1, 2, 4, 6, 9, 12, 15, 19, 22, 26, 30, 40)
    pairs = [(j * 22.5, ms) for j in range(16) for ms in speeds]
    g = rose_geometry(_bins(pairs), BOX)
    assert len(g.segments) == MAX_SEGMENTS
    assert len({(s.start, s.color) for s in g.segments}) == MAX_SEGMENTS


def test_colours_valid_hex_and_ends():
    colours = [beaufort_color(k) for k in range(-3, 20)]
    assert all(HEX.match(c) for c in colours)
    assert beaufort_color(0) == "#3333ff" and beaufort_color(12) == "#ff3333"
    assert beaufort_color(-5) == beaufort_color(0) and beaufort_color(99) == beaufort_color(12)


def test_huge_and_nan_speed_never_reach_a_coordinate():
    b = bin_wind(
        [(1.0, 0), (2.0, 90), (3.0, 180), (4.0, 270)],
        [(1.0, 1e300), (2.0, math.nan), (3.0, math.inf), (4.0, 1e308)],
        "km/h",
    )
    assert b is not None and b.total == 2
    assert _count(b, 0, 12) == 1 and _count(b, 12, 12) == 1
    _check(rose_geometry(b, BOX), BOX)


def test_huge_counts_in_bins_stay_finite():
    counts = tuple(tuple(10**30 if k == 12 else 0 for k in range(13)) for _ in range(16))
    g = rose_geometry(RoseBins(counts, 16 * 10**30, 0), BOX)
    _check(g, BOX)


def test_a_direction_and_compensation_that_overflow_together_are_not_counted():
    bins = bin_wind([(1.0, "1e308"), (2.0, "10")], [(0.0, "5")], "m/s", 1.7e308)
    assert bins is not None and bins.total == 1


def test_each_ring_has_its_percentage_to_the_south_east():
    g = rose_geometry(_bins([(0, 6), (0, 6), (90, 6), (180, 6)]), BOX)
    assert [lab.text for lab in g.ring_labels] == ["10%", "20%", "30%", "40%", "50%"]
    for lab, ring in zip(g.ring_labels, g.rings, strict=True):
        assert math.hypot(lab.x - g.cx, lab.y - g.cy) == pytest.approx(ring.radius, abs=0.02)
        assert lab.x > g.cx and lab.y > g.cy


@pytest.mark.parametrize("scale", ["windspeed_relative", "absolute", "percentage_relative", "x"])
@pytest.mark.parametrize("full", [True, False])
def test_a_speed_bar_fills_its_width_in_every_scale(scale, full):
    bins = _bins([(0, 0.1), (0, 6), (90, 6), (90, 12)])
    bar = rose.rose_bar(bins, "Wind", 10.0, 20.0, 340.0, full, scale)
    assert len(bar.cells) == (13 if full else 7)  # 12 m/s is class 6
    assert [c.label for c in bar.cells] == [str(k) for k in range(len(bar.cells))]
    at = 10.0
    for cell in bar.cells:
        assert cell.x == pytest.approx(at, abs=0.02) and cell.width > 0
        at = cell.x + cell.width
    assert at == pytest.approx(350.0, abs=0.05)


def test_speed_bar_percentages_and_an_empty_bar():
    bins = _bins([(0, 0.1), (0, 6), (90, 6), (90, 12)])
    bar = rose.rose_bar(bins, "", 0.0, 0.0, 340.0, False, "percentage_relative")
    assert [c.percent for c in bar.cells] == ["25%", "", "", "", "50%", "", "25%"]
    narrow = rose.rose_bar(bins, "", 0.0, 0.0, 340.0)
    assert narrow.cells[0].percent == ""  # class 0 is a few pixels wide by its range of speeds
    empty = rose.rose_bar(empty_bins(), "", 0.0, 0.0, 340.0, False)
    assert len(empty.cells) == 13 and not any(c.percent for c in empty.cells)


def test_the_text_on_a_class_colour_is_the_readable_one():
    assert rose.text_color_on(beaufort_color(0)) == "#ffffff"  # blue
    assert rose.text_color_on(beaufort_color(9)) == "#000000"  # yellow


@pytest.mark.parametrize("side", [120.0, 160.0, 200.0, 342.0])
def test_ring_labels_do_not_touch_and_the_outer_ring_has_one(side: float) -> None:
    samples = [(float(i), str((i * i * 7) % 360 if i % 3 else 300 + i % 40)) for i in range(300)]
    bins = bin_wind(samples, [(float(i), "5") for i in range(300)], "m/s")
    assert bins is not None
    g = rose_geometry(bins, ChartBox(0.0, 0.0, side, side))
    assert g.ring_labels[-1].text == f"{g.rings[-1].percent:g}%"
    ys = [label.y for label in g.ring_labels]
    assert all(b - a >= 10 for a, b in zip(ys, ys[1:], strict=False))


def test_a_narrow_bar_leaves_out_the_class_numbers_that_would_touch() -> None:
    bins = bin_wind([(0.0, "10")], [(0.0, "5")], "m/s")
    assert bins is not None
    narrow = rose_bar(bins, "Wind", 0.0, 0.0, 160.0)
    wide = rose_bar(bins, "Wind", 0.0, 0.0, 600.0)
    assert [c.label for c in wide.cells] == [str(k) for k in range(13)]
    shown = [(c.x + c.width / 2, len(c.label)) for c in narrow.cells if c.label]
    assert len(shown) < 13
    for (a, n), (b, m) in zip(shown, shown[1:], strict=False):
        assert b - a >= 6.4 * (n + m) / 2
