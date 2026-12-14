"""The hapanel command line, called in-process on synthetic fixtures (PLAN.md 5.5, 5.9)."""

import copy
import json
import tempfile
from pathlib import Path
from typing import Any

import pytest

from hapanel.cli import EXIT_FAILED, EXIT_FINGERPRINT, EXIT_RATCHET, main
from hapanel.engine.importer.pipeline import LoadStatus, load_model

SECRET_VALUE = "SENTINEL-SECRET-NAME-4471"

DASHBOARD = """\
decluttering_templates:
  tile:
    card:
      type: tile
      entity: "[[entity]]"
views:
  - path: home
    type: sections
    sections:
      - cards:
          - type: custom:decluttering-card
            template: tile
            for_each:
              domain: light
          - type: custom:no-such-card
          - type: custom:decluttering-card
            template: tile
            variables:
              - entity: light.one
"""

THEMES = """\
optimized:
  card-mod-theme: optimized
  card-mod-card: "ha-card { color: red; }"
  other-key: 1
"""


def states_payload() -> list[dict[str, Any]]:
    return [
        {
            "entity_id": f"light.{name}",
            "state": "on",
            "attributes": {"friendly_name": name},
            "last_changed": "2026-12-01T10:00:00+00:00",
            "last_updated": "2026-12-01T10:00:00+00:00",
            "context": {"id": f"c{name}"},
        }
        for name in ("one", "two")
    ]


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "dash"
    root.mkdir()
    (root / "main.yaml").write_text(DASHBOARD, encoding="utf-8")
    (root / "themes").mkdir()
    (root / "themes" / "optimized.yaml").write_text(THEMES, encoding="utf-8")
    return root


def run_import(tree: Path, tmp_path: Path, *extra: str) -> int:
    return main(
        ["import", "--root", str(tree), "--dashboard", "main.yaml",
         "--report", str(tmp_path / "coverage.json"), *extra]
    )


def test_help_works(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])
    assert exit_info.value.code == 0
    assert "import" in capsys.readouterr().out
    with pytest.raises(SystemExit) as exit_info:
        main(["import", "--help"])
    assert exit_info.value.code == 0


def test_import_with_registries_and_states_resolves_for_each(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    states = tmp_path / "states.json"
    states.write_text(json.dumps(states_payload()), encoding="utf-8")
    regs = tmp_path / "registries.json"
    regs.write_text(
        json.dumps({"entities": [{"entity_id": "light.one", "platform": "hue"}]}),
        encoding="utf-8",
    )
    model_path = tmp_path / "model.json"
    code = run_import(
        tree, tmp_path, "--registries", str(regs), "--states", str(states),
        "--model", str(model_path),
    )
    assert code == 0
    report = json.loads((tmp_path / "coverage.json").read_text(encoding="ascii"))
    assert report["version"] == 1
    paths = [r["path"] for r in report["rows"]]
    assert any(".cards[" in p for p in paths)
    refs = {e for r in report["rows"] for e in r["entity_refs"]}
    assert {"light.one", "light.two"} <= refs
    assert report["rules"]["card_node_rule"]["wrappers_expanded"] == 1
    assert load_model(model_path).status is LoadStatus.OK
    assert "model hash" in capsys.readouterr().out


def _cover_rows(tree: Path, tmp_path: Path, *extra: str) -> dict[str, Any]:
    (tree / "main.yaml").write_text(
        "views:\n  - path: a\n    type: sections\n    sections:\n      - cards:\n"
        "          - type: tile\n            entity: cover.garage\n"
        "            tap_action:\n              action: toggle\n",
        encoding="utf-8",
    )
    states = tmp_path / "states.json"
    payload = states_payload()
    payload[0].update(entity_id="cover.garage")
    states.write_text(json.dumps(payload), encoding="utf-8")
    assert run_import(tree, tmp_path, "--states", str(states), *extra) == 0
    return json.loads((tmp_path / "coverage.json").read_text(encoding="ascii"))  # type: ignore[no-any-return]


def _gates(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        gate for row in report["rows"] for action in row["actions"]
        for gate in action["gate_classes"]
    ]


def test_import_config_sets_confirm_class(tree: Path, tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text('[actions]\nconfirm = ["cover.garage"]\n', encoding="utf-8")
    report = _cover_rows(tree, tmp_path, "--config", str(config))
    assert report["policy_inputs"] == "config"
    gates = _gates(report)
    assert gates
    assert all(g["confirm"] for g in gates)


def test_import_config_pin_list_shows_pin_class(tree: Path, tmp_path: Path) -> None:
    (tree / "main.yaml").write_text(
        "views:\n  - path: a\n    type: sections\n    sections:\n      - cards:\n"
        "          - type: tile\n            entity: lock.front\n"
        "            tap_action:\n              action: perform-action\n"
        "              perform_action: lock.unlock\n"
        "              target:\n                entity_id: lock.front\n",
        encoding="utf-8",
    )
    states = tmp_path / "states.json"
    payload = states_payload()
    payload[0].update(entity_id="lock.front", state="locked")
    states.write_text(json.dumps(payload), encoding="utf-8")
    config = tmp_path / "config.toml"
    config.write_text('[actions]\npin = ["lock.front"]\n', encoding="utf-8")
    assert run_import(tree, tmp_path, "--states", str(states), "--config", str(config)) == 0
    report = json.loads((tmp_path / "coverage.json").read_text(encoding="ascii"))
    gates = _gates(report)
    assert gates
    assert all(g["pin_required"] for g in gates)
    assert run_import(tree, tmp_path, "--states", str(states)) == 0
    report = json.loads((tmp_path / "coverage.json").read_text(encoding="ascii"))
    assert not any(g["pin_required"] for g in _gates(report))


def test_import_without_config_records_none(tree: Path, tmp_path: Path) -> None:
    report = _cover_rows(tree, tmp_path)
    assert report["policy_inputs"] == "none"
    gates = _gates(report)
    assert gates
    assert not any(g["confirm"] for g in gates)


def test_import_bad_config_exits_failed(tree: Path, tmp_path: Path) -> None:
    config = tmp_path / "config.toml"
    config.write_text("[nope]\nx = 1\n", encoding="utf-8")
    assert run_import(tree, tmp_path, "--config", str(config)) == EXIT_FAILED


def test_import_without_states_matches_nothing(tree: Path, tmp_path: Path) -> None:
    assert run_import(tree, tmp_path) == 0
    report = json.loads((tmp_path / "coverage.json").read_text(encoding="ascii"))
    refs = {e for r in report["rows"] for e in r["entity_refs"]}
    assert refs == {"light.one"}


def test_secret_fixture_exits_non_zero_without_echo(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tree / "main.yaml").write_text(
        f"views:\n  - path: a\n    title: !secret {SECRET_VALUE}\n", encoding="utf-8"
    )
    code = run_import(tree, tmp_path)
    captured = capsys.readouterr()
    assert code == EXIT_FAILED
    assert "main.yaml:3" in captured.err
    assert SECRET_VALUE not in captured.out + captured.err
    assert not (tmp_path / "coverage.json").exists()


def test_load_error_and_bad_inputs_exit_non_zero(tree: Path, tmp_path: Path) -> None:
    assert main(["import", "--root", str(tree), "--dashboard", "missing.yaml",
                 "--report", str(tmp_path / "c.json")]) == EXIT_FAILED
    bad = tmp_path / "bad.json"
    bad.write_text("not json", encoding="utf-8")
    assert run_import(tree, tmp_path, "--states", str(bad)) == EXIT_FAILED
    assert run_import(tree, tmp_path, "--registries", str(bad)) == EXIT_FAILED
    (tree / "main.yaml").write_text("just a string\n", encoding="utf-8")
    assert run_import(tree, tmp_path) == EXIT_FAILED


def make_report(tree: Path, tmp_path: Path) -> Path:
    assert run_import(tree, tmp_path) == 0
    return tmp_path / "coverage.json"


def test_write_baseline_then_compare_passes(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = make_report(tree, tmp_path)
    baseline = tmp_path / "baseline.json"
    assert main(["coverage", "--report", str(report), "--baseline", str(baseline),
                 "--write-baseline"]) == 0
    assert main(["coverage", "--report", str(report), "--baseline", str(baseline)]) == 0
    out = capsys.readouterr().out
    assert "ratchet: ok" in out
    assert "card_node_rule" in out and "typed_node_rule" in out and "entity_rule" in out


def test_ratchet_failure_exit_code(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = make_report(tree, tmp_path)
    data = json.loads(report.read_text(encoding="ascii"))
    lower = copy.deepcopy(data)
    lower["totals"]["placeholders"] = data["totals"]["placeholders"] - 1
    lower["totals"]["unsupported_types"] = []
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps(lower), encoding="ascii")
    code = main(["coverage", "--report", str(report), "--baseline", str(baseline)])
    assert code == EXIT_RATCHET
    assert "ratchet failure" in capsys.readouterr().err


def theme_args(tree: Path, fingerprint: Path) -> list[str]:
    return ["--theme-root", str(tree), "--theme", "themes/optimized.yaml",
            "--theme-name", "optimized", "--fingerprint", str(fingerprint)]


def test_fingerprint_write_match_and_mismatch(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report = make_report(tree, tmp_path)
    fingerprint = tmp_path / "fingerprint.txt"
    base = ["coverage", "--report", str(report), *theme_args(tree, fingerprint)]
    assert main(base) == EXIT_FINGERPRINT  # nothing recorded yet
    assert main([*base, "--write-fingerprint"]) == 0
    assert main(base) == 0
    (tree / "themes" / "optimized.yaml").write_text(
        THEMES.replace("red", "blue"), encoding="utf-8"
    )
    assert main(base) == EXIT_FINGERPRINT
    err = capsys.readouterr().err
    assert "fingerprint failure" in err and "blue" not in err


def test_coverage_usage_errors(tree: Path, tmp_path: Path) -> None:
    report = make_report(tree, tmp_path)
    assert main(["coverage", "--report", str(tmp_path / "none.json")]) == EXIT_FAILED
    assert main(["coverage", "--report", str(report), "--theme-name", "x"]) == EXIT_FAILED
    assert main(["coverage", "--report", str(report), "--write-baseline"]) == EXIT_FAILED


def test_states_not_list_exit_1(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    states = tmp_path / "states.json"
    states.write_text(json.dumps({"id": 1, "result": []}), encoding="utf-8")
    code = run_import(tree, tmp_path, "--states", str(states))
    err = capsys.readouterr().err
    assert code == EXIT_FAILED
    assert "states.json" in err and "not a JSON list" in err
    assert "result" not in err
    assert not (tmp_path / "coverage.json").exists()


def test_write_baseline_theme_failure_keeps_baseline(tree: Path, tmp_path: Path) -> None:
    report = make_report(tree, tmp_path)
    baseline = tmp_path / "baseline.json"
    baseline.write_text("old baseline\n", encoding="ascii")
    before = baseline.read_bytes()
    (tree / "themes" / "optimized.yaml").unlink()
    code = main(["coverage", "--report", str(report), "--baseline", str(baseline),
                 "--write-baseline", *theme_args(tree, tmp_path / "fingerprint.txt")])
    assert code == EXIT_FAILED
    assert baseline.read_bytes() == before
    assert not list(tmp_path.glob(".baseline.json.*"))


def test_report_write_oserror_no_traceback(
    tree: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    blocker = tmp_path / "blocker"
    blocker.write_text("a file", encoding="ascii")
    code = main(["import", "--root", str(tree), "--dashboard", "main.yaml",
                 "--report", str(blocker / "coverage.json")])
    err = capsys.readouterr().err
    assert code == EXIT_FAILED
    assert "cannot write coverage.json" in err
    assert "Traceback" not in err


def test_multi_file_write_failing_second_temp_leaves_both_unchanged(
    tree: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    report = make_report(tree, tmp_path)
    baseline = tmp_path / "baseline.json"
    baseline.write_text("old baseline\n", encoding="ascii")
    fingerprint = tmp_path / "fingerprint.txt"
    fingerprint.write_text("old fingerprint\n", encoding="ascii")
    before = (baseline.read_bytes(), fingerprint.read_bytes())
    real_mkstemp = tempfile.mkstemp
    calls: list[str] = []

    def failing_mkstemp(*args: Any, **kwargs: Any) -> Any:
        calls.append(kwargs.get("prefix", ""))
        if len(calls) == 2:
            raise OSError("disk full")
        return real_mkstemp(*args, **kwargs)

    monkeypatch.setattr(tempfile, "mkstemp", failing_mkstemp)
    code = main(["coverage", "--report", str(report), "--baseline", str(baseline),
                 "--write-baseline", "--write-fingerprint", *theme_args(tree, fingerprint)])
    assert code == EXIT_FAILED
    assert len(calls) == 2
    assert (baseline.read_bytes(), fingerprint.read_bytes()) == before
    assert not list(tmp_path.glob(".*.tmp"))
    assert "cannot write fingerprint.txt" in capsys.readouterr().err
