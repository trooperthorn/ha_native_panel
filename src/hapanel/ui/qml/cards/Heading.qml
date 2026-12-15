import QtQuick

// A heading card: an optional icon glyph, the heading text and the entity badges on the right,
// on a transparent background. `card` is a CardProxy; badges come from `card.items`. Nothing here
// takes touch: the card, the badges and the text have no handler. All text is plain text, single
// line and elided. `headingHeight` is layout.HEADING_HEIGHT (a test keeps them equal); the engine
// track is at least 56 px high, so everything centres on the card's own height, not on this one.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real headingHeight: 32
    // Pixel values the design does not give (UNVERIFIED against a browser dump).
    readonly property real sidePadding: 8
    readonly property real iconSize: 20
    readonly property real titleSize: 16
    readonly property real subtitleSize: 14
    readonly property bool isSubtitle: card ? card.headingStyle === "subtitle" : false

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Text {
        id: glyph

        objectName: "headingGlyph"
        x: root.sidePadding
        width: visible ? root.iconSize : 0
        height: parent.height
        visible: text !== ""
        text: root.card ? root.card.iconGlyph : ""
        color: root.card ? root.card.iconColor : "transparent"
        font.family: "Material Design Icons"
        font.pixelSize: root.iconSize
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        textFormat: Text.PlainText
    }

    Row {
        id: badges

        objectName: "badges"
        anchors.right: parent.right
        anchors.rightMargin: root.sidePadding
        height: parent.height
        spacing: 8

        Repeater {
            model: root.card ? root.card.items : []

            ItemBadge {
                entry: modelData
                badgeHeight: root.height
                maxWidth: Math.max(0, root.width / 2)
            }
        }
    }

    Text {
        objectName: "headingText"
        anchors.left: glyph.right
        anchors.leftMargin: glyph.visible ? 8 : 0
        anchors.right: badges.left
        anchors.rightMargin: 8
        height: parent.height
        text: root.card ? root.card.heading : ""
        color: root.card ? root.card.nameColor : "transparent"
        font.pixelSize: root.isSubtitle ? root.subtitleSize : root.titleSize
        font.bold: !root.isSubtitle
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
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
