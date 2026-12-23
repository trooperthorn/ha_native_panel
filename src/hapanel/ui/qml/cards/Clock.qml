import QtQuick

// A clock card: the time and the long date, drawn as plain text. The engine formats both and
// sends a new `card.timeText` once a minute (once a second while the card shows seconds); there
// is no Qt timer here. Nothing takes touch. Pixel sizes the design does not give are UNVERIFIED.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    // Pixel values the design does not give (UNVERIFIED against a browser dump).
    readonly property real sidePadding: 8
    readonly property real timeSize: card ? card.timeSize : 40
    readonly property real dateSize: card ? card.dateSize : 14

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Column {
        objectName: "clockBody"
        anchors.centerIn: parent
        width: parent.width - 2 * root.sidePadding
        spacing: 2

        Text {
            objectName: "timeText"
            width: parent.width
            text: root.card ? root.card.timeText : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: root.timeSize
            fontSizeMode: Text.HorizontalFit  // smaller on a narrow card, never cut off
            minimumPixelSize: 12
            horizontalAlignment: Text.AlignHCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "dateText"
            width: parent.width
            text: root.card ? root.card.dateText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.dateSize
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: 10
            horizontalAlignment: Text.AlignHCenter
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
}
