"""Weather forecast entries, the forecast type and the forecast entity (E19 pure part, M3.11).

No network and no Qt. `parse_forecast` turns a `weather/subscribe_forecast` event into frozen
`ForecastEntry`s; `forecast_type` picks the kind from `supported_features`; `forecast_entity`
names the one weather entity a live radar card shows: `[weather] forecast_entity` of
config.toml when set, else the first weather card's. `collect_forecasts` gives that entity
alone to subscribe. Text is plain and bounded. Skips log a fixed word once per kind and never a
value.
"""

import asyncio
import logging
import math
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any, Protocol

from hapanel.engine.clocktext import load_zone
from hapanel.engine.ha.conn import CommandError, ConnectionClosed, HAConnection, HAConnectionError
from hapanel.engine.ha.history import _wait_any
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import Dashboard
from hapanel.engine.layout import is_radar_card, radar_has_strip

log = logging.getLogger(__name__)

MAX_FORECAST_ENTRIES = 72  # entries kept from one event (default, open to change)
MAX_CONDITION = 32  # (default, open to change)
MAX_TIME_LENGTH = 64
MAX_ID_LENGTH = 255
MAX_FORECAST_ENTITIES = 4  # weather entities subscribed at once (default, open to change)
FORECAST_TIMEOUT_SECONDS = 60.0  # per subscribe or unsubscribe (default, open to change)
RETRY_SECONDS = 300.0  # until a refused or unanswered subscribe is tried again (default)
FORECAST_RENEW_SECONDS = 10800.0  # a silent subscription is made again (default, open to change)
MAX_LOGGED_CODES = 16
FEATURE_DAILY = 1
FEATURE_HOURLY = 2
FEATURE_TWICE_DAILY = 4
_BIDI = dict.fromkeys(
    [0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)]
)
_CODE = re.compile(r"[a-z0-9_]{1,64}")
_LOGGED: set[str] = set()


def _log_once(kind: str) -> None:
    if kind not in _LOGGED:
        _LOGGED.add(kind)
        log.warning("forecast: %s", kind)


@dataclass(frozen=True)
class ForecastEntry:
    datetime: str
    condition: str | None = None
    temperature: float | None = None
    templow: float | None = None
    precipitation_probability: float | None = None
    is_daytime: bool | None = None


def forecast_type(supported_features: object) -> str | None:
    """The forecast kind to show (default, open to change): hourly when supported (bit 2), else
    twice daily (bit 4), else daily (bit 1), else None. A non-int or a bool gives None."""
    if not isinstance(supported_features, int) or isinstance(supported_features, bool):
        return None
    if supported_features & FEATURE_HOURLY:
        return "hourly"
    if supported_features & FEATURE_TWICE_DAILY:
        return "twice_daily"
    if supported_features & FEATURE_DAILY:
        return "daily"
    return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        number = float(value)
    except OverflowError:  # an int too large for a float
        return None
    return number if math.isfinite(number) else None


def _when(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > MAX_TIME_LENGTH:
        return None
    try:
        datetime.fromisoformat(text)
    except ValueError:
        return None
    return text


def _condition(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.translate(_BIDI).strip()
    return text if text and len(text) <= MAX_CONDITION else None


def parse_forecast(event: object, expected_type: str) -> tuple[ForecastEntry, ...] | None:
    """The entries of a `weather/subscribe_forecast` event.

    None for a payload that is not a map, whose `type` is not `expected_type` or whose `forecast`
    is null or not a list, and for a non-empty list with no usable entry (a malformed answer is
    refused, not known empty). An empty list is known empty. At most MAX_FORECAST_ENTRIES
    entries; an entry needs a valid ISO `datetime` and other bad fields are dropped."""
    if not isinstance(event, Mapping) or event.get("type") != expected_type:
        return None
    raw = event.get("forecast")
    if not isinstance(raw, list | tuple):
        return None
    out: list[ForecastEntry] = []
    for item in raw:
        if len(out) >= MAX_FORECAST_ENTRIES:
            _log_once("entry limit reached")
            break
        when = _when(item.get("datetime")) if isinstance(item, Mapping) else None
        if when is None or not isinstance(item, Mapping):
            _log_once("malformed entry skipped")
            continue
        daytime = item.get("is_daytime")
        out.append(ForecastEntry(
            when,
            _condition(item.get("condition")),
            _number(item.get("temperature")),
            _number(item.get("templow")),
            _number(item.get("precipitation_probability")),
            daytime if isinstance(daytime, bool) else None,
        ))
    if raw and not out:
        _log_once("no usable entry")
        return None
    return tuple(out)


def forecast_entity(model: Dashboard, configured: str | None = None) -> str | None:
    """`configured` (`[weather] forecast_entity`, validated by the config loader) when set. Else
    the entity of the first live, non-placeholder `weather-forecast` card in `live_nodes()`
    order (default, open to change: the weatherwise card has no entity option). None when there
    is no such card or its entity is not a `weather.` id."""
    if configured is not None:
        return configured
    for node in model.live_nodes():
        if node.type != "weather-forecast" or node.card_class in (
            CardClass.PLACEHOLDER, CardClass.DROPPED
        ):
            continue
        entity = node.fields.get("entity")
        if (
            isinstance(entity, str)
            and len(entity) <= MAX_ID_LENGTH
            and entity.startswith("weather.")
            and entity == entity.lower()
            and entity.isascii()
            and entity[len("weather."):].replace("_", "").isalnum()
        ):
            return entity
        return None
    return None


def collect_forecasts(model: Dashboard, configured: str | None = None) -> tuple[str, ...]:
    """The weather entity to subscribe a forecast for: `forecast_entity` when a live radar card
    with a strip exists, else nothing. A weather card draws no forecast, so its own entity is
    not added."""
    if not any(is_radar_card(n) and radar_has_strip(n) for n in model.live_nodes()):
        return ()
    entity = forecast_entity(model, configured)
    return (entity,) if entity else ()


@dataclass(frozen=True)
class EntityForecast:
    entity_id: str
    forecast_type: str
    entries: tuple[ForecastEntry, ...]


@dataclass(frozen=True)
class ForecastSnapshot:
    """`forecasts` holds the entities that have entries (in the order given to `set_entities`),
    `errors` those whose last payload was refused or whose subscribe failed, `unsupported` those
    whose `supported_features` has no forecast bit."""

    forecasts: tuple[EntityForecast, ...] = ()
    errors: tuple[str, ...] = ()
    unsupported: tuple[str, ...] = ()


class ForecastSink(Protocol):
    """Receives the forecast snapshot whenever it changes."""

    def on_forecast(self, snapshot: ForecastSnapshot) -> None: ...


@dataclass
class _Sub:
    sub_id: int
    kind: str
    token: int
    stamp: datetime


class ForecastSession:
    """Holds `weather/subscribe_forecast` subscriptions on the live connection (E19, M3.11).

    Read-only: it sends only `entity_id` and `forecast_type`. Only the entities given to
    `set_entities` are subscribed, one at a time and each under FORECAST_TIMEOUT_SECONDS.
    `features(entity_id)` gives the store's supported_features or None while unknown: unknown
    means wait and send nothing (the hand-off starts before the first entity snapshot), known
    without a forecast bit means unsupported and nothing is sent. `refresh()` wakes the session
    when the store learns or changes them. A changed type unsubscribes and subscribes again; while
    the entity is unavailable (features unknown again) the last known type is kept. A refused or
    unanswered subscribe is tried again after RETRY_SECONDS (Home Assistant may still be loading
    the integration). A null or malformed payload keeps the last good entries and marks the entity
    as an error. A subscription silent for FORECAST_RENEW_SECONDS is dropped and made again,
    because a reloaded weather integration leaves the old one silent. Only the socket closing ends
    the task; subscription ids restart per connection. Ids, values and text are never logged.
    """

    def __init__(
        self,
        sink: ForecastSink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeout_factory: Callable[
            [float], AbstractAsyncContextManager[object]
        ] = asyncio.timeout,
        features: Callable[[str], int | None] = lambda _entity: None,
    ) -> None:
        self._sink = sink
        self._now = now
        self._sleep = sleep
        self._timeout_factory = timeout_factory
        self._features = features
        self._ids: tuple[str, ...] = ()
        self._types: dict[str, str] = {}
        self._entries: dict[str, tuple[ForecastEntry, ...]] = {}
        self._errors: set[str] = set()
        self._unsupported: set[str] = set()
        self._subs: dict[str, _Sub] = {}
        self._live: dict[str, int] = {}  # entity to the token whose payloads are accepted
        self._retry_at: dict[str, datetime] = {}
        self._tokens = 0
        self._published: ForecastSnapshot | None = None
        self._codes: set[str] = set()
        self._wake = asyncio.Event()
        self._connected = False

    def set_entities(self, ids: tuple[str, ...]) -> None:
        ids = tuple(dict.fromkeys(ids))[:MAX_FORECAST_ENTITIES]
        if ids == self._ids:
            return
        self._ids = ids
        if self._connected:
            self._wake.set()

    def refresh(self) -> None:
        """The store learned or changed supported_features: look again."""
        self._wake.set()

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor-side task: subscribe and renew until the socket closes."""
        self._connected = True
        self._errors = set()  # tried again; the last good entries stay until replaced
        self._subs = {}
        self._live = {}
        self._retry_at = {}
        try:
            while True:
                self._wake.clear()
                try:
                    await self._sync(conn)
                except ConnectionClosed:
                    return
                self._publish()
                if not await _wait_any(conn, self._sleep, self._wake, self._delay()):
                    return
        finally:
            self._connected = False

    def _delay(self) -> float | None:
        if not self._ids:
            return None
        now = self._now()
        due = [now + timedelta(seconds=FORECAST_RENEW_SECONDS)]
        due += [t for e, t in self._retry_at.items() if e in self._ids]
        due += [s.stamp + timedelta(seconds=FORECAST_RENEW_SECONDS) for s in self._subs.values()]
        return max((min(due) - now).total_seconds(), 0.0)

    async def _sync(self, conn: HAConnection) -> None:
        wanted = set(self._ids)
        for entity in sorted(self._subs.keys() - wanted):
            await self._unsubscribe(conn, entity)
        for entity in (
            self._types.keys() | self._entries.keys() | self._errors | self._unsupported
        ) - wanted:
            self._forget(entity)
        for entity in self._ids:
            await self._sync_one(conn, entity)

    def _forget(self, entity: str) -> None:
        for table in (self._types, self._entries, self._retry_at):
            table.pop(entity, None)
        self._errors.discard(entity)
        self._unsupported.discard(entity)

    async def _sync_one(self, conn: HAConnection, entity: str) -> None:
        features = self._features(entity)
        if features is None:  # unknown or unavailable: keep what is known, send nothing new
            kind = self._types.get(entity)
        else:
            kind = forecast_type(features)
            if kind is None:
                self._unsupported.add(entity)
                self._types.pop(entity, None)
                self._drop_data(entity)
                await self._unsubscribe(conn, entity)
                return
            self._unsupported.discard(entity)
        if kind is None:
            return
        sub = self._subs.get(entity)
        if self._types.get(entity) not in (None, kind):
            self._drop_data(entity)
            await self._unsubscribe(conn, entity)
            sub = None
        self._types[entity] = kind
        now = self._now()
        if sub is not None and (now - sub.stamp).total_seconds() >= FORECAST_RENEW_SECONDS:
            await self._unsubscribe(conn, entity)
            sub = None
        if sub is not None:
            return
        retry = self._retry_at.get(entity)
        if retry is not None and now < retry:
            return
        await self._subscribe(conn, entity, kind)

    def _drop_data(self, entity: str) -> None:
        self._entries.pop(entity, None)
        self._errors.discard(entity)
        self._retry_at.pop(entity, None)

    async def _subscribe(self, conn: HAConnection, entity: str, kind: str) -> None:
        self._tokens += 1
        token = self._tokens
        self._live[entity] = token

        def on_event(event: Any) -> None:
            self._receive(entity, token, kind, event)

        try:
            async with self._timeout_factory(FORECAST_TIMEOUT_SECONDS):
                sub_id = await conn.subscribe(
                    "weather/subscribe_forecast", on_event,
                    entity_id=entity, forecast_type=kind,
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
            self._subs[entity] = _Sub(sub_id, kind, token, self._now())
            self._retry_at.pop(entity, None)
            return
        self._live.pop(entity, None)
        self._errors.add(entity)
        self._retry_at[entity] = self._now() + timedelta(seconds=RETRY_SECONDS)

    async def _unsubscribe(self, conn: HAConnection, entity: str) -> None:
        self._live.pop(entity, None)
        sub = self._subs.pop(entity, None)
        if sub is None:
            return
        try:
            async with self._timeout_factory(FORECAST_TIMEOUT_SECONDS):
                await conn.unsubscribe(sub.sub_id)
        except TimeoutError:
            _log_once("unsubscribe timed out")
        except CommandError as exc:
            self._log_code(exc.code)
        except ConnectionClosed:
            raise
        except HAConnectionError:
            _log_once("unsubscribe failed")

    def _receive(self, entity: str, token: int, kind: str, event: Any) -> None:
        """One pushed payload; one of a dropped subscription is ignored."""
        if self._live.get(entity) != token:
            return
        sub = self._subs.get(entity)
        if sub is not None and sub.token == token:
            sub.stamp = self._now()
        entries = parse_forecast(event, kind)
        if entries is None:
            _log_once("forecast missing")
            self._errors.add(entity)
        else:
            self._entries[entity] = entries
            self._errors.discard(entity)
        self._publish()

    def _snapshot(self) -> ForecastSnapshot:
        forecasts = tuple(
            EntityForecast(e, self._types[e], self._entries[e])
            for e in self._ids if e in self._entries and e in self._types
        )
        return ForecastSnapshot(
            forecasts,
            tuple(e for e in self._ids if e in self._errors),
            tuple(e for e in self._ids if e in self._unsupported),
        )

    def _publish(self) -> None:
        snapshot = self._snapshot()
        if snapshot == self._published:
            return
        if self._published is None and snapshot == ForecastSnapshot():
            return  # nothing to show and nothing shown before
        self._published = snapshot
        try:
            self._sink.on_forecast(snapshot)
        except Exception as exc:
            log.error("forecast sink raised %s", type(exc).__name__)

    def _log_code(self, code: str) -> None:
        text = code if _CODE.fullmatch(code) else "unknown"
        if text not in self._codes and len(self._codes) < MAX_LOGGED_CODES:
            self._codes.add(text)
            log.warning("forecast: request refused: %s", text)


FORECAST_TYPES = ("hourly", "twice_daily", "daily")  # the type names a scenario may hold
FAKE_FORECAST_WAKE_SECONDS = 3600.0  # the fake answers again at least hourly (default)


def _moved(value: object, kind: str, shift: timedelta, days: int, zone: tzinfo) -> object:
    """An entry's `datetime` moved for the fake: hourly by `shift` (absolute time), the others by
    `days` whole local days (the local wall time stays). A naive value is read in `zone`; a value
    that is not a string or does not parse is returned unchanged and `parse_forecast` drops it."""
    if not isinstance(value, str):
        return value
    try:
        moment = datetime.fromisoformat(value.strip())
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=zone)
        if kind == "hourly":
            return (moment.astimezone(UTC) + shift).astimezone(zone).isoformat()
        local = moment.astimezone(zone).replace(tzinfo=None) + timedelta(days=days)
        return local.replace(tzinfo=zone).isoformat()
    except (ValueError, OverflowError):
        return value


class FakeForecast:
    """Answers the forecast of the radar card's weather entity from a scenario's `forecast.json`
    (fake mode, no network).

    `data` is `{"anchor": ISO datetime, "forecasts": {entity id: {type: [entries in the
    `weather/subscribe_forecast` shape]}}}`. Only the entities given to `set_entities` are
    answered. The type comes from `features(entity)` through `forecast_type`, as the live session
    chooses it: an entity whose features are unknown is not answered, one with no forecast bit is
    `unsupported`, one the file lacks or whose chosen type the file lacks is an `error` (not
    known). Every entry time is moved so the anchor falls on the hour of the injected now (hourly,
    by whole hours) or on its local day (daily and twice daily, by whole local days), so a scenario
    never depends on the date. Entries go through `parse_forecast`, as live ones do. `run()`
    answers once and again at the next local hour (at most hourly) on the injected sleep. The sink
    is told only when the snapshot changed.
    """

    def __init__(
        self,
        data: Mapping[str, Any],
        sink: ForecastSink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        time_zone: Callable[[], str | None] = lambda: None,
        features: Callable[[str], int | None] = lambda _entity: None,
    ) -> None:
        self._data = data
        self._sink = sink
        self._now = now
        self._sleep = sleep
        self._time_zone = time_zone
        self._features = features
        self._ids: tuple[str, ...] = ()
        self._published: ForecastSnapshot | None = None
        self.fetches = 0

    def set_entities(self, ids: tuple[str, ...]) -> None:
        self._ids = tuple(dict.fromkeys(ids))[:MAX_FORECAST_ENTITIES]

    def _anchor(self, zone: tzinfo) -> datetime | None:
        anchor = self._data.get("anchor")
        if not isinstance(anchor, str):
            return None
        try:
            moment = datetime.fromisoformat(anchor.strip())
        except ValueError:
            return None
        return moment.replace(tzinfo=zone) if moment.tzinfo is None else moment.astimezone(zone)

    def fetch(self) -> None:
        self.fetches += 1
        if not self._ids:
            return
        zone = load_zone(self._time_zone()) or UTC
        now = self._now().astimezone(zone)
        anchor = self._anchor(zone)
        shift = timedelta(0)
        days = 0
        if anchor is not None:
            hour = now.replace(minute=0, second=0, microsecond=0).astimezone(UTC)
            shift = hour - anchor.replace(minute=0, second=0, microsecond=0).astimezone(UTC)
            days = (now.date() - anchor.date()).days
        forecasts_raw = self._data.get("forecasts")
        forecasts: list[EntityForecast] = []
        errors: list[str] = []
        unsupported: list[str] = []
        for entity in self._ids:
            features = self._features(entity)
            if features is None:  # unknown, as live: send nothing
                continue
            kind = forecast_type(features)
            if kind is None:
                unsupported.append(entity)
                continue
            held = forecasts_raw.get(entity) if isinstance(forecasts_raw, Mapping) else None
            raw = held.get(kind) if isinstance(held, Mapping) else None
            if anchor is None or not isinstance(raw, list | tuple):
                errors.append(entity)
                continue
            moved = [
                {**item, "datetime": _moved(item.get("datetime"), kind, shift, days, zone)}
                if isinstance(item, Mapping) else item
                for item in raw
            ]
            entries = parse_forecast({"type": kind, "forecast": moved}, kind)
            if entries is None:
                errors.append(entity)
            else:
                forecasts.append(EntityForecast(entity, kind, entries))
        snapshot = ForecastSnapshot(tuple(forecasts), tuple(errors), tuple(unsupported))
        if snapshot != self._published:
            self._published = snapshot
            try:
                self._sink.on_forecast(snapshot)
            except Exception as exc:
                log.error("forecast sink raised %s", type(exc).__name__)

    def _delay(self) -> float:
        zone = load_zone(self._time_zone()) or UTC
        now = self._now().astimezone(zone)
        into = now.minute * 60 + now.second + now.microsecond / 1e6
        return min(max(3600.0 - into, 1.0), FAKE_FORECAST_WAKE_SECONDS)

    async def run(self) -> None:
        while True:
            self.fetch()
            await self._sleep(self._delay())
