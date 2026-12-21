"""E19 pure part: calendar ids, the week window and the bounded event parser (M3.9)."""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

import hapanel.engine.ha.calendar as cal
from hapanel.engine import clocktext
from hapanel.engine.ha.calendar import (
    MAX_CALENDARS,
    MAX_EVENTS_PER_CALENDAR,
    CalendarEvent,
    collect_calendars,
    parse_events,
    subscribe_fields,
    week_window,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import Dashboard, PolicyInputs, build_model
from tzfile import chicago


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


@pytest.fixture(autouse=True)
def _fresh_log_state() -> None:
    cal._LOGGED.clear()


@pytest.fixture(autouse=True)
def _zones(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The host may have no tz database (Windows): zones come from in-memory TZif files."""

    def open_zone(key: str) -> Any:
        if key != "America/Chicago":
            raise KeyError(key)
        return chicago()

    monkeypatch.setattr(clocktext, "_open_zone", open_zone)
    clocktext._zone.cache_clear()
    yield
    clocktext._zone.cache_clear()


def _model(*cards: dict[str, Any]) -> Dashboard:
    config = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": list(cards)}]}]}
    return build_model(config, Registries.from_payloads(), {}, PolicyInputs(_Actions()))


def _cal(entities: Any, **rest: Any) -> dict[str, Any]:
    return {"type": "calendar", "entities": entities, **rest}


def test_collect_native_dedup_and_entity_map() -> None:
    model = _model(
        _cal(["calendar.a", {"entity": "calendar.b"}, "calendar.a"]),
        _cal(["calendar.c", "calendar.b"]),
    )
    assert collect_calendars(model) == ("calendar.a", "calendar.b", "calendar.c")


def test_collect_skips_placeholder_and_bad_ids(caplog: pytest.LogCaptureFixture) -> None:
    model = _model(
        {"type": "calendar", "entities": "calendar.x"},  # wrong type: placeholder
        _cal(["sensor.a", "calendar.", "Calendar.A", "calendar.a b", 4, None, {"entity": 3},
              {"name": "x"}, "calendar.ok"]),
    )
    nodes = [n for n in model.live_nodes() if n.type == "calendar"]
    assert nodes[0].card_class is CardClass.PLACEHOLDER
    with caplog.at_level(logging.WARNING):
        assert collect_calendars(model) == ("calendar.ok",)
    assert [r.getMessage() for r in caplog.records] == ["calendar: calendar id skipped"]


def test_collect_conditional_wrapped_and_popup_dropped() -> None:
    inner = _cal(["calendar.inner"])
    wrapped = {"type": "conditional", "conditions": [], "card": inner}
    popup = {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#orphan",
             "name": "P", "entity": "light.x", "cards": [_cal(["calendar.orphan"])]}
    model = _model(wrapped, popup)
    assert {p.card_class for p in model.popups} == {CardClass.DROPPED}
    assert collect_calendars(model) == ("calendar.inner",)


def test_collect_bound() -> None:
    many = [f"calendar.c{i}" for i in range(MAX_CALENDARS + 5)]
    assert collect_calendars(_model(_cal(many))) == tuple(many[:MAX_CALENDARS])


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text).astimezone(UTC)


def test_week_window_sunday_and_monday() -> None:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)  # a Wednesday
    assert week_window(now, "UTC") == (
        _utc("2026-12-13T00:00+00:00"), _utc("2026-12-20T00:00+00:00"))
    assert week_window(now, "UTC", 0) == (
        _utc("2026-12-14T00:00+00:00"), _utc("2026-12-21T00:00+00:00"))
    sunday = datetime(2026, 12, 13, 0, 0, tzinfo=UTC)
    assert week_window(sunday, "UTC")[0] == sunday
    assert week_window(datetime(2026, 12, 13, 23, 59, tzinfo=UTC), "UTC", 0)[0] == _utc(
        "2026-12-07T00:00+00:00")


def test_week_window_zone_dst_and_year_end() -> None:
    zone = "America/Chicago"
    # Spring forward on Sunday 2026-03-08: the week is 7 days minus one hour.
    start, end = week_window(datetime(2026, 3, 11, 15, 0, tzinfo=UTC), zone)
    assert start == _utc("2026-03-08T06:00+00:00")
    assert end == _utc("2026-03-15T05:00+00:00")
    assert end - start == timedelta(days=7) - timedelta(hours=1)
    # Fall back on Sunday 2026-11-01: the week is 7 days plus one hour.
    start, end = week_window(datetime(2026, 11, 4, 15, 0, tzinfo=UTC), zone)
    assert start == _utc("2026-11-01T05:00+00:00")
    assert end == _utc("2026-11-08T06:00+00:00")
    # Year end: the week of Wed 2026-12-30 starts Sunday 12-27 and ends on 2027-01-03.
    assert week_window(datetime(2026, 12, 30, 12, 0, tzinfo=UTC), "UTC") == (
        _utc("2026-12-27T00:00+00:00"), _utc("2027-01-03T00:00+00:00"))
    # The local date, not the UTC date, picks the week: Sunday 00:30 UTC is Saturday in Chicago.
    start, _ = week_window(datetime(2026, 12, 13, 0, 30, tzinfo=UTC), zone)
    assert start == _utc("2026-12-06T06:00+00:00")


def test_week_window_unknown_zone_naive_and_bad_weekday() -> None:
    now = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)
    expected = week_window(now, "UTC")
    assert week_window(now, "Nowhere/Land") == expected
    assert week_window(now, None) == expected
    with pytest.raises(ValueError):
        week_window(datetime(2026, 12, 16, 12, 0), "UTC")
    with pytest.raises(ValueError):
        week_window(now, "UTC", 7)


def test_subscribe_fields_exact() -> None:
    window = week_window(datetime(2026, 12, 16, 12, 0, tzinfo=UTC), "UTC")
    assert subscribe_fields("calendar.a", window) == {
        "entity_id": "calendar.a",
        "start": "2026-12-13T00:00:00+00:00",
        "end": "2026-12-20T00:00:00+00:00",
    }
    with pytest.raises(ValueError):
        subscribe_fields("calendar.a", (datetime(2026, 1, 1), window[1]))


def test_parse_null_and_empty() -> None:
    assert parse_events({"events": None}) is None
    assert parse_events({}) is None
    assert parse_events(None) is None
    assert parse_events({"events": "x"}) is None
    assert parse_events({"events": []}) == ()


def test_parse_timed_all_day_and_missing_end() -> None:
    result = parse_events({"events": [
        {"start": "2026-12-14T09:00:00-05:00", "end": "2026-12-14T10:00:00-05:00",
         "summary": "Standup", "location": "Room 1"},
        {"start": "2026-12-15", "end": "2026-12-16", "summary": "Holiday"},
        {"start": "2026-12-17T08:00:00+00:00", "summary": "No end"},
    ]}, "calendar.a")
    assert result == (
        CalendarEvent("calendar.a", "2026-12-14T09:00:00-05:00", "2026-12-14T10:00:00-05:00",
                      False, "Standup", "Room 1"),
        CalendarEvent("calendar.a", "2026-12-15", "2026-12-16", True, "Holiday", ""),
        CalendarEvent("calendar.a", "2026-12-17T08:00:00+00:00", "2026-12-17T08:00:00+00:00",
                      False, "No end", ""),
    )


def test_parse_end_before_start_clamped() -> None:
    result = parse_events({"events": [
        {"start": "2026-12-14T09:00:00+00:00", "end": "2026-12-14T08:00:00+00:00"},
        {"start": "2026-12-15", "end": "2026-12-14"},
        {"start": "2026-12-16", "end": "garbage"},
    ]})
    assert result is not None
    assert [(e.start, e.end) for e in result] == [
        ("2026-12-14T09:00:00+00:00", "2026-12-14T09:00:00+00:00"),
        ("2026-12-15", "2026-12-15"),
        ("2026-12-16", "2026-12-16"),
    ]


def test_parse_hostile_text() -> None:
    result = parse_events({"events": [
        {"start": "2026-12-14", "summary": "<b>bold</b><script>x()</script>", "location": "<i>"},
        {"start": "2026-12-14", "summary": "x" * 10000, "location": "y" * 10000},
        {"start": "2026-12-14", "summary": "a\x00b\nc\td\x1be", "location": "\u202eevil\u2066"},
        {"start": "2026-12-14", "summary": 5, "location": ["x"]},
        {"start": "2026-12-14", "summary": None},
    ]})
    assert result is not None
    assert result[0].summary == "<b>bold</b><script>x()</script>"
    assert result[0].location == "<i>"
    assert len(result[1].summary) == 128 and result[1].summary.endswith("...")
    assert len(result[1].location) == 64
    assert result[2].summary == "a b c d e"
    assert result[2].location == "evil"
    assert result[3].summary == "" and result[3].location == ""
    assert result[4].summary == ""


def test_parse_count_bound() -> None:
    count = MAX_EVENTS_PER_CALENDAR + 50
    events = [{"start": "2026-12-14", "summary": f"e{i}"} for i in range(count)]
    result = parse_events({"events": events})
    assert result is not None and len(result) == MAX_EVENTS_PER_CALENDAR
    assert result[-1].summary == f"e{MAX_EVENTS_PER_CALENDAR - 1}"


def test_parse_malformed_skipped_one_log_line(caplog: pytest.LogCaptureFixture) -> None:
    secret = "SENTINEL_VALUE_4412"
    bad: list[Any] = [
        None, 5, "str", [], {}, {"start": None}, {"start": 5}, {"start": secret},
        {"start": "2026-13-45"}, {"start": "2026-12-14T99:00"}, {"start": "20261214"},
        {"start": "9" * 100},
    ]
    good = {"start": "2026-12-14", "summary": "ok"}
    with caplog.at_level(logging.WARNING):
        result = parse_events({"events": [*bad, good]})
    assert result is not None and [e.summary for e in result] == ["ok"]
    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["calendar: malformed event skipped"]
    assert secret not in caplog.text


def test_parse_description_and_other_fields_never_kept() -> None:
    result = parse_events({"events": [{
        "start": "2026-12-14", "summary": "s", "description": "SECRET DESC", "uid": "u1",
        "rrule": "FREQ=DAILY", "recurrence_id": "r1",
    }]})
    assert result is not None
    assert "SECRET DESC" not in repr(result) and "u1" not in repr(result)
    assert "FREQ" not in repr(result) and "r1" not in repr(result)
    assert set(CalendarEvent.__dataclass_fields__) == {
        "calendar", "start", "end", "all_day", "summary", "location"}
