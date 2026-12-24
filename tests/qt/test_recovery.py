"""The recovery screen draws its text inside the window and runs by itself."""

import os
import subprocess
import sys

import pytest

pytest.importorskip("PySide6")

HEAD = """
from PySide6.QtCore import QSize, QTimer
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from hapanel.ui import recovery
"""


def _in_own_process(body: str) -> None:
    done = subprocess.run(  # noqa: S603
        [sys.executable, "-c", HEAD + body],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
        capture_output=True, text=True, timeout=60, check=False,
    )
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize(("width", "height"), [(1080, 1920), (1920, 1080)])
def test_the_text_is_drawn_and_stays_off_the_edges(width: int, height: int) -> None:
    _in_own_process(f"""
app = QGuiApplication([])
image = QImage({width}, {height}, QImage.Format.Format_RGB32)
painter = QPainter(image)
recovery.draw(painter, QSize({width}, {height}))
painter.end()
lit = [(x, y) for x in range(0, {width}, 2) for y in range(0, {height}, 2)
       if image.pixelColor(x, y).lightness() > 100]
assert any(y < {height} // 2 for _, y in lit), "no title"
assert any(y > {height} // 2 for _, y in lit), "no hint"
assert min(x for x, _ in lit) > 10 and max(x for x, _ in lit) < {width} - 10
""")


def test_main_shows_the_window_and_ends_with_the_loop() -> None:
    _in_own_process("""
def check():
    window, = QGuiApplication.topLevelWindows()
    assert window.isVisible()
    QGuiApplication.exit(7)
app = QGuiApplication([])
QTimer.singleShot(200, check)
assert recovery.main() == 7
""")
