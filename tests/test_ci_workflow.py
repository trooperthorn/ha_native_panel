"""The CI workflow, checked as text (offline)."""

from pathlib import Path

import yaml

CI = Path(__file__).resolve().parent.parent / ".github" / "workflows" / "ci.yml"


def test_qt_job_requires_pyside6() -> None:
    workflow = yaml.safe_load(CI.read_text(encoding="ascii"))
    job = workflow["jobs"]["qt"]
    assert job["env"]["HAPANEL_QT_REQUIRED"] == "1"
    pytest_lines = [
        line
        for step in job["steps"]
        for line in str(step.get("run", "")).splitlines()
        if "-m pytest" in line
    ]
    assert len(pytest_lines) == 1
    assert "tests/qt" in pytest_lines[0]
    assert " -rs" in pytest_lines[0]


def _deb_steps() -> list[dict[str, object]]:
    workflow = yaml.safe_load(CI.read_text(encoding="ascii"))
    return list(workflow["jobs"]["deb"]["steps"])


def _step(name: str) -> dict[str, object]:
    matches = [step for step in _deb_steps() if step.get("name") == name]
    assert len(matches) == 1, name
    return matches[0]


def _index(name: str) -> int:
    return _deb_steps().index(_step(name))


def test_deb_job_runs_the_panel_after_install() -> None:
    step = _step("Run the panel")
    assert _index("Run the panel") > _index("Install")
    assert "uses" not in step
    assert isinstance(step["timeout-minutes"], int)
    assert 0 < step["timeout-minutes"] <= 10  # type: ignore[operator]
    script = str(step["run"])
    assert script.startswith("set -eu")
    # The fake scenario is the checkout's fixture, copied; the live address is never set.
    assert "tests/fixtures/scenarios/overview-synthetic" in script
    assert 'HAPANEL_FAKE="$work/scenario"' in script
    assert "HAPANEL_HA_URL" not in script
    assert "HAPANEL_READONLY=1 HAPANEL_ACTIONS=off" in script
    assert "HAPANEL_BRIDGE=off HAPANEL_MEDIA=off" in script
    assert "QT_QPA_PLATFORM=offscreen" in script
    assert "QT_QUICK_BACKEND=software" in script
    assert "QT_FORCE_STDERR_LOGGING=1" in script
    # Unprivileged, and setpriv execs so that $! is the panel.
    assert "setpriv --reuid hapanel --regid hapanel --clear-groups env" in script
    assert "runuser" not in script
    assert "hapanel panel --state-dir" in script
    assert "kill -TERM" in script
    assert "kill -KILL" in script
    assert '"$status" -ne 0' in script
    assert "Traceback" in script
    assert "cat \"$log\"" in script


def test_deb_job_waits_for_the_log_line_the_code_emits() -> None:
    source = (CI.parent.parent.parent / "src/hapanel/ui/layer_model.py").read_text(encoding="utf-8")
    assert 'log.info("screen %s", screen)' in source
    assert '"main"' in source
    assert "grep -q 'screen main' \"$log\"" in str(_step("Run the panel")["run"])


def test_deb_job_checks_the_installed_files_and_the_new_units() -> None:
    files = _step("Check the installed files")
    assert _index("Check the installed files") > _index("Install")
    script = str(files["run"])
    assert script.startswith("set -eu")
    assert "qml6-module-qtquick-vectorimage" in script
    assert "ui/qml" in script
    assert "assets/mdi" in script
    assert "ui/qtquickcontrols2.conf" in script
    assert "aarch64-linux-gnu" in script
    assert "multi-user.target.wants" in script
    for fragment in ("logind", "udev", "boot/"):
        assert fragment in script
    verify = str(_step("Verify the panel units")["run"])
    for unit in (
        "hapanel.service", "hapanel-session.service",
        "hapanel-recovery.service", "hapanel-retry.service",
    ):
        assert unit in verify
    assert "grep -q 'hapanel'" in verify
    # The shadow check stays as it was.
    assert "hapanel-shadow.service" in str(_step("Verify the unit")["run"])


def test_each_package_dates_its_files_anew_so_qt_drops_its_cached_qml() -> None:
    """Debian dates packaged files by the changelog and Qt compares only a QML file's date with
    its disk cache: with a fixed date an upgraded panel kept drawing the old QML."""
    text = (Path(__file__).parents[1] / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    dated = text.index(r'sed -i "1,/^ -- /s/^\( -- .*>  \).*/\1$(date -uR)/" debian/changelog')
    assert dated < text.index("dpkg-buildpackage -us -uc -b")
    assert "-name '*.qml' ! -newermt '1 hour ago'" in text
