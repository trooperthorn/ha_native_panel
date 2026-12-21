import QtQuick

// A weather-forecast card, current conditions only: the condition icon, the translated condition,
// the temperature with its unit, the humidity attribute and the entity name. The forecast is not
// drawn, by design: the hourly strip belongs to the weatherwise radar card (D17). All text is
// plain text. Press feedback is an overlay only: with interactive false the handler does not
// exist, and its onTapped and onLongPressed do nothing in M3. Pixel sizes the design does not give
// are UNVERIFIED.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    // Pixel values the design does not give (UNVERIFIED against a browser dump).
    readonly property real sidePadding: 12
    readonly property real glyphSize: 40
    readonly property real temperatureSize: 28
    readonly property real textSize: 14

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Text {
        id: iconGlyph

        objectName: "iconGlyph"
        anchors.left: parent.left
        anchors.leftMargin: root.sidePadding
        anchors.verticalCenter: parent.verticalCenter
        width: root.glyphSize
        text: root.card ? root.card.iconGlyph : ""
        color: root.card ? root.card.iconColor : "transparent"
        font.family: "Material Design Icons"
        font.pixelSize: root.glyphSize
        horizontalAlignment: Text.AlignHCenter
        textFormat: Text.PlainText
    }

    Column {
        objectName: "weatherBody"
        anchors.left: iconGlyph.right
        anchors.leftMargin: root.sidePadding
        anchors.right: parent.right
        anchors.rightMargin: root.sidePadding
        anchors.verticalCenter: parent.verticalCenter
        spacing: 2

        Text {
            objectName: "temperatureText"
            width: parent.width
            text: root.card ? root.card.temperatureText : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: root.temperatureSize
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "stateText"
            width: parent.width
            text: root.card ? root.card.stateText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.textSize
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "humidityText"
            width: parent.width
            text: root.card ? root.card.humidityText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.textSize
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
            visible: text !== ""
        }

        Text {
            objectName: "nameText"
            width: parent.width
            text: root.card ? root.card.name : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.textSize
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }
    }

    Rectangle {
        objectName: "staleMark"
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.margins: 2
        width: 6
        height: 6
        radius: 3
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
