"""Qt tests run only where Debian's PySide6 is installed (the CI qt job)."""

import os

import pytest


@pytest.fixture(autouse=True)
def _require_pyside6() -> None:
    # A fixture, not a module-level call: each test module imports PySide6 inside its tests, so
    # the skip also covers collection on a machine without Qt.
    if os.environ.get("HAPANEL_QT_REQUIRED") == "1":
        # The CI qt job sets this: a missing PySide6 must fail the job, not skip every test.
        try:
            import PySide6  # noqa: F401
        except ImportError:
            pytest.fail("HAPANEL_QT_REQUIRED=1 but PySide6 is not importable", pytrace=False)
        return
    pytest.importorskip(
        "PySide6", reason="PySide6 is not installed; these tests run in the CI qt job"
    )


@pytest.fixture(autouse=True)
def _closing_a_window_quits_nothing(_require_pyside6: None) -> None:
    """The whole pytest process shares one application. By default the last window to close posts
    a quit event to it; the next `processEvents` outside `exec` then makes every later event loop
    return at once."""
    from PySide6.QtGui import QGuiApplication

    QGuiApplication.setQuitOnLastWindowClosed(False)
