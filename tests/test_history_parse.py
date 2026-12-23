"""History requests for the windrose cards and the bounded `history/history_during_period`
parser (M3.10 history-parse). Pure, no network."""

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

import hapanel.engine.ha.history as history
from hapanel.engine.ha.history import (
    MAX_HISTORY_HOURS,
    MAX_HISTORY_POINTS,
    MAX_HISTORY_REQUESTS,
    HistoryPoint,
    HistoryRequest,
    HistorySeries,
    collect_history,
    history_command,
    history_hours,
    parse_history,
    rose_entities,
)
from hapanel.engine.importer.pipeline import model_hash
from test_statistics_parse import _model

SENTINEL = "SENTINEL_ID_9137"


@pytest.fixture(autouse=True)
def _fresh_log_state() -> None:
    history._LOGGED.clear()


def _rose(direction: Any = "sensor.dir", speeds: Any = None, **rest: Any) -> dict[str, Any]:
    if speeds is None:
        speeds = [{"entity": "sensor.spd"}]
    return {
        "type": "custom:windrose-card",
        "wind_direction_entity": {"entity": direction},
        "windspeed_entities": speeds,
        **rest,
    }


def _popup(hash_: str, *cards: dict[str, Any]) -> dict[str, Any]:
    return {"type": "custom:bubble-card", "card_type": "pop-up", "hash": hash_,
            "name": "p", "cards": list(cards)}


def test_collect_live_windrose_only() -> None:
    model = _model(
        _rose("sensor.d1", [{"entity": "sensor.s1"}]),
        {"type": "vertical-stack", "cards": [_rose("sensor.d2", [{"entity": "sensor.s2"}])]},
        {"type": "custom:windrose-card"},  # missing the required map: a placeholder
        {"type": "entities", "entities": ["sensor.other"]},
    )
    assert collect_history(model) == (
        HistoryRequest("sensor.d1", 24), HistoryRequest("sensor.s1", 24),
        HistoryRequest("sensor.d2", 24), HistoryRequest("sensor.s2", 24),
    )


def test_collect_placeholder_with_bad_type_excluded() -> None:
    model = _model(_rose("sensor.d1", [{"entity": "sensor.s1"}], refresh_interval="x"))
    assert collect_history(model) == ()


def test_collect_excludes_a_dropped_popup() -> None:
    model = _model(_popup("#a", _rose("sensor.d9", [{"entity": "sensor.s9"}])))
    assert [p.card_class.value for p in model.popups] == ["dropped"]
    assert collect_history(model) == ()


def test_use_for_windrose_choice() -> None:
    fields = _rose(speeds=[{"entity": "sensor.a"}, {"entity": "sensor.b", "use_for_windrose": True},
                           {"entity": "sensor.c", "use_for_windrose": True}])
    assert rose_entities(fields) == ("sensor.dir", "sensor.b")
    plain = _rose(speeds=[{"entity": "sensor.a"}, {"entity": "sensor.b"}])
    assert rose_entities(plain) == ("sensor.dir", "sensor.a")
    truthy = _rose(
        speeds=[{"entity": "sensor.a"}, {"entity": "sensor.b", "use_for_windrose": "yes"}])
    assert rose_entities(truthy) == ("sensor.dir", "sensor.a")


def test_dedupe_takes_the_longest_period() -> None:
    model = _model(
        _rose("sensor.d", [{"entity": "sensor.s"}], data_period={"period_back": "-6h"}),
        _rose("sensor.d", [{"entity": "sensor.s"}], data_period={"period_back": "-2d"}),
    )
    assert collect_history(model) == (
        HistoryRequest("sensor.d", 48), HistoryRequest("sensor.s", 48))


def test_requests_are_bounded() -> None:
    cards = [_rose(f"sensor.d{i}", [{"entity": f"sensor.s{i}"}]) for i in range(10)]
    got = collect_history(_model(*cards))
    assert len(got) == MAX_HISTORY_REQUESTS
    assert "history: history request limit reached" in _logged()


def _logged() -> set[str]:
    return {f"history: {k}" for k in history._LOGGED}


def test_attribute_entity_is_not_requested(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    fields = _rose(speeds=[{"entity": "sensor.s", "attribute": "wind_speed"}])
    assert rose_entities(fields) == ("sensor.dir", None)
    fields = _rose(speeds=[{"entity": "sensor.s"}])
    fields["wind_direction_entity"] = {"entity": "sensor.d", "attribute": "bearing"}
    assert rose_entities(fields) == (None, "sensor.s")
    model = _model(_rose("sensor.d", [{"entity": "sensor.s", "attribute": "x"}]))
    assert collect_history(model) == (HistoryRequest("sensor.d", 24),)
    assert caplog.text.count("attribute entity not requested") == 1


def test_rose_entities_malformed() -> None:
    assert rose_entities({}) == (None, None)
    assert rose_entities({"wind_direction_entity": "sensor.d", "windspeed_entities": "x"}) == (
        None, None)
    assert rose_entities(_rose("Not An Id", [{"entity": 4}, {"entity": "sensor.s"}])) == (
        None, None)


@pytest.mark.parametrize(("period", "expected"), [
    (None, (24, False)),
    ({}, (24, False)),
    ({"period_back": "-24h"}, (24, False)),
    ({"period_back": "-1d"}, (24, False)),
    ({"period_back": "-1d-6h"}, (30, False)),
    ({"period_back": "-90mi"}, (2, False)),
    ({"period_back": "-1s"}, (1, False)),
    ({"period_back": "-1w"}, (168, False)),
    ({"period_back": "-1w-1s"}, (168, True)),
    ({"period_back": "-2w"}, (168, True)),
    ({"period_back": "-99999999999999999999h"}, (24, False)),
    ({"period_back": "-999999999d"}, (168, True)),
    ({"period_back": "+1h"}, (24, False)),
    ({"period_back": "-1d+1d"}, (24, False)),
    ({"period_back": "-2d+1d"}, (24, False)),
    ({"period_back": "-1m"}, (24, False)),
    ({"period_back": "-1y"}, (24, False)),
    ({"period_back": "24h"}, (24, False)),
    ({"period_back": "-h"}, (24, False)),
    ({"period_back": ""}, (24, False)),
    ({"period_back": 24}, (24, False)),
    ({"period_back": "-1h" * 40}, (24, False)),
    ({"preset_period": "today"}, (24, False)),
    ({"period_back": "-6h", "from_hour_of_day": 3}, (24, False)),
    ("-6h", (24, False)),
])
def test_history_hours(period: Any, expected: tuple[int, bool]) -> None:
    fields = {} if period is None else {"data_period": period}
    assert history_hours(fields) == expected


def test_history_hours_logs_one_fixed_word(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    history_hours({"data_period": {"preset_period": "today"}})
    history_hours({"data_period": {"period_back": "bogus"}})
    assert caplog.text.count("history period option not supported") == 1
    assert "bogus" not in caplog.text


def test_cut_period_is_reported(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    model = _model(_rose(data_period={"period_back": "-30d"}))
    assert [r.hours for r in collect_history(model)] == [MAX_HISTORY_HOURS] * 2
    assert caplog.text.count("history period cut") == 1


def test_command_exact() -> None:
    now = datetime(2026, 12, 20, 12, 30, tzinfo=timezone(timedelta(hours=-6)))
    assert history_command(HistoryRequest("sensor.d", 30), now) == {
        "type": "history/history_during_period",
        "start_time": "2026-12-19T12:30:00+00:00",
        "entity_ids": ["sensor.d"],
        "minimal_response": True,
        "no_attributes": True,
    }


def test_command_refuses_naive_now() -> None:
    with pytest.raises(ValueError):
        history_command(HistoryRequest("sensor.d", 24), datetime(2026, 12, 20, 12, 0))


REQ = HistoryRequest("sensor.d", 24)


def test_parse_compressed_rows() -> None:
    result = {"sensor.d": [
        {"s": "180", "a": {"unit": "deg"}, "lu": 1000.5, "lc": 1000.5},
        {"s": "190", "lu": 1060.0},
        {"s": "200", "lc": 1120.0},
    ]}
    assert parse_history(result, REQ) == HistorySeries((
        HistoryPoint(1000.5, "180"), HistoryPoint(1060.0, "190"), HistoryPoint(1120.0, "200"),
    ), False)


def test_unknown_unavailable_and_odd_states_are_gaps() -> None:
    result = {"sensor.d": [
        {"s": "unknown", "lu": 1.0}, {"s": "unavailable", "lu": 2.0}, {"s": "", "lu": 3.0},
        {"s": "x" * 300, "lu": 4.0}, {"s": 5, "lu": 5.0}, {"s": None, "lu": 6.0},
        {"s": "7", "lu": 7.0},
    ]}
    series = parse_history(result, REQ)
    assert series is not None
    assert [p.state for p in series.points] == [None] * 6 + ["7"]
    assert [p.t for p in series.points] == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]


def test_bad_times_are_dropped_and_rows_sorted() -> None:
    result = {"sensor.d": [
        {"s": "3", "lu": 30.0}, {"s": "x", "lu": math.nan}, {"s": "x", "lu": math.inf},
        {"s": "x", "lu": -math.inf}, {"s": "x", "lu": True}, {"s": "x", "lu": "5"},
        {"s": "x"}, "junk", None, {"s": "1", "lu": 10}, {"s": "2", "lu": 20.0},
        {"s": "x", "lu": 1e999},
    ]}
    series = parse_history(result, REQ)
    assert series is not None
    assert [(p.t, p.state) for p in series.points] == [(10.0, "1"), (20.0, "2"), (30.0, "3")]
    assert not series.truncated


def test_over_bound_keeps_the_newest(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    count = MAX_HISTORY_POINTS + 5
    rows = [{"s": str(i), "lu": float(i)} for i in reversed(range(count))]
    series = parse_history({"sensor.d": rows}, REQ)
    assert series is not None
    assert series.truncated
    assert len(series.points) == MAX_HISTORY_POINTS
    assert series.points[0].t == 5.0
    assert series.points[-1].t == float(count - 1)
    assert caplog.text.count("history series truncated") == 1


def test_non_map_is_refused(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    for bad in (None, [], "x", 3):
        assert parse_history(bad, REQ) is None
    assert caplog.text.count("history result is not a map") == 1


def test_absent_id_is_known_empty() -> None:
    assert parse_history({}, REQ) == HistorySeries((), False)
    assert parse_history({"sensor.other": [{"s": "1", "lu": 1.0}]}, REQ) == HistorySeries((), False)
    assert parse_history({"sensor.d": []}, REQ) == HistorySeries((), False)


def test_log_carries_no_id_or_value(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    req = HistoryRequest(SENTINEL.lower(), 24)
    parse_history("x", req)
    rows = [{"s": SENTINEL, "lu": float(i)} for i in range(MAX_HISTORY_POINTS + 1)]
    parse_history({req.entity_id: rows}, req)
    history_hours({"data_period": {"period_back": SENTINEL}})
    collect_history(_model(_rose(f"sensor.{SENTINEL.lower()}",
                                 [{"entity": "sensor.s", "attribute": SENTINEL}])))
    assert caplog.text
    assert SENTINEL not in caplog.text
    assert SENTINEL.lower() not in caplog.text


def test_model_hash_unchanged_by_collect_history() -> None:
    model = _model(_rose(data_period={"period_back": "-2d"}))
    before = model_hash(model)
    collect_history(model)
    assert model_hash(model) == before


@pytest.mark.parametrize("rows", [5, "text", {"s": "1"}, [5, "x"], [{"s": "1"}, {"s": "2"}]])
def test_malformed_rows_are_refused_not_empty(
    rows: Any, caplog: pytest.LogCaptureFixture
) -> None:
    assert parse_history({REQ.entity_id: rows}, REQ) is None
    assert parse_history({REQ.entity_id: rows}, REQ) is None
    assert [r.getMessage() for r in caplog.records] == ["history: history rows malformed"]


def test_an_empty_row_list_is_known_empty() -> None:
    series = parse_history({REQ.entity_id: []}, REQ)
    assert series is not None and series.points == ()


def test_every_speed_bar_is_requested_once_and_bounded() -> None:
    speeds = [{"entity": f"sensor.s{i}"} for i in range(5)]
    got = [r.entity_id for r in collect_history(_model(_rose("sensor.d", speeds)))]
    assert got == ["sensor.d", "sensor.s0", "sensor.s1", "sensor.s2"]
    assert [e for e, _ in history.rose_speeds(_rose("sensor.d", [7, {"entity": "sensor.s"}]))] == [
        "sensor.s"
    ]
