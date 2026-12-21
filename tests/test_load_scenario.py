"""tools/make_load_scenario.py makes a scenario the panel reads, changing state at the rate."""

import importlib.util
from pathlib import Path

import pytest

from hapanel.engine.fake import read_scenario

TOOL = Path(__file__).resolve().parent.parent / "tools" / "make_load_scenario.py"
_spec = importlib.util.spec_from_file_location("make_load_scenario", TOOL)
assert _spec is not None and _spec.loader is not None
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)


def test_the_scenario_loads_and_loops_at_the_rate(tmp_path: Path) -> None:
    out = tmp_path / "load"
    assert tool.main(["--rate", "50", str(out)]) == 0
    timeline = read_scenario(out).timeline
    assert timeline.loop
    assert timeline.period == pytest.approx(len(timeline.entries) / 50, abs=0.001)


def test_every_event_changes_the_state_it_names(tmp_path: Path) -> None:
    turns = tool.timeline([{"entity_id": "light.a", "state": "on"},
                           {"entity_id": "sensor.b", "state": "20.5"},
                           {"entity_id": "sensor.c", "state": "unknown"}], 1.0)
    changes = [next(iter(e["event"]["c"].items())) for e in turns if "event" in e]
    assert [(name, value["+"]["s"]) for name, value in changes] == [
        ("light.a", "off"), ("sensor.b", "10"), ("light.a", "on"), ("sensor.b", "20")
    ]


@pytest.mark.parametrize("rate", ["0", "-1", "1001"])
def test_a_bad_rate_or_an_existing_directory_is_refused(tmp_path: Path, rate: str) -> None:
    with pytest.raises(SystemExit):
        tool.main(["--rate", rate, str(tmp_path / "new")])
    with pytest.raises(SystemExit):
        tool.main(["--rate", "5", str(tmp_path)])
    assert list(tmp_path.iterdir()) == []
