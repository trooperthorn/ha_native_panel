"""Weather forecast entries, the forecast type and the forecast entity (E19 pure part, M3.11).

No network and no Qt. `parse_forecast` turns a `weather/subscribe_forecast` event into frozen
`ForecastEntry`s; `forecast_type` picks the kind from `supported_features`; `forecast_entity`
and `collect_forecasts` name the one weather entity a live radar card needs. Text is plain and
bounded. Skips log a fixed word once per kind and never a value.
"""

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import Dashboard
from hapanel.engine.layout import is_radar_card, radar_has_strip

log = logging.getLogger(__name__)

MAX_FORECAST_ENTRIES = 72  # entries kept from one event (default, open to change)
MAX_CONDITION = 32  # (default, open to change)
MAX_TIME_LENGTH = 64
MAX_ID_LENGTH = 255
FEATURE_DAILY = 1
FEATURE_HOURLY = 2
FEATURE_TWICE_DAILY = 4
_BIDI = dict.fromkeys(
    [0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)]
)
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


def forecast_entity(model: Dashboard) -> str | None:
    """The entity of the first live, non-placeholder `weather-forecast` card in `live_nodes()`
    order (default, open to change: the weatherwise card has no entity option). None when there
    is no such card or its entity is not a `weather.` id."""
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


def collect_forecasts(model: Dashboard) -> tuple[str, ...]:
    """The weather entity to subscribe a forecast for: `forecast_entity` when a live radar card
    with a strip exists, else nothing."""
    if not any(is_radar_card(n) and radar_has_strip(n) for n in model.live_nodes()):
        return ()
    entity = forecast_entity(model)
    return (entity,) if entity else ()
