"""`hapanel panel` without Qt, and the other commands never loading it (GUI-DESIGN.md E26)."""

import subprocess
import sys
from pathlib import Path

import pytest

from hapanel.cli import PANEL_FAKE_HA_URL, PANEL_NO_QT, main

PROBE = Path(__file__).parent / "probe_cli_modules.py"


def test_panel_without_pyside6_exits_1_with_the_fixed_message(
    capsys: pytest.CaptureFixture[str], block_qt: None
) -> None:
    # None in sys.modules makes `import PySide6` raise ImportError, whether or not Qt is installed.
    assert main(["panel"]) == 1
    captured = capsys.readouterr()
    assert captured.err == PANEL_NO_QT + "\n"
    assert captured.out == ""
    assert "Traceback" not in captured.err


def test_panel_takes_config_and_state_dir() -> None:
    from hapanel.cli import _parser

    args = _parser().parse_args(["panel", "--config", "c.toml", "--state-dir", "s"])
    assert (args.config, args.state_dir) == (Path("c.toml"), Path("s"))
    assert _parser().parse_args(["panel"]).config is None


def test_other_commands_never_load_qt() -> None:
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(PROBE)], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("LOADED []"), result.stdout


def test_fake_mode_refuses_a_config_ha_url_and_never_prints_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url = "ws://127.0.0.1:8123/api/websocket"
    config = tmp_path / "config.toml"
    config.write_text(f'[ha]\nurl = "{url}"\n', encoding="ascii")
    scenario = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
    monkeypatch.delenv("HAPANEL_HA_URL", raising=False)
    monkeypatch.setenv("HAPANEL_FAKE", str(scenario))
    # Refused before Qt is imported, so this runs where PySide6 is absent too.
    assert main(["panel", "--config", str(config)]) == 1
    captured = capsys.readouterr()
    assert captured.err == f"hapanel panel: {PANEL_FAKE_HA_URL}\n"
    assert "[ha] url" in captured.err
    assert url not in captured.err + captured.out
    assert "127.0.0.1" not in captured.err + captured.out
    assert captured.out == ""


SWITCH_VARS = (
    "HAPANEL_READONLY", "HAPANEL_ACTIONS", "HAPANEL_BRIDGE", "HAPANEL_MEDIA",
    "HAPANEL_HA_URL", "HAPANEL_FAKE", "STATE_DIRECTORY",
)


@pytest.fixture
def clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in SWITCH_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    ("var", "value", "text"),
    [
        ("HAPANEL_READONLY", "0", "HAPANEL_READONLY must be 1 or unset"),
        ("HAPANEL_ACTIONS", "on", "HAPANEL_ACTIONS must be off or unset"),
        ("HAPANEL_BRIDGE", "on", "HAPANEL_BRIDGE must be off or unset"),
        ("HAPANEL_MEDIA", "on", "HAPANEL_MEDIA must be off, stills or unset"),
    ],
)
def test_live_panel_refuses_an_unsafe_switch_before_qt(
    var: str, value: str, text: str, clean_env: None, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], tmp_path: Path,
) -> None:
    monkeypatch.setenv(var, value)
    # Refused before Qt is imported, so this runs where PySide6 is absent too.
    assert main(["panel", "--state-dir", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.err == f"hapanel panel: refusing to start: {text}\n"
    assert captured.out == ""


def test_live_panel_with_stills_reaches_the_qt_import(
    clean_env: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    block_qt: None, tmp_path: Path,
) -> None:
    monkeypatch.setenv("HAPANEL_MEDIA", "stills")
    assert main(["panel", "--state-dir", str(tmp_path)]) == 1
    assert capsys.readouterr().err == PANEL_NO_QT + "\n"


def test_live_panel_refuses_a_bad_state_directory_variable(
    clean_env: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("STATE_DIRECTORY", "relative/dir")
    assert main(["panel"]) == 1
    captured = capsys.readouterr()
    assert captured.err == "hapanel panel: STATE_DIRECTORY must be one absolute path\n"


def test_live_panel_with_safe_switches_reaches_the_qt_import(
    clean_env: None, capsys: pytest.CaptureFixture[str], block_qt: None, tmp_path: Path
) -> None:
    assert main(["panel", "--state-dir", str(tmp_path)]) == 1
    assert capsys.readouterr().err == PANEL_NO_QT + "\n"


def test_fake_panel_ignores_the_live_switch_rules_it_does_not_own(
    clean_env: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    block_qt: None,
) -> None:
    # HAPANEL_MEDIA is not part of the fake rules (check_fake_switches), and fake mode never
    # resolves $STATE_DIRECTORY.
    scenario = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
    monkeypatch.setenv("HAPANEL_FAKE", str(scenario))
    monkeypatch.setenv("HAPANEL_MEDIA", "on")
    monkeypatch.setenv("STATE_DIRECTORY", "relative/dir")
    assert main(["panel"]) == 1
    assert capsys.readouterr().err == PANEL_NO_QT + "\n"
