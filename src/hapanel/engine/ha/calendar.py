"""Calendar ids, the week window and a bounded `calendar/event/subscribe` parser (E19, M3.9).

Pure part, no network and no Qt. `collect_calendars(model)` names only the calendars a live,
non-placeholder calendar card lists; `week_window` is the local week the card shows;
`subscribe_fields` builds the read-only subscribe fields; `parse_events` turns an event payload
into frozen `CalendarEvent`s. Text is plain: summary and location are cleaned and capped, a tag
stays literal text, and description, uid, rrule and recurrence_id are never kept. Skips log a
fixed word once and never a value.
"""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta

from hapanel.engine.clocktext import load_zone
from hapanel.engine.format import clean_text
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import Dashboard

log = logging.getLogger(__name__)

MAX_CALENDARS = 8  # distinct calendar entities per dashboard (default, open to change)
MAX_EVENTS_PER_CALENDAR = 100  # (default, open to change)
MAX_SUMMARY = 128  # (default, open to change)
MAX_LOCATION = 64  # (default, open to change)
MAX_ENTITY_ITEMS = 32  # entries read from one card's `entities` (default, open to change)
MAX_ID_LENGTH = 255
MAX_TIME_LENGTH = 64
# The en listWeek start is Sunday; UNVERIFIED (default, open to change). Monday is 0.
DEFAULT_FIRST_WEEKDAY = 6

_ID_RE = re.compile(r"calendar\.[a-z0-9_]+")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
_DATETIME_RE = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\S.*")
_BIDI = dict.fromkeys(
    [0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)]
)
_LOGGED: set[str] = set()


def _log_once(kind: str) -> None:
    if kind not in _LOGGED:
        _LOGGED.add(kind)
        log.warning("calendar: %s", kind)


@dataclass(frozen=True)
class CalendarEvent:
    calendar: str
    start: str
    end: str
    all_day: bool
    summary: str
    location: str


def _is_calendar_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= MAX_ID_LENGTH
        and _ID_RE.fullmatch(value) is not None
    )


def collect_calendars(model: Dashboard) -> tuple[str, ...]:
    """The calendar entity ids named by live, non-placeholder calendar nodes, deduplicated in
    order and bounded by MAX_CALENDARS. A string entry or a map with an `entity` key is taken;
    anything that is not `calendar.<object id>` is skipped."""
    out: list[str] = []
    for node in model.live_nodes():
        if node.type != "calendar" or node.card_class in (
            CardClass.PLACEHOLDER, CardClass.DROPPED
        ):
            continue
        raw = node.fields.get("entities")
        if not isinstance(raw, (list, tuple)):
            continue
        for item in raw[:MAX_ENTITY_ITEMS]:
            candidate = item.get("entity") if isinstance(item, Mapping) else item
            if not isinstance(candidate, str) or not _is_calendar_id(candidate):
                _log_once("calendar id skipped")
                continue
            if candidate in out:
                continue
            if len(out) >= MAX_CALENDARS:
                _log_once("calendar limit reached")
                continue
            out.append(candidate)
    return tuple(out)


def week_window(
    now: datetime, time_zone: str | None, first_weekday: int = DEFAULT_FIRST_WEEKDAY
) -> tuple[datetime, datetime]:
    """Local midnight on `first_weekday` (Monday 0 ... Sunday 6) of the current week to 7 local
    days later, as UTC datetimes; UTC when the zone is unknown. A week over a DST change keeps
    its real length. `now` must be aware."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    if isinstance(first_weekday, bool) or not 0 <= first_weekday <= 6:
        raise ValueError("first_weekday must be 0 to 6")
    zone = load_zone(time_zone) or UTC
    today = now.astimezone(zone).date()
    first = today - timedelta(days=(today.weekday() - first_weekday) % 7)
    start = datetime.combine(first, time(), tzinfo=zone)
    end = datetime.combine(first + timedelta(days=7), time(), tzinfo=zone)
    return start.astimezone(UTC), end.astimezone(UTC)


def subscribe_fields(entity_id: str, window: tuple[datetime, datetime]) -> dict[str, str]:
    """The fields of a `calendar/event/subscribe` command: entity_id, start and end (ISO)."""
    start, end = window
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("window must be timezone-aware")
    return {
        "entity_id": entity_id,
        "start": start.astimezone(UTC).isoformat(),
        "end": end.astimezone(UTC).isoformat(),
    }


def _when(value: object) -> tuple[str, bool, datetime] | None:
    """(text, all_day, sort key) of an ISO date or datetime string, else None."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > MAX_TIME_LENGTH:
        return None
    try:
        if _DATE_RE.fullmatch(text):
            day = date.fromisoformat(text)
            return text, True, datetime.combine(day, time(), tzinfo=UTC)
        if not _DATETIME_RE.fullmatch(text):
            return None
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return text, False, moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return clean_text(value.translate(_BIDI), limit).strip()


def parse_events(event: object, calendar: str = "") -> tuple[CalendarEvent, ...] | None:
    """The events of a subscribe payload. None when `events` is null or not a list (an error);
    otherwise at most MAX_EVENTS_PER_CALENDAR events. A missing end is the start and an end
    before the start is clamped to it. Malformed entries are skipped."""
    if not isinstance(event, Mapping):
        return None
    raw = event.get("events")
    if not isinstance(raw, (list, tuple)):
        return None
    if len(raw) > MAX_EVENTS_PER_CALENDAR:
        _log_once("event limit reached")
    out: list[CalendarEvent] = []
    for item in raw[:MAX_EVENTS_PER_CALENDAR]:
        start = _when(item.get("start")) if isinstance(item, Mapping) else None
        if start is None:
            _log_once("malformed event skipped")
            continue
        end = _when(item.get("end")) if item.get("end") is not None else None
        if end is None or end[2] < start[2]:
            if end is not None or item.get("end") is not None:
                _log_once("event end clamped")
            end = start
        out.append(CalendarEvent(
            calendar, start[0], end[0], start[1],
            _text(item.get("summary"), MAX_SUMMARY), _text(item.get("location"), MAX_LOCATION),
        ))
    return tuple(out)
