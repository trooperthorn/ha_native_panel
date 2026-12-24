"""E19 pure part: the forecast parser, the type choice and the forecast entity (M3.11)."""

import json
import logging
from dataclasses import dataclass
from typing import Any

import pytest

import hapanel.engine.ha.forecast as fc
from hapanel.engine.ha.forecast import (
    MAX_FORECAST_ENTRIES,
    ForecastEntry,
    collect_forecasts,
    forecast_entity,
    forecast_type,
    parse_forecast,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.importer.model import Dashboard, PolicyInputs, build_model

NOW = "2026-12-20T10:00:00+00:00"


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


@pytest.fixture(autouse=True)
def _fresh_log_state() -> None:
    fc._LOGGED.clear()


def _event(forecast: Any, kind: str = "hourly") -> dict[str, Any]:
    return {"type": kind, "forecast": forecast}


@pytest.mark.parametrize(
    ("features", "expected"),
    [
        (0, None), (1, "daily"), (2, "hourly"), (3, "hourly"), (4, "twice_daily"),
        (6, "hourly"), (7, "hourly"), (5, "twice_daily"),
        (None, None), (True, None), ("2", None), (2.0, None),
    ],
)
def test_forecast_type_table(features: object, expected: str | None) -> None:
    assert forecast_type(features) == expected


def test_a_good_entry_is_parsed() -> None:
    result = parse_forecast(_event([
        {"datetime": NOW, "condition": "sunny", "temperature": 21.5, "templow": 10,
         "precipitation_probability": 30, "is_daytime": True, "wind_speed": 4},
    ]), "hourly")
    assert result == (ForecastEntry(NOW, "sunny", 21.5, 10.0, 30.0, True),)


@pytest.mark.parametrize(
    "event",
    [None, "x", [], {}, _event(None), _event("rain"), _event({"a": 1}), _event([1], "daily")],
)
def test_null_non_list_and_wrong_type_are_refused(event: object) -> None:
    assert parse_forecast(event, "hourly") is None


def test_an_empty_list_is_known_empty() -> None:
    assert parse_forecast(_event([]), "hourly") == ()


def test_a_list_of_only_malformed_entries_is_refused(caplog: pytest.LogCaptureFixture) -> None:
    bad = [None, 3, "x", {}, {"datetime": 5}, {"datetime": "tomorrow"}, {"datetime": ""}]
    with caplog.at_level(logging.WARNING):
        assert parse_forecast(_event(bad), "hourly") is None
    assert [r.getMessage() for r in caplog.records] == [
        "forecast: malformed entry skipped", "forecast: no usable entry",
    ]


def test_malformed_entries_are_skipped_among_good_ones() -> None:
    result = parse_forecast(_event([None, {"datetime": NOW}, {"datetime": "no"}]), "hourly")
    assert result == (ForecastEntry(NOW),)


def test_the_entry_count_is_bounded(caplog: pytest.LogCaptureFixture) -> None:
    entries = [{"datetime": NOW} for _ in range(MAX_FORECAST_ENTRIES + 20)]
    with caplog.at_level(logging.WARNING):
        result = parse_forecast(_event(entries), "hourly")
        assert result is not None and len(result) == MAX_FORECAST_ENTRIES
        parse_forecast(_event(entries), "hourly")
    assert [r.getMessage() for r in caplog.records] == ["forecast: entry limit reached"]


def test_nan_infinities_bools_and_long_strings_are_dropped() -> None:
    result = parse_forecast(_event([{
        "datetime": NOW, "condition": "c" * 500, "temperature": float("nan"),
        "templow": float("inf"), "precipitation_probability": True, "is_daytime": 1,
    }, {"datetime": NOW, "condition": 5, "temperature": "20", "templow": float("-inf")}]),
        "hourly")
    assert result is not None and len(result) == 2
    first, second = result
    assert first == ForecastEntry(NOW)  # the over-long condition is dropped, not truncated
    assert second == ForecastEntry(NOW)


def test_a_condition_at_the_limit_is_kept() -> None:
    text = "c" * fc.MAX_CONDITION
    result = parse_forecast(_event([{"datetime": NOW, "condition": text}]), "hourly")
    assert result is not None and result[0].condition == text


def test_an_over_long_datetime_is_dropped() -> None:
    long_valid = "2026-12-20T10:00:00" + "." + "0" * fc.MAX_TIME_LENGTH
    assert len(long_valid) > fc.MAX_TIME_LENGTH
    assert parse_forecast(_event([{"datetime": long_valid}]), "hourly") is None
    ok = "2026-12-20T10:00:00" + "." + "0" * 6
    result = parse_forecast(_event([{"datetime": ok}]), "hourly")
    assert result is not None and result[0].datetime == ok


def test_an_integer_too_large_for_a_float_is_dropped() -> None:
    huge = json.loads("1" + "0" * 400)
    result = parse_forecast(_event([{
        "datetime": NOW, "temperature": huge, "templow": huge,
        "precipitation_probability": huge, "condition": "rain",
    }]), "hourly")
    assert result == (ForecastEntry(NOW, "rain"),)


def test_the_bound_counts_usable_entries_not_raw_ones() -> None:
    entries: list[object] = [None] * MAX_FORECAST_ENTRIES
    entries.append({"datetime": NOW})
    assert parse_forecast(_event(entries), "hourly") == (ForecastEntry(NOW),)


def test_markup_stays_literal() -> None:
    result = parse_forecast(_event([{"datetime": NOW, "condition": "<b>rain</b>"}]), "hourly")
    assert result is not None and result[0].condition == "<b>rain</b>"


def test_logs_hold_no_value(caplog: pytest.LogCaptureFixture) -> None:
    secret = "SECRET-VALUE"
    with caplog.at_level(logging.WARNING):
        parse_forecast(_event([{"datetime": secret}, secret]), "hourly")
    assert secret not in caplog.text


def _model(*cards: dict[str, Any]) -> Dashboard:
    config = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": list(cards)}]}]}
    return build_model(config, Registries.from_payloads(), {}, PolicyInputs(_Actions()))


RADAR = {"type": "custom:weatherwise-card"}
WEATHER = {"type": "weather-forecast", "entity": "weather.home"}


def test_collect_needs_a_radar_card() -> None:
    assert collect_forecasts(_model(WEATHER)) == ()
    assert collect_forecasts(_model(RADAR, WEATHER)) == ("weather.home",)


@pytest.mark.parametrize(
    "radar",
    [{**RADAR, "view": "state"}, {**RADAR, "show_hourly": False}, {**RADAR, "view": 5},
     {**RADAR, "hourly_count": "x"}],
)
def test_collect_skips_a_radar_card_without_a_strip_or_with_an_invalid_config(
    radar: dict[str, Any],
) -> None:
    assert collect_forecasts(_model(radar, WEATHER)) == ()


def test_collect_metro_view_and_show_hourly_true_count() -> None:
    assert collect_forecasts(_model({**RADAR, "view": "metro", "show_hourly": True}, WEATHER)) == (
        "weather.home",
    )


def test_a_configured_entity_is_collected_in_place_of_the_first_weather_cards() -> None:
    station = {"type": "weather-forecast", "entity": "weather.station"}
    model = _model(RADAR, station)
    # Only the strip reads a forecast: the weather card's own entity is not collected.
    assert collect_forecasts(model, "weather.hourly") == ("weather.hourly",)
    assert forecast_entity(model, "weather.hourly") == "weather.hourly"
    assert collect_forecasts(model, "weather.station") == ("weather.station",)
    assert collect_forecasts(model) == ("weather.station",)
    # No card has to name a weather entity, but a strip has to exist.
    assert collect_forecasts(_model(RADAR), "weather.hourly") == ("weather.hourly",)
    assert collect_forecasts(_model(station), "weather.hourly") == ()
    assert collect_forecasts(_model({**RADAR, "view": "state"}, station), "weather.hourly") == ()


def test_collect_needs_a_weather_forecast_card() -> None:
    assert collect_forecasts(_model(RADAR)) == ()
    assert collect_forecasts(_model(RADAR, {"type": "weather-forecast"})) == ()


def test_the_first_weather_forecast_card_is_chosen() -> None:
    other = {"type": "weather-forecast", "entity": "weather.second"}
    model = _model(RADAR, other, WEATHER)
    assert forecast_entity(model) == "weather.second"
    assert collect_forecasts(model) == ("weather.second",)


def test_cards_nested_in_a_stack_or_conditional_are_found() -> None:
    stack = {"type": "vertical-stack", "cards": [RADAR]}
    cond = {
        "type": "conditional",
        "conditions": [{"condition": "state", "entity": "sun.sun", "state": "above_horizon"}],
        "card": WEATHER,
    }
    model = _model(stack, cond)
    assert collect_forecasts(model) == ("weather.home",)


def test_a_dropped_popup_is_ignored() -> None:
    popup = {
        "type": "custom:bubble-card", "card_type": "pop-up", "hash": "#unused",
        "cards": [RADAR, WEATHER],
    }
    model = _model(popup, {"type": "tile", "entity": "light.k1"})
    assert {p.card_class.value for p in model.popups} == {"dropped"}
    assert collect_forecasts(model) == ()
    assert collect_forecasts(_model(popup, RADAR, WEATHER)) == ("weather.home",)


def test_a_weather_card_that_is_a_placeholder_is_ignored() -> None:
    model = _model(RADAR, {"type": "weather-forecast", "entity": 5}, WEATHER)
    first = next(n for n in model.live_nodes() if n.type == "weather-forecast")
    assert first.card_class.value == "placeholder"
    assert collect_forecasts(model) == ("weather.home",)
