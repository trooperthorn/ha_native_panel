import QtQuick

// The picture of a remote control: the name of what it controls, its state, and the keys the
// engine placed (`remoteKeys`, in card pixels). The card is inert, and `noteText` says so. All
// text is plain text.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Text {
        objectName: "nameText"
        x: 16
        y: 10
        width: noteLabel.x - x - 12
        height: 28
        text: !root.card ? "" : root.card.stateText === "" ? root.card.name
            : root.card.name + " - " + root.card.stateText
        color: root.card ? root.card.nameColor : "transparent"
        font.pixelSize: 16
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Text {
        id: noteLabel

        objectName: "noteText"
        x: root.width - width - 20
        y: 10
        width: Math.min(implicitWidth, root.width / 2)
        height: 28
        text: root.card ? root.card.noteText : ""
        color: root.card ? root.card.stateColor : "transparent"
        font.pixelSize: 13
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Repeater {
        model: root.card ? root.card.remoteKeys : []

        Rectangle {
            objectName: "remoteKey"
            x: modelData.x
            y: modelData.y
            width: modelData.width
            height: modelData.height
            radius: modelData.round || modelData.kind === "key" ? height / 2 : 12
            color: modelData.kind === "key" ? "#3a3a3a" : "#1a1a1a"

            Rectangle {
                objectName: "sliderTrack"
                visible: modelData.kind === "slider"
                x: 20
                y: (parent.height - height) / 2
                width: parent.width - 40
                height: 6
                radius: 3
                color: "#666666"
            }

            Text {
                objectName: "keyGlyph"
                anchors.fill: parent
                visible: modelData.kind !== "slider"
                text: modelData.glyph
                color: root.card ? root.card.iconColor : "transparent"
                font.family: "Material Design Icons"
                font.pixelSize: 28
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }

            Text {
                objectName: "keyText"
                anchors.fill: parent
                anchors.margins: 6
                visible: modelData.kind !== "slider" && modelData.glyph === ""
                text: modelData.label
                color: root.card ? root.card.iconColor : "transparent"
                font.pixelSize: 12
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }
        }
    }

    Rectangle {
        objectName: "staleMark"
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.margins: 6
        width: 8
        height: 8
        radius: 4
        color: "#ffcc00"
        visible: root.stale
    }
}
