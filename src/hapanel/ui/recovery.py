"""The static screen of hapanel-recovery.service: fixed text, shown while the panel is down.

It is a painted window without QML or the GPU, and it imports nothing else of hapanel, so that
what broke the panel is unlikely to break this too. The rotation is labwc's output transform, as
for the panel. It never exits by itself; hapanel-retry.service stops it.
"""

import sys

from PySide6.QtCore import QMarginsF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QPainter,
    QPaintEvent,
    QRasterWindow,
    QTextOption,
)

TITLE = "Panel restarting"
HINT = "If this stays, check the journal: journalctl -u hapanel"


def draw(painter: QPainter, size: QSize) -> None:
    whole = QRectF(0, 0, size.width(), size.height())
    painter.fillRect(whole, QColor("black"))
    unit = min(size.width(), size.height()) // 30
    area = whole.marginsRemoved(QMarginsF(unit, unit, unit, unit))
    top, bottom = QRectF(area), QRectF(area)
    top.setBottom(whole.center().y() - unit / 2)
    bottom.setTop(whole.center().y() + unit / 2)
    font = QFont("Roboto")
    for text, rect, pixels, color, edge in (
        (TITLE, top, 3 * unit, "#e1e1e1", Qt.AlignmentFlag.AlignBottom),
        (HINT, bottom, unit, "#9b9b9b", Qt.AlignmentFlag.AlignTop),
    ):
        font.setPixelSize(max(1, pixels))
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(rect, text, QTextOption(Qt.AlignmentFlag.AlignHCenter | edge))


class RecoveryWindow(QRasterWindow):
    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802 (Qt's name)
        painter = QPainter(self)
        draw(painter, self.size())
        painter.end()


def main() -> int:
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)
    window = RecoveryWindow()
    window.setCursor(Qt.CursorShape.BlankCursor)
    window.showFullScreen()
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(main())
