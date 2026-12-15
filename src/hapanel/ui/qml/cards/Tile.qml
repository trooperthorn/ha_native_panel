import QtQuick

// A tile: icon area, name and state text on the card-mod background, features drawn inert.
// `card` is a CardProxy. All text is plain text. Press feedback is an overlay only: the tap
// handler's onTapped and onLongPressed do nothing in M3, and with interactive false the handler
// does not exist.
Rectangle {
    id: root

    property QtObject card: null
    // True while the connection is down and the values shown are the last ones received.
    property bool stale: false

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"

    Rectangle {
        id: iconArea

        objectName: "iconArea"
        x: 8
        y: 8
        width: 32
        height: 32
        // The coloured square stays as the fallback for an icon name with no glyph.
        color: card ? card.iconColor : "transparent"
        visible: iconGlyph.text === ""
    }

    // The glyph fills the icon area; the square above hides while there is one.
    Text {
        id: iconGlyph

        objectName: "iconGlyph"
        x: iconArea.x
        y: iconArea.y
        width: iconArea.width
        height: iconArea.height
        visible: text !== ""
        text: root.card ? root.card.iconGlyph : ""
        color: root.card ? root.card.iconColor : "transparent"
        font.family: "Material Design Icons"
        font.pixelSize: 28
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        textFormat: Text.PlainText
    }

    Column {
        anchors.left: iconArea.right
        anchors.leftMargin: 8
        anchors.right: parent.right
        anchors.rightMargin: 8
        anchors.verticalCenter: iconArea.verticalCenter
        spacing: 2

        Text {
            objectName: "nameText"
            width: parent.width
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
            text: root.card ? root.card.stateText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: 12
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }
    }

    Row {
        objectName: "features"
        anchors.left: parent.left
        anchors.leftMargin: 8
        anchors.bottom: parent.bottom
        anchors.bottomMargin: 6
        spacing: 4

        Repeater {
            model: root.card ? root.card.featureCount : 0

            Rectangle {
                width: 24
                height: 6
                color: "#666666"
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
