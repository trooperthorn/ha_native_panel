"""Offscreen rendering is proven by grabbing pixels, not assumed from a window that loads."""

from typing import Any

PLAIN = b"""
import QtQuick
import QtQuick.Window

Window {
    visible: true
    width: 20
    height: 20
    Rectangle {
        anchors.fill: parent
        color: "red"
    }
}
"""

CONTROLS_AND_SHAPES = b"""
import QtQuick
import QtQuick.Controls
import QtQuick.Shapes
import QtQuick.Window

Window {
    visible: true
    width: 60
    height: 40
    Shape {
        x: 0
        y: 0
        width: 60
        height: 20
        ShapePath {
            fillColor: "blue"
            strokeColor: "transparent"
            startX: 0
            startY: 0
            PathLine { x: 60; y: 0 }
            PathLine { x: 60; y: 20 }
            PathLine { x: 0; y: 20 }
            PathLine { x: 0; y: 0 }
        }
    }
    Button {
        x: 0
        y: 20
        width: 60
        height: 20
        text: "ok"
    }
}
"""


def _grab(qml: bytes) -> tuple[Any, list[str]]:
    from PySide6.QtCore import QByteArray, QEvent, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine
    from PySide6.QtTest import QTest

    messages: list[str] = []
    qInstallMessageHandler(lambda _mode, _context, message: messages.append(message))
    try:
        app = QGuiApplication.instance() or QGuiApplication([])
        engine = QQmlApplicationEngine()
        engine.warnings.connect(lambda ws: messages.extend(w.toString() for w in ws))
        engine.loadData(QByteArray(qml), QUrl("inline.qml"))
        roots = engine.rootObjects()
        assert len(roots) == 1
        window = roots[0]
        assert QTest.qWaitForWindowExposed(window)
        image = window.grabWindow()
        assert not image.isNull()
        roots[0].deleteLater()
        engine.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    finally:
        qInstallMessageHandler(None)
    return image, messages


def test_offscreen_renders_rectangle() -> None:
    from PySide6.QtGui import QColor

    image, messages = _grab(PLAIN)
    assert image.pixelColor(10, 10) == QColor("red")
    assert messages == []


def test_offscreen_renders_controls_and_shapes() -> None:
    from PySide6.QtGui import QColor

    image, messages = _grab(CONTROLS_AND_SHAPES)
    assert image.pixelColor(30, 10) == QColor("blue")
    # The Controls Button sits below the shape and paints its own, non-blue background.
    assert image.pixelColor(30, 30) != QColor("blue")
    assert image.pixelColor(30, 30) != QColor("white")
    assert messages == []
