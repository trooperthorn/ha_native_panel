import QtQuick

// A bubble-card room button: icon glyph, name, state line and a row of sub-buttons on the card-mod
// background. `card` is a CardProxy. All text is plain text. Press feedback is an overlay only,
// the same as Tile.qml: the tap handler's onTapped and onLongPressed do nothing, and with
// interactive false the handler does not exist. The sub-buttons are drawn from the proxy's
// `subButtons` maps (iconGlyph, stateText, shown) and are inert; one whose `shown` is false is not
// drawn and takes no room. Pixel sizes the design does not give are UNVERIFIED against a browser
// dump.
Rectangle {
    id: root

    property QtObject card: null
    // True while the connection is down and the values shown are the last ones received.
    property bool stale: false
    readonly property real sidePadding: 8
    readonly property real glyphSize: 24
    readonly property real subGlyphSize: 18
    readonly property real subTextSize: 12
    readonly property real subGap: 6

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"

    Item {
        id: body

        objectName: "bubbleBody"
        anchors.fill: parent
        anchors.leftMargin: root.sidePadding
        anchors.rightMargin: root.sidePadding

        Text {
            id: iconGlyph

            objectName: "iconGlyph"
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            width: visible ? root.glyphSize + 4 : 0
            visible: text !== ""
            text: root.card ? root.card.iconGlyph : ""
            color: root.card ? root.card.iconColor : "transparent"
            font.family: "Material Design Icons"
            font.pixelSize: root.glyphSize
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            textFormat: Text.PlainText
        }

        Row {
            id: subRow

            objectName: "subButtons"
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: root.subGap

            Repeater {
                model: root.card ? root.card.subButtons : []

                Row {
                    objectName: "subButton"
                    visible: modelData.shown
                    spacing: 2

                    Text {
                        objectName: "subGlyph"
                        visible: text !== ""
                        text: modelData.iconGlyph
                        color: root.card ? root.card.iconColor : "transparent"
                        font.family: "Material Design Icons"
                        font.pixelSize: root.subGlyphSize
                        verticalAlignment: Text.AlignVCenter
                        textFormat: Text.PlainText
                    }

                    Text {
                        objectName: "subState"
                        visible: text !== ""
                        width: Math.min(implicitWidth, 80)
                        text: modelData.stateText
                        color: root.card ? root.card.stateColor : "transparent"
                        font.pixelSize: root.subTextSize
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                        maximumLineCount: 1
                        textFormat: Text.PlainText
                    }
                }
            }
        }

        Column {
            anchors.left: iconGlyph.right
            anchors.leftMargin: 4
            anchors.right: subRow.left
            anchors.rightMargin: 4
            anchors.verticalCenter: parent.verticalCenter
            spacing: 2

            Text {
                objectName: "nameText"
                width: parent.width
                visible: text !== ""
                text: root.card ? root.card.name : ""
                color: root.card ? root.card.nameColor : "transparent"
                font.pixelSize: 14
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }

            Text {
                objectName: "stateText"
                width: parent.width
                visible: text !== ""
                text: root.card ? root.card.stateText : ""
                color: root.card ? root.card.stateColor : "transparent"
                font.pixelSize: 12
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

    Loader {
        objectName: "feedbackLoader"
        anchors.fill: parent
        active: root.card ? root.card.interactive : false
        sourceComponent: Component {
            Rectangle {
                objectName: "pressOverlay"
                color: "white"
                opacity: press.pressed ? 0.15 : 0

                TapHandler {
                    id: press

                    // Feedback only: nothing is sent in M3.
                    onTapped: {}
                    onLongPressed: {}
                }
            }
        }
    }
}
