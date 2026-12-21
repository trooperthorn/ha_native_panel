"""Source-level check that hapanel.ui.app installs its stop handlers before the runtime starts.

The Qt tests that exercise the behaviour run only in the CI qt job; this one runs everywhere.
"""

from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "src" / "hapanel" / "ui" / "app.py"


def test_stop_handlers_are_installed_before_the_runtime_starts() -> None:
    text = APP.read_text(encoding="ascii")
    run_body = text[text.index("\ndef run(") :]
    install = run_body.index("install_stop_handlers(")
    start = run_body.index("runtime.start()")
    restore = run_body.index("restore_signals()", start)
    assert install < start < restore


def test_the_handler_queues_the_quit_instead_of_calling_it() -> None:
    text = APP.read_text(encoding="ascii")
    assert "QTimer.singleShot(0, app.quit)" in text
