import QtQuick

// LIMITED: the clock, the long date and two status lines. No entity data, no controls.
Rectangle {
    id: root

    property string clockText: ""
    property string dateText: ""
    property string connText: "connecting"
    property string consoleText: "unknown"

    objectName: "limitedScreen"
    color: "black"

    Column {
        anchors.centerIn: parent
        spacing: 24

        Text {
            objectName: "clock"
            anchors.horizontalCenter: parent.horizontalCenter
            text: root.clockText
            color: "white"
            font.pixelSize: 160
            textFormat: Text.PlainText
        }

        Text {
            objectName: "date"
            anchors.horizontalCenter: parent.horizontalCenter
            text: root.dateText
            color: "#cccccc"
            font.pixelSize: 40
            textFormat: Text.PlainText
        }

        Text {
            objectName: "connLine"
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Home Assistant: " + root.connText
            color: "#999999"
            font.pixelSize: 28
            textFormat: Text.PlainText
        }

        Text {
            objectName: "consoleLine"
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Console: " + root.consoleText
            color: "#999999"
            font.pixelSize: 28
            textFormat: Text.PlainText
        }
    }
}
