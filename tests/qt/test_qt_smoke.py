QML = b"""
import QtQuick

Item {
    width: 10
    height: 10
    Rectangle {
        anchors.fill: parent
        color: "red"
    }
}
"""


def test_trivial_qml_loads_without_warnings() -> None:
    from PySide6.QtCore import QByteArray, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine

    messages: list[str] = []
    qInstallMessageHandler(lambda _mode, _context, message: messages.append(message))
    try:
        app = QGuiApplication.instance() or QGuiApplication([])
        engine = QQmlApplicationEngine()
        engine.warnings.connect(lambda warnings: messages.extend(w.toString() for w in warnings))
        engine.loadData(QByteArray(QML), QUrl("inline.qml"))
        roots = engine.rootObjects()
        assert len(roots) == 1
        roots[0].deleteLater()
        engine.deleteLater()
        app.processEvents()
    finally:
        qInstallMessageHandler(None)
    assert messages == []
