"""`hapanel panel` stops on SIGTERM, logs its screen and asks for full screen under Wayland."""

import logging
import os
import queue
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

SCENARIO = Path(__file__).parent.parent / "fixtures" / "scenarios" / "overview-synthetic"
WAIT_S = 60
pytestmark = pytest.mark.skipif(
    not hasattr(signal, "SIGTERM") or sys.platform == "win32", reason="POSIX signals"
)


def test_the_panel_logs_its_screen_and_stops_on_sigterm(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "HAPANEL_FAKE": str(SCENARIO),
        "QT_QPA_PLATFORM": "offscreen",
        "QT_QUICK_BACKEND": "software",
        "QT_FORCE_STDERR_LOGGING": "1",
    }
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "hapanel.cli", "panel", "--state-dir", str(tmp_path)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line.rstrip("\n"))
        lines.put(None)

    reader = threading.Thread(target=pump, name="panel-output", daemon=True)
    reader.start()
    seen: list[str] = []
    try:
        while True:
            line = lines.get(timeout=WAIT_S)  # blocks on the output; no sleep
            if line is None:
                break
            seen.append(line)
            if line.endswith("screen main"):
                break
        assert any(line.endswith("screen main") for line in seen), seen
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=WAIT_S) == 0, seen
        reader.join(timeout=WAIT_S)
        while (line := lines.get(timeout=WAIT_S)) is not None:
            seen.append(line)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=WAIT_S)
    assert [line for line in seen if ".qml" in line] == [], seen


def _in_own_process(tmp_path: Path, body: str) -> None:
    """Run `body` in a fresh interpreter: quitting the application would leave the one that the
    whole pytest process shares unable to run an event loop."""
    head = f"""
import os, signal
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from hapanel.engine.config import Config
from hapanel.engine.runtime import PanelRuntime
from hapanel.engine.switches import Switches
from hapanel.ui import app
gui = QGuiApplication([])
switches = Switches(True, True, True, True, None, Path({str(SCENARIO)!r}))
state = Path({str(tmp_path)!r})
"""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"}
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", head + body], env=env, capture_output=True, text=True,
        timeout=WAIT_S, check=False,
    )
    assert done.returncode == 0, done.stderr


def test_sigterm_before_exec_still_ends_the_run(tmp_path: Path) -> None:
    # Without the queued quit the run would never end, and the timeout fails the test.
    _in_own_process(tmp_path, """
real_start = PanelRuntime.start
def start_then_term(self):
    real_start(self)
    os.kill(os.getpid(), signal.SIGTERM)  # arrives before exec() runs
PanelRuntime.start = start_then_term
assert app.run(Config(), switches, state) == 0
""")


def test_run_restores_the_old_signal_handlers(tmp_path: Path) -> None:
    _in_own_process(tmp_path, """
before = {sig: signal.getsignal(sig) for sig in app.STOP_SIGNALS}
during = {}
def probe():
    during.update({sig: signal.getsignal(sig) for sig in app.STOP_SIGNALS})
    gui.quit()
QTimer.singleShot(0, probe)
assert app.run(Config(), switches, state) == 0
assert all(during[sig] != before[sig] for sig in app.STOP_SIGNALS)
assert {sig: signal.getsignal(sig) for sig in app.STOP_SIGNALS} == before
""")


@pytest.mark.parametrize(
    ("platform", "expected"),
    [("wayland", True), ("wayland-egl", True), ("offscreen", False), ("xcb", False)],
)
def test_full_screen_only_under_wayland(platform: str, expected: bool) -> None:
    from hapanel.ui.app import wants_full_screen

    assert wants_full_screen(platform) is expected


def test_the_layer_model_logs_once_per_screen_change(caplog: pytest.LogCaptureFixture) -> None:
    from test_layer_screens import _frame

    from hapanel.engine.layer import Content
    from hapanel.ui.layer_model import LayerModel

    model = LayerModel()
    with caplog.at_level(logging.INFO, logger="hapanel.ui.layer_model"):
        for content in (Content.FULL, Content.FULL, Content.FULL, Content.LOCKED, Content.LOCKED):
            model.apply(_frame(content))
    assert [r.getMessage() for r in caplog.records] == ["screen main", "screen locked"]
