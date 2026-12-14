"""`hapanel panel` without Qt, and the other commands never loading it (GUI-DESIGN.md E26)."""

import subprocess
import sys
from pathlib import Path

import pytest

from hapanel.cli import PANEL_FAKE_HA_URL, PANEL_NO_QT, main

PROBE = Path(__file__).parent / "probe_cli_modules.py"


def test_panel_without_pyside6_exits_1_with_the_fixed_message(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # None in sys.modules makes `import PySide6` raise ImportError, whether or not Qt is installed.
    monkeypatch.setitem(sys.modules, "PySide6", None)
    for name in ("hapanel.ui.app", "hapanel.ui.bridge"):
        monkeypatch.delitem(sys.modules, name, raising=False)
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
