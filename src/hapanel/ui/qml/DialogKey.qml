import QtQuick

// One key of a dialog: fixed text, 64 logical pixels high. `picked` is a finished tap.
Rectangle {
    id: root

    property string label: ""
    property bool strong: false

    signal picked()

    width: Math.max(144, keyText.implicitWidth + 32)
    height: 64
    radius: 8
    color: strong ? "#03a9f4" : "#3a3a3a"
    opacity: press.pressed ? 0.7 : 1

    Text {
        id: keyText

        anchors.centerIn: parent
        text: root.label
        color: "white"
        font.pixelSize: 22
        textFormat: Text.PlainText
    }

    TapHandler {
        id: press

        onTapped: root.picked()
    }
}
