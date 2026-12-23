import QtQuick

// The front panel of a receiver: what it plays in glowing letters, and its volume as seven segment
// digits the engine placed (`receiverDigits`, in card pixels). The card is inert. All text is
// plain text.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property bool on: card ? card.stateText === "" : false
    readonly property color glow: card ? card.nameColor : "transparent"
    readonly property color dim: card ? card.stateColor : "transparent"
    readonly property color halo: "#3344d9ff"
    readonly property color unlit: "#0c1c23"
    readonly property real padding: 16

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    border.color: "#1e2227"
    border.width: 1
    radius: 10
    clip: true

    Text {
        objectName: "offText"
        anchors.fill: parent
        anchors.margins: root.padding
        visible: !root.on
        text: root.card ? root.card.stateText : ""
        color: root.dim
        font.pixelSize: 32
        font.letterSpacing: 9
        fontSizeMode: Text.HorizontalFit
        minimumPixelSize: 14
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Repeater {
        model: root.card ? root.card.receiverReadouts : []

        Item {
            objectName: "readout"
            x: modelData.x
            y: modelData.y
            width: modelData.width
            height: 40

            Text {
                objectName: "readoutLabel"
                width: parent.width
                height: 14
                text: modelData.label
                color: root.dim
                font.pixelSize: 11
                font.letterSpacing: 2.5
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }

            Text {
                objectName: "readoutValue"
                y: 16
                width: parent.width
                height: 22
                text: modelData.value
                color: root.glow
                style: Text.Outline
                styleColor: root.halo
                font.pixelSize: 16
                font.letterSpacing: 1.5
                fontSizeMode: Text.HorizontalFit
                minimumPixelSize: 10
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }
        }
    }

    Text {
        objectName: "sourceText"
        x: root.padding
        y: (root.height - height) / 2 + 6
        width: root.card ? root.card.textWidth : 0
        height: 48
        visible: root.on
        text: root.card ? root.card.title : ""
        color: root.glow
        style: Text.Outline
        styleColor: root.halo
        font.pixelSize: 34
        font.letterSpacing: 5
        fontSizeMode: Text.HorizontalFit
        minimumPixelSize: 14
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Text {
        objectName: "modeText"
        x: root.padding
        y: root.height - height - 12
        width: root.card ? root.card.textWidth : 0
        height: 26
        visible: root.on
        text: root.card ? root.card.noteText : ""
        color: root.glow
        style: Text.Outline
        styleColor: root.halo
        font.pixelSize: 18
        font.letterSpacing: 4
        fontSizeMode: Text.HorizontalFit
        minimumPixelSize: 10
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Repeater {
        model: root.card ? root.card.receiverDigits : []

        Rectangle {
            objectName: "digitBar"
            x: modelData.x
            y: modelData.y
            width: modelData.width
            height: modelData.height
            radius: 2
            color: modelData.lit ? root.glow : root.unlit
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
