import QtQuick

// The owner-override bar over the main view, with the button that ends the override. The engine
// asks before it sends anything.
Rectangle {
    id: root

    signal ended()

    objectName: "overrideBar"
    height: 72
    color: "#5c3d00"

    Text {
        anchors.left: parent.left
        anchors.leftMargin: 16
        anchors.verticalCenter: parent.verticalCenter
        text: "Owner override"
        color: "white"
        font.pixelSize: 24
        textFormat: Text.PlainText
    }

    DialogKey {
        objectName: "endOverrideKey"
        anchors.right: parent.right
        anchors.rightMargin: 16
        anchors.verticalCenter: parent.verticalCenter
        height: 56
        label: "End override"
        onPicked: root.ended()
    }
}
