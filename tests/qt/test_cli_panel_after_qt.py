"""`hapanel panel` without PySide6 in a process that already loaded Qt."""

import os

import pytest

from hapanel.cli import PANEL_NO_QT, main


def test_no_pyside6_after_qt_loaded(
    request: pytest.FixtureRequest,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import hapanel.ui.app  # noqa: F401  (loads Qt and caches the module)

    before = os.environ.get("QT_QUICK_CONTROLS_CONF")
    request.getfixturevalue("block_qt")
    assert main(["panel"]) == 1
    captured = capsys.readouterr()
    assert captured.err == PANEL_NO_QT + "\n"
    assert captured.out == ""
    assert "Traceback" not in captured.err
    assert "QT_QUICK_CONTROLS_CONF" not in os.environ
    monkeypatch.undo()
    assert os.environ.get("QT_QUICK_CONTROLS_CONF") == before
