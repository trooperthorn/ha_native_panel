"""Publish the Theme as the `theme` context property and read it from QML; print what QML saw."""

from PySide6.QtCore import QByteArray, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlComponent, QQmlEngine

from hapanel.ui import app
from hapanel.ui.theme import NAME, Theme

app.configure_environment()
gui = QGuiApplication([])
theme = Theme()
engine = QQmlEngine()
engine.rootContext().setContextProperty(NAME, theme)
component = QQmlComponent(engine)
component.setData(
    QByteArray(
        b"import QtQuick\n"
        b"Item { property string seen: theme.primaryColor\n Rectangle {} }\n"
    ),
    QUrl("p.qml"),
)
item = component.create()
print("ERRORS", [e.toString() for e in component.errors()])
print("SEEN", item.property("seen") if item is not None else None)
