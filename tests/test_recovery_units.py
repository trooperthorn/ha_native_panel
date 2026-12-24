"""The recovery screen and its retry, checked as text and by running the retry loop (offline)."""

import ast
import shutil
import subprocess
from pathlib import Path

import pytest

from test_panel_unit import _env, _one, _parse

ROOT = Path(__file__).resolve().parent.parent
SYSTEMD = ROOT / "data" / "systemd"
SCREEN = "hapanel-recovery.service"
RETRY = "hapanel-retry.service"
PAUSE_SECONDS = 300


def _unit(name: str) -> dict[str, dict[str, list[str]]]:
    return _parse((SYSTEMD / name).read_text(encoding="ascii"))


@pytest.mark.parametrize("name", [SCREEN, RETRY])
def test_neither_unit_can_be_enabled_and_no_other_unit_names_it(name: str) -> None:
    assert set(_unit(name)) == {"Unit", "Service"}
    for other in ("hapanel-shadow.service", "hapanel-session.service"):
        text = (SYSTEMD / other).read_text(encoding="ascii")
        assert "hapanel-recovery" not in text and "hapanel-retry" not in text
    assert "hapanel-shadow" not in str(_unit(name))


@pytest.mark.parametrize("name", [SCREEN, RETRY])
def test_no_conflicts_line(name: str) -> None:
    """Stopping hapanel.service stops the retry (PartOf=), and Conflicts= adds such a stop."""
    assert "Conflicts" not in _unit(name)["Unit"]
    assert "hapanel-re" not in _one(_unit("hapanel.service"), "Unit", "Conflicts")


def test_the_screen_has_no_credential_no_network_and_no_rights() -> None:
    unit = _unit(SCREEN)
    service = unit["Service"]
    assert _one(unit, "Service", "ExecStart") == "/usr/bin/python3 -I -m hapanel.ui.recovery"
    assert _one(unit, "Service", "User") == "hapanel"
    assert not [key for key in service if "Credential" in key or key == "IPAddressAllow"]
    assert not {"StateDirectory", "CacheDirectory", "DeviceAllow"} & set(service)
    for key, value in {
        "PrivateNetwork": "yes", "IPAddressDeny": "any", "RestrictAddressFamilies": "AF_UNIX",
        "PrivateDevices": "yes", "CapabilityBoundingSet": "", "NoNewPrivileges": "yes",
        "ProtectSystem": "strict", "ProtectHome": "yes",
    }.items():
        assert _one(unit, "Service", key) == value


def test_the_screen_uses_the_panels_session_and_waits_for_it_without_a_limit() -> None:
    unit, panel = _unit(SCREEN), _unit("hapanel.service")
    for key in ("QT_QPA_PLATFORM", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY"):
        assert _env(unit)[key] == _env(panel)[key]
    assert _one(unit, "Unit", "Requires") == "hapanel-session.service"
    assert _one(unit, "Unit", "After") == "hapanel-session.service"
    assert _one(unit, "Unit", "StartLimitIntervalSec") == "0"
    assert _one(unit, "Service", "Restart") == "always"
    assert unit["Service"]["ExecStartPre"][0] == _one(panel, "Service", "ExecStartPre")


def test_the_screen_imports_only_qt_core_and_gui() -> None:
    ui = ROOT / "src" / "hapanel" / "ui"
    modules: set[str | None] = set()
    # Running the module also imports the two packages it is in.
    for path in (ui / "recovery.py", ui / "__init__.py", ui.parent / "__init__.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="ascii"))):
            if isinstance(node, ast.Import):
                modules.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                modules.add(node.module)
    assert modules == {"sys", "PySide6.QtCore", "PySide6.QtGui"}


def test_the_screen_shows_the_two_fixed_texts() -> None:
    text = (ROOT / "src" / "hapanel" / "ui" / "recovery.py").read_text(encoding="ascii")
    assert '"Panel restarting"' in text
    assert '"If this stays, check the journal: journalctl -u hapanel"' in text
    assert "showFullScreen()" in text


def test_the_retry_runs_as_root_goes_with_the_panel_and_ends_the_screen() -> None:
    unit = _unit(RETRY)
    assert "User" not in unit["Service"]
    assert _one(unit, "Unit", "PartOf") == "hapanel.service"
    assert "Restart" not in unit["Service"]
    assert _one(unit, "Service", "ExecStopPost") == (
        "-/usr/bin/systemctl --no-block stop hapanel-recovery.service"
    )


def _run_retry(
    active_at_check: int, result: str = "exit-code", became_active: int = 0
) -> tuple[list[str], int]:
    """Run the unit's loop with stand-ins; returns the commands and the seconds slept."""
    shell = shutil.which("sh")
    if shell is None:
        pytest.skip("no sh")
    start = _one(_unit(RETRY), "Service", "ExecStart")
    prefix = "/bin/sh -c '"
    assert start.startswith(prefix) and start.endswith("'")
    script = start[len(prefix) : -1].replace("$$", "$")
    assert "'" not in script
    fakes = (
        "n=0; sleep() { echo \"sleep $1\"; }; "
        "systemctl() { case \"$1\" in is-active) n=$((n+1)); "
        f"[ $n -eq {active_at_check} ];; show) case \"$3\" in Result) echo {result};; "
        f"ActiveEnterTimestampMonotonic) echo {became_active};; "
        "ExecMainStartTimestampMonotonic) echo 500;; esac;; *) echo \"$*\";; esac; }; "
    )
    done = subprocess.run(  # noqa: S603
        [shell, "-c", fakes + script], capture_output=True, text=True, timeout=30, check=True
    )
    lines = done.stdout.splitlines()
    slept = sum(int(line.split()[1]) for line in lines if line.startswith("sleep "))
    return [line for line in lines if not line.startswith("sleep ")], slept


def test_the_retry_waits_five_minutes_then_resets_the_limit_and_starts_the_panel() -> None:
    commands, slept = _run_retry(active_at_check=0)
    assert slept == PAUSE_SECONDS
    assert commands == [
        "reset-failed hapanel.service hapanel-session.service",
        "--no-block start hapanel.service",
    ]


def test_the_retry_ends_early_when_the_panel_runs_again() -> None:
    assert _run_retry(active_at_check=3) == ([], 10)


def test_a_running_panel_killed_in_a_hung_stop_is_not_started_again() -> None:
    assert _run_retry(active_at_check=0, result="timeout", became_active=600) == ([], 0)


@pytest.mark.parametrize(("result", "became_active"), [("timeout", 400), ("watchdog", 600)])
def test_a_hung_start_and_a_crash_are_retried(result: str, became_active: int) -> None:
    commands, slept = _run_retry(0, result, became_active)
    assert slept == PAUSE_SECONDS
    assert commands[-1] == "--no-block start hapanel.service"


def test_the_runbook_clears_the_start_limit_before_a_start_by_hand() -> None:
    text = (ROOT / "docs" / "BENCH.md").read_text(encoding="ascii")
    intro = text.split("## 8. Recovery screen", 1)[1].split("Try it once:", 1)[0]
    assert "`sudo systemctl reset-failed hapanel && sudo systemctl restart hapanel`" in intro
    assert intro.count("systemctl restart hapanel") == 1


@pytest.mark.parametrize("name", [SCREEN, RETRY])
def test_unverified_is_marked_and_the_file_is_lf_ascii(name: str) -> None:
    raw = (SYSTEMD / name).read_bytes()
    assert "UNVERIFIED" in raw.decode("ascii").split("[Unit]")[0]
    assert b"\r" not in raw
