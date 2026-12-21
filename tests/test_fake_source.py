"""The fake source: scenario reader, script timeline and replay (GUI-DESIGN.md 4.2, E5)."""

import ast
import asyncio
import dataclasses
import json
import shutil
import socket
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine import fake
from hapanel.engine.fake import (
    FakeSource,
    Scenario,
    ScenarioError,
    ScriptTimeline,
    parse_script,
    read_scenario,
)
from hapanel.engine.ha.store import Change, ChangeKind, EntityStore
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.ha.templates import TemplateResult, markdown_spec
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import PolicyInputs
from hapanel.engine.importer.pipeline import import_dashboard
from netguard import NonLoopbackConnectError

SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"


class _NoActions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


@pytest.fixture
def scenario_copy(tmp_path: Path) -> Path:
    target = tmp_path / "scenario"
    shutil.copytree(SCENARIO, target)
    return target


def _line(at: float, **rest: Any) -> str:
    return json.dumps({"at": at, **rest})


# --- the reader ---------------------------------------------------------------------------


def test_scenario_imports_with_the_overview_shape() -> None:
    scenario = read_scenario(SCENARIO)
    result = import_dashboard(
        scenario.dashboard, scenario.registries, scenario.states, PolicyInputs(_NoActions())
    )
    assert result.errors == ()
    model = result.model
    assert model is not None
    assert len(model.views) == 1
    view = model.views[0]
    assert view.max_columns == 3
    assert len(view.sections) == 7
    assert [len(s.cards) for s in view.sections] == [9, 13, 5, 4, 13, 6, 0]
    assert len(view.badges) == 4
    assert len(model.popups) == 11
    nodes = list(model.live_nodes())
    types = {n.type for n in nodes}
    # Every main-view card type of GUI-DESIGN.md 2.1; decluttering cards are expanded to tiles.
    assert {"tile", "heading", "clock", "conditional", "glance", "weather-forecast", "gauge",
            "picture-glance", "entities", "markdown", "picture-entity", "grid",
            "horizontal-stack", "vertical-stack", "statistics-graph", "energy-usage-graph",
            "calendar", "custom:bubble-card", "custom:vertical-stack-in-card",
            "custom:auto-entities", "custom:power-flow-card-plus", "custom:weatherwise-card",
            "custom:windrose-card", "custom:horizon-card"} <= types
    assert "custom:decluttering-card" not in types
    assert len(nodes) == 93
    by_class = {c: sorted(n.type for n in nodes if n.card_class is c) for c in CardClass}
    assert by_class[CardClass.PLACEHOLDER] == ["custom:weatherwise-card"]
    assert by_class[CardClass.DROPPED] == []
    assert len(by_class[CardClass.DEGRADED]) == 4
    assert "input_select.console_state" in scenario.states


def test_scenario_is_ascii_and_synthetic() -> None:
    for path in SCENARIO.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            data.decode("ascii")
            assert b"\r" not in data
    assert "secret" not in "".join(
        p.read_text(encoding="ascii") for p in SCENARIO.rglob("*.yaml")
    ).lower()


def test_snapshot_replaces_into_a_store() -> None:
    scenario = read_scenario(SCENARIO)
    store = EntityStore()
    changes = store.replace(scenario.snapshot())
    assert len(store) == len(scenario.states)
    assert {c.kind for c in changes} == {ChangeKind.ADDED}
    state = store.get("input_select.console_state")
    assert state is not None
    assert state.state == "normal"
    assert state.attributes["options"] == ("normal", "limited", "locked")


def test_optional_files_are_read(scenario_copy: Path) -> None:
    (scenario_copy / "themes").mkdir()
    (scenario_copy / "themes" / "optimized.yaml").write_text("bg: '#000000'\n", encoding="ascii")
    (scenario_copy / "templates.json").write_text('{"k": "text"}', encoding="ascii")
    scenario = read_scenario(scenario_copy)
    assert scenario.theme == {"bg": "#000000"}
    assert scenario.templates == {"k": "text"}
    assert read_scenario(SCENARIO).theme is None
    assert read_scenario(SCENARIO).templates is not None  # the markdown card's text


def test_the_shipped_statistics_cover_the_graph_cards_and_hold_a_gap_and_a_huge_value() -> None:
    data = read_scenario(SCENARIO).statistics
    assert data is not None
    assert set(data) == {
        "sensor.fx_alpha_temperature", "sensor.fx_beta_temperature", "sensor.fx_delta_temperature",
    }
    alpha = [entry["start"] for entry in data["sensor.fx_alpha_temperature"]]
    gaps = [b - a for a, b in zip(alpha, alpha[1:], strict=False) if b - a > 3_600_000]
    assert gaps == [7 * 3_600_000]  # six hours with no entry, and no NaN anywhere
    assert max(e["max"] for e in data["sensor.fx_delta_temperature"]) >= 1e300
    assert "NaN" not in (SCENARIO / "statistics.json").read_text(encoding="ascii")


def test_statistics_file_is_optional_and_read(scenario_copy: Path) -> None:
    (scenario_copy / "statistics.json").unlink()
    assert read_scenario(scenario_copy).statistics is None
    (scenario_copy / "statistics.json").write_text(
        '{"sensor.a": [{"start": 1000, "mean": 2.5}], "sensor.b": []}', encoding="ascii"
    )
    assert read_scenario(scenario_copy).statistics == {
        "sensor.a": ({"start": 1000, "mean": 2.5},), "sensor.b": (),
    }


@pytest.mark.parametrize(
    "text",
    [
        "{not json", "[]", '"x"', '{"sensor.a": {}}', '{"sensor.a": [1]}',
        '{"sensor.a": [[]]}', '{"": []}',
        json.dumps({f"sensor.s{i}": [] for i in range(fake.MAX_STAT_IDS + 1)}),
        json.dumps({"sensor.a": [{}] * (fake.MAX_POINTS_PER_SERIES + 1)}),
        json.dumps({"s" * (fake.MAX_ID_LENGTH + 1): []}),
    ],
)
def test_bad_statistics_file_is_refused_with_a_fixed_message(
    scenario_copy: Path, text: str
) -> None:
    (scenario_copy / "statistics.json").write_text(text, encoding="ascii")
    with pytest.raises(ScenarioError, match=r"^statistics\.json: (not valid JSON|not an object)"):
        read_scenario(scenario_copy)


def test_a_too_large_statistics_file_is_refused_unread(scenario_copy: Path) -> None:
    (scenario_copy / "statistics.json").write_text(
        '{"sensor.a": []}' + " " * fake.STATISTICS_MAX_BYTES, encoding="ascii"
    )
    with pytest.raises(ScenarioError, match=r"^statistics\.json: too large$"):
        read_scenario(scenario_copy)


def test_statistics_file_that_leaves_the_scenario_is_refused(
    scenario_copy: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="ascii")
    (scenario_copy / "statistics.json").unlink()
    try:
        (scenario_copy / "statistics.json").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are not available")
    with pytest.raises(ScenarioError, match="leaves the scenario"):
        read_scenario(scenario_copy)


def test_energy_file_that_leaves_the_scenario_is_refused(
    scenario_copy: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="ascii")
    try:
        (scenario_copy / "energy.json").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are not available")
    with pytest.raises(ScenarioError, match="leaves the scenario"):
        read_scenario(scenario_copy)


def test_the_shipped_history_holds_the_wind_rows_a_gap_and_calm_periods() -> None:
    data = read_scenario(SCENARIO).history
    assert data is not None
    assert set(data) == {"sensor.fx_wind_direction", "sensor.fx_wind_speed"}
    direction = data["sensor.fx_wind_direction"]
    speed = data["sensor.fx_wind_speed"]
    assert len(direction) == len(speed) == 49
    assert [row["lu"] for row in direction] == [row["lu"] for row in speed]
    assert sum(row["s"] == "unavailable" for row in direction) == 3
    assert sum(row["s"] == "0.2" for row in speed) == 5  # calm periods (Beaufort 0)
    raw = (SCENARIO / "history.json").read_bytes()
    assert raw.isascii()
    assert b"\r" not in raw
    assert b"NaN" not in raw


def test_history_file_is_optional_and_read(scenario_copy: Path) -> None:
    (scenario_copy / "history.json").unlink()
    assert read_scenario(scenario_copy).history is None
    (scenario_copy / "history.json").write_text(
        '{"sensor.a": [{"s": "5", "lu": 1000}], "sensor.b": []}', encoding="ascii"
    )
    assert read_scenario(scenario_copy).history == {
        "sensor.a": ({"s": "5", "lu": 1000},), "sensor.b": (),
    }


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{not json", r"not valid JSON"),
        ("[]", r"not an object of lists of objects"),
        ('{"sensor.a": {}}', r"not an object of lists of objects"),
        ('{"sensor.a": [1]}', r"not an object of lists of objects"),
        ('{"": []}', r"not an object of lists of objects"),
        (json.dumps({"s" * (fake.MAX_ID_LENGTH + 1): []}), r"not an object of lists of objects"),
        (json.dumps({f"sensor.s{i}": [] for i in range(fake.MAX_HISTORY_IDS + 1)}),
         r"too many entity ids"),
        (json.dumps({"sensor.a": [{}] * (fake.MAX_HISTORY_POINTS + 1)}), r"too many entries"),
    ],
)
def test_bad_history_file_is_refused_with_a_fixed_message(
    scenario_copy: Path, text: str, message: str
) -> None:
    (scenario_copy / "history.json").write_text(text, encoding="ascii")
    with pytest.raises(ScenarioError, match=rf"^history\.json: {message}") as error:
        read_scenario(scenario_copy)
    assert "sensor.a" not in str(error.value)


def test_a_too_large_history_file_is_refused_unread(scenario_copy: Path) -> None:
    (scenario_copy / "history.json").write_text(
        '{"sensor.a": []}' + " " * fake.HISTORY_MAX_BYTES, encoding="ascii"
    )
    with pytest.raises(ScenarioError, match=r"^history\.json: too large$"):
        read_scenario(scenario_copy)


def test_history_file_that_leaves_the_scenario_is_refused(
    scenario_copy: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="ascii")
    (scenario_copy / "history.json").unlink()
    try:
        (scenario_copy / "history.json").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are not available")
    with pytest.raises(ScenarioError, match="leaves the scenario"):
        read_scenario(scenario_copy)


def test_a_directory_where_statistics_belong_is_ignored(scenario_copy: Path) -> None:
    (scenario_copy / "statistics.json").unlink()
    (scenario_copy / "statistics.json").mkdir()
    assert read_scenario(scenario_copy).statistics is None


def test_translations_file_is_read(scenario_copy: Path) -> None:
    key = "component.binary_sensor.entity_component.door.state.on"
    (scenario_copy / "translations.json").write_text(
        json.dumps({"entity_component": {key: "Open"}, "entity": {}}), encoding="ascii"
    )
    scenario = read_scenario(scenario_copy)
    assert dict(scenario.translations.table) == {key: "Open"}


def test_translations_file_absent_means_empty(scenario_copy: Path) -> None:
    assert dict(read_scenario(scenario_copy).translations.table) == {}


@pytest.mark.parametrize(
    "text",
    ["{not json", "[]", '"x"', '{"other": {}}', '{"entity": []}', '{"entity": "x"}'],
)
def test_translations_file_malformed_is_refused(scenario_copy: Path, text: str) -> None:
    (scenario_copy / "translations.json").write_text(text, encoding="ascii")
    with pytest.raises(ScenarioError, match="translations.json"):
        read_scenario(scenario_copy)


def test_translations_file_that_leaves_the_scenario_is_refused(
    scenario_copy: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="ascii")
    try:
        (scenario_copy / "translations.json").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are not available")
    with pytest.raises(ScenarioError, match="leaves the scenario"):
        read_scenario(scenario_copy)


def test_secret_in_a_scenario_is_refused(scenario_copy: Path) -> None:
    (scenario_copy / "dashboard" / "overview.yaml").write_text(
        "views:\n  - title: !secret hidden\n", encoding="ascii"
    )
    with pytest.raises(ScenarioError, match="!secret is refused"):
        read_scenario(scenario_copy)


def test_secret_in_the_theme_is_refused(scenario_copy: Path) -> None:
    (scenario_copy / "themes").mkdir()
    (scenario_copy / "themes" / "optimized.yaml").write_text("bg: !secret x\n", encoding="ascii")
    with pytest.raises(ScenarioError, match="!secret is refused"):
        read_scenario(scenario_copy)


def test_include_escape_is_refused(scenario_copy: Path) -> None:
    (scenario_copy / "outside.yaml").write_text("views: []\n", encoding="ascii")
    (scenario_copy / "dashboard" / "overview.yaml").write_text(
        "views: !include ../outside.yaml\n", encoding="ascii"
    )
    with pytest.raises(ScenarioError, match="leaves the dashboard root"):
        read_scenario(scenario_copy)


@pytest.mark.parametrize("name", ["../outside.yaml", "..\\outside.yaml", "../../x.yaml"])
def test_dashboard_txt_escape_is_refused(scenario_copy: Path, name: str) -> None:
    (scenario_copy / "outside.yaml").write_text("views: []\n", encoding="ascii")
    (scenario_copy / "dashboard.txt").write_text(name + "\n", encoding="ascii")
    with pytest.raises(ScenarioError):
        read_scenario(scenario_copy)


def test_absolute_dashboard_txt_is_refused(scenario_copy: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_text("views: []\n", encoding="ascii")
    (scenario_copy / "dashboard.txt").write_text(outside.as_posix() + "\n", encoding="ascii")
    with pytest.raises(ScenarioError, match="leaves the scenario directory"):
        read_scenario(scenario_copy)


def test_linked_file_leaving_the_root_is_refused(scenario_copy: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.json"
    outside.write_text("[]", encoding="ascii")
    (scenario_copy / "states.json").unlink()
    try:
        (scenario_copy / "states.json").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks are not available")
    with pytest.raises(ScenarioError, match="leaves the scenario directory"):
        read_scenario(scenario_copy)


@pytest.mark.parametrize("name", [fake.DASHBOARD_TXT, fake.REGISTRIES_JSON, fake.STATES_JSON])
def test_required_files_must_exist(scenario_copy: Path, name: str) -> None:
    (scenario_copy / name).unlink()
    with pytest.raises(ScenarioError, match="missing"):
        read_scenario(scenario_copy)


def test_bad_registries_and_states_are_refused(scenario_copy: Path) -> None:
    (scenario_copy / "registries.json").write_text('{"bogus": []}', encoding="ascii")
    with pytest.raises(ScenarioError, match="unknown keys: bogus"):
        read_scenario(scenario_copy)
    (scenario_copy / "registries.json").write_text("[]", encoding="ascii")
    with pytest.raises(ScenarioError, match="not a JSON object"):
        read_scenario(scenario_copy)
    shutil.copy(SCENARIO / "registries.json", scenario_copy / "registries.json")
    (scenario_copy / "states.json").write_text("{}", encoding="ascii")
    with pytest.raises(ScenarioError, match="not a JSON list"):
        read_scenario(scenario_copy)
    (scenario_copy / "states.json").write_text('[{"entity_id": 5}]', encoding="ascii")
    with pytest.raises(ScenarioError, match="malformed or repeated"):
        read_scenario(scenario_copy)


def test_missing_directory_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match="does not exist"):
        read_scenario(tmp_path / "none")


# --- the script ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "line", "why"),
    [
        ("not json\n", 1, "not valid JSON"),
        ("[1]\n", 1, "JSON object"),
        ('{"at": 1, "bogus": 2}\n', 1, "unknown keys: bogus"),
        ('{"at": 1}\n', 1, "a line is"),
        ('{"event": {}}\n', 1, "a line is"),
        ('{"at": 1, "event": {}, "conn": "CONNECTED"}\n', 1, "a line is"),
        ('{"at": "1", "event": {}}\n', 1, "at must be"),
        ('{"at": true, "event": {}}\n', 1, "at must be"),
        ('{"at": -1, "event": {}}\n', 1, "at must be"),
        ('{"at": NaN, "event": {}}\n', 1, "at must be"),
        ('{"at": 1, "event": []}\n', 1, "event must be an object"),
        ('{"at": 1, "conn": "NOPE"}\n', 1, "ConnState name"),
        ('{"at": 1, "conn": 3}\n', 1, "ConnState name"),
        ('{"loop": false}\n', 1, "loop must be true"),
        ('{"loop": 1}\n', 1, "loop must be true"),
        ('{"loop": true, "at": 1}\n', 1, "a line is"),
    ],
)
def test_bad_script_line_is_refused_with_its_number(text: str, line: int, why: str) -> None:
    prefix = '{"at": 0.5, "conn": "CONNECTED"}\n\n'
    with pytest.raises(ScenarioError) as info:
        parse_script(prefix + text)
    assert str(info.value).startswith(f"script.jsonl:{line + 2}:")
    assert why in str(info.value)


def test_script_order_and_loop_rules() -> None:
    with pytest.raises(ScenarioError, match=r"script\.jsonl:2: at must not decrease"):
        parse_script(_line(2, conn="CONNECTED") + "\n" + _line(1, conn="LATCHED") + "\n")
    with pytest.raises(ScenarioError, match=r"script\.jsonl:3: nothing may follow"):
        parse_script(_line(1, conn="CONNECTED") + '\n{"loop": true}\n' + _line(2, event={}) + "\n")
    with pytest.raises(ScenarioError, match="loop needs"):
        parse_script('{"loop": true}\n')
    with pytest.raises(ScenarioError, match="loop needs"):
        parse_script(_line(0, conn="CONNECTED") + '\n{"loop": true}\n')


def test_bad_script_in_a_scenario_names_the_file(scenario_copy: Path) -> None:
    (scenario_copy / "script.jsonl").write_text('{"at": 1, "x": 1}\n', encoding="ascii")
    with pytest.raises(ScenarioError, match=r"^script\.jsonl:1:"):
        read_scenario(scenario_copy)


def test_empty_and_absent_script() -> None:
    assert parse_script("") == ScriptTimeline()
    assert parse_script("\n  \n") == ScriptTimeline()
    assert read_scenario(SCENARIO).timeline.loop is True


def test_shipped_script_parses() -> None:
    timeline = read_scenario(SCENARIO).timeline
    assert [e.at for e in timeline.entries] == [1.0, 2.0, 3.0, 5.0, 6.0, 7.0]
    assert timeline.period == 7.0
    assert [e.conn for e in timeline.entries if e.conn] == [
        ConnState.RECONNECTING, ConnState.CONNECTED,
    ]


# --- the replay ---------------------------------------------------------------------------


class _Run:
    """Collects what a replay reports, with a fake clock that sleep advances."""

    def __init__(self, stop_after: int | None = None) -> None:
        self.now = 100.0
        self.sleeps: list[float] = []
        self.log: list[tuple[float, str, Any]] = []
        self.stop_after = stop_after

    def clock(self) -> float:
        return self.now

    async def sleep(self, delay: float) -> None:
        self.sleeps.append(delay)
        self.now += delay

    def on_conn(self, state: ConnState) -> None:
        self.log.append((self.now, "conn", state))
        self._maybe_stop()

    def on_changes(self, changes: list[Change]) -> None:
        self.log.append((self.now, "changes", changes))
        self._maybe_stop()

    def _maybe_stop(self) -> None:
        if self.stop_after is not None and len(self.log) >= self.stop_after:
            raise _Stop


class _Stop(Exception):
    pass


def _replay(scenario: Scenario, run: _Run) -> EntityStore:
    store = EntityStore()
    source = FakeSource(scenario)

    async def go() -> None:
        await asyncio.wait_for(
            source.run(store, run.on_conn, run.on_changes, run.sleep, run.clock), timeout=30
        )

    try:
        asyncio.run(go())
    except _Stop:
        pass
    return store


def _cut(scenario: Scenario, text: str) -> Scenario:
    return Scenario(
        root=scenario.root, dashboard=scenario.dashboard, registries=scenario.registries,
        states=scenario.states, timeline=parse_script(text),
    )


def test_replay_yields_scripted_changes_and_conn_states_in_order() -> None:
    scenario = read_scenario(SCENARIO)
    text = "".join(
        line + "\n"
        for line in (
            _line(1, event={"c": {"light.fx_beta": {"+": {"s": "off", "lu": 5.0}}}}),
            _line(3, conn="RECONNECTING"),
            _line(5, conn="CONNECTED"),
            _line(6, event={"c": {"light.fx_beta": {"+": {"s": "on", "lu": 6.0}}}}),
        )
    )
    run = _Run()
    store = _replay(_cut(scenario, text), run)
    kinds = [(at - 100.0, kind) for at, kind, _ in run.log]
    assert kinds == [
        (0.0, "changes"), (0.0, "conn"), (1.0, "changes"), (3.0, "conn"), (5.0, "conn"),
        (6.0, "changes"),
    ]
    assert run.sleeps == [1.0, 2.0, 2.0, 1.0]
    assert run.log[1][2] is ConnState.CONNECTED
    assert [e[2] for e in run.log if e[1] == "conn"] == [
        ConnState.CONNECTED, ConnState.RECONNECTING, ConnState.CONNECTED,
    ]
    first = run.log[0][2]
    assert len(first) == len(scenario.states)
    assert run.log[2][2] == [Change("light.fx_beta", ChangeKind.CHANGED)]
    assert run.log[5][2] == [Change("light.fx_beta", ChangeKind.CHANGED)]
    state = store.get("light.fx_beta")
    assert state is not None
    assert state.state == "on"


def test_replay_skips_the_sleep_for_entries_already_due() -> None:
    scenario = read_scenario(SCENARIO)
    text = _line(0, conn="LATCHED") + "\n" + _line(0, conn="CONNECTED") + "\n"
    run = _Run()
    _replay(_cut(scenario, text), run)
    assert run.sleeps == []
    assert [e[2] for e in run.log if e[1] == "conn"] == [
        ConnState.CONNECTED, ConnState.LATCHED, ConnState.CONNECTED,
    ]


def test_an_event_that_changes_nothing_reports_no_changes() -> None:
    scenario = read_scenario(SCENARIO)
    text = _line(1, event={"c": {"light.fx_alpha": {"+": {"s": "on"}}}}) + "\n"
    run = _Run()
    _replay(_cut(scenario, text), run)
    assert [kind for _, kind, _ in run.log] == ["changes", "conn"]


def test_loop_repeats_the_timeline() -> None:
    scenario = read_scenario(SCENARIO)
    text = "".join(
        line + "\n"
        for line in (
            _line(1, event={"c": {"light.fx_beta": {"+": {"s": "off", "lu": 5.0}}}}),
            _line(2, event={"c": {"light.fx_beta": {"+": {"s": "on", "lu": 6.0}}}}),
            _line(3, conn="RECONNECTING"),
            '{"loop": true}',
        )
    )
    run = _Run(stop_after=2 + 3 * 3)
    _replay(_cut(scenario, text), run)
    entries = [(round(at - 100.0, 6), kind) for at, kind, _ in run.log]
    assert entries == [
        (0.0, "changes"), (0.0, "conn"),
        (1.0, "changes"), (2.0, "changes"), (3.0, "conn"),
        (4.0, "changes"), (5.0, "changes"), (6.0, "conn"),
        (7.0, "changes"), (8.0, "changes"), (9.0, "conn"),
    ]
    assert run.sleeps == [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0]


def test_shipped_script_loops_and_returns_to_its_start() -> None:
    scenario = read_scenario(SCENARIO)
    run = _Run(stop_after=2 + 6 + 6)
    store = _replay(scenario, run)
    states = {s.entity_id: s.state for s in store.states()}
    assert states["input_select.console_state"] == "normal"
    assert states["light.fx_beta"] == "on"
    conns = [e[2] for e in run.log if e[1] == "conn"]
    assert conns[:3] == [ConnState.CONNECTED, ConnState.RECONNECTING, ConnState.CONNECTED]
    assert len(conns) == 5


def test_a_script_free_scenario_replays_the_snapshot_and_returns(scenario_copy: Path) -> None:
    (scenario_copy / "script.jsonl").unlink()
    run = _Run()
    store = _replay(read_scenario(scenario_copy), run)
    assert [kind for _, kind, _ in run.log] == ["changes", "conn"]
    assert len(store) == len(read_scenario(SCENARIO).states)


def test_cancelling_a_replay_leaves_no_task() -> None:
    scenario = read_scenario(SCENARIO)
    store = EntityStore()
    run = _Run()
    gate: list[asyncio.Event] = []

    async def block(delay: float) -> None:
        run.sleeps.append(delay)
        await gate[0].wait()

    async def go() -> None:
        gate.append(asyncio.Event())
        task = asyncio.create_task(
            FakeSource(scenario).run(store, run.on_conn, run.on_changes, block, run.clock)
        )
        for _ in range(5):
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(go())
    assert run.sleeps == [1.0]


# --- no network ---------------------------------------------------------------------------


def test_reading_and_replaying_opens_no_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a socket was created")

    class Refusing(socket.socket):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            refuse()

    # asyncio.run builds its own self-pipe sockets, so the guard covers read and replay only.
    monkeypatch.setattr(socket, "socket", Refusing)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    scenario = read_scenario(SCENARIO)
    store = EntityStore()
    run = _Run(stop_after=8)

    async def drive() -> None:
        await FakeSource(scenario).run(store, run.on_conn, run.on_changes, run.sleep, run.clock)

    coro = drive()
    try:
        coro.send(None)
    except (_Stop, StopIteration):
        pass
    finally:
        coro.close()
    assert len(run.log) == 8


def test_the_module_imports_no_network_or_qt_code() -> None:
    tree = ast.parse(Path(fake.__file__).read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    assert not names & {"socket", "ssl", "aiohttp", "websockets", "http", "urllib", "requests",
                        "PySide6", "shiboken6", "gi"}
    # The loopback guard in conftest stays on: a non-loopback connect still fails.
    # The guard raises before any packet leaves, so this opens no socket to the address.
    with pytest.raises(NonLoopbackConnectError):
        socket.create_connection(("192.0.2.1", 80), timeout=1)


def _markdown_node(content: str = "{{ 1 }}") -> Any:
    config = {"views": [{"path": "v", "type": "sections", "sections": [{"cards": [
        {"type": "markdown", "content": content},
        {"type": "markdown", "content": "plain"},
    ]}]}]}
    model = import_dashboard(
        config, read_scenario(SCENARIO).registries, {}, PolicyInputs(_NoActions())
    ).model
    assert model is not None
    return [n for n in model.live_nodes() if n.type == "markdown"]


def test_template_result_prefers_the_path_over_the_key() -> None:
    templated, plain = _markdown_node()
    key = markdown_spec(templated, None).key  # type: ignore[union-attr]
    scenario = dataclasses.replace(
        read_scenario(SCENARIO), templates={key: "by key", templated.path: "by path"}
    )
    got = scenario.template_result(templated)
    assert got == TemplateResult("by path", None, 0, False)
    by_key = dataclasses.replace(scenario, templates={key: "by key"})
    got = by_key.template_result(templated)
    assert got is not None and got.text == "by key"
    assert by_key.template_result(plain) is None


def test_template_result_is_none_when_absent() -> None:
    templated, _ = _markdown_node()
    scenario = dataclasses.replace(read_scenario(SCENARIO), templates=None)
    assert scenario.template_result(templated) is None
    empty = dataclasses.replace(scenario, templates={})
    assert empty.template_result(templated) is None
