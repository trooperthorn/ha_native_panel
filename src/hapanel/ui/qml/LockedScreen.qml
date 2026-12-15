import QtQuick

// LOCKED: fixed text only. There is no keypad and no override button on this screen.
Rectangle {
    id: root

    property bool threat: false
    property bool threatTest: false

    objectName: "lockedScreen"
    color: "black"

    Column {
        anchors.centerIn: parent
        spacing: 24

        Text {
            objectName: "title"
            anchors.horizontalCenter: parent.horizontalCenter
            text: root.threat ? "Threat Detected" : "Console Locked"
            color: root.threat ? "#ff5555" : "white"
            font.pixelSize: 96
            textFormat: Text.PlainText
        }

        Text {
            objectName: "threatTestLine"
            anchors.horizontalCenter: parent.horizontalCenter
            visible: root.threatTest
            text: "threat test: active"
            color: "#ffaa00"
            font.pixelSize: 36
            textFormat: Text.PlainText
        }

        Text {
            objectName: "unlockLine"
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Unlock at the alarm keypad."
            color: "#cccccc"
            font.pixelSize: 40
            textFormat: Text.PlainText
        }
    }
}
