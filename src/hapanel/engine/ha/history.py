"""Statistics requests and a bounded `recorder/statistics_during_period` parser (E18, M3.8).

Pure part, no network and no Qt. `collect_statistics(model)` reads the native statistics-graph
nodes of a dashboard and groups the statistic ids they name into frozen `StatRequest`s;
`statistics_command(request, now)` builds the one read-only WebSocket command (no `end_time`, no
`units`); `parse_statistics(result, request)` turns a result into `StatPoint` series, keeping only
the requested ids and types, dropping every non-finite or non-number value and bounding the
entries kept per series. Ids and values are never logged: a refusal logs a fixed word once.
"""

import logging
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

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


def _entity_ids(node_fields: Mapping[str, Any]) -> list[str]:
    raw = node_fields.get("entities")
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[str] = []
    if len(raw) > MAX_STAT_IDS * 2:
        _log_once("statistic ids per card limit reached")
    for item in raw[:MAX_STAT_IDS * 2]:
        candidate = item.get("entity") if isinstance(item, Mapping) else item
        if isinstance(candidate, str) and _is_entity_id(candidate):
            out.append(candidate)
        elif isinstance(candidate, str):
            _log_once("external or malformed statistic id skipped")
    return out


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
