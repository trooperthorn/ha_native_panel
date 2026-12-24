"""The clock card: text table across a DST change and a zone override, and the minute tick."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hapanel.engine import clocktext
from hapanel.engine.clocktext import (
    MAX_DATE_PARTS,
    load_zone,
    parts_date_text,
    resolve_zone,
    time_text,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.present import views
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import NO_RECT, ClockView, clock_view
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import
from tzfile import chicago, kolkata, utc

TOKENS = ThemeTokens()
ZONES = {"America/Chicago": chicago(), "Asia/Kolkata": kolkata(), "UTC": utc()}
ROOT = "views[0].sections[0].cards[0]"


@pytest.fixture(autouse=True)
def _zones(monkeypatch: pytest.MonkeyPatch) -> None:
    """The host may have no tz database (Windows): zones come from in-memory TZif files."""

    def open_zone(key: str) -> Any:
        if key not in ZONES:
            raise KeyError(key)
        return ZONES[key]

    monkeypatch.setattr(clocktext, "_open_zone", open_zone)
    clocktext._zone.cache_clear()
    views._logged.clear()
    yield
    clocktext._zone.cache_clear()


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def _node(**fields: Any) -> CardNode:
    model, _digest = _import(_raw(fields), Registries(), {})
    return model.views[0].sections[0].cards[0]


def _raw(fields: dict[str, Any]) -> dict[str, Any]:
    card = {"type": "clock", **fields}
    return {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [card]}]}]}


LONG = ["weekday-long", "separator-dash", "month-long", "day-numeric"]  # "Sunday-March 8"


def _view(now: datetime, ha_zone: str | None = None, **fields: Any) -> ClockView:
    return clock_view(_node(**fields), NO_RECT, True, TOKENS, now, ha_zone)


# (UTC instant, HA zone, card fields beside date_format LONG, time text, date text)
TABLE = [
    # Chicago springs forward on 2026-03-08: 01:59 CST, then 03:00 CDT.
    ("2026-03-08T07:59:00", "America/Chicago", {}, "1:59 AM", "Sunday-March 8"),
    ("2026-03-08T08:00:00", "America/Chicago", {}, "3:00 AM", "Sunday-March 8"),
    # and falls back on 2026-11-01: 01:59 CDT, then 01:00 CST again.
    ("2026-11-01T06:59:00", "America/Chicago", {}, "1:59 AM", "Sunday-November 1"),
    ("2026-11-01T07:00:00", "America/Chicago", {}, "1:00 AM", "Sunday-November 1"),
    ("2026-12-20T18:05:09", "America/Chicago", {}, "12:05 PM", "Sunday-December 20"),
    ("2026-12-20T06:05:09", "America/Chicago", {}, "12:05 AM", "Sunday-December 20"),
    ("2026-12-20T23:05:09", "America/Chicago", {"time_format": "24"}, "17:05",
     "Sunday-December 20"),
    ("2026-12-20T18:05:09", "America/Chicago", {"show_seconds": True}, "12:05:09 PM",
     "Sunday-December 20"),
    ("2026-12-20T18:05:09", "America/Chicago", {"time_format": "24", "show_seconds": True},
     "12:05:09", "Sunday-December 20"),
    ("2026-12-20T18:05:09", "America/Chicago", {"time_format": "language"}, "12:05 PM",
     "Sunday-December 20"),
    # The card's own zone wins over Home Assistant's; the date follows the zone.
    ("2026-12-20T18:05:00", "America/Chicago", {"time_zone": "Asia/Kolkata"}, "11:35 PM",
     "Sunday-December 20"),
    ("2026-12-20T20:00:00", "America/Chicago", {"time_zone": "Asia/Kolkata"}, "1:30 AM",
     "Monday-December 21"),
    # An unknown card zone falls to Home Assistant's; an unknown HA zone to the host's.
    ("2026-12-20T18:05:00", "America/Chicago", {"time_zone": "Mars/Base"}, "12:05 PM",
     "Sunday-December 20"),
    ("2026-12-20T18:05:00", "UTC", {"time_zone": "../etc/passwd"}, "6:05 PM",
     "Sunday-December 20"),
]


@pytest.mark.parametrize(("instant", "ha_zone", "fields", "time", "date"), TABLE)
def test_the_text_table(instant: str, ha_zone: str, fields: dict[str, Any], time: str,
                        date: str) -> None:
    view = _view(_utc(instant), ha_zone, date_format=LONG, **fields)
    assert (view.time_text, view.date_text) == (time, date)
    assert view.show_seconds is (fields.get("show_seconds") is True)
    assert view.interactive is False and view.type == "clock"


def test_without_any_zone_the_host_zone_is_used() -> None:
    now = _utc("2026-12-20T18:05:09")
    view = _view(now, None, date_format=LONG)
    local = now.astimezone()
    assert (view.time_text, view.date_text) == (time_text(local), parts_date_text(local, LONG))
    assert resolve_zone(None, None) is None
    assert resolve_zone("", "Not/AZone") is None


def test_zone_names_that_are_not_plain_keys_never_reach_the_loader(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str] = []
    monkeypatch.setattr(clocktext, "_open_zone", lambda key: seen.append(key) or utc())
    clocktext._zone.cache_clear()
    for bad in ("/etc/localtime", "..", "a/../b", "x" * 65, "a b", "", 5, None, "UTC\n"):
        assert load_zone(bad) is None
    assert seen == []
    assert load_zone("UTC") is not None and seen == ["UTC"]


def test_an_unknown_card_zone_is_logged_once_with_fixed_words(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level("WARNING"):
        _view(_utc("2026-12-20T18:00:00"), None, time_zone="Mars/Base")
        _view(_utc("2026-12-20T18:00:00"), None, time_zone="Mars/Other")
    lines = [r.getMessage() for r in caplog.records]
    assert lines == ["views: clock time_zone is not a known zone; using the next zone"]


def test_without_now_the_text_is_empty() -> None:
    view = clock_view(_node(date_format=LONG), NO_RECT, True, TOKENS, None)
    assert (view.time_text, view.date_text) == ("", "")


WEDNESDAY = "2026-12-24T03:39:00"  # Wednesday 23 December, 21:39 in Chicago


@pytest.mark.parametrize(("parts", "text"), [
    (["weekday-long", "day-2-digit", "month-long"], "Wednesday 23 December"),
    (["weekday-short", "month-short", "day-numeric", "year-numeric"], "Wed Dec 23 2026"),
    (["day-2-digit", "separator-dot", "month-2-digit", "separator-dot", "year-2-digit"],
     "23.12.26"),
    (["month-numeric", "separator-slash", "day-numeric"], "12/23"),
    (["year-numeric", "separator-dash", "month-2-digit"], "2026-12"),
    # A new line is drawn as a space: the date is one line.
    (["weekday-long", "separator-new-line", "month-long"], "Wednesday December"),
    # Unknown tokens and values that are not text are left out, as in the frontend.
    (["weekday-long", "era", 5, None, "day-numeric"], "Wednesday 23"),
])
def test_the_date_follows_the_date_format_tokens(parts: list[Any], text: str) -> None:
    view = _view(_utc(WEDNESDAY), "America/Chicago", date_format=parts)
    assert view.date_text == text


def test_single_digits_are_padded_only_by_the_two_digit_tokens() -> None:
    local = datetime(2009, 3, 8, tzinfo=UTC)
    assert parts_date_text(local, ["day-numeric", "month-numeric", "year-2-digit"]) == "8 3 09"
    assert parts_date_text(local, ["day-2-digit", "month-2-digit"]) == "08 03"


@pytest.mark.parametrize("value", [None, [], "weekday-long", ["era"], 5, {"a": 1}])
def test_a_clock_without_date_tokens_shows_no_date(value: Any) -> None:
    fields = {} if value is None else {"date_format": value}
    node = replace(_node(), fields=fields)  # also what the importer would refuse
    assert clock_view(node, NO_RECT, True, TOKENS, _utc(WEDNESDAY), "UTC").date_text == ""


def test_only_the_first_tokens_of_a_long_list_are_read() -> None:
    local = datetime(2026, 12, 23, tzinfo=UTC)
    text = parts_date_text(local, ["day-numeric"] * 1000)
    assert text == " ".join(["23"] * MAX_DATE_PARTS)


# --- the tick --------------------------------------------------------------------------------


class Wall:
    def __init__(self, start: str) -> None:
        self.now = _utc(start)

    def __call__(self) -> datetime:
        return self.now


def _rig(wall: Wall, ha_zone: str | None = "America/Chicago", **fields: Any) -> tuple[
    Presenter, list[PresenterUpdate]
]:
    model, digest = _import(_raw(fields), Registries(), {})
    updates: list[PresenterUpdate] = []
    presenter = Presenter(
        EntityStore(), Registries(), TOKENS, 1000.0, updates.append, now=wall, time_zone=ha_zone
    )
    presenter.on_model(model, digest)
    return presenter, updates


def test_a_tick_before_the_minute_boundary_emits_nothing_and_after_it_one_delta() -> None:
    wall = Wall("2026-12-20T18:05:10")
    presenter, updates = _rig(wall)
    full = updates.pop()
    (shown,) = [v for v in full.views if isinstance(v, ClockView)]
    assert shown.time_text == "12:05 PM"
    wall.now = _utc("2026-12-20T18:05:59.999")
    assert presenter.tick_clock() is False
    assert updates == []
    wall.now = _utc("2026-12-20T18:06:00")
    assert presenter.tick_clock() is True
    (update,) = updates
    assert update.tree is None and update.subtrees == () and len(update.deltas) == 1
    assert update.deltas[0].path == ROOT
    assert dict(update.deltas[0].changes) == {"time_text": "12:06 PM"}
    updates.clear()
    assert presenter.tick_clock() is False and updates == []
    assert presenter.snapshot() is not None


def test_a_tick_across_a_dst_change_moves_the_hour_with_the_zone() -> None:
    wall = Wall("2026-03-08T07:59:00")
    presenter, updates = _rig(wall)
    updates.clear()
    wall.now += timedelta(minutes=1)
    presenter.tick_clock()
    assert dict(updates[-1].deltas[0].changes) == {"time_text": "3:00 AM"}


def test_the_date_changes_in_the_cards_zone_at_its_midnight() -> None:
    wall = Wall("2026-12-20T18:29:00")
    presenter, updates = _rig(wall, time_zone="Asia/Kolkata", date_format=LONG)  # 23:59 local
    updates.clear()
    wall.now += timedelta(minutes=1)
    presenter.tick_clock()
    assert dict(updates[-1].deltas[0].changes) == {
        "time_text": "12:00 AM", "date_text": "Monday-December 21",
    }


def test_a_new_ha_zone_shows_at_the_next_tick() -> None:
    wall = Wall("2026-12-20T18:05:00")
    presenter, updates = _rig(wall, ha_zone=None)
    updates.clear()
    presenter.set_time_zone("Asia/Kolkata")
    assert updates == []
    wall.now += timedelta(minutes=1)
    presenter.tick_clock()
    assert dict(updates[-1].deltas[0].changes)["time_text"] == "11:36 PM"


def test_the_period_is_a_minute_unless_a_clock_shows_seconds() -> None:
    wall = Wall("2026-12-20T18:05:00")
    assert _rig(wall)[0].clock_period() == 60
    assert _rig(wall, show_seconds=True)[0].clock_period() == 1


def test_a_presenter_without_now_has_empty_text_and_no_tick() -> None:
    model, digest = _import(_raw({}), Registries(), {})
    updates: list[PresenterUpdate] = []
    presenter = Presenter(EntityStore(), Registries(), TOKENS, 1000.0, updates.append)
    presenter.on_model(model, digest)
    (view,) = [v for v in updates[0].views if isinstance(v, ClockView)]
    assert view.time_text == ""
    assert presenter.tick_clock() is False
