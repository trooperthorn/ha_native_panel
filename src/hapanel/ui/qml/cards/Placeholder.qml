import QtQuick

// A framed card that names the type and gives the model's fixed reason, drawn as plain text.
// Every card type that is not drawn yet comes here. It has no touch handler.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a placeholder draws no mark

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    border.width: 1
    border.color: "#666666"

    Column {
        anchors.fill: parent
        anchors.margins: 8
        spacing: 2

        Text {
            objectName: "typeText"
            width: parent.width
            text: root.card ? root.card.typeName : ""
            color: "#ffffff"
            font.pixelSize: 14
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "reasonText"
            width: parent.width
            text: root.card ? root.card.reason : ""
            color: "#b0b0b0"
            font.pixelSize: 12
            wrapMode: Text.Wrap
            elide: Text.ElideRight
            maximumLineCount: 2
            textFormat: Text.PlainText
        }
    }
}
