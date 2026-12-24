"""Statistics requests and a bounded `recorder/statistics_during_period` parser (E18, M3.8).

Pure part, no network and no Qt. `collect_statistics(model)` reads the native statistics-graph
nodes of a dashboard and groups the statistic ids they name into frozen `StatRequest`s;
`statistics_command(request, now)` builds the one read-only WebSocket command (no `end_time`, no
`units`); `parse_statistics(result, request)` turns a result into `StatPoint` series, keeping only
the requested ids and types, dropping every non-finite or non-number value and bounding the
entries kept per series. Ids and values are never logged: a refusal logs a fixed word once.
"""

import asyncio
import logging
import math
import re
from collections.abc import Awaitable, Callable, Collection, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from time import monotonic as monotonic_time
from typing import Any, Protocol

from hapanel.engine.clocktext import load_zone
from hapanel.engine.ha.conn import CommandError, ConnectionClosed, HAConnection, HAConnectionError
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import Dashboard
from hapanel.engine.present.charts import StatPoint

log = logging.getLogger(__name__)

STATISTICS_COMMAND = "recorder/statistics_during_period"

PERIODS = ("5minute", "hour", "day", "week", "month")
STAT_TYPES = ("mean", "min", "max", "state", "sum", "change")
DEFAULT_PERIOD = "hour"  # auto, year and anything else become this (default, open to change)
DEFAULT_TYPES = STAT_TYPES  # the frontend default: all six types (hass_frontend 20260930.5)
DEFAULT_DAYS = 30  # the frontend default (hass_frontend 20260930.5)
MAX_STAT_IDS = 64  # distinct statistic ids per dashboard (default, open to change)
MAX_IDS_PER_REQUEST = 32  # (default, open to change)
MAX_REQUESTS = 8  # (default, open to change)
MAX_POINTS_PER_SERIES = 2048  # points kept per series, the newest kept (default, open to change)
MAX_ID_LENGTH = 255
FETCH_MINUTE = 20  # hourly fetch at HH:20:00 on the injected wall clock
FAST_SECONDS = 300.0  # while any request uses the 5minute period (default, open to change)
STATISTICS_TIMEOUT_SECONDS = 60.0  # per request; a slow recorder query (default, open to change)
MAX_LOGGED_CODES = 16
_CODE = re.compile(r"[a-z0-9_]{1,64}")
# week and month count as one point per day (a deliberate overcount; default, open to change)
_POINTS_PER_DAY = {"5minute": 288, "hour": 24, "day": 1, "week": 1, "month": 1}
_ID_RE = re.compile(r"[a-z0-9_]+\.[a-z0-9_]+")
_LOGGED: set[str] = set()


@dataclass(frozen=True)
class StatRequest:
    statistic_ids: tuple[str, ...]
    period: str
    types: tuple[str, ...]
    days: int


def _log_once(kind: str) -> None:
    if kind not in _LOGGED:
        _LOGGED.add(kind)
        log.warning("history: %s", kind)


def _is_entity_id(value: object) -> bool:
    return (
        isinstance(value, str)
        and len(value) <= MAX_ID_LENGTH
        and _ID_RE.fullmatch(value) is not None
    )


def _period(value: object) -> str:
    return value if isinstance(value, str) and value in PERIODS else DEFAULT_PERIOD


def _types(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        raw: tuple[object, ...] = (value,)
    elif isinstance(value, (list, tuple)):
        raw = tuple(value)
    else:
        return DEFAULT_TYPES
    wanted = {t for t in raw if isinstance(t, str) and t in STAT_TYPES}
    out = tuple(t for t in STAT_TYPES if t in wanted)
    return out or DEFAULT_TYPES


def _days(value: object, period: str) -> int:
    limit = max(1, MAX_POINTS_PER_SERIES // _POINTS_PER_DAY[period])
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        days = DEFAULT_DAYS
    else:
        days = math.ceil(value)
    return max(1, min(days, limit))


def card_entities(node_fields: Mapping[str, Any]) -> list[tuple[str, object]]:
    """(statistic id, configured name) of a statistics-graph card's `entities`, in order. Only
    entity-id form ids are taken; the name is the raw `name` of a map entry, else None."""
    raw = node_fields.get("entities")
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[tuple[str, object]] = []
    if len(raw) > MAX_STAT_IDS * 2:
        _log_once("statistic ids per card limit reached")
    for item in raw[:MAX_STAT_IDS * 2]:
        candidate = item.get("entity") if isinstance(item, Mapping) else item
        if isinstance(candidate, str) and _is_entity_id(candidate):
            out.append((candidate, item.get("name") if isinstance(item, Mapping) else None))
        elif isinstance(candidate, str):
            _log_once("external or malformed statistic id skipped")
    return out


def _entity_ids(node_fields: Mapping[str, Any]) -> list[str]:
    return [sid for sid, _name in card_entities(node_fields)]


def stat_params(node_fields: Mapping[str, Any]) -> tuple[str, tuple[str, ...], int]:
    """The (period, types, days) a statistics-graph card asks for, as `collect_statistics`
    groups them."""
    period = _period(node_fields.get("period"))
    return period, _types(node_fields.get("stat_types")), _days(
        node_fields.get("days_to_show"), period)


def collect_statistics(model: Dashboard) -> tuple[StatRequest, ...]:
    """The requests the dashboard needs: native statistics-graph nodes only, grouped by
    (period, types, days). Only entity-id form ids are taken (external `domain:name` statistic
    ids are skipped, default, open to change). Distinct ids, ids per request and requests are
    bounded."""
    groups: dict[tuple[str, tuple[str, ...], int], list[str]] = {}
    seen: set[str] = set()
    for node in model.live_nodes():
        if node.type != "statistics-graph" or node.card_class is not CardClass.NATIVE:
            continue
        period = _period(node.fields.get("period"))
        key = (period, _types(node.fields.get("stat_types")), _days(
            node.fields.get("days_to_show"), period))
        for eid in _entity_ids(node.fields):
            if eid not in seen:
                if len(seen) >= MAX_STAT_IDS:
                    _log_once("statistic id limit reached")
                    continue
                seen.add(eid)
            ids = groups.setdefault(key, [])
            if eid not in ids:
                ids.append(eid)
    requests: list[StatRequest] = []
    for (period, types, days), ids in groups.items():
        for start in range(0, len(ids), MAX_IDS_PER_REQUEST):
            requests.append(StatRequest(
                tuple(ids[start:start + MAX_IDS_PER_REQUEST]), period, types, days))
    if len(requests) > MAX_REQUESTS:
        _log_once("statistics request limit reached")
    return tuple(requests[:MAX_REQUESTS])


def statistics_command(request: StatRequest, now: datetime) -> dict[str, Any]:
    """The read-only command for `request`: no `end_time`, no `units`. `now` must be aware."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    start = now.astimezone(UTC) - timedelta(hours=24 * request.days + 1)
    return {
        "type": STATISTICS_COMMAND,
        "start_time": start.isoformat(),
        "statistic_ids": list(request.statistic_ids),
        "period": request.period,
        "types": list(request.types),
    }


def _number(value: object) -> float | None:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        out = float(value)
    except OverflowError:
        return None
    return out if math.isfinite(out) else None


def parse_statistics(
    result: object, request: StatRequest
) -> Mapping[tuple[str, str], tuple[StatPoint, ...]]:
    """Series for the requested ids and types. `start` is epoch milliseconds; a non-map result
    gives an empty mapping and a fixed word in the log, once. Values are never logged."""
    if not isinstance(result, Mapping):
        _log_once("statistics result is not a map")
        return {}
    out: dict[tuple[str, str], tuple[StatPoint, ...]] = {}
    for sid in request.statistic_ids:
        entries = result.get(sid)
        if not isinstance(entries, (list, tuple)):
            continue
        series: dict[str, list[StatPoint]] = {t: [] for t in request.types}
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            start = _number(entry.get("start"))
            if start is None:
                continue
            for stat_type, points in series.items():
                value = _number(entry.get(stat_type))
                if value is not None:
                    points.append(StatPoint(start / 1000.0, value))
        for stat_type, points in series.items():
            if points:
                newest = sorted(points, key=lambda p: p.t)[-MAX_POINTS_PER_SERIES:]
                out[(sid, stat_type)] = tuple(newest)
    return out


HISTORY_COMMAND = "history/history_during_period"
WINDROSE_TYPE = "custom:windrose-card"
DEFAULT_HISTORY_HOURS = 24  # PLAN.md 4.6 says one day (default, open to change)
MAX_HISTORY_HOURS = 168  # a longer period is cut to a week and reported (default, open to change)
MAX_HISTORY_REQUESTS = 8  # distinct entities over all windrose cards (default, open to change)
MAX_ROSE_BARS = 3  # speed bars under one rose, such as speed and gust (default, open to change)
MAX_HISTORY_POINTS = 40000  # points kept per series, the newest kept (UNVERIFIED)
MAX_STATE_LENGTH = 255  # a longer state is a gap (default, open to change)
MAX_PERIOD_CODE_LENGTH = 64
# The fork's CHECK_REGEX (PeriodCodeHelper.ts) without the month, quarter and year units, which
# are not offered here (default, open to change); the digits are bounded.
_PERIOD_CODE = re.compile(r"(?:[+-]\d{1,9}(?:mi|[shdw]))+")
_PERIOD_PART = re.compile(r"([+-])(\d+)(mi|[shdw])")
_UNIT_SECONDS = {"s": 1, "mi": 60, "h": 3600, "d": 86400, "w": 604800}
_GAP_STATES = frozenset({"unknown", "unavailable"})


@dataclass(frozen=True)
class HistoryRequest:
    entity_id: str
    hours: int


@dataclass(frozen=True)
class HistoryPoint:
    t: float  # epoch seconds
    state: str | None  # None is a gap (unknown, unavailable, empty or over-long)


@dataclass(frozen=True)
class HistorySeries:
    points: tuple[HistoryPoint, ...]
    truncated: bool


def _config_entity(value: object) -> str | None:
    """The entity id of a windrose entity config, None when absent, malformed or an `attribute`
    entity (states are fetched without attributes: a stated gap)."""
    if not isinstance(value, Mapping):
        return None
    entity = value.get("entity")
    if not _is_entity_id(entity):
        return None
    if value.get("attribute"):
        _log_once("attribute entity not requested")
        return None
    return str(entity)


def rose_speed_item(node_fields: Mapping[str, Any]) -> object:
    """The `windspeed_entities` item the rose takes its speed from: the first with
    `use_for_windrose: true`, else item 0 (the fork, CardConfigWrapper.ts:206); None without any."""
    speeds = node_fields.get("windspeed_entities")
    if not isinstance(speeds, (list, tuple)) or not speeds:
        return None
    for item in speeds[:MAX_HISTORY_REQUESTS * 8]:
        if isinstance(item, Mapping) and item.get("use_for_windrose") is True:
            return item
    return speeds[0]


def rose_entities(node_fields: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """(direction entity, speed entity) of a windrose card; None for one that is absent,
    malformed or configured with an `attribute`. The speed entity is `rose_speed_item`'s."""
    direction = _config_entity(node_fields.get("wind_direction_entity"))
    return direction, _config_entity(rose_speed_item(node_fields))


def rose_speeds(node_fields: Mapping[str, Any]) -> tuple[tuple[str, Mapping[str, Any]], ...]:
    """(entity, its config) for each speed bar of a windrose card, in card order: every usable
    `windspeed_entities` item, at most MAX_ROSE_BARS."""
    speeds = node_fields.get("windspeed_entities")
    if not isinstance(speeds, (list, tuple)):
        return ()
    found = ((_config_entity(item), item) for item in speeds[:MAX_ROSE_BARS])
    return tuple((entity, item) for entity, item in found if entity is not None)


def history_hours(node_fields: Mapping[str, Any]) -> tuple[int, bool]:
    """(hours, cut) a windrose card asks for. `data_period.period_back` in the fork's period
    code (units mi, s, h, d, w; -24h, -1d, -1d-6h); a missing period is 24 h, any other
    `data_period` option, a malformed or future code gives 24 h and one fixed log word. Rounded up
    to whole hours; above MAX_HISTORY_HOURS the period is cut and `cut` is True."""
    period = node_fields.get("data_period")
    if period is None or (isinstance(period, Mapping) and not period):
        return DEFAULT_HISTORY_HOURS, False
    code = period.get("period_back") if isinstance(period, Mapping) else None
    if (
        not isinstance(period, Mapping)
        or set(period) != {"period_back"}
        or not isinstance(code, str)
        or len(code) > MAX_PERIOD_CODE_LENGTH
        or _PERIOD_CODE.fullmatch(code) is None
    ):
        _log_once("history period option not supported")
        return DEFAULT_HISTORY_HOURS, False
    seconds = 0
    for sign, number, unit in _PERIOD_PART.findall(code):
        seconds += (1 if sign == "+" else -1) * int(number) * _UNIT_SECONDS[unit]
    if seconds >= 0:
        _log_once("history period option not supported")
        return DEFAULT_HISTORY_HOURS, False
    hours = max(1, math.ceil(-seconds / 3600))
    if hours > MAX_HISTORY_HOURS:
        return MAX_HISTORY_HOURS, True
    return hours, False


def collect_history(model: Dashboard) -> tuple[HistoryRequest, ...]:
    """The requests the live windrose cards need (placeholders and dropped pop-ups excluded):
    the direction, the speed entity and the speed bars of each, distinct (the longest period
    wins) and bounded to MAX_HISTORY_REQUESTS. A period cut to MAX_HISTORY_HOURS is logged once."""
    hours_by_id: dict[str, int] = {}
    for node in model.live_nodes():
        if node.type != WINDROSE_TYPE or node.card_class is not CardClass.DEGRADED:
            continue
        hours, cut = history_hours(node.fields)
        if cut:
            _log_once("history period cut")
        wanted = (*rose_entities(node.fields), *(eid for eid, _ in rose_speeds(node.fields)))
        for eid in wanted:
            if eid is None:
                continue
            if eid not in hours_by_id and len(hours_by_id) >= MAX_HISTORY_REQUESTS:
                _log_once("history request limit reached")
                continue
            hours_by_id[eid] = max(hours, hours_by_id.get(eid, 0))
    return tuple(HistoryRequest(eid, h) for eid, h in hours_by_id.items())


def history_command(request: HistoryRequest, now: datetime) -> dict[str, Any]:
    """The read-only command for `request`: one id, minimal and without attributes, no
    `end_time`. `now` must be aware."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    start = now.astimezone(UTC) - timedelta(hours=request.hours)
    return {
        "type": HISTORY_COMMAND,
        "start_time": start.isoformat(),
        "entity_ids": [request.entity_id],
        "minimal_response": True,
        "no_attributes": True,
    }


def _history_state(value: object) -> str | None:
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_STATE_LENGTH
        or value.strip().lower() in _GAP_STATES
    ):
        return None
    return value


def parse_history(result: object, request: HistoryRequest) -> HistorySeries | None:
    """The series of `request.entity_id` from compressed rows `{s, lu, lc?, a?}` (`lu` in epoch
    seconds, `lc` when `lu` is missing). Rows with a non-finite time are dropped, the rest
    sorted; the newest MAX_HISTORY_POINTS are kept and `truncated` set. A non-map result, rows
    that are not a list and rows of which none can be read are refused (None, one fixed word in
    the log); a map without the id, or with no rows, is known empty."""
    if not isinstance(result, Mapping):
        _log_once("history result is not a map")
        return None
    rows = result.get(request.entity_id, ())
    if not isinstance(rows, (list, tuple)):
        _log_once("history rows malformed")
        return None
    points: list[HistoryPoint] = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        t = _number(row.get("lu"))
        if t is None:
            t = _number(row.get("lc"))
        if t is None:
            continue
        points.append(HistoryPoint(t, _history_state(row.get("s"))))
    if rows and not points:
        _log_once("history rows malformed")
        return None
    points.sort(key=lambda p: p.t)
    truncated = len(points) > MAX_HISTORY_POINTS
    if truncated:
        _log_once("history series truncated")
        points = points[-MAX_HISTORY_POINTS:]
    return HistorySeries(tuple(points), truncated)


ENERGY_COMMAND_UNITS = {"energy": "kWh"}  # as the frontend sends
MAX_ENERGY_SOURCES = 16  # energy_sources entries read (default, open to change)
MAX_ENERGY_IDS = 32  # statistic ids kept over all five groups (default, open to change)
MAX_ENERGY_ID_LENGTH = 255  # (default, open to change)
MAX_KWH = 1e9  # per-hour input cap so the split stays finite (default, open to change)
_ENERGY_ID_RE = re.compile(r"[a-z0-9_]+[.:][a-z0-9_]+")  # entity id or external domain:name


@dataclass(frozen=True)
class EnergyPrefs:
    from_grid: tuple[str, ...] = ()
    to_grid: tuple[str, ...] = ()
    solar: tuple[str, ...] = ()
    to_battery: tuple[str, ...] = ()
    from_battery: tuple[str, ...] = ()


def _energy_ids(source: Mapping[str, Any], key: str, flows: str | None) -> list[str]:
    """Ids of `key` on the source itself and, for a grid, inside its `flows` list."""
    raw: list[object] = [source.get(key)]
    entries = source.get(flows) if flows else None
    if isinstance(entries, (list, tuple)):
        raw.extend(e.get(key) for e in entries[:MAX_ENERGY_IDS] if isinstance(e, Mapping))
    out: list[str] = []
    for item in raw:
        if item is None:
            continue
        if (
            isinstance(item, str)
            and len(item) <= MAX_ENERGY_ID_LENGTH
            and _ENERGY_ID_RE.fullmatch(item)
        ):
            out.append(item)
        else:
            _log_once("energy statistic id skipped")
    return out


def parse_energy_prefs(result: object) -> EnergyPrefs:
    """The statistic ids of the grid, solar and battery sources in an `energy/get_prefs` result.
    Gas, water and device consumption are ignored. A non-map result or a malformed
    `energy_sources` gives empty prefs and a fixed word in the log, once. Ids are never logged."""
    if not isinstance(result, Mapping):
        _log_once("energy prefs result is not a map")
        return EnergyPrefs()
    sources = result.get("energy_sources")
    if not isinstance(sources, (list, tuple)):
        if sources is not None:
            _log_once("energy sources malformed")
        return EnergyPrefs()
    if len(sources) > MAX_ENERGY_SOURCES:
        _log_once("energy source limit reached")
    groups: dict[str, list[str]] = {
        "from_grid": [], "to_grid": [], "solar": [], "to_battery": [], "from_battery": [],
    }
    for source in sources[:MAX_ENERGY_SOURCES]:
        if not isinstance(source, Mapping):
            continue
        kind = source.get("type")
        if kind == "grid":
            groups["from_grid"] += _energy_ids(source, "stat_energy_from", "flow_from")
            groups["to_grid"] += _energy_ids(source, "stat_energy_to", "flow_to")
        elif kind == "solar":
            groups["solar"] += _energy_ids(source, "stat_energy_from", None)
        elif kind == "battery":
            groups["from_battery"] += _energy_ids(source, "stat_energy_from", None)
            groups["to_battery"] += _energy_ids(source, "stat_energy_to", None)
    kept: dict[str, tuple[str, ...]] = {}
    total = 0
    for name, ids in groups.items():
        unique = list(dict.fromkeys(ids))
        room = MAX_ENERGY_IDS - total
        if len(unique) > room:
            _log_once("energy id limit reached")
            unique = unique[:room]
        total += len(unique)
        kept[name] = tuple(unique)
    return EnergyPrefs(**kept)


def energy_day_window(now: datetime, time_zone: str | None) -> tuple[datetime, datetime]:
    """Local midnight to the next local midnight (UTC datetimes) in `time_zone`, UTC when the
    zone is unknown. A 23 h or 25 h day on a DST change keeps its real length. `now` must be
    aware."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    zone = load_zone(time_zone) or UTC
    day = now.astimezone(zone).date()
    start = datetime.combine(day, time(), tzinfo=zone)
    end = datetime.combine(day + timedelta(days=1), time(), tzinfo=zone)
    return start.astimezone(UTC), end.astimezone(UTC)


def energy_command(prefs: EnergyPrefs, window: tuple[datetime, datetime]) -> dict[str, Any]:
    """The read-only hourly `change` request for the ids in `prefs` over `window`, in kWh as the
    frontend asks. Ids are deduplicated and bounded."""
    ids: list[str] = []
    for group in (
        prefs.from_grid, prefs.to_grid, prefs.solar, prefs.to_battery, prefs.from_battery
    ):
        for sid in group:
            if sid not in ids and len(ids) < MAX_ENERGY_IDS:
                ids.append(sid)
    start, end = window
    if start.tzinfo is None or end.tzinfo is None:
        raise ValueError("window must be timezone-aware")
    return {
        "type": STATISTICS_COMMAND,
        "start_time": start.astimezone(UTC).isoformat(),
        "end_time": end.astimezone(UTC).isoformat(),
        "statistic_ids": ids,
        "period": "hour",
        "types": ["change"],
        "units": dict(ENERGY_COMMAND_UNITS),
    }


def needs_energy(model: Dashboard) -> bool:
    """True when a live node is a non-placeholder native energy-usage-graph."""
    return any(
        n.type == "energy-usage-graph" and n.card_class is CardClass.NATIVE
        for n in model.live_nodes()
    )


@dataclass(frozen=True)
class HourSplit:
    used_solar: float
    used_grid: float
    used_battery: float
    used_total: float
    grid_to_battery: float
    battery_to_grid: float
    solar_to_battery: float
    solar_to_grid: float


def split_hour(
    from_grid: float, to_grid: float, solar: float, to_battery: float, from_battery: float
) -> HourSplit:
    """The frontend's hourly consumption split (hass_frontend 20260930.5, chunk 96523, `yt`).
    Negative inputs count as 0 and each is capped at `MAX_KWH`, so every result is finite.
    NaN, infinities and non-numbers are refused with ValueError before the split."""
    values = (from_grid, to_grid, solar, to_battery, from_battery)
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError("energy value must be a finite number")
    n, e, r, o, s = (min(max(float(v), 0.0), MAX_KWH) for v in values)
    total = n + r + s - e - o
    c = max(total, 0.0)
    i = 0.0
    x = max(0.0, min(o, n - c))  # grid charges the battery
    i += x
    o -= x
    n -= x
    solar_to_battery = min(r, o)
    o -= solar_to_battery
    r -= solar_to_battery
    solar_to_grid = min(r, e)
    e -= solar_to_grid
    r -= solar_to_grid
    battery_to_grid = min(s, e)
    s -= battery_to_grid
    g = min(n, o)
    i += g
    n -= g
    used_solar = min(c, r)
    c -= used_solar
    used_battery = min(s, c)
    c -= used_battery
    return HourSplit(
        used_solar=used_solar,
        used_grid=min(c, n),
        used_battery=used_battery,
        used_total=total,
        grid_to_battery=i,
        battery_to_grid=battery_to_grid,
        solar_to_battery=solar_to_battery,
        solar_to_grid=solar_to_grid,
    )


Snapshot = Mapping[tuple[str, str], tuple[StatPoint, ...]]


class StatisticsSink(Protocol):
    """Receives the merged series whenever they change."""

    def on_statistics(self, snapshot: Snapshot) -> None: ...


def next_fetch_delay(now: datetime) -> float:
    """Seconds from `now` (aware) to the next HH:20:00, strictly later than `now`."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    target = now.replace(minute=FETCH_MINUTE, second=0, microsecond=0)
    if target <= now:
        target += timedelta(hours=1)
    return (target - now).total_seconds()


def fetch_interval(requests: tuple[StatRequest, ...], now: datetime) -> float:
    """Seconds to the next fetch: FAST_SECONDS while a request uses the 5minute period, else the
    time to the next HH:20:00 of `now`."""
    if any(r.period == "5minute" for r in requests):
        return FAST_SECONDS
    return next_fetch_delay(now)


def _plain_number(value: object) -> bool:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # an int too large for a float
        return False


class FakeStatistics:
    """Answers the same requests from a scenario's `statistics.json` (fake mode, no network).

    `data` maps a statistic id to HA-shaped entries (`start` in epoch milliseconds, then the
    types). `run()` answers every request once through `parse_statistics`, then again on the
    fetcher's schedule (`fetch_interval` on the injected wall clock, waited on the injected
    sleep). The sink is told only when the merged series changed, as the fetcher does. Only ids
    named by the requests are read.
    """

    def __init__(
        self,
        data: Mapping[str, Any],
        sink: StatisticsSink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._data = data
        self._sink = sink
        self._now = now
        self._sleep = sleep
        self._requests: tuple[StatRequest, ...] = ()
        self._published: Snapshot = {}
        self.fetches = 0

    def set_requests(self, requests: tuple[StatRequest, ...]) -> None:
        self._requests = tuple(requests)

    def _shifted(self) -> Mapping[str, Any]:
        """The fixture with every `start` moved so its newest entry is the current hour: a
        scenario's graphs keep drawing whatever the date (its times are only a shape)."""
        starts = [
            entry["start"]
            for entries in self._data.values() if isinstance(entries, list)
            for entry in entries
            if isinstance(entry, Mapping) and _plain_number(entry.get("start"))
        ]
        if not starts:
            return self._data
        hour = self._now().replace(minute=0, second=0, microsecond=0)
        shift = hour.timestamp() * 1000.0 - max(starts)
        return {
            sid: [
                {**entry, "start": entry["start"] + shift}
                if isinstance(entry, Mapping) and _plain_number(entry.get("start")) else entry
                for entry in entries
            ] if isinstance(entries, list) else entries
            for sid, entries in self._data.items()
        }

    def fetch(self) -> None:
        self.fetches += 1
        data = self._shifted()
        merged: dict[tuple[str, str], tuple[StatPoint, ...]] = {}
        for request in self._requests:
            merged.update(parse_statistics(data, request))
        if merged != self._published:
            self._published = merged
            self._sink.on_statistics(merged)

    async def run(self) -> None:
        while True:
            self.fetch()
            await self._sleep(fetch_interval(self._requests, self._now()))


class StatisticsFetcher:
    """Polls `recorder/statistics_during_period` over the live connection (E18, M3.8).

    One fetch right after the hand-off on every connection, then at HH:20:00 (every 300 s while
    a request uses the 5minute period), and again when `set_requests` changes the set. Requests
    go one at a time, so it never adds more than one outstanding command. A CommandError keeps
    that request's last series and logs its code once per code; a malformed result is logged
    with a fixed word once. Neither ends the session; only the socket closing does. Statistic
    ids come only from `set_requests` (the model); values are never logged.
    """

    def __init__(
        self,
        sink: StatisticsSink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeout_factory: Callable[
            [float], AbstractAsyncContextManager[object]
        ] = asyncio.timeout,
        monotonic: Callable[[], float] = monotonic_time,
    ) -> None:
        self._sink = sink
        self._now = now
        self._monotonic = monotonic
        self._sleep = sleep
        self._timeout_factory = timeout_factory
        self._requests: tuple[StatRequest, ...] = ()
        self._results: dict[StatRequest, Snapshot] = {}
        self._good: dict[StatRequest, float] = {}  # monotonic time of each last good answer
        self._published: Snapshot = {}
        self._codes: set[str] = set()
        self._wake = asyncio.Event()
        self._connected = False

    def set_requests(self, requests: tuple[StatRequest, ...]) -> None:
        requests = tuple(requests)
        if requests == self._requests:
            return
        self._requests = requests
        keep = set(requests)
        self._results = {r: v for r, v in self._results.items() if r in keep}
        self._good = {r: t for r, t in self._good.items() if r in keep}
        if self._connected:
            self._wake.set()

    def data_age(self, statistic_ids: Collection[str]) -> float | None:
        """Seconds since the oldest last good answer of the requests that hold these ids; not
        moved by a change of the wall clock."""
        ids = set(statistic_ids)
        good = [t for r, t in self._good.items() if not ids.isdisjoint(r.statistic_ids)]
        return self._monotonic() - min(good) if good else None

    def _interval(self) -> float:
        return fetch_interval(self._requests, self._now())

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor-side task: fetch, wait for the next time, until the socket closes."""
        self._connected = True
        try:
            while True:
                self._wake.clear()
                try:
                    await self._fetch_all(conn)
                except ConnectionClosed:
                    return
                self._publish()
                if not await self._wait(conn, self._interval()):
                    return
        finally:
            self._connected = False

    async def _wait(self, conn: HAConnection, delay: float) -> bool:
        """True when the delay passed or the set changed; False when the socket closed."""
        tasks = [
            asyncio.ensure_future(self._sleep(delay)),
            asyncio.ensure_future(self._wake.wait()),
            asyncio.ensure_future(conn.wait_closed()),
        ]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            return not tasks[2].done()
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def _fetch_all(self, conn: HAConnection) -> None:
        for request in tuple(self._requests):
            command = statistics_command(request, self._now())
            kind = command.pop("type")
            try:
                # A request HA never answers must not stop every later refresh.
                async with self._timeout_factory(STATISTICS_TIMEOUT_SECONDS):
                    result = await conn.send_command(kind, **command)
            except TimeoutError:
                _log_once("statistics request timed out")
                continue
            except CommandError as exc:
                self._log_code(exc.code)
                continue
            except ConnectionClosed:
                raise
            except HAConnectionError:
                _log_once("statistics request failed")
                continue
            if not isinstance(result, Mapping):
                _log_once("statistics result malformed")
                continue
            self._results[request] = parse_statistics(result, request)
            self._good[request] = self._monotonic()

    def _log_code(self, code: str) -> None:
        text = code if _CODE.fullmatch(code) else "unknown"
        if text not in self._codes and len(self._codes) < MAX_LOGGED_CODES:
            self._codes.add(text)
            log.warning("history: statistics request refused: %s", text)

    def _publish(self) -> None:
        merged: dict[tuple[str, str], tuple[StatPoint, ...]] = {}
        for request in self._requests:
            merged.update(self._results.get(request, {}))
        if merged != self._published:
            self._published = merged
            self._sink.on_statistics(merged)


ENERGY_TIMEOUT_SECONDS = 60.0  # per request (default, open to change)
ENERGY_PREFS_COMMAND = "energy/get_prefs"


@dataclass(frozen=True)
class EnergySnapshot:
    """The energy prefs, the hourly `change` series of their ids and the day they cover."""

    prefs: EnergyPrefs
    series: Snapshot
    day_start: datetime
    day_end: datetime


class EnergySink(Protocol):
    """Receives the energy snapshot whenever it changes."""

    def on_energy(self, snapshot: EnergySnapshot) -> None: ...


async def _wait_any(
    conn: HAConnection,
    sleep: Callable[[float], Awaitable[None]],
    wake: asyncio.Event,
    delay: float | None,
) -> bool:
    """True when the delay passed or `wake` was set; False when the socket closed. A delay of
    None waits only for the wake or the close."""
    tasks = [asyncio.ensure_future(wake.wait()), asyncio.ensure_future(conn.wait_closed())]
    if delay is not None:
        tasks.append(asyncio.ensure_future(sleep(delay)))
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        return not tasks[1].done()
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def energy_delay(now: datetime, time_zone: str | None) -> float:
    """Seconds to the next HH:20 or the next local midnight, whichever comes first."""
    _start, end = energy_day_window(now, time_zone)
    return min(next_fetch_delay(now), (end - now).total_seconds())


class FakeEnergy:
    """Answers the energy fetch from a scenario's `energy.json` (fake mode, no network).

    `data` is `{"prefs": <get_prefs result>, "statistics": {id: [{start, change}]}}`. Every fetch
    reads the prefs through `parse_energy_prefs`, moves every `start` by whole hours so the
    newest entry is the current hour of the injected clock, keeps only the entries inside
    today's window and reads them through `parse_statistics`, so a scenario never depends on the
    date. `run()` fetches once, then at the fetcher's times (`energy_delay`) on the injected
    sleep. The sink is told only when the snapshot changed.
    """

    def __init__(
        self,
        data: Mapping[str, Any],
        sink: EnergySink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        time_zone: Callable[[], str | None] = lambda: None,
    ) -> None:
        self._data = data
        self._sink = sink
        self._now = now
        self._sleep = sleep
        self._time_zone = time_zone
        self._published: EnergySnapshot | None = None
        self.fetches = 0

    def _shifted(self, window: tuple[datetime, datetime]) -> dict[str, list[Any]]:
        stats = self._data.get("statistics")
        if not isinstance(stats, Mapping):
            return {}
        starts = [
            e["start"]
            for entries in stats.values() if isinstance(entries, (list, tuple))
            for e in entries
            if isinstance(e, Mapping) and _plain_number(e.get("start"))
        ]
        hour_ms = 3_600_000.0
        shift = 0.0
        if starts:
            now_hour = self._now().replace(minute=0, second=0, microsecond=0)
            shift = round((now_hour.timestamp() * 1000.0 - max(starts)) / hour_ms) * hour_ms
        low, high = window[0].timestamp() * 1000.0, window[1].timestamp() * 1000.0
        out: dict[str, list[Any]] = {}
        for sid, entries in stats.items():
            if not isinstance(entries, (list, tuple)):
                continue
            out[sid] = [
                {**e, "start": e["start"] + shift}
                for e in entries
                if isinstance(e, Mapping) and _plain_number(e.get("start"))
                and low <= e["start"] + shift < high
            ]
        return out

    def fetch(self) -> None:
        self.fetches += 1
        prefs = parse_energy_prefs(self._data.get("prefs"))
        window = energy_day_window(self._now(), self._time_zone())
        command = energy_command(prefs, window)
        request = StatRequest(tuple(command["statistic_ids"]), "hour", ("change",), 1)
        series = parse_statistics(self._shifted(window), request) if request.statistic_ids else {}
        snapshot = EnergySnapshot(prefs, series, window[0], window[1])
        if snapshot != self._published:
            self._published = snapshot
            self._sink.on_energy(snapshot)

    async def run(self) -> None:
        while True:
            self.fetch()
            await self._sleep(energy_delay(self._now(), self._time_zone()))


class EnergyFetcher:
    """Reads `energy/get_prefs` and today's hourly energy statistics over the live connection
    (E18 EnergyPrefs, M3.9).

    While enabled, each connection fetches the prefs and then the `change` statistics of their
    ids for the local day, again at the next HH:20 or the next local midnight (whichever comes
    first) and whenever `set_enabled` turns true. One request is outstanding at a time and each
    runs under its own timeout. A CommandError (`not_found` when energy is not configured)
    keeps the last snapshot and logs its code once per code; a timeout or a malformed result
    logs a fixed word once. Neither ends the session; only the socket closing does. The sink is
    told only when the snapshot changed. Ids and values are never logged.
    """

    def __init__(
        self,
        sink: EnergySink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeout_factory: Callable[
            [float], AbstractAsyncContextManager[object]
        ] = asyncio.timeout,
        time_zone: Callable[[], str | None] = lambda: None,
        monotonic: Callable[[], float] = monotonic_time,
    ) -> None:
        self._sink = sink
        self._now = now
        self._monotonic = monotonic
        self._sleep = sleep
        self._timeout_factory = timeout_factory
        self._time_zone = time_zone
        self._enabled = False
        self._published: EnergySnapshot | None = None
        self._good: float | None = None  # monotonic time of the last good answer
        self._codes: set[str] = set()
        self._wake = asyncio.Event()
        self._connected = False

    def data_age(self) -> float | None:
        """Seconds since the last good answer; not moved by a change of the wall clock."""
        return None if self._good is None else self._monotonic() - self._good

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if self._connected:
            self._wake.set()

    def _delay(self) -> float:
        return energy_delay(self._now(), self._time_zone())

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor-side task: fetch, wait for the next time, until the socket closes."""
        self._connected = True
        try:
            while True:
                self._wake.clear()
                if self._enabled:
                    try:
                        await self._fetch(conn)
                    except ConnectionClosed:
                        return
                delay = self._delay() if self._enabled else None
                if not await _wait_any(conn, self._sleep, self._wake, delay):
                    return
        finally:
            self._connected = False

    async def _request(
        self, conn: HAConnection, kind: str, **fields: Any
    ) -> Mapping[str, Any] | None:
        """The result map of one command, or None after a logged failure."""
        try:
            async with self._timeout_factory(ENERGY_TIMEOUT_SECONDS):
                result = await conn.send_command(kind, **fields)
        except TimeoutError:
            _log_once("energy request timed out")
            return None
        except CommandError as exc:
            self._log_code(exc.code)
            return None
        except ConnectionClosed:
            raise
        except HAConnectionError:
            _log_once("energy request failed")
            return None
        if not isinstance(result, Mapping):
            _log_once("energy result malformed")
            return None
        return result

    async def _fetch(self, conn: HAConnection) -> None:
        prefs_result = await self._request(conn, ENERGY_PREFS_COMMAND)
        if prefs_result is None:
            return
        prefs = parse_energy_prefs(prefs_result)
        if not isinstance(prefs_result.get("energy_sources"), (list, tuple)):
            return  # malformed: keep the last snapshot
        window = energy_day_window(self._now(), self._time_zone())
        command = energy_command(prefs, window)
        series: Snapshot = {}
        if command["statistic_ids"]:
            kind = command.pop("type")
            result = await self._request(conn, kind, **command)
            if result is None:
                return
            request = StatRequest(tuple(command["statistic_ids"]), "hour", ("change",), 1)
            series = parse_statistics(result, request)
        snapshot = EnergySnapshot(prefs, series, window[0], window[1])
        self._good = self._monotonic()
        if snapshot != self._published:
            self._published = snapshot
            try:
                self._sink.on_energy(snapshot)
            except Exception as exc:  # must not end the hand-off with every other session
                log.error("energy sink raised %s", type(exc).__name__)

    def _log_code(self, code: str) -> None:
        text = code if _CODE.fullmatch(code) else "unknown"
        if text not in self._codes and len(self._codes) < MAX_LOGGED_CODES:
            self._codes.add(text)
            log.warning("history: energy request refused: %s", text)


# The card's refresh_interval is ignored: a stated gap (default, open to change).
HISTORY_SECONDS = 900.0
HISTORY_TIMEOUT_SECONDS = 60.0  # per request (default, open to change)


@dataclass(frozen=True)
class HistorySnapshot:
    """The last good series per (entity id, hours). A request that never answered is absent, so
    unknown differs from a known empty series."""

    series: Mapping[tuple[str, int], HistorySeries]

    def get(self, entity_id: str, hours: int) -> HistorySeries | None:
        return self.series.get((entity_id, hours))


class HistorySink(Protocol):
    """Receives the snapshot whenever a series changed."""

    def on_history(self, snapshot: HistorySnapshot) -> None: ...


def _row_time(row: object) -> float | None:
    if not isinstance(row, Mapping):
        return None
    t = _number(row.get("lu"))
    return t if t is not None else _number(row.get("lc"))


def _merge(results: Mapping[HistoryRequest, HistorySeries]) -> HistorySnapshot:
    return HistorySnapshot({(r.entity_id, r.hours): s for r, s in results.items()})


class FakeHistory:
    """Answers the same requests from a scenario's `history.json` (fake mode, no network).

    `data` maps an entity id to HA-shaped compressed rows `{s, lu}`. Every fetch moves all times
    by one shift so the newest row of the fixture falls at the injected now, so a scenario never
    depends on the date, then reads each request through `parse_history`. `run()` fetches once,
    then every HISTORY_SECONDS on the injected sleep. The sink is told only when a series changed.
    """

    def __init__(
        self,
        data: Mapping[str, Any],
        sink: HistorySink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._data = data
        self._sink = sink
        self._now = now
        self._sleep = sleep
        self._requests: tuple[HistoryRequest, ...] = ()
        self._published: HistorySnapshot | None = None
        self.fetches = 0

    def set_requests(self, requests: tuple[HistoryRequest, ...]) -> None:
        self._requests = tuple(requests)

    def _shifted(self) -> dict[str, list[Any]]:
        times = [
            t
            for rows in self._data.values() if isinstance(rows, (list, tuple))
            for t in map(_row_time, rows) if t is not None
        ]
        shift = self._now().timestamp() - max(times) if times else 0.0
        out: dict[str, list[Any]] = {}
        for eid, rows in self._data.items():
            if not isinstance(rows, (list, tuple)):
                continue
            moved: list[Any] = []
            for row in rows:
                t = _row_time(row)
                if t is None or not isinstance(row, Mapping):
                    continue
                moved.append({"s": row.get("s"), "lu": t + shift})
            out[eid] = moved
        return out

    def fetch(self) -> None:
        self.fetches += 1
        data = self._shifted()
        results: dict[HistoryRequest, HistorySeries] = {}
        for request in self._requests:
            series = parse_history(data, request)
            if series is not None:
                results[request] = series
        snapshot = _merge(results)
        if snapshot != self._published:
            self._published = snapshot
            self._sink.on_history(snapshot)

    async def run(self) -> None:
        while True:
            self.fetch()
            await self._sleep(HISTORY_SECONDS)


class HistoryFetcher:
    """Polls `history/history_during_period` over the live connection (M3.10).

    One fetch right after the hand-off on every connection, then every HISTORY_SECONDS and again
    when `set_requests` changes the set; nothing is sent for an empty set. Requests go one at a
    time, each under HISTORY_TIMEOUT_SECONDS. A CommandError, a timeout or a malformed result
    keeps that request's last good series and is retried on the schedule; the code of a
    CommandError is logged once per code. Only the socket closing ends the session. The sink is
    told only when a series changed, and a sink that raises is logged by type name only. Entity
    ids and states are never logged.
    """

    def __init__(
        self,
        sink: HistorySink,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeout_factory: Callable[
            [float], AbstractAsyncContextManager[object]
        ] = asyncio.timeout,
        monotonic: Callable[[], float] = monotonic_time,
    ) -> None:
        self._sink = sink
        self._now = now
        self._monotonic = monotonic
        self._sleep = sleep
        self._timeout_factory = timeout_factory
        self._requests: tuple[HistoryRequest, ...] = ()
        self._results: dict[HistoryRequest, HistorySeries] = {}
        self._published: HistorySnapshot | None = None
        self._good: dict[HistoryRequest, float] = {}  # monotonic time of each last good answer
        self._codes: set[str] = set()
        self._wake = asyncio.Event()
        self._connected = False

    def set_requests(self, requests: tuple[HistoryRequest, ...]) -> None:
        requests = tuple(requests)
        if requests == self._requests:
            return
        self._requests = requests
        keep = set(requests)
        self._results = {r: s for r, s in self._results.items() if r in keep}
        self._good = {r: t for r, t in self._good.items() if r in keep}
        if self._connected:
            self._wake.set()

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor-side task: fetch, wait for the next time, until the socket closes."""
        self._connected = True
        try:
            while True:
                self._wake.clear()
                if self._requests:
                    try:
                        await self._fetch_all(conn)
                    except ConnectionClosed:
                        return
                    self._publish()
                delay = HISTORY_SECONDS if self._requests else None
                if not await _wait_any(conn, self._sleep, self._wake, delay):
                    return
        finally:
            self._connected = False

    async def _fetch_all(self, conn: HAConnection) -> None:
        for request in tuple(self._requests):
            command = history_command(request, self._now())
            kind = command.pop("type")
            try:
                async with self._timeout_factory(HISTORY_TIMEOUT_SECONDS):
                    result = await conn.send_command(kind, **command)
            except TimeoutError:
                _log_once("history request timed out")
                continue
            except CommandError as exc:
                self._log_code(exc.code)
                continue
            except ConnectionClosed:
                raise
            except HAConnectionError:
                _log_once("history request failed")
                continue
            series = parse_history(result, request)
            if series is None:
                continue  # malformed: parse_history logged it, the last series stays
            self._results[request] = series
            self._good[request] = self._monotonic()

    def data_age(self, entity_ids: Collection[str]) -> float | None:
        """Seconds since the oldest last good answer for these entities; not moved by a change of
        the wall clock."""
        good = [t for r, t in self._good.items() if r.entity_id in entity_ids]
        return self._monotonic() - min(good) if good else None

    def _log_code(self, code: str) -> None:
        text = code if _CODE.fullmatch(code) else "unknown"
        if text not in self._codes and len(self._codes) < MAX_LOGGED_CODES:
            self._codes.add(text)
            log.warning("history: history request refused: %s", text)

    def _publish(self) -> None:
        snapshot = _merge({r: self._results[r] for r in self._requests if r in self._results})
        if snapshot == self._published or (self._published is None and not snapshot.series):
            return
        self._published = snapshot
        try:
            self._sink.on_history(snapshot)
        except Exception as exc:  # must not end the hand-off with every other session
            log.error("history sink raised %s", type(exc).__name__)
