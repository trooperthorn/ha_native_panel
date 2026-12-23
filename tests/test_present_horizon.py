"""The horizon card's sun times, arc and view from `sun.sun` (M3.10, E11, C56)."""

import math
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hapanel.engine import clocktext
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.layout import content_height
from hapanel.engine.present.charts import ChartBox, Polyline, sane_box
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.sunarc import (
    ARC_POINTS,
    HORIZON_FRACTION,
    SunTimes,
    sun_arc,
    sun_times,
)
from hapanel.engine.present.views import (
    HORIZON_NOTE_NO_EVENT,
    HORIZON_NOTE_UNAVAILABLE,
    HorizonView,
    Rect,
    horizon_view,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import
from tzfile import chicago, kolkata

TOKENS = ThemeTokens()
RECT = Rect(0.0, 0.0, 400.0, 300.0)
HORIZON_PATH = "views[0].sections[0].cards[0]"
CHICAGO, KOLKATA = "America/Chicago", "Asia/Kolkata"
# Chicago, Sunday 2026-12-20: sunrise 7:25 AM CST (13:25Z), sunset 4:23 PM CST (22:23Z).
RISE = datetime(2026, 12, 21, 13, 25, tzinfo=UTC)
SET = datetime(2026, 12, 20, 22, 23, tzinfo=UTC)
NOON = datetime(2026, 12, 20, 18, 0, tzinfo=UTC)  # 12:00 CST


@pytest.fixture(autouse=True)
def _zones(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    def open_zone(key: str) -> Any:
        zones = {CHICAGO: chicago, KOLKATA: kolkata}
        if key not in zones:
            raise KeyError(key)
        return zones[key]()

    monkeypatch.setattr(clocktext, "_open_zone", open_zone)
    clocktext._zone.cache_clear()
    yield
    clocktext._zone.cache_clear()


def _iso(moment: datetime) -> str:
    return moment.isoformat()


def _sun(
    updated: datetime = NOON,
    rising: object = RISE,
    setting: object = SET,
    state: str = "above_horizon",
) -> EntityState:
    return EntityState(
        "sun.sun",
        state,
        {
            "next_rising": _iso(rising) if isinstance(rising, datetime) else rising,
            "next_setting": _iso(setting) if isinstance(setting, datetime) else setting,
            "elevation": 10.0,
        },
        last_updated=updated.timestamp(),
    )


def _node(**fields: Any) -> CardNode:
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [{"type": "custom:horizon-card", **fields}]}]}]}
    model, _digest = _import(raw, Registries(), {})
    return model.views[0].sections[0].cards[0]


def _view(
    state: EntityState | None,
    zone: str | None = CHICAGO,
    rect: Rect = RECT,
    **fields: Any,
) -> HorizonView:
    store = EntityStore()
    if state is not None:
        store._set(state)
    return horizon_view(_node(**fields), rect, True, store, TOKENS, zone)


def _flat(view: HorizonView) -> list[float]:
    lines = (view.horizon, *view.day, *view.night)
    return [c for line in lines for c in line.points]


def _pairs(line: Polyline) -> list[tuple[float, float]]:
    return list(zip(line.points[0::2], line.points[1::2], strict=True))


# --- goldens --------------------------------------------------------------------------------------


def test_day_golden() -> None:
    view = _view(_sun(NOON), title="Sun")
    assert view.type == "horizon" and not view.interactive and view.has_data and view.note == ""
    assert view.title == "Sun"
    assert (view.sunrise_text, view.sunset_text) == ("7:25 AM", "4:23 PM")
    assert view.next_text == "Sunset 4:23 PM"
    assert view.has_marker and len(view.day) == 1 and len(view.night) == 2  # the night wraps
    x, y, w, h = view.plot.x, view.plot.y, view.plot.width, view.plot.height
    # Noon on the 24 h wall clock is the middle of the box.
    assert view.marker_x == pytest.approx(x + w / 2, abs=0.01)
    assert y <= view.marker_y < y + h * HORIZON_FRACTION  # above the horizon line


def test_night_golden() -> None:
    night = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)  # 9:00 PM CST on the 20th
    view = _view(_sun(night, RISE, SET + timedelta(days=1), "below_horizon"))
    assert view.next_text == "Sunrise 7:25 AM"
    assert (view.sunrise_text, view.sunset_text) == ("7:25 AM", "4:23 PM")
    assert view.marker_y > view.plot.y + view.plot.height * HORIZON_FRACTION  # below the line


@pytest.mark.parametrize(
    ("updated", "setting", "rising", "expected"),
    [
        # a minute before sunset: sunset is next; a minute after: the next sunset is tomorrow
        (SET - timedelta(minutes=1), SET, RISE, "Sunset 4:23 PM"),
        (SET + timedelta(minutes=1), SET + timedelta(days=1), RISE, "Sunrise 7:25 AM"),
        # a minute before sunrise: sunrise is next; a minute after: sunset today is next
        (RISE - timedelta(minutes=1), SET + timedelta(days=1), RISE, "Sunrise 7:25 AM"),
        (RISE + timedelta(minutes=1), SET + timedelta(days=1), RISE + timedelta(days=1),
         "Sunset 4:23 PM"),
    ],
)
def test_next_event_either_side_of_each_event(
    updated: datetime, setting: datetime, rising: datetime, expected: str
) -> None:
    assert _view(_sun(updated, rising, setting)).next_text == expected


def test_the_marker_is_on_the_polyline_and_the_curve() -> None:
    for hour in (7, 9, 12, 15, 16, 18, 22, 3):
        updated = datetime(2026, 12, 20, tzinfo=UTC) + timedelta(hours=hour + 6)  # local `hour`
        rising = RISE - timedelta(days=1) if hour < 7 else RISE
        view = _view(_sun(updated, rising, SET if hour < 16 else SET + timedelta(days=1)))
        marker = (view.marker_x, view.marker_y)
        nearest = min(
            _distance(marker, a, b)
            for line in (*view.day, *view.night)
            for a, b in zip(_pairs(line), _pairs(line)[1:], strict=False)
        )
        assert nearest < 0.5, hour


def _distance(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = dx * dx + dy * dy
    along = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length if length else 0.0
    t = max(0.0, min(1.0, along))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def test_marker_height_follows_the_half_sine() -> None:
    view = _view(_sun(NOON))
    x, y, w, h = view.plot.x, view.plot.y, view.plot.width, view.plot.height
    hy = y + h * HORIZON_FRACTION
    day = (16 * 60 + 23 - (7 * 60 + 25)) / 1440
    phase = (12 * 60 - (7 * 60 + 25)) / 1440
    assert view.marker_y == pytest.approx(hy - (hy - y) * math.sin(math.pi * phase / day), abs=0.02)
    assert view.horizon.points == (x, round(hy, 2), x + w, round(hy, 2))


# --- zones and DST --------------------------------------------------------------------------------


def test_two_ha_zones_give_different_local_texts() -> None:
    chi = _view(_sun(NOON), CHICAGO)
    ind = _view(_sun(NOON), KOLKATA)
    assert (chi.sunrise_text, chi.sunset_text) == ("7:25 AM", "4:23 PM")
    assert (ind.sunrise_text, ind.sunset_text) == ("6:55 PM", "3:53 AM")  # 13:25Z, 22:23Z + 5:30
    assert chi.marker_x != ind.marker_x


def test_an_unknown_zone_reads_in_utc() -> None:
    for zone in (None, "", "Mars/Olympus", "../etc/passwd"):
        view = _view(_sun(NOON), zone)
        assert (view.sunrise_text, view.sunset_text) == ("1:25 PM", "10:23 PM"), zone


def test_a_dst_day_keeps_the_wall_clock() -> None:
    # Sunday 2027-03-14: 2 AM CST jumps to 3 AM CDT. Sunrise 6:40 AM CDT, sunset 6:50 PM CDT.
    rising = datetime(2027, 3, 15, 11, 40, tzinfo=UTC)
    setting = datetime(2027, 3, 14, 23, 50, tzinfo=UTC)

    def at(hour_utc: int, minute: int) -> HorizonView:
        updated = datetime(2027, 3, 14, hour_utc, minute, tzinfo=UTC)
        next_rising = rising - timedelta(days=1) if hour_utc < 11 else rising
        return _view(_sun(updated, next_rising, setting))

    before, after, later = at(7, 30), at(8, 30), at(15, 0)  # 1:30 CST, 3:30 CDT, 10:00 CDT
    assert (later.sunrise_text, later.sunset_text) == ("6:40 AM", "6:50 PM")
    x, w = later.plot.x, later.plot.width
    assert before.marker_x == pytest.approx(x + w * 90 / 1440, abs=0.01)
    assert after.marker_x == pytest.approx(x + w * 210 / 1440, abs=0.01)
    assert later.marker_x == pytest.approx(x + w * 600 / 1440, abs=0.01)
    assert before.marker_x < after.marker_x < later.marker_x


# --- polar and bad data ---------------------------------------------------------------------------


def test_a_polar_day_has_no_time_and_no_marker() -> None:
    far = NOON + timedelta(days=40)
    view = _view(_sun(NOON, far, far + timedelta(hours=1)))
    assert view.has_data and view.note == HORIZON_NOTE_NO_EVENT
    assert (view.sunrise_text, view.sunset_text, view.next_text) == ("", "", "")
    assert not view.has_marker and view.day == () and view.night == ()


def test_an_event_just_past_a_day_is_not_drawn_and_one_inside_is() -> None:
    inside = _view(_sun(NOON, NOON + timedelta(hours=25), SET))
    assert inside.sunrise_text != "" and inside.has_marker
    outside = _view(_sun(NOON, NOON + timedelta(hours=27), SET))
    assert outside.sunrise_text == "" and outside.sunset_text == "4:23 PM"
    assert outside.next_text == "Sunset 4:23 PM" and not outside.has_marker
    assert outside.day == () and outside.note == ""


def test_a_null_event_is_the_polar_case_not_an_error() -> None:
    view = _view(_sun(NOON, None, SET))
    assert view.has_data and view.sunrise_text == "" and view.next_text == "Sunset 4:23 PM"
    assert not view.has_marker


@pytest.mark.parametrize(
    "bad",
    [
        "2026-12-21T13:25:00",  # naive
        "garbage",
        "",
        12345,
        ["2026-12-21T13:25:00+00:00"],
        "0001-01-01T00:00:00+23:59",  # out of range once read in UTC
        "9999-12-31T23:59:59-23:59",
        "2026-12-21T13:25:00+00:00" + "0" * 100,  # too long
    ],
)
def test_a_malformed_event_timestamp_is_not_available(bad: object) -> None:
    for state in (_sun(NOON, bad, SET), _sun(NOON, RISE, bad)):
        view = _view(state)
        assert not view.has_data and view.note == HORIZON_NOTE_UNAVAILABLE
        assert view.next_text == "" and not view.has_marker and view.day == ()


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, 1e30, -1e30, "x", None, True])
def test_an_unusable_last_updated_is_not_available(bad: Any) -> None:
    state = _sun()
    broken = EntityState("sun.sun", state.state, state.attributes)
    object.__setattr__(broken, "last_updated", bad)
    assert not _view(broken).has_data


def test_a_far_future_last_updated_does_not_raise() -> None:
    state = EntityState("sun.sun", "above_horizon", _sun().attributes, last_updated=2.5e11)
    result = sun_times(state, None)  # a result or None, never an exception
    assert result is None or result.updated.year > 8000


@pytest.mark.parametrize("state", ["unavailable", "unknown", ""])
def test_an_unavailable_sun_is_not_available(state: str) -> None:
    view = _view(_sun(state=state))
    assert not view.has_data and view.note == HORIZON_NOTE_UNAVAILABLE
    assert (view.sunrise_text, view.sunset_text) == ("", "")
    assert view.horizon.points == () and not view.has_marker


def test_a_missing_sun_or_missing_attributes_is_not_available() -> None:
    assert _view(None).note == HORIZON_NOTE_UNAVAILABLE
    for attrs in ({}, {"next_rising": _iso(RISE)}, {"next_setting": _iso(SET)}):
        state = EntityState("sun.sun", "above_horizon", attrs, last_updated=NOON.timestamp())
        assert _view(state).note == HORIZON_NOTE_UNAVAILABLE


def test_the_notes_are_fixed_words() -> None:
    notes = {
        _view(None).note,
        _view(_sun(NOON, "<b>x</b>", SET)).note,
        _view(_sun(NOON, NOON + timedelta(days=9), NOON + timedelta(days=9))).note,
        _view(_sun()).note,
    }
    assert notes == {HORIZON_NOTE_UNAVAILABLE, HORIZON_NOTE_NO_EVENT, ""}


# --- geometry -------------------------------------------------------------------------------------


def _times(rise_hour: float, set_hour: float, now_hour: float) -> SunTimes:
    base = datetime(2026, 6, 21, tzinfo=UTC)

    def at(hour: float) -> datetime:
        return base + timedelta(hours=hour)

    return SunTimes(at(now_hour), at(rise_hour), at(set_hour))


def _check_inside(arc: Any, box: ChartBox) -> None:
    sx, sy, width, height = sane_box(box)
    ex, ey = sx + width, sy + height
    for line in (arc.horizon, *arc.day, *arc.night):
        for x, y in _pairs(line):
            assert math.isfinite(x) and math.isfinite(y)
            assert sx - 1e-9 <= x <= ex + 1e-9 and sy - 1e-9 <= y <= ey + 1e-9
    if arc.marker is not None:
        assert sx <= arc.marker[0] <= ex and sy <= arc.marker[1] <= ey
    assert sum(len(p.points) // 2 for p in (*arc.day, *arc.night)) <= ARC_POINTS


@pytest.mark.parametrize(
    "box",
    [
        ChartBox(0, 0, 0, 0),
        ChartBox(16, 16, 0.004, 0.004),
        ChartBox(16, 16, 1, 1),
        ChartBox(0, 0, 368, 0),
        ChartBox(0, 0, 0, 120),
        ChartBox(-50, -50, 100, 100),
        ChartBox(math.nan, math.inf, -math.inf, math.nan),
        ChartBox(1e12, -1e12, 1e12, 1e12),
        ChartBox(16.123456, 16.987654, 367.777, 93.3333),
    ],
)
def test_every_point_is_inside_a_degenerate_box(box: ChartBox) -> None:
    for times in (_times(7.4, 16.4, 12), _times(23.0, 1.0, 0.5), _times(0.0, 23.99, 3),
                  _times(5, 5, 5), _times(0.001, 0.002, 23.999)):
        _check_inside(sun_arc(times, box), box)


def test_the_point_budget_holds_for_every_rise_and_set() -> None:
    box = ChartBox(16, 16, 368, 120)
    for rise in range(0, 24):
        for set_ in range(0, 24):
            arc = sun_arc(_times(rise + 0.3, set_ + 0.7, 11.5), box)
            _check_inside(arc, box)
            assert arc.day and arc.night


def test_a_day_that_wraps_past_midnight_is_two_pieces_that_meet_at_the_edges() -> None:
    box = ChartBox(10, 20, 300, 100)
    arc = sun_arc(_times(23.0, 1.0, 0.5), box)  # up from 23:00 to 01:00
    assert len(arc.day) == 2 and len(arc.night) == 1
    left, right = arc.day
    assert _pairs(left)[-1][0] == 310.0 and _pairs(right)[0][0] == 10.0
    assert _pairs(left)[-1][1] == _pairs(right)[0][1]
    assert arc.marker is not None
    nearest = min(
        _distance(arc.marker, a, b)
        for line in arc.day for a, b in zip(_pairs(line), _pairs(line)[1:], strict=False)
    )
    assert nearest < 0.5


def test_a_missing_event_draws_only_the_horizon_line() -> None:
    box = ChartBox(0, 0, 100, 50)
    arc = sun_arc(SunTimes(NOON, None, SET), box)
    assert arc.day == () and arc.night == () and arc.marker is None
    assert len(arc.horizon.points) == 4


def test_every_coordinate_of_the_view_is_finite_and_inside_the_card() -> None:
    for rect in (RECT, Rect(0.0, 0.0, 30.0, 30.0), Rect(0.0, 0.0, 0.0, 0.0),
                 Rect(0.0, 0.0, math.nan, math.inf)):
        view = _view(_sun(NOON), rect=rect, title="T")
        assert all(math.isfinite(c) for c in _flat(view))
        px, py = view.plot.x, view.plot.y
        pw, ph = view.plot.width, view.plot.height
        coords = _flat(view)
        assert all(px <= x <= px + pw for x in coords[0::2])
        assert all(py <= y <= py + ph for y in coords[1::2])


# --- the view does not depend on the clock --------------------------------------------------------


def test_the_view_is_the_same_for_any_injected_now() -> None:
    def build(now: datetime) -> HorizonView:
        store = EntityStore()
        store._set(_sun(NOON))
        updates: list[PresenterUpdate] = []
        model = _model()
        presenter = Presenter(
            store, Registries(), TOKENS, 1000.0, updates.append, now=lambda: now, time_zone=CHICAGO
        )
        presenter.on_model(*model)
        snap = presenter.snapshot()
        assert snap is not None
        (view,) = [v for v in snap.views if isinstance(v, HorizonView)]
        return view

    assert build(datetime(2026, 12, 20, 13, 5, tzinfo=UTC)) == build(
        datetime(2031, 7, 9, 2, 40, tzinfo=UTC)
    )


# --- the presenter --------------------------------------------------------------------------------


def _model() -> Any:
    cards = [
        {"type": "custom:horizon-card", "title": "Sun", "grid_options": {"rows": 3}},
        {"type": "tile", "entity": "light.a"},
    ]
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": cards}]}]}
    return _import(raw, Registries(), {})


class _Rig:
    def __init__(self, zone: str | None = CHICAGO, sun: EntityState | None = None) -> None:
        self.updates: list[PresenterUpdate] = []
        self.store = EntityStore()
        self.store._set(EntityState("light.a", "on", {}))
        if sun is not None:
            self.store._set(sun)
        self.presenter = Presenter(
            self.store, Registries(), TOKENS, 1000.0, self.updates.append, time_zone=zone
        )
        self.presenter.on_model(*_model())
        self.updates.clear()

    def push(self, state: EntityState) -> list[str]:
        self.store._set(state)
        self.presenter.on_changes([Change(state.entity_id, ChangeKind.CHANGED)])
        paths = [d.path for u in self.updates for d in u.deltas]
        self.updates.clear()
        return paths

    def view(self) -> HorizonView:
        snap = self.presenter.snapshot()
        assert snap is not None
        (view,) = [v for v in snap.views if isinstance(v, HorizonView)]
        return view


def test_a_horizon_card_is_drawn_not_a_placeholder() -> None:
    rig = _Rig()
    snap = rig.presenter.snapshot()
    assert snap is not None and snap.tree is not None
    assert snap.tree.types[0] == "horizon"
    assert rig.view().note == HORIZON_NOTE_UNAVAILABLE


def test_a_sun_change_updates_only_the_horizon_card() -> None:
    rig = _Rig()
    assert rig.push(_sun(NOON)) == [HORIZON_PATH]
    view = rig.view()
    assert view.has_data and view.next_text == "Sunset 4:23 PM"
    later = _sun(NOON + timedelta(minutes=10))
    assert rig.push(later) == [HORIZON_PATH]  # the marker moved


def test_a_repeat_of_the_same_state_sends_nothing() -> None:
    rig = _Rig()
    rig.push(_sun(NOON))
    assert rig.push(_sun(NOON)) == []
    assert rig.updates == []


def test_an_unrelated_entity_change_does_not_touch_the_horizon() -> None:
    rig = _Rig(sun=_sun(NOON))
    rig.presenter.on_model(*_model())
    rig.updates.clear()
    paths = rig.push(EntityState("light.a", "off", {}))
    assert HORIZON_PATH not in paths


def test_a_rebuilt_presenter_shows_the_stored_sun() -> None:
    rig = _Rig(sun=_sun(NOON))
    assert rig.view().has_data and rig.view().sunrise_text == "7:25 AM"


def test_a_new_ha_zone_rebuilds_the_horizon_and_the_same_zone_does_not() -> None:
    rig = _Rig(zone=None, sun=_sun(NOON))
    assert rig.view().sunrise_text == "1:25 PM"  # UTC until the zone is known
    rig.presenter.set_time_zone(CHICAGO)
    assert [d.path for u in rig.updates for d in u.deltas] == [HORIZON_PATH]
    assert rig.view().sunrise_text == "7:25 AM"
    rig.updates.clear()
    rig.presenter.set_time_zone(CHICAGO)
    assert rig.updates == []


def test_a_horizon_card_ignores_a_measured_height_when_rows_are_auto() -> None:
    node = _node(grid_options={"rows": "auto"})
    assert content_height(node, 320.0, 999.0) == content_height(node, 320.0) < 300


def test_a_stale_event_is_not_available_rather_than_a_polar_day() -> None:
    old = NOON - timedelta(hours=3)
    for state in (_sun(NOON, old, old), _sun(NOON, RISE, old)):
        view = _view(state)
        assert not view.has_data and view.note == HORIZON_NOTE_UNAVAILABLE


def test_a_raise_while_the_zone_changes_keeps_the_old_zone_so_it_is_tried_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rig = _Rig(zone=None, sun=_sun(NOON))

    def boom(*_args: Any) -> None:
        raise RuntimeError("x")

    with monkeypatch.context() as patch:
        patch.setattr(rig.presenter, "_refresh", boom)
        with pytest.raises(RuntimeError):
            rig.presenter.set_time_zone(CHICAGO)
    rig.presenter.set_time_zone(CHICAGO)
    assert rig.view().sunrise_text == "7:25 AM"
