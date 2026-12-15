"""TextInput has no textFormat property: it is plain text by type (GUI-DESIGN.md 8.1)."""


def test_textinput_loads_plain() -> None:
    from PySide6.QtCore import QByteArray, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine

    qml = b'import QtQuick\nTextInput { text: "<b>x</b>" }\n'
    messages: list[str] = []
    qInstallMessageHandler(lambda _mode, _context, message: messages.append(message))
    try:
        app = QGuiApplication.instance() or QGuiApplication([])
        engine = QQmlApplicationEngine()
        engine.warnings.connect(lambda warnings: messages.extend(w.toString() for w in warnings))
        engine.loadData(QByteArray(qml), QUrl("inline.qml"))
        roots = engine.rootObjects()
        assert len(roots) == 1
        shown = roots[0].property("displayText")
        roots[0].deleteLater()
        engine.deleteLater()
        app.processEvents()
    finally:
        qInstallMessageHandler(None)
    assert not [m for m in messages if "non-existent property" in m]
    assert shown == "<b>x</b>"
