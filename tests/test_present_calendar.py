"""The calendar seven-day list card's view from the calendar snapshot (M3.9, E19)."""

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hapanel.engine import clocktext
from hapanel.engine.ha.calendar import (
    MAX_CALENDARS,
    MAX_LOCATION,
    MAX_SUMMARY,
    CalendarEvent,
    CalendarSnapshot,
    parse_events,
    week_window,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.present import presenter as presenter_module
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    CALENDAR_CUT,
    CALENDAR_EMPTY,
    CALENDAR_ERROR,
    GRAPH_PALETTE,
    MAX_CALENDAR_ROWS,
    CalendarRow,
    CalendarView,
    Rect,
    calendar_view,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import
from tzfile import chicago

TOKENS = ThemeTokens()
RECT = Rect(0.0, 0.0, 800.0, 400.0)
ZONE = "America/Chicago"
# The week of Sunday 2027-03-14 (US daylight time starts at 2 AM that day): 167 hours long.
WINDOW = (datetime(2027, 3, 14, 6, tzinfo=UTC), datetime(2027, 3, 21, 5, tzinfo=UTC))
CALENDAR_PATH = "views[0].sections[0].cards[0]"
HOME, WORK, OTHER = "calendar.home", "calendar.work", "calendar.other"


@pytest.fixture(autouse=True)
def _zones(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    def open_zone(key: str) -> Any:
        if key != ZONE:
            raise KeyError(key)
        return chicago()

    monkeypatch.setattr(clocktext, "_open_zone", open_zone)
    clocktext._zone.cache_clear()
    yield
    clocktext._zone.cache_clear()


def _node(**fields: Any) -> CardNode:
    card = {"type": "calendar", "entities": [HOME, WORK], **fields}
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [card]}]}]}
    model, _digest = _import(raw, Registries(), {})
    return model.views[0].sections[0].cards[0]


def _timed(summary: str, start: str, end: str, location: str = "") -> CalendarEvent:
    return CalendarEvent("", start, end, False, summary, location)


def _all_day(summary: str, start: str, end: str) -> CalendarEvent:
    return CalendarEvent("", start, end, True, summary, "")


def _snap(
    home: tuple[CalendarEvent, ...] = (),
    work: tuple[CalendarEvent, ...] = (),
    other: tuple[CalendarEvent, ...] = (),
    errors: tuple[str, ...] = (),
) -> CalendarSnapshot:
    return CalendarSnapshot(
        WINDOW, ((HOME, home), (WORK, work), (OTHER, other)), errors
    )


def _view(snapshot: CalendarSnapshot | None, **fields: Any) -> CalendarView:
    return calendar_view(_node(**fields), RECT, True, TOKENS, snapshot, ZONE)


def _day(text: str) -> CalendarRow:
    weekday, _, date_part = text.partition(", ")
    return CalendarRow("day", weekday, date_part, "", "")


C0, C1 = GRAPH_PALETTE[0], GRAPH_PALETTE[1]

WEEK = _snap(
    home=(
        _timed("Late show", "2027-03-15T22:00:00-05:00", "2027-03-16T01:30:00-05:00"),
        _timed("Standup", "2027-03-15T09:00:00-05:00", "2027-03-15T09:30:00-05:00"),
        _all_day("Holiday", "2027-03-15", "2027-03-16"),
        _all_day("Conference", "2027-03-17", "2027-03-20"),
    ),
    work=(
        _timed("Retreat", "2027-03-16T20:00:00-05:00", "2027-03-18T10:00:00-05:00"),
        _timed("Overnight", "2027-03-13T23:00:00-06:00", "2027-03-14T03:30:00-05:00", "Lab"),
    ),
    other=(_all_day("Not on the card", "2027-03-15", "2027-03-16"),),
)


def test_the_window_is_the_local_dst_week() -> None:
    assert week_window(datetime(2027, 3, 14, 12, tzinfo=UTC), ZONE) == WINDOW
    assert WINDOW[1] - WINDOW[0] == timedelta(hours=167)


# --- goldens --------------------------------------------------------------------------------------


def test_a_dst_week_golden() -> None:
    view = _view(WEEK, title="Week")
    assert view.title == "Week" and view.type == "calendar"
    assert view.error == "" and view.empty_text == "" and view.has_data
    assert view.rows == (
        _day("Sunday, March 14"),
        CalendarRow("event", "Overnight", "Until 3:30 AM", "Lab", C1),
        _day("Monday, March 15"),
        CalendarRow("event", "Holiday", "All day", "", C0),
        CalendarRow("event", "Standup", "9:00 AM - 9:30 AM", "", C0),
        CalendarRow("event", "Late show", "10:00 PM", "", C0),
        _day("Tuesday, March 16"),
        CalendarRow("event", "Late show", "Until 1:30 AM", "", C0),
        CalendarRow("event", "Retreat", "8:00 PM", "", C1),
        _day("Wednesday, March 17"),
        CalendarRow("event", "Conference", "All day", "", C0),
        CalendarRow("event", "Retreat", "All day", "", C1),
        _day("Thursday, March 18"),
        CalendarRow("event", "Conference", "All day", "", C0),
        CalendarRow("event", "Retreat", "Until 10:00 AM", "", C1),
        _day("Friday, March 19"),
        CalendarRow("event", "Conference", "All day", "", C0),
    )


def test_a_timed_event_ending_at_local_midnight_does_not_cover_the_next_day() -> None:
    view = _view(_snap(home=(
        _timed("Dinner", "2027-03-15T20:00:00-05:00", "2027-03-16T00:00:00-05:00"),
    )))
    assert view.rows == (
        _day("Monday, March 15"),
        CalendarRow("event", "Dinner", "8:00 PM - 12:00 AM", "", C0),
    )


def test_events_outside_the_window_are_clipped_to_it() -> None:
    view = _view(_snap(home=(
        _all_day("Long", "2027-03-01", "2027-04-01"),
        _all_day("Before", "2027-03-01", "2027-03-14"),
        _all_day("After", "2027-03-21", "2027-03-22"),
    )))
    days = [f"{r.text}, {r.time_text}" for r in view.rows if r.kind == "day"]
    assert days[0] == "Sunday, March 14" and days[-1] == "Saturday, March 20"
    assert len(days) == 7
    assert {r.text for r in view.rows if r.kind == "event"} == {"Long"}


def test_the_order_is_all_day_then_start_then_summary() -> None:
    view = _view(_snap(home=(
        _timed("b", "2027-03-15T10:00:00-05:00", "2027-03-15T11:00:00-05:00"),
        _timed("a", "2027-03-15T10:00:00-05:00", "2027-03-15T11:00:00-05:00"),
        _timed("early", "2027-03-15T08:00:00-05:00", "2027-03-15T08:30:00-05:00"),
        _all_day("z", "2027-03-15", "2027-03-16"),
        _all_day("y", "2027-03-15", "2027-03-16"),
    )))
    assert [r.text for r in view.rows if r.kind == "event"] == ["y", "z", "early", "a", "b"]


def test_times_are_twelve_hour_in_the_local_zone() -> None:
    view = _view(_snap(home=(
        _timed("Noon", "2027-03-15T17:00:00+00:00", "2027-03-15T17:05:00+00:00"),
        _timed("Midnight", "2027-03-15T05:05:00+00:00", "2027-03-15T06:00:00+00:00"),
    )))
    # 17:00 UTC is 12:00 PM CDT; 05:05 UTC is 12:05 AM CDT (daylight time began on Mar 14).
    assert [r.time_text for r in view.rows if r.kind == "event"] == [
        "12:05 AM - 1:00 AM", "12:00 PM - 12:05 PM"]


def _view_at(now: datetime, snapshot: CalendarSnapshot) -> CalendarView:
    return calendar_view(_node(), RECT, True, TOKENS, snapshot, ZONE, now)


def test_no_day_before_today_is_listed() -> None:
    now = datetime(2027, 3, 17, 17, tzinfo=UTC)  # Wednesday noon CDT
    view = _view_at(now, _snap(home=(
        _all_day("Gone", "2027-03-14", "2027-03-15"),
        _all_day("Yesterday", "2027-03-16", "2027-03-17"),
        _all_day("Running", "2027-03-15", "2027-03-18"),
        _all_day("Now", "2027-03-17", "2027-03-18"),
        _all_day("Last", "2027-03-20", "2027-03-21"),
    )))
    assert view.rows == (
        CalendarRow("day", "Today", "March 17", "", "", "today"),
        CalendarRow("event", "Running", "All day", "", C0, "today"),
        CalendarRow("event", "Now", "All day", "", C0, "today"),
        _day("Saturday, March 20"),
        CalendarRow("event", "Last", "All day", "", C0),
    )


def test_a_snapshot_wholly_before_today_lists_nothing_and_claims_nothing() -> None:
    now = datetime(2027, 3, 21, 17, tzinfo=UTC)  # the day after the window
    for events in ((), (_all_day("Gone", "2027-03-20", "2027-03-21"),)):
        view = _view_at(now, _snap(home=events))
        assert view.rows == () and view.error == "" and view.empty_text == ""


# --- bounds and text ------------------------------------------------------------------------------


def test_the_row_bound_truncates_and_never_ends_on_a_heading() -> None:
    many = tuple(
        _timed(f"e{i:03d}", "2027-03-15T10:00:00-05:00", "2027-03-15T11:00:00-05:00")
        for i in range(100)
    )
    view = _view(_snap(home=many))
    assert len(view.rows) == MAX_CALENDAR_ROWS and view.error == CALENDAR_CUT
    assert view.rows[0] == _day("Monday, March 15")
    assert [r.text for r in view.rows[1:]] == [f"e{i:03d}" for i in range(MAX_CALENDAR_ROWS - 1)]
    # A later day that would only fit its heading is left out entirely.
    nearly = tuple(
        _timed(f"e{i:03d}", "2027-03-15T10:00:00-05:00", "2027-03-15T11:00:00-05:00")
        for i in range(MAX_CALENDAR_ROWS - 1)
    ) + (_timed("late", "2027-03-16T10:00:00-05:00", "2027-03-16T11:00:00-05:00"),)
    view = _view(_snap(home=nearly))
    assert len(view.rows) == MAX_CALENDAR_ROWS and view.error == CALENDAR_CUT
    assert view.rows[-1].kind == "event" and view.rows[-1].text == f"e{MAX_CALENDAR_ROWS - 2:03d}"


def test_text_is_cleaned_again_and_capped() -> None:
    long_summary = "s" * 500
    event = _timed(
        long_summary, "2027-03-15T10:00:00-05:00", "2027-03-15T11:00:00-05:00", "l" * 500
    )
    event2 = _timed(
        "a\x00b\nc\u202ed", "2027-03-15T12:00:00-05:00", "2027-03-15T13:00:00-05:00"
    )
    view = _view(_snap(home=(event, event2)), title="t\x07" + "T" * 500)
    first, second = view.rows[1], view.rows[2]
    assert len(first.text) == MAX_SUMMARY and first.text.endswith("...")
    assert len(first.location) == MAX_LOCATION and first.location.endswith("...")
    assert all(ch.isprintable() for ch in second.text) and second.text.startswith("a b c")
    assert all(ch.isprintable() for ch in view.title) and len(view.title) <= 128


def test_an_empty_summary_gets_a_fixed_word() -> None:
    view = _view(_snap(home=(_all_day("  ", "2027-03-15", "2027-03-16"),)))
    assert view.rows[1].text == "No title"


@pytest.mark.parametrize("summary", [
    "<b>bold</b>", "[x](http://evil.example/p.png)", "![i](http://evil.example/i.png)",
    "<img src=http://evil.example/i.png>", "**not bold**", "&amp; {{ states('x') }}",
])
def test_hostile_summaries_are_shown_literally(summary: str) -> None:
    view = _view(_snap(home=(
        _timed(summary, "2027-03-15T10:00:00-05:00", "2027-03-15T11:00:00-05:00", summary),
    )))
    assert view.rows[1].text == summary and view.rows[1].location == summary


# --- errors and selection -------------------------------------------------------------------------


def test_the_error_is_a_fixed_line_when_a_calendar_of_the_card_failed() -> None:
    view = _view(_snap(home=WEEK.events[0][1], errors=(WORK,)))
    assert view.error == CALENDAR_ERROR == "Calendar not available"
    assert view.has_data and view.empty_text == ""  # the other calendar still shows


def test_the_error_names_no_text_from_home_assistant(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    view = _view(_snap(errors=(HOME,)))
    assert view.error == CALENDAR_ERROR and view.rows == () and view.empty_text == ""
    assert HOME not in repr(view) and caplog.records == []


def test_an_error_of_a_calendar_not_on_the_card_is_not_shown() -> None:
    view = _view(_snap(errors=(OTHER,)))
    assert view.error == "" and view.empty_text == CALENDAR_EMPTY == "No events"


def test_events_of_calendars_not_on_the_card_are_excluded() -> None:
    view = _view(WEEK, entities=[{"entity": WORK}])
    texts = {r.text for r in view.rows if r.kind == "event"}
    assert texts == {"Overnight", "Retreat"}
    assert {r.color for r in view.rows if r.kind == "event"} == {C0}  # index on the card
    assert "Not on the card" not in texts


def test_the_colour_follows_the_calendar_index_on_the_card() -> None:
    view = _view(WEEK, entities=[WORK, HOME], color="#ff0000")
    by_text = {r.text: r.color for r in view.rows if r.kind == "event"}
    assert by_text["Retreat"] == C0 and by_text["Standup"] == C1


def test_no_snapshot_is_no_data_and_no_empty_line() -> None:
    view = _view(None)
    assert view.rows == () and not view.has_data
    assert view.error == "" and view.empty_text == ""


def test_an_empty_week_says_no_events() -> None:
    view = _view(_snap())
    assert view.rows == () and not view.has_data and view.empty_text == "No events"


def test_a_malformed_event_time_is_skipped() -> None:
    view = _view(_snap(home=(
        _timed("bad", "2027-13-45T10:00:00-05:00", "2027-13-45T11:00:00-05:00"),
        _all_day("worse", "2027-99-99", "2027-99-99"),
        _all_day("good", "2027-03-15", "2027-03-16"),
    )))
    assert [r.text for r in view.rows if r.kind == "event"] == ["good"]


def test_extreme_dates_that_parse_events_accepts_are_skipped() -> None:
    raw = {"events": [
        {"summary": "far", "start": "2027-03-18T10:00:00-05:00",
         "end": "9999-12-31T23:59:59-06:00"},
        {"summary": "old", "start": "0001-01-01", "end": "0001-01-01"},
        {"summary": "ok", "start": "2027-03-15", "end": "2027-03-16"},
    ]}
    events = parse_events(raw, HOME)
    assert events is not None
    view = _view(_snap(home=events))
    assert [r.text for r in view.rows if r.kind == "event"] == ["ok"]


def test_empty_is_not_claimed_when_unknown() -> None:
    cut = CalendarSnapshot(WINDOW, ((HOME, ()), (WORK, ())), (), True)
    assert _view(cut).empty_text == "" and _view(cut).error == CALENDAR_CUT
    pending = CalendarSnapshot(WINDOW, ((HOME, ()),), (), False)
    assert _view(pending).empty_text == ""


def test_a_dropped_event_or_calendar_is_said_and_never_reads_as_no_events() -> None:
    far = _timed("far", "2027-03-18T10:00:00-05:00", "9999-12-31T23:59:59-06:00")
    view = _view(_snap(home=(far,)))
    assert view.rows == () and view.empty_text == ""
    assert view.error == CALENDAR_CUT == "Some events may be missing"
    ids = [f"calendar.c{i}" for i in range(MAX_CALENDARS + 1)]
    answered = CalendarSnapshot(WINDOW, tuple((c, ()) for c in ids[:MAX_CALENDARS]), ())
    assert _view(answered, entities=ids).error == CALENDAR_CUT
    whole = _view(answered, entities=ids[:MAX_CALENDARS])
    assert whole.error == "" and whole.empty_text == CALENDAR_EMPTY


def test_an_all_day_event_precedes_a_continuing_timed_event() -> None:
    view = _view(_snap(
        home=(_all_day("Holiday", "2027-03-18", "2027-03-19"),),
        work=(_timed("Trip", "2027-03-16T20:00:00-05:00", "2027-03-18T10:00:00-05:00"),),
    ))
    thursday = view.rows[view.rows.index(_day("Thursday, March 18")) + 1:]
    assert [r.text for r in thursday] == ["Holiday", "Trip"]


# --- the presenter --------------------------------------------------------------------------------


class _Rig:
    def __init__(self) -> None:
        self.updates: list[PresenterUpdate] = []
        self.store = EntityStore()
        self.store._set(EntityState("sensor.a", "1", {"friendly_name": "Alpha"}))
        cards = [
            {"type": "calendar", "entities": [HOME, WORK]},
            {"type": "energy-usage-graph"},
            {"type": "tile", "entity": "sensor.a"},
        ]
        raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
            {"type": "grid", "cards": cards}]}]}
        model, digest = _import(raw, Registries(), {})
        self.presenter = Presenter(
            self.store, Registries(), TOKENS, 1000.0, self.updates.append, time_zone=ZONE
        )
        self.presenter.on_model(model, digest)
        self.updates.clear()

    def paths(self) -> list[str]:
        out = [d.path for u in self.updates for d in u.deltas]
        self.updates.clear()
        return out


def test_a_calendar_card_is_drawn_not_a_placeholder() -> None:
    rig = _Rig()
    snap = rig.presenter.snapshot()
    assert snap is not None and snap.tree is not None
    assert snap.tree.types[0] == "calendar"
    view = snap.views[0]
    assert isinstance(view, CalendarView) and not view.has_data and view.interactive is False


def test_set_calendar_touches_only_calendar_paths() -> None:
    rig = _Rig()
    assert rig.presenter.set_calendar(WEEK) is True
    assert rig.paths() == [CALENDAR_PATH]
    snap = rig.presenter.snapshot()
    assert snap is not None
    assert isinstance(snap.views[0], CalendarView) and snap.views[0].has_data


def test_set_calendar_rebuilds_only_calendar_cards(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig()
    built: list[str] = []
    for name in ("calendar_view", "energy_view", "tile_view"):
        real = getattr(presenter_module, name)

        def spy(*args: Any, _real: Any = real, _name: str = name) -> Any:
            built.append(_name)
            return _real(*args)

        monkeypatch.setattr(presenter_module, name, spy)
    rig.presenter.set_calendar(WEEK)
    assert built == ["calendar_view"]


def test_the_same_snapshot_twice_emits_nothing() -> None:
    rig = _Rig()
    rig.presenter.set_calendar(WEEK)
    rig.updates.clear()
    same = CalendarSnapshot(WEEK.window, WEEK.events, WEEK.errors)
    assert rig.presenter.set_calendar(same) is False
    assert rig.updates == []


def test_the_clock_marks_today_and_moves_on_at_midnight_only() -> None:
    rig = _Rig()
    now = datetime(2027, 3, 17, 4, 50, tzinfo=UTC)  # Tuesday 11:50 PM CDT
    rig.presenter._now = lambda: now  # noqa: SLF001
    rig.presenter.set_calendar(WEEK)

    def marks() -> dict[str, str]:
        snap = rig.presenter.snapshot()
        assert snap is not None
        (view,) = [v for v in snap.views if isinstance(v, CalendarView)]
        return {r.time_text: f"{r.text} {r.when}".strip() for r in view.rows if r.kind == "day"}

    assert marks() == {
        "March 16": "Today today", "March 17": "Wednesday", "March 18": "Thursday",
        "March 19": "Friday",
    }
    rig.updates.clear()
    now += timedelta(minutes=5)
    assert rig.presenter.tick_clock() is False and rig.updates == []
    now += timedelta(minutes=6)
    assert rig.presenter.tick_clock() is True
    assert marks() == {
        "March 17": "Today today", "March 18": "Thursday", "March 19": "Friday",
    }


def test_a_new_snapshot_emits_only_calendar_fields() -> None:
    rig = _Rig()
    rig.presenter.set_calendar(WEEK)
    rig.updates.clear()
    rig.presenter.set_calendar(_snap(errors=(HOME,)))
    (delta,) = [d for u in rig.updates for d in u.deltas]
    assert {name for name, _ in delta.changes} <= {"rows", "error", "has_data", "empty_text"}
    assert dict(delta.changes)["error"] == CALENDAR_ERROR


def test_a_raise_restores_the_previous_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = _Rig()
    rig.presenter.set_calendar(WEEK)
    rig.updates.clear()

    def boom(*_args: Any) -> CalendarView:
        raise RuntimeError("boom")

    monkeypatch.setattr(presenter_module, "calendar_view", boom)
    with pytest.raises(RuntimeError):
        rig.presenter.set_calendar(_snap(errors=(HOME,)))
    assert rig.presenter._calendar is WEEK  # noqa: SLF001
    assert rig.updates == []


def test_set_calendar_before_a_model_stores_it_and_sends_nothing() -> None:
    updates: list[PresenterUpdate] = []
    presenter = Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append)
    assert presenter.set_calendar(WEEK) is False and updates == []


def test_an_extreme_event_does_not_stop_the_dashboard_or_later_updates() -> None:
    events = parse_events({"events": [
        {"summary": "far", "start": "2027-03-18T10:00:00-05:00",
         "end": "9999-12-31T23:59:59-06:00"},
    ]}, HOME)
    assert events is not None
    snap = _snap(home=events)
    rig = _Rig()
    assert rig.presenter.set_calendar(snap) in (True, False)
    assert rig.presenter.set_calendar(WEEK) is True
    early: list[PresenterUpdate] = []
    presenter = Presenter(EntityStore(), Registries(), TOKENS, 1000.0, early.append)
    assert presenter.set_calendar(snap) is False
