"""Print the active Qt Quick Controls style after hapanel's own environment setup."""

from PySide6.QtCore import QByteArray, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle

from hapanel.ui import app

app.configure_environment()
gui = QGuiApplication([])
engine = QQmlApplicationEngine()
engine.loadData(QByteArray(b"import QtQuick\nimport QtQuick.Controls\nButton { }\n"), QUrl("p.qml"))
print("STYLE", QQuickStyle.name())
