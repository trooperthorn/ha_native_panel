"""Qt tests run only where Debian's PySide6 is installed (the CI qt job)."""

import pytest


@pytest.fixture(autouse=True)
def _require_pyside6() -> None:
    # A fixture, not a module-level call: each test module imports PySide6 inside its tests, so
    # the skip also covers collection on a machine without Qt.
    pytest.importorskip(
        "PySide6", reason="PySide6 is not installed; these tests run in the CI qt job"
    )
