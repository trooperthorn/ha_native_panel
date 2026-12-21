import QtQuick

// The one dialog of the action session: a question (Confirm, Cancel), an information panel
// (Close), the PIN keypad (Cancel) or a notice line that takes no touch. `port` is the ActionPort. All text is plain text.
Item {
    id: root

    property QtObject port: null
    readonly property bool notice: port ? port.kind === "notice" : false

    objectName: "actionDialog"

    Rectangle {
        objectName: "scrim"
        anchors.fill: parent
        visible: !root.notice
        color: "#b0000000"
    }

    Rectangle {
        objectName: "noticeBar"
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 32
        visible: root.notice
        width: Math.min(parent.width - 32, noticeText.implicitWidth + 48)
        height: 64
        radius: 8
        color: "#323232"

        Text {
            id: noticeText

            objectName: "noticeText"
            anchors.centerIn: parent
            text: root.notice ? root.port.title : ""
            color: "white"
            font.pixelSize: 22
            textFormat: Text.PlainText
        }
    }

    Rectangle {
        id: panel

        objectName: "dialogPanel"
        anchors.centerIn: parent
        visible: !root.notice
        width: Math.min(parent.width - 32, 560)
        height: Math.min(parent.height - 32, content.implicitHeight + keys.height + 64)
        radius: 12
        clip: true
        color: "#1c1c1c"

        // Everything above the keys scrolls when it is too tall; the keys stay on screen.
        Flickable {
            objectName: "dialogBody"
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            anchors.bottom: keys.top
            anchors.margins: 24
            anchors.bottomMargin: 16
            contentHeight: content.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            flickableDirection: Flickable.VerticalFlick
            clip: true

            Column {
                id: content

                width: parent.width
                spacing: 16

                Text {
                    objectName: "dialogTitle"
                    width: parent.width
                    text: root.port ? root.port.title : ""
                    color: "white"
                    font.pixelSize: 28
                    wrapMode: Text.Wrap
                    maximumLineCount: 3
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "dialogState"
                    width: parent.width
                    visible: text !== ""
                    text: root.port ? root.port.stateText : ""
                    color: "#e1e1e1"
                    font.pixelSize: 24
                    elide: Text.ElideRight
                    textFormat: Text.PlainText
                }

                Loader {
                    objectName: "controlsLoader"
                    width: parent.width
                    active: root.port ? root.port.controls.length > 0 : false
                    visible: active
                    source: "cards/ControlStrip.qml"
                    onLoaded: {
                        item.rowHeight = 56
                        item.controls = Qt.binding(() => root.port ? root.port.controls : [])
                        item.picked.connect((index, label, value) => root.port.dialogControl(index, label, value))
                    }
                }

                Repeater {
                    model: root.port ? root.port.details : []

                    Item {
                        width: content.width
                        height: 24

                        Text {
                            anchors.left: parent.left
                            width: parent.width / 2 - 8
                            text: modelData.name
                            color: "#9b9b9b"
                            font.pixelSize: 18
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                        }

                        Text {
                            anchors.right: parent.right
                            width: parent.width / 2 - 8
                            horizontalAlignment: Text.AlignRight
                            text: modelData.value
                            color: "#e1e1e1"
                            font.pixelSize: 18
                            elide: Text.ElideRight
                            textFormat: Text.PlainText
                        }
                    }
                }

                Loader {
                    objectName: "pinLoader"
                    anchors.horizontalCenter: parent.horizontalCenter
                    active: root.port ? root.port.kind === "pin" : false
                    visible: active
                    sourceComponent: Component {
                        Keypad {
                            onEntered: (code) => root.port.enterPin(code)
                        }
                    }
                }
            }
        }

        Row {
            id: keys

            anchors.right: parent.right
            anchors.bottom: parent.bottom
            anchors.margins: 24
            spacing: 16

            DialogKey {
                objectName: "refuseKey"
                label: root.port && root.port.kind !== "info" ? "Cancel" : "Close"
                onPicked: root.port.answer(false)
            }

            DialogKey {
                objectName: "acceptKey"
                visible: root.port ? root.port.kind === "confirm" : false
                strong: true
                label: "Confirm"
                onPicked: root.port.answer(true)
            }
        }
    }
}
