"""Calendar ids, the seven-day window and a bounded `calendar/event/subscribe` parser (E19, M3.9).

Pure part, no network and no Qt. `collect_calendars(model)` names only the calendars a live,
non-placeholder calendar card lists; `week_window` is the seven local days the card shows, today
and the next six, as the frontend's `listWeek` view; `subscribe_fields` builds the read-only
subscribe fields; `parse_events` turns an event payload into frozen `CalendarEvent`s. Text is
plain: summary and location are cleaned and capped, a tag stays literal text, and description,
uid, rrule and recurrence_id are never kept. Skips log a fixed word once and never a value.

`CalendarSession` is the live part (E19): `calendar/event/subscribe` for the calendars the model
names and no others, one subscription per calendar for that window, renewed at local midnight
of the injected clock. Subscribes go one at a time, each under its own timeout; an
unanswered one is logged once and the next calendar still goes. Events are merged into a
`CalendarSnapshot` bounded by MAX_CALENDAR_EVENTS and sent to the sink only when it changed.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Protocol

from hapanel.engine.clocktext import load_zone
from hapanel.engine.format import clean_text
from hapanel.engine.ha.conn import CommandError, ConnectionClosed, HAConnection, HAConnectionError
from hapanel.engine.ha.history import _wait_any
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import CardNode, Dashboard

log = logging.getLogger(__name__)

MAX_CALENDARS = 8  # distinct calendar entities per dashboard (default, open to change)
MAX_EVENTS_PER_CALENDAR = 100  # (default, open to change)
MAX_CALENDAR_EVENTS = 400  # events in one snapshot, over all calendars (default, open to change)
CALENDAR_TIMEOUT_SECONDS = 60.0  # per subscribe or unsubscribe (default, open to change)
RETRY_SECONDS = 300.0  # until a refused or unanswered subscribe is tried again (default)
# Default, open to change: a calendar that pushed nothing for this long is subscribed again. Home
# Assistant tells an old subscription nothing when the calendar's integration is reloaded.
RENEW_SECONDS = 10800.0
MAX_LOGGED_CODES = 16
MAX_WAKE_SECONDS = 3600.0  # the window is re-read at least hourly (default, open to change)
MAX_SUMMARY = 128  # (default, open to change)
MAX_LOCATION = 64  # (default, open to change)
MAX_ENTITY_ITEMS = 32  # entries read from one card's `entities` (default, open to change)
MAX_ID_LENGTH = 255
MAX_TIME_LENGTH = 64

_CODE = re.compile(r"[a-z0-9_]{1,64}")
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


def card_calendars(node: CardNode) -> tuple[str, ...]:
    """The calendar entity ids one calendar card lists, in order, deduplicated and bounded by
    MAX_CALENDARS; entries that are not `calendar.<object id>` are skipped. Pure, logs nothing."""
    raw = node.fields.get("entities")
    if not isinstance(raw, (list, tuple)):
        return ()
    out: list[str] = []
    for item in raw[:MAX_ENTITY_ITEMS]:
        candidate = item.get("entity") if isinstance(item, Mapping) else item
        if (
            isinstance(candidate, str)
            and _is_calendar_id(candidate)
            and candidate not in out
            and len(out) < MAX_CALENDARS
        ):
            out.append(candidate)
    return tuple(out)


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


def week_window(now: datetime, time_zone: str | None) -> tuple[datetime, datetime]:
    """Local midnight today to 7 local days later, as UTC datetimes; UTC when the zone is
    unknown. A window over a DST change keeps its real length. `now` must be aware."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    zone = load_zone(time_zone) or UTC
    first = now.astimezone(zone).date()
    start = datetime.combine(first, time(), tzinfo=zone)
    end = datetime.combine(first + timedelta(days=7), time(), tzinfo=zone)
    return start.astimezone(UTC), end.astimezone(UTC)


def _wake_delay(
    window: tuple[datetime, datetime], now: datetime, time_zone: str | None
) -> float:
    """Seconds from `now` to the local midnight that ends the first day of `window` (0 when it
    has passed, so the window is read again at once), at most MAX_WAKE_SECONDS."""
    zone = load_zone(time_zone) or UTC
    tomorrow = window[0].astimezone(zone).date() + timedelta(days=1)
    midnight = datetime.combine(tomorrow, time(), tzinfo=zone).astimezone(UTC)
    return min(max((midnight - now).total_seconds(), 0.0), MAX_WAKE_SECONDS)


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


@dataclass(frozen=True)
class CalendarSnapshot:
    """The window, the events of each subscribed calendar and the calendars in error.

    `events` pairs a calendar id with its events, in the model's calendar order, for the
    calendars that answered; `errors` lists, in the same order, the calendars whose subscribe
    failed, timed out or pushed `events: null`. A calendar refused after a reconnect on the same
    day is in both: its last events and the error. At most MAX_CALENDAR_EVENTS events in all.
    `truncated` is true when a cap may have cut events (a calendar holding the per-calendar
    maximum, or the overall limit reached), so a calendar shown empty then is not known empty.
    """

    window: tuple[datetime, datetime]
    events: tuple[tuple[str, tuple[CalendarEvent, ...]], ...]
    errors: tuple[str, ...]
    truncated: bool = False


class CalendarSink(Protocol):
    """Receives the calendar snapshot whenever it changes."""

    def on_calendar(self, snapshot: CalendarSnapshot) -> None: ...


class CalendarSession:
    """Holds `calendar/event/subscribe` subscriptions on the live connection (E19, M3.9).

    Only the calendars given to `set_calendars` (the model's) are subscribed, one at a time and each
    under CALENDAR_TIMEOUT_SECONDS, for today and the next six local days of the injected clock. At
    local midnight every subscription is dropped and the new window subscribed. `set_calendars`
    while connected touches only the difference. A subscription that was silent for RENEW_SECONDS is
    made again; its events stay until the new ones arrive. A CommandError marks that calendar as an
    error and logs its code once per code; a timeout logs a fixed word once and the next calendar
    still goes. A calendar without a subscription is tried again after RETRY_SECONDS (Home Assistant
    may still be loading it after a restart), on the next connection and on the next day. Neither
    ends the session; only the socket closing does. Subscription ids restart on every connection, so
    nothing carries over. Ids, text and values are never logged.
    """

    def __init__(
        self,
        sink: CalendarSink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeout_factory: Callable[
            [float], AbstractAsyncContextManager[object]
        ] = asyncio.timeout,
        time_zone: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._sink = sink
        self._now = now
        self._sleep = sleep
        self._timeout_factory = timeout_factory
        self._time_zone = time_zone
        self._ids: tuple[str, ...] = ()
        self._window: tuple[datetime, datetime] | None = None
        self._events: dict[str, tuple[CalendarEvent, ...]] = {}
        self._errors: set[str] = set()
        self._attempted: set[str] = set()
        self._subs: dict[str, int] = {}
        self._heard: dict[str, datetime] = {}  # when it was subscribed or last pushed
        self._published: CalendarSnapshot | None = None
        self._codes: set[str] = set()
        self._wake = asyncio.Event()
        self._connected = False

    def set_calendars(self, ids: tuple[str, ...]) -> None:
        ids = tuple(dict.fromkeys(ids))[:MAX_CALENDARS]
        if ids == self._ids:
            return
        self._ids = ids
        if self._connected:
            self._wake.set()

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor-side task: subscribe, renew at local midnight, until the socket closes."""
        self._connected = True
        self._errors = set()  # a calendar in error is tried again; good events stay until replaced
        self._attempted = set()
        self._subs = {}
        try:
            while True:
                self._wake.clear()
                try:
                    window = week_window(self._now(), self._time_zone())
                    if window != self._window:
                        await self._drop_all(conn)
                        self._window = window
                        self._events = {}
                        self._errors = set()
                    await self._drop_silent(conn)
                    await self._sync(conn, window)
                except ConnectionClosed:
                    return
                self._publish()
                delay = _wake_delay(window, self._now(), self._time_zone())
                failed = self._errors - self._subs.keys()
                if failed:
                    delay = min(delay, RETRY_SECONDS)
                if not await _wait_any(conn, self._sleep, self._wake, delay):
                    return
                # One whose late answer brought events is no longer in error and is left alone.
                self._attempted -= failed & self._errors
        finally:
            self._connected = False

    async def _drop_all(self, conn: HAConnection) -> None:
        for calendar in tuple(self._subs):
            await self._unsubscribe(conn, calendar)
        self._attempted = set()

    async def _drop_silent(self, conn: HAConnection) -> None:
        """End the subscriptions that are due for renewal; `_sync` makes them again."""
        now = self._now()
        for calendar in tuple(self._subs):
            if (now - self._heard.get(calendar, now)).total_seconds() >= RENEW_SECONDS:
                await self._unsubscribe(conn, calendar)
                self._attempted.discard(calendar)

    async def _sync(self, conn: HAConnection, window: tuple[datetime, datetime]) -> None:
        wanted = set(self._ids)
        for calendar in sorted(self._attempted - wanted):
            await self._unsubscribe(conn, calendar)
            self._attempted.discard(calendar)
            self._events.pop(calendar, None)
            self._errors.discard(calendar)
        for calendar in self._events.keys() - wanted:  # removed while disconnected
            del self._events[calendar]
        for calendar in self._ids:
            if calendar in self._attempted:
                continue
            self._attempted.add(calendar)
            await self._subscribe(conn, calendar, window)

    async def _subscribe(
        self, conn: HAConnection, calendar: str, window: tuple[datetime, datetime]
    ) -> None:
        def on_event(event: Any) -> None:
            self._receive(calendar, window, event)

        self._heard[calendar] = self._now()
        try:
            async with self._timeout_factory(CALENDAR_TIMEOUT_SECONDS):
                self._subs[calendar] = await conn.subscribe(
                    "calendar/event/subscribe", on_event, **subscribe_fields(calendar, window)
                )
        except TimeoutError:
            _log_once("subscribe timed out")
        except CommandError as exc:
            self._log_code(exc.code)
        except ConnectionClosed:
            raise
        except HAConnectionError:
            _log_once("subscribe failed")
        else:
            return
        self._errors.add(calendar)

    async def _unsubscribe(self, conn: HAConnection, calendar: str) -> None:
        sub_id = self._subs.pop(calendar, None)
        if sub_id is None:
            return
        try:
            async with self._timeout_factory(CALENDAR_TIMEOUT_SECONDS):
                await conn.unsubscribe(sub_id)
        except TimeoutError:
            _log_once("unsubscribe timed out")
        except CommandError as exc:
            self._log_code(exc.code)
        except ConnectionClosed:
            raise
        except HAConnectionError:
            _log_once("unsubscribe failed")

    def _receive(
        self, calendar: str, window: tuple[datetime, datetime], event: Any
    ) -> None:
        """One pushed payload; one for a dropped calendar or an old window is ignored."""
        if window != self._window or calendar not in self._ids:
            return
        self._heard[calendar] = self._now()
        events = parse_events(event, calendar)
        if events is None:
            _log_once("events missing")
            self._events.pop(calendar, None)
            self._errors.add(calendar)
        else:
            self._events[calendar] = events
            self._errors.discard(calendar)
        self._publish()

    def _snapshot(self) -> CalendarSnapshot | None:
        if self._window is None:
            return None
        room = MAX_CALENDAR_EVENTS
        truncated = False
        events: list[tuple[str, tuple[CalendarEvent, ...]]] = []
        for calendar in self._ids:
            found = self._events.get(calendar)
            if found is None:
                continue
            if len(found) > room:
                _log_once("snapshot limit reached")
                truncated = True
            if len(found) >= MAX_EVENTS_PER_CALENDAR:
                truncated = True
            kept = found[:room]
            room -= len(kept)
            events.append((calendar, kept))
        errors = tuple(c for c in self._ids if c in self._errors)
        return CalendarSnapshot(self._window, tuple(events), errors, truncated)

    def _publish(self) -> None:
        snapshot = self._snapshot()
        if snapshot is None or snapshot == self._published:
            return
        if self._published is None and not self._ids:
            return  # nothing to show and nothing shown before
        self._published = snapshot
        try:
            self._sink.on_calendar(snapshot)
        except Exception as exc:
            log.error("calendar sink raised %s", type(exc).__name__)

    def _log_code(self, code: str) -> None:
        text = code if _CODE.fullmatch(code) else "unknown"
        if text not in self._codes and len(self._codes) < MAX_LOGGED_CODES:
            self._codes.add(text)
            log.warning("calendar: request refused: %s", text)


def _shift_when(value: object, days: int, zone: Any) -> object:
    """`value`, an ISO date or datetime string, moved by whole local days; anything else (or a
    string that does not parse) is returned unchanged, and `parse_events` then drops it. A date
    keeps its form; a datetime keeps its local wall time in `zone` (naive values are taken as
    they are), so a shift over a DST change does not move the clock time."""
    if not isinstance(value, str):
        return value
    text = value.strip()
    try:
        if _DATE_RE.fullmatch(text):
            return (date.fromisoformat(text) + timedelta(days=days)).isoformat()
        if not _DATETIME_RE.fullmatch(text):
            return value
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is None:
            return (moment + timedelta(days=days)).isoformat()
        local = moment.astimezone(zone).replace(tzinfo=None) + timedelta(days=days)
        return local.replace(tzinfo=zone).isoformat()
    except (ValueError, OverflowError):
        return value


class FakeCalendar:
    """Answers the calendar subscriptions from a scenario's `calendar.json` (fake mode, no
    network).

    `data` is `{"anchor": "YYYY-MM-DD", "calendars": {entity id: [events in the subscribe event
    shape]}}`, or None when the scenario has no such file. Only the calendars given to
    `set_calendars` (the model's) are answered; one the file does not list answers with no events.
    Every date and datetime of the file is moved by whole local days so the anchor falls on
    today (the first day of the window) of the injected clock, so a scenario never depends on the
    date. Events go through `parse_events`, as live ones do. `run()` answers once and again at
    local midnight (at least hourly, as the session), waiting on the injected sleep. The sink is
    told only when the snapshot changed.
    """

    def __init__(
        self,
        data: Mapping[str, Any] | None,
        sink: CalendarSink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        time_zone: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._data = data
        self._sink = sink
        self._now = now
        self._sleep = sleep
        self._time_zone = time_zone
        self._ids: tuple[str, ...] = ()
        self._published: CalendarSnapshot | None = None
        self.fetches = 0

    def set_calendars(self, ids: tuple[str, ...]) -> None:
        self._ids = tuple(dict.fromkeys(ids))[:MAX_CALENDARS]

    def _days(self, window: tuple[datetime, datetime], zone: Any) -> int:
        """Whole days from the anchor to the first local day of the window; 0 without one."""
        anchor = self._data.get("anchor") if self._data is not None else None
        if not isinstance(anchor, str) or not _DATE_RE.fullmatch(anchor):
            return 0
        try:
            return (window[0].astimezone(zone).date() - date.fromisoformat(anchor)).days
        except ValueError:
            return 0

    def fetch(self) -> None:
        self.fetches += 1
        if not self._ids:
            return
        window = week_window(self._now(), self._time_zone())
        zone = load_zone(self._time_zone()) or UTC
        days = self._days(window, zone)
        calendars = self._data.get("calendars") if self._data is not None else None
        events: list[tuple[str, tuple[CalendarEvent, ...]]] = []
        errors: list[str] = []
        left = MAX_CALENDAR_EVENTS
        truncated = False
        for calendar in self._ids:
            raw = calendars.get(calendar, ()) if isinstance(calendars, Mapping) else ()
            shifted = [
                {
                    **item,
                    "start": _shift_when(item.get("start"), days, zone),
                    "end": _shift_when(item.get("end"), days, zone),
                } if isinstance(item, Mapping) else item
                for item in (raw if isinstance(raw, (list, tuple)) else ())
            ]
            parsed = parse_events({"events": shifted}, calendar)
            if parsed is None:  # cannot happen: `shifted` is a list
                errors.append(calendar)
                continue
            if len(parsed) > left:
                truncated = True
            if len(parsed) >= MAX_EVENTS_PER_CALENDAR:
                truncated = True
            kept = parsed[:left]
            left -= len(kept)
            events.append((calendar, kept))
        snapshot = CalendarSnapshot(window, tuple(events), tuple(errors), truncated)
        if snapshot != self._published:
            self._published = snapshot
            self._sink.on_calendar(snapshot)

    async def run(self) -> None:
        while True:
            self.fetch()
            window = week_window(self._now(), self._time_zone())
            await self._sleep(_wake_delay(window, self._now(), self._time_zone()))
