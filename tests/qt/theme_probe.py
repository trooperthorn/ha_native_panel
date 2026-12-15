"""Register the Theme singleton and read it from QML; print the colour QML saw."""

from PySide6.QtCore import QByteArray, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from hapanel.ui import app
from hapanel.ui.theme import Theme, register

app.configure_environment()
gui = QGuiApplication([])
theme = Theme()
register(theme)
engine = QQmlEngine()
component = QQmlComponent(engine)
component.setData(
    QByteArray(
        b"import QtQuick\nimport HaPanel 1.0\n"
        b"QtObject { property string seen: Theme.primaryColor }\n"
    ),
    QUrl("p.qml"),
)
item = component.create()
print("ERRORS", [e.toString() for e in component.errors()])
print("SEEN", item.property("seen") if item is not None else None)
