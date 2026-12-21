"""FrameTimer and the geometry dump of `hapanel panel` (E23, M3.13)."""

import json
import os
import subprocess
import sys
from pathlib import Path

from test_view_root import _app, _delta_frame, _drain, _tile, _tree_frame

from hapanel.engine.health import LATENCY_EVERY, GuiStats
from hapanel.engine.present.views import CardDelta

SCENARIO = Path(__file__).parent.parent / "fixtures" / "scenarios" / "overview-synthetic"


def test_a_sampled_frame_is_timed_to_the_next_swap() -> None:
    _app()
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtQuick import QQuickWindow

    from hapanel.ui.bench import FrameTimer

    stats = GuiStats()
    window = QQuickWindow()
    timer = FrameTimer(stats, clock=lambda: 100.0)
    timer.watch(window)
    timer.applied(_tree_frame(_tile()), 99.5)
    frame = _delta_frame(CardDelta("p0", {"state_text": "Off"}))
    for _ in range(LATENCY_EVERY):
        timer.applied(frame, 99.998)
    window.frameSwapped.emit()
    QCoreApplication.processEvents()  # the connection is queued
    window.frameSwapped.emit()  # nothing is pending: not a second sample
    QCoreApplication.processEvents()
    text = stats.take()
    assert f"frames={LATENCY_EVERY + 1} deltas={LATENCY_EVERY} " in text
    assert "max_batch_ms=2.0 build_ms=500.0" in text
    assert "latency_samples=1 " in text
    assert f"latency_ms={(100.0 - frame.received_at) * 1000:.1f} " in text


def test_the_dump_holds_rectangles_and_no_text() -> None:
    _app()
    from hapanel.ui.bench import geometry_dump
    from hapanel.ui.view_root import ViewRoot

    root = ViewRoot()
    root.apply(_tree_frame(_tile("p0", "Secret state")))
    data = json.loads(geometry_dump(root, 1080.0))
    assert (data["source"], data["version"], data["viewport_width"]) == ("panel", 1, 1080.0)
    [card] = data["cards"]
    assert set(card) == {"path", "parent", "type", "visible", "x", "y", "width", "height"}
    assert card["path"] == "p0" and card["type"] == "tile"
    assert "Secret" not in json.dumps(data)
    root.clear()
    _drain()


def test_no_main_view_writes_no_file(tmp_path: Path, caplog: object) -> None:
    _app()
    from hapanel.ui.bench import write_geometry
    from hapanel.ui.view_root import ViewRoot

    write_geometry(tmp_path / "g.json", ViewRoot(), 1080.0)
    assert list(tmp_path.iterdir()) == []


def test_the_panel_writes_its_geometry_when_it_stops(tmp_path: Path) -> None:
    out = tmp_path / "geometry.json"
    code = f"""
from pathlib import Path
from PySide6.QtCore import QTimer
from PySide6.QtGui import QGuiApplication
from hapanel.engine.config import Config
from hapanel.engine.switches import Switches
from hapanel.ui import app
from hapanel.ui.view_root import ViewRoot
gui = QGuiApplication([])
rebuild = ViewRoot._rebuild
def rebuilt(self, frame):
    rebuild(self, frame)
    QTimer.singleShot(500, gui.quit)  # after the measured heights have settled
ViewRoot._rebuild = rebuilt
switches = Switches(True, True, True, True, None, Path({str(SCENARIO)!r}))
raise SystemExit(app.run(Config(), switches, None, geometry_out=Path({str(out)!r})))
"""
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"}
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["viewport_width"] == 1280.0
    assert len(data["cards"]) > 50
    assert any(card["visible"] and card["height"] > 0 for card in data["cards"])
