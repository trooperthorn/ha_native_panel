"""E18 EnergyPrefs: prefs parser, today's window, the statistics command and the hourly split
(M3.9 energy-prefs). Pure, no network."""

import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

import hapanel.engine.ha.history as history
from hapanel.engine import clocktext
from hapanel.engine.ha.history import (
    MAX_ENERGY_IDS,
    MAX_ENERGY_SOURCES,
    MAX_KWH,
    STATISTICS_COMMAND,
    EnergyPrefs,
    energy_command,
    energy_day_window,
    needs_energy,
    parse_energy_prefs,
    split_hour,
)
from test_statistics_parse import _model
from tzfile import chicago, make_zone

SENTINEL = "SENTINEL_ID_9137"


@pytest.fixture(autouse=True)
def _fresh_log_state() -> None:
    history._LOGGED.clear()


@pytest.fixture(autouse=True)
def _zones(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The host may have no tz database (Windows): zones come from in-memory TZif files."""
    zones = {
        "America/Chicago": chicago(),
        "Europe/London": make_zone(
            "Europe/London", "GMT0BST,M3.5.0/1,M10.5.0", ("GMT", 0), ("BST", 3600)),
    }

    def open_zone(key: str) -> Any:
        if key not in zones:
            raise KeyError(key)
        return zones[key]

    monkeypatch.setattr(clocktext, "_open_zone", open_zone)
    clocktext._zone.cache_clear()
    yield
    clocktext._zone.cache_clear()


def _grid(**rest: Any) -> dict[str, Any]:
    return {"type": "grid", **rest}


def test_grid_flows_and_top_level_fields() -> None:
    result = {"energy_sources": [_grid(
        flow_from=[{"stat_energy_from": "sensor.imp"}, {"stat_energy_from": "sensor.imp2"}],
        flow_to=[{"stat_energy_to": "sensor.exp"}],
    )]}
    assert parse_energy_prefs(result) == EnergyPrefs(
        from_grid=("sensor.imp", "sensor.imp2"), to_grid=("sensor.exp",))
    old = {"energy_sources": [_grid(stat_energy_from="sensor.a", stat_energy_to="sensor.b")]}
    assert parse_energy_prefs(old) == EnergyPrefs(from_grid=("sensor.a",), to_grid=("sensor.b",))


def test_grid_without_return() -> None:
    result = {"energy_sources": [_grid(flow_from=[{"stat_energy_from": "sensor.imp"}])]}
    prefs = parse_energy_prefs(result)
    assert prefs.from_grid == ("sensor.imp",)
    assert prefs.to_grid == ()


def test_solar_and_battery() -> None:
    result = {"energy_sources": [
        {"type": "solar", "stat_energy_from": "sensor.pv"},
        {"type": "battery", "stat_energy_from": "sensor.bout", "stat_energy_to": "sensor.bin"},
    ]}
    assert parse_energy_prefs(result) == EnergyPrefs(
        solar=("sensor.pv",), to_battery=("sensor.bin",), from_battery=("sensor.bout",))


def test_gas_water_and_devices_ignored() -> None:
    result = {
        "energy_sources": [
            {"type": "gas", "stat_energy_from": "sensor.gas"},
            {"type": "water", "stat_energy_from": "sensor.water"},
            {"type": "other", "stat_energy_from": "sensor.x"},
            "junk",
            None,
        ],
        "device_consumption": [{"stat_consumption": "sensor.dev"}],
    }
    assert parse_energy_prefs(result) == EnergyPrefs()


@pytest.mark.parametrize("result", [
    {}, {"energy_sources": None}, {"energy_sources": []},
    {"energy_sources": [{"type": "solar"}]},
    {"energy_sources": [{"type": "grid", "flow_from": "x", "flow_to": [1, None]}]},
])
def test_missing_keys_give_empty_prefs(result: object) -> None:
    assert parse_energy_prefs(result) == EnergyPrefs()


def test_wrong_types_are_skipped_and_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    result = {"energy_sources": [
        {"type": "solar", "stat_energy_from": 5},
        {"type": "solar", "stat_energy_from": ["sensor.a"]},
        {"type": "solar", "stat_energy_from": "sensor.ok"},
    ]}
    assert parse_energy_prefs(result).solar == ("sensor.ok",)
    assert parse_energy_prefs({"energy_sources": "text"}) == EnergyPrefs()
    assert parse_energy_prefs({"energy_sources": {"a": 1}}) == EnergyPrefs()
    words = [r.getMessage() for r in caplog.records]
    assert words.count("history: energy statistic id skipped") == 1
    assert words.count("history: energy sources malformed") == 1


def test_overlong_and_malformed_ids() -> None:
    long_id = "sensor." + "a" * 248  # 255 characters
    too_long = "sensor." + "a" * 249  # 256 characters
    assert len(long_id) == 255
    ids = [long_id, too_long, "Sensor.Upper", "nodot", "sensor.a b", "sensor.", ".x", "a:b:c",
           "sensor.a\n", ""]
    result = {"energy_sources": [{"type": "solar", "stat_energy_from": i} for i in ids]}
    assert parse_energy_prefs(result).solar == (long_id,)


def test_external_ids_accepted() -> None:
    result = {"energy_sources": [{"type": "solar", "stat_energy_from": "pv_import:daily_total"}]}
    assert parse_energy_prefs(result).solar == ("pv_import:daily_total",)


def test_source_bound(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    sources = [{"type": "solar", "stat_energy_from": f"sensor.s{i}"}
               for i in range(MAX_ENERGY_SOURCES + 5)]
    prefs = parse_energy_prefs({"energy_sources": sources})
    assert prefs.solar == tuple(f"sensor.s{i}" for i in range(MAX_ENERGY_SOURCES))
    assert [r.getMessage() for r in caplog.records] == ["history: energy source limit reached"]


def test_id_bound_and_dedupe() -> None:
    sources = [{"type": "solar", "stat_energy_from": f"sensor.s{i % 20}"} for i in range(16)]
    sources = sources[:MAX_ENERGY_SOURCES - 1]
    sources += [{"type": "grid", "flow_from": [{"stat_energy_from": f"sensor.g{i}"}
                                                  for i in range(40)]}]
    prefs = parse_energy_prefs({"energy_sources": sources})
    # the budget goes to from_grid, to_grid, solar, to_battery, from_battery in that order
    assert len(prefs.from_grid) == MAX_ENERGY_IDS
    assert prefs.solar == ()
    dup = {"energy_sources": [{"type": "solar", "stat_energy_from": "sensor.a"}] * 3}
    assert parse_energy_prefs(dup).solar == ("sensor.a",)


@pytest.mark.parametrize("result", [None, [], "text", 7, [SENTINEL]])
def test_non_map_logs_once_and_never_a_value(
    result: object, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    assert parse_energy_prefs(result) == EnergyPrefs()
    assert parse_energy_prefs(result) == EnergyPrefs()
    assert [r.getMessage() for r in caplog.records] == [
        "history: energy prefs result is not a map"]


def test_ids_are_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    parse_energy_prefs({"energy_sources": [
        {"type": "solar", "stat_energy_from": SENTINEL},
        {"type": "solar", "stat_energy_from": "sensor.x" + SENTINEL.lower() + " bad"},
    ]})
    assert SENTINEL not in caplog.text
    assert SENTINEL.lower() not in caplog.text


# ---- window ----

def _window(now: datetime, zone: str | None) -> tuple[datetime, datetime]:
    return energy_day_window(now, zone)


def test_window_plain_day_chicago() -> None:
    start, end = _window(datetime(2026, 12, 20, 15, 0, tzinfo=UTC), "America/Chicago")
    assert start == datetime(2026, 12, 20, 6, 0, tzinfo=UTC)
    assert end == datetime(2026, 12, 21, 6, 0, tzinfo=UTC)
    assert start.utcoffset() == timedelta(0)


def test_window_spring_forward_chicago_is_23_hours() -> None:
    start, end = _window(datetime(2026, 3, 8, 12, 0, tzinfo=UTC), "America/Chicago")
    assert start == datetime(2026, 3, 8, 6, 0, tzinfo=UTC)
    assert end == datetime(2026, 3, 9, 5, 0, tzinfo=UTC)
    assert end - start == timedelta(hours=23)


def test_window_fall_back_chicago_is_25_hours() -> None:
    start, end = _window(datetime(2026, 11, 1, 12, 0, tzinfo=UTC), "America/Chicago")
    assert start == datetime(2026, 11, 1, 5, 0, tzinfo=UTC)
    assert end == datetime(2026, 11, 2, 6, 0, tzinfo=UTC)
    assert end - start == timedelta(hours=25)


def test_window_london_dst_days() -> None:
    start, end = _window(datetime(2026, 3, 29, 12, 0, tzinfo=UTC), "Europe/London")
    assert (start, end - start) == (datetime(2026, 3, 29, 0, 0, tzinfo=UTC), timedelta(hours=23))
    start, end = _window(datetime(2026, 10, 25, 12, 0, tzinfo=UTC), "Europe/London")
    assert (start, end - start) == (datetime(2026, 10, 24, 23, 0, tzinfo=UTC), timedelta(hours=25))


def test_window_uses_local_date_not_utc_date() -> None:
    now = datetime(2026, 12, 21, 3, 0, tzinfo=UTC)  # still the 20th in Chicago
    start, _end = _window(now, "America/Chicago")
    assert start == datetime(2026, 12, 20, 6, 0, tzinfo=UTC)


@pytest.mark.parametrize("zone", [None, "", "Not/AZone", "../etc", 5])
def test_unknown_zone_gives_utc(zone: Any) -> None:
    start, end = _window(datetime(2026, 12, 20, 15, 30, tzinfo=timezone(timedelta(hours=5))), zone)
    assert start == datetime(2026, 12, 20, 0, 0, tzinfo=UTC)
    assert end == datetime(2026, 12, 21, 0, 0, tzinfo=UTC)


def test_naive_now_raises() -> None:
    with pytest.raises(ValueError):
        energy_day_window(datetime(2026, 12, 20, 12, 0), "America/Chicago")


# ---- command ----

def test_command_exact_fields() -> None:
    prefs = EnergyPrefs(
        from_grid=("sensor.a", "sensor.b"), to_grid=("sensor.c",), solar=("sensor.a", "x:y"),
        to_battery=("sensor.d",), from_battery=("sensor.e",))
    window = (datetime(2026, 12, 20, 6, 0, tzinfo=UTC), datetime(2026, 12, 21, 6, 0, tzinfo=UTC))
    assert energy_command(prefs, window) == {
        "type": STATISTICS_COMMAND,
        "start_time": "2026-12-20T06:00:00+00:00",
        "end_time": "2026-12-21T06:00:00+00:00",
        "statistic_ids": ["sensor.a", "sensor.b", "sensor.c", "x:y", "sensor.d", "sensor.e"],
        "period": "hour",
        "types": ["change"],
        "units": {"energy": "kWh"},
    }


def test_command_bounds_ids_and_rejects_naive_window() -> None:
    prefs = EnergyPrefs(solar=tuple(f"sensor.s{i}" for i in range(60)))
    window = (datetime(2026, 12, 20, tzinfo=UTC), datetime(2026, 12, 21, tzinfo=UTC))
    assert len(energy_command(prefs, window)["statistic_ids"]) == MAX_ENERGY_IDS
    with pytest.raises(ValueError):
        energy_command(prefs, (datetime(2026, 12, 20), window[1]))


def test_command_units_not_shared() -> None:
    window = (datetime(2026, 12, 20, tzinfo=UTC), datetime(2026, 12, 21, tzinfo=UTC))
    energy_command(EnergyPrefs(), window)["units"]["energy"] = "Wh"
    assert energy_command(EnergyPrefs(), window)["units"] == {"energy": "kWh"}


# ---- needs_energy ----

def test_needs_energy() -> None:
    assert needs_energy(_model({"type": "energy-usage-graph"}))
    assert needs_energy(_model({"type": "entities", "entities": []},
                               {"type": "energy-usage-graph", "title": "E"}))
    assert not needs_energy(_model({"type": "energy-usage-graph", "show_legend": "x"}))
    assert not needs_energy(_model({"type": "entities", "entities": []}))
    assert not needs_energy(_model())


# ---- split_hour goldens: values computed by running the frontend function yt
# (hass_frontend 20260930.5, chunk 96523) in node ----

def _fields(h: history.HourSplit) -> tuple[float, ...]:
    return (h.used_solar, h.used_grid, h.used_battery, h.used_total, h.grid_to_battery,
            h.battery_to_grid, h.solar_to_battery, h.solar_to_grid)


@pytest.mark.parametrize(("args", "want"), [
    # grid only
    ((2, 0, 0, 0, 0), (0, 2, 0, 2, 0, 0, 0, 0)),
    # grid plus solar export
    ((3, 1, 2, 0, 0), (1, 3, 0, 4, 0, 0, 0, 1)),
    # battery charge from grid and solar
    ((4, 0, 3, 5, 0), (0, 2, 0, 2, 2, 0, 3, 0)),
    # battery discharge
    ((1, 0, 0, 0, 2), (0, 1, 2, 3, 0, 0, 0, 0)),
    # negative inputs clamp to zero
    ((-5, -1, 2, -3, 1), (2, 0, 1, 3, 0, 0, 0, 0)),
    # large but in range
    ((1e6, 2e5, 3e5, 4e5, 5e5), (0, 900000, 300000, 1200000, 100000, 200000, 300000, 0)),
    # fractions, with battery export
    ((2, 1, 0.5, 0.25, 0.75), (0, 2, 0, 2, 0, 0.75, 0.25, 0.25)),
])
def test_split_hour_goldens(args: tuple[float, ...], want: tuple[float, ...]) -> None:
    assert _fields(split_hour(*args)) == pytest.approx(want)


def test_split_hour_huge_inputs_stay_finite() -> None:
    out = split_hour(1e308, 1e308, 1e308, 1e308, 1e308)
    assert all(v == v and abs(v) <= 4 * MAX_KWH for v in _fields(out))
    out = split_hour(1.7976931348623157e308, 0, 1.7976931348623157e308, 0, 1e300)
    assert out.used_total == 3 * MAX_KWH


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), None, "1", True])
def test_split_hour_refuses_bad_values_before_the_call(bad: Any) -> None:
    for slot in range(5):
        args: list[Any] = [1.0] * 5
        args[slot] = bad
        with pytest.raises(ValueError):
            split_hour(*args)
