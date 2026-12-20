"""E18 part 1: statistics requests from the model and the bounded result parser (M3.8)."""

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

import hapanel.engine.ha.history as history
from hapanel.engine.fake import read_scenario
from hapanel.engine.ha.history import (
    MAX_IDS_PER_REQUEST,
    MAX_POINTS_PER_SERIES,
    MAX_REQUESTS,
    MAX_STAT_IDS,
    STATISTICS_COMMAND,
    StatRequest,
    collect_statistics,
    parse_statistics,
    statistics_command,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import Dashboard, PolicyInputs, build_model
from hapanel.engine.importer.pipeline import import_dashboard, model_hash
from hapanel.engine.present.charts import StatPoint

SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
SENTINEL = "SENTINEL_ID_9137"


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


@pytest.fixture(autouse=True)
def _fresh_log_state() -> None:
    history._LOGGED.clear()


def _model(*cards: dict[str, Any]) -> Dashboard:
    config = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": list(cards)}]}]}
    return build_model(config, Registries.from_payloads(), {}, PolicyInputs(_Actions()))


def _stat(entities: Any, **rest: Any) -> dict[str, Any]:
    return {"type": "statistics-graph", "entities": entities, **rest}


def test_collect_groups_by_period_types_days() -> None:
    model = _model(
        _stat(["sensor.a", {"entity": "sensor.b"}, "sensor.a"], stat_types="mean", days_to_show=3),
        _stat(["sensor.c"], stat_types=["mean"], days_to_show=3),
        _stat(["sensor.d"], period="day", days_to_show=7),
    )
    assert collect_statistics(model) == (
        StatRequest(("sensor.a", "sensor.b", "sensor.c"), "hour", ("mean",), 3),
        StatRequest(("sensor.d",), "day", history.DEFAULT_TYPES, 7),
    )


def test_config_validation() -> None:
    model = _model(
        _stat(["sensor.a"], period="auto", stat_types=["bogus", "sum", "max", 4]),
        _stat(["sensor.b"], period="5minute", days_to_show=100),
        _stat(["sensor.c"], days_to_show=100000),
        _stat(["sensor.d"], stat_types="nope"),
    )
    reqs = {r.statistic_ids[0]: r for r in collect_statistics(model)}
    assert reqs["sensor.a"].period == "hour"
    assert reqs["sensor.a"].types == ("max", "sum")
    assert reqs["sensor.b"].days == MAX_POINTS_PER_SERIES // 288
    assert reqs["sensor.c"].days == MAX_POINTS_PER_SERIES // 24
    assert reqs["sensor.d"].types == history.DEFAULT_TYPES
    assert reqs["sensor.d"].days == history.DEFAULT_DAYS


def test_bad_ids_skipped_and_not_echoed(caplog: pytest.LogCaptureFixture) -> None:
    model = _model(_stat(["sensor.ok", f"ext:{SENTINEL}", f"Bad {SENTINEL}", 5, None]))
    with caplog.at_level(logging.DEBUG):
        reqs = collect_statistics(model)
        collect_statistics(model)
    assert reqs == (StatRequest(("sensor.ok",), "hour", history.DEFAULT_TYPES, 30),)
    assert SENTINEL not in caplog.text
    assert len([r for r in caplog.records if "skipped" in r.getMessage()]) == 1


def test_placeholders_add_nothing() -> None:
    model = _model(
        {"type": "statistics-graph"},  # entities is required: a placeholder
        # a placeholder that still carries valid entities: only the NATIVE filter drops it
        {"type": "statistics-graph", "entities": ["sensor.p"], "days_to_show": "x"},
        {"type": "custom:windrose-card", "entities": ["sensor.w"]},
        {"type": "tile", "entity": "sensor.t"},
    )
    graphs = [n for n in model.live_nodes() if n.type == "statistics-graph"]
    assert len(graphs) == 2
    assert all(n.card_class is CardClass.PLACEHOLDER for n in graphs)
    assert graphs[1].fields.get("entities") == ("sensor.p",)
    assert collect_statistics(model) == ()


def _popup(hash_: str, *cards: dict[str, Any]) -> dict[str, Any]:
    return {"type": "custom:bubble-card", "card_type": "pop-up", "hash": hash_,
            "name": "P", "entity": "light.x", "cards": list(cards)}


def test_dropped_popup_adds_nothing_reachable_popup_does() -> None:
    nav = {"type": "tile", "entity": "sensor.t", "tap_action": {
        "action": "navigate", "navigation_path": "#live"}}
    model = _model(
        nav,
        _popup("#live", _stat(["sensor.live"])),
        _popup("#orphan", _stat(["sensor.orphan"])),
    )
    states = {p.hash: p.card_class for p in model.popups}
    assert states["#orphan"] is CardClass.DROPPED
    assert states["#live"] is CardClass.NATIVE
    ids = [i for r in collect_statistics(model) for i in r.statistic_ids]
    assert ids == ["sensor.live"]


def test_caps_hold() -> None:
    many = [f"sensor.s{i}" for i in range(MAX_STAT_IDS + 40)]
    reqs = collect_statistics(_model(_stat(many)))
    ids = [i for r in reqs for i in r.statistic_ids]
    assert len(ids) == MAX_STAT_IDS
    assert all(len(r.statistic_ids) <= MAX_IDS_PER_REQUEST for r in reqs)
    cards = [_stat([f"sensor.c{i}"], days_to_show=i + 1) for i in range(MAX_REQUESTS + 5)]
    assert len(collect_statistics(_model(*cards))) == MAX_REQUESTS


def test_scenario_model() -> None:
    scenario = read_scenario(SCENARIO)
    result = import_dashboard(
        scenario.dashboard, scenario.registries, scenario.states, PolicyInputs(_Actions())
    )
    assert result.model is not None
    assert collect_statistics(result.model) == (
        StatRequest(
            ("sensor.fx_alpha_temperature", "sensor.fx_beta_temperature"), "hour", ("mean",), 3
        ),
        StatRequest(("sensor.fx_delta_temperature",), "hour", history.DEFAULT_TYPES, 30),
    )


def test_command_golden() -> None:
    request = StatRequest(("sensor.a", "sensor.b"), "day", ("mean", "max"), 3)
    now = datetime(2026, 12, 20, 12, 20, tzinfo=UTC)
    assert statistics_command(request, now) == {
        "type": "recorder/statistics_during_period",
        "start_time": "2026-12-17T11:20:00+00:00",
        "statistic_ids": ["sensor.a", "sensor.b"],
        "period": "day",
        "types": ["mean", "max"],
    }
    assert STATISTICS_COMMAND == "recorder/statistics_during_period"


REQ = StatRequest(("sensor.a", "sensor.b"), "hour", ("mean", "max"), 1)


@pytest.mark.parametrize("result", [None, [], "x", 5, [{"start": 1}]])
def test_wrong_result_type(result: object, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        assert parse_statistics(result, REQ) == {}
        assert parse_statistics(result, REQ) == {}
    assert len([r for r in caplog.records if "not a map" in r.getMessage()]) == 1


def test_parse_table() -> None:
    huge = 10**400
    result = {
        "sensor.a": [
            {"start": 1_700_000_000_000, "mean": 1.5, "max": 2, "min": 0.1, "sum": 9},
            {"start": 1_700_003_600_000, "mean": float("nan"), "max": float("inf")},
            {"start": 1_700_007_200_000, "mean": "3", "max": True},
            {"start": 1_700_010_800_000, "mean": huge, "max": -float("inf")},
            {"start": float("nan"), "mean": 1.0},
            {"start": "x", "mean": 1.0},
            {"mean": 1.0},
            "junk",
            None,
        ],
        "sensor.unknown": [{"start": 1, "mean": 1.0}],
        "sensor.b": "not a list",
    }
    out = parse_statistics(result, REQ)
    assert out == {
        ("sensor.a", "mean"): (StatPoint(1_700_000_000.0, 1.5),),
        ("sensor.a", "max"): (StatPoint(1_700_000_000.0, 2.0),),
    }


def test_huge_counts_truncated_to_newest() -> None:
    n = MAX_POINTS_PER_SERIES + 500
    entries = [{"start": i * 1000, "mean": float(i)} for i in range(n)]
    out = parse_statistics({"sensor.a": entries}, REQ)
    series = out[("sensor.a", "mean")]
    assert len(series) == MAX_POINTS_PER_SERIES
    assert series[-1] == StatPoint(float(n - 1), float(n - 1))
    assert series[0].value == float(n - MAX_POINTS_PER_SERIES)


def test_no_values_or_ids_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        parse_statistics({SENTINEL: [{"start": 1, "mean": 987654.321}]}, REQ)
        parse_statistics(f"{SENTINEL} 987654.321", REQ)
    assert SENTINEL not in caplog.text
    assert "987654" not in caplog.text


def test_truncation_keeps_newest_even_when_unordered() -> None:
    n = MAX_POINTS_PER_SERIES + 10
    entries = [{"start": i * 1000, "mean": float(i)} for i in range(n)]
    entries.reverse()
    entries.append({"start": 5000, "mean": float("nan")})
    series = parse_statistics({"sensor.a": entries}, REQ)[("sensor.a", "mean")]
    assert len(series) == MAX_POINTS_PER_SERIES
    assert series[-1].value == float(n - 1)
    assert series[0].value == 10.0


def test_naive_now_rejected() -> None:
    with pytest.raises(ValueError):
        statistics_command(REQ, datetime(2026, 12, 20, 12, 0))


def test_card_entity_list_cap_logs_once(caplog: pytest.LogCaptureFixture) -> None:
    ids = [f"Bad{i}" for i in range(MAX_STAT_IDS * 2)] + ["sensor.late"]
    with caplog.at_level(logging.DEBUG):
        assert collect_statistics(_model(_stat(ids))) == ()
    assert any("per card limit" in r.getMessage() for r in caplog.records)


def test_collection_leaves_model_unchanged() -> None:
    scenario = read_scenario(SCENARIO)
    result = import_dashboard(
        scenario.dashboard, scenario.registries, scenario.states, PolicyInputs(_Actions())
    )
    assert result.model is not None
    assert model_hash(result.model) == result.model_hash
    collect_statistics(result.model)
    assert model_hash(result.model) == result.model_hash


