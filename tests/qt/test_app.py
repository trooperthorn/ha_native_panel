"""The Qt adapter shell: refusing network factory, Basic style, run() with the fake source."""

import logging
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from hapanel.engine.config import Config
from hapanel.engine.switches import Switches

PROBE = Path(__file__).parent / "style_probe.py"
SCENARIO = Path(__file__).parent.parent / "fixtures" / "scenarios" / "overview-synthetic"
WAIT_MS = 10000


def test_nam_factory_refuses_an_http_request() -> None:
    from PySide6.QtCore import QEventLoop, QTimer, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtNetwork import QNetworkReply, QNetworkRequest

    from hapanel.ui.app import RefusingNamFactory

    QGuiApplication.instance() or QGuiApplication([])
    factory = RefusingNamFactory()
    nam = factory.create(None)
    reply = nam.get(QNetworkRequest(QUrl("http://127.0.0.1:9/x")))
    loop = QEventLoop()
    reply.finished.connect(loop.quit)
    if not reply.isFinished():
        QTimer.singleShot(WAIT_MS, loop.quit)
        loop.exec()
    assert reply.isFinished()
    # The request never left: no socket was tried, so this is not a connection error.
    assert reply.error() == QNetworkReply.NetworkError.ProtocolUnknownError


def test_all_text_is_drawn_in_roboto() -> None:
    from PySide6.QtGui import QFont, QFontInfo, QGuiApplication

    from hapanel.ui.app import use_text_font

    app = QGuiApplication.instance() or QGuiApplication([])
    before = app.font()
    try:
        use_text_font()
        assert app.font().family() == "Roboto"
        assert QFontInfo(QFont()).family() == "Roboto"
    finally:
        app.setFont(before)


def test_active_controls_style_is_basic() -> None:
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(PROBE)], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stderr
    assert "STYLE Basic" in result.stdout.splitlines(), result.stdout


def test_run_starts_and_stops_the_runtime() -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QGuiApplication

    from hapanel.ui import app

    gui = QGuiApplication.instance() or QGuiApplication([])
    switches = Switches(True, True, True, True, None, SCENARIO)
    QTimer.singleShot(0, gui.quit)
    assert app.run(Config(), switches, None) == 0
    assert [t for t in threading.enumerate() if t.name == "hapanel-runtime"] == []


def test_run_wires_heartbeat_to_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QGuiApplication

    from hapanel.engine.runtime import PanelRuntime
    from hapanel.ui import app
    from hapanel.ui.bridge import UiBridge

    made: list[UiBridge] = []

    class RecordingBridge(UiBridge):
        def __init__(self) -> None:
            super().__init__()
            made.append(self)

    beats: list[int] = []
    seen: dict[str, object] = {}
    monkeypatch.setattr(app, "UiBridge", RecordingBridge)
    monkeypatch.setattr(PanelRuntime, "gui_heartbeat", lambda self: beats.append(1))
    gui = QGuiApplication.instance() or QGuiApplication([])

    def probe() -> None:
        timer = made[0].heartbeat_timer
        seen["active"] = timer.isActive()
        seen["interval"] = timer.interval()
        timer.timeout.emit()
        gui.quit()

    switches = Switches(True, True, True, True, None, SCENARIO)
    QTimer.singleShot(0, probe)
    assert app.run(Config(), switches, None) == 0
    assert seen == {"active": True, "interval": 5000}
    assert beats == [1]
    assert not made[0].heartbeat_timer.isActive()
    assert [t for t in threading.enumerate() if t.name == "hapanel-runtime"] == []


def test_a_failed_qml_load_logs_one_fixed_line_and_returns_1(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from PySide6.QtGui import QGuiApplication

    from hapanel.ui import app

    QGuiApplication.instance() or QGuiApplication([])
    bad = tmp_path / "Main.qml"
    secret = "SECRET_QML_TEXT"
    bad.write_text(f"import QtQuick 2.15\nItem {{ {secret} !!! }}\n", encoding="ascii")
    monkeypatch.setattr(app, "MAIN_QML", bad)
    switches = Switches(True, True, True, True, None, SCENARIO)
    with caplog.at_level(logging.ERROR, logger="hapanel.ui.app"):
        assert app.run(Config(), switches, None) == 1
    assert [r.getMessage() for r in caplog.records] == [app.LOAD_FAILED]
    assert secret not in caplog.text
    assert [t for t in threading.enumerate() if t.name == "hapanel-runtime"] == []


def test_a_missing_icon_font_logs_one_fixed_line_and_gives_an_empty_table(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    from PySide6.QtGui import QGuiApplication

    from hapanel.ui import app

    QGuiApplication.instance() or QGuiApplication([])
    with caplog.at_level(logging.WARNING, logger=app.log.name):
        table = app.load_icon_codepoints(tmp_path / "nope.ttf")
    assert dict(table) == {}
    assert [r.getMessage() for r in caplog.records] == [app.FONT_FAILED]


def test_the_vendored_icon_font_registers_under_the_family_name_constant() -> None:
    from PySide6.QtGui import QFontDatabase, QGuiApplication

    from hapanel.engine.icons import MDI_FONT_FAMILY
    from hapanel.ui import app

    QGuiApplication.instance() or QGuiApplication([])
    table = app.load_icon_codepoints()
    assert table["lightbulb"] > 0
    assert MDI_FONT_FAMILY in QFontDatabase.families()
