import QtQuick

// LOCKED: fixed text, and the alarm keypad when `[actions] keypad` turns it on. The code goes to
// Home Assistant; only a changed console state unlocks the screen, never this file.
Rectangle {
    id: root

    property bool threat: false
    property bool threatTest: false
    property bool keypad: false
    property string notice: ""
    property string note: ""  // why the screen may be locked for want of Home Assistant

    signal codeEntered(string code)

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
            text: root.keypad ? "Enter your code to disarm." : "Unlock at the alarm keypad."
            color: "#cccccc"
            font.pixelSize: 40
            textFormat: Text.PlainText
        }

        Text {
            objectName: "lockedNote"
            anchors.horizontalCenter: parent.horizontalCenter
            visible: text !== ""
            text: root.note
            color: "#999999"
            font.pixelSize: 28
            textFormat: Text.PlainText
        }

        Loader {
            objectName: "keypadLoader"
            anchors.horizontalCenter: parent.horizontalCenter
            active: root.keypad
            sourceComponent: Component {
                Keypad {
                    most: 8
                    onEntered: (code) => root.codeEntered(code)
                }
            }
        }

        Text {
            objectName: "noticeLine"
            anchors.horizontalCenter: parent.horizontalCenter
            visible: text !== ""
            text: root.notice
            color: "white"
            font.pixelSize: 28
            textFormat: Text.PlainText
        }
    }
}
