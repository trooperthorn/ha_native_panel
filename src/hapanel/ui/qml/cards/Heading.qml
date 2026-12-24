import QtQuick

// A heading card: an optional icon glyph, the heading text and the entity badges on the right,
// on a transparent background. `card` is a CardProxy; badges come from `card.items`. Only a
// badge with an action takes touch (`itemPicked`), in the copy of the badges that is shown. All text is plain text, single
// line and elided. `headingHeight` is layout.HEADING_HEIGHT (a test keeps them equal); the engine
// track is at least 56 px high, so everything centres on the card's own height, not on this one.
// Badges that do not fit beside the text go on lines of their own below it, and the card reports
// the height it then needs.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property var entries: card ? card.items : []
    readonly property real headingHeight: 32
    // Pixel values the design does not give (UNVERIFIED against a browser dump).
    readonly property real sidePadding: 8
    readonly property real iconSize: 20
    readonly property real titleSize: 16
    readonly property real subtitleSize: 14
    readonly property real lineHeight: 32
    // The text keeps up to half of the card; the badges beside it get the rest.
    readonly property real textRoom: headingText.text !== ""
        ? Math.min(root.width / 2, headingText.x + headingText.implicitWidth + 8)
        : glyph.visible ? glyph.x + glyph.width + 8 : 0
    // The line of the text and the icon, when there is one, stands above the wrapped badges.
    readonly property real topLine: textRoom > 0 ? headingHeight : 0
    readonly property bool wraps: badges.implicitWidth > width - textRoom - 2 * sidePadding
    readonly property real wanted: wraps ? topLine + lines.implicitHeight + 8 : headingHeight
    readonly property bool isSubtitle: card ? card.headingStyle === "subtitle" : false

    signal itemPicked(int index, string key)
    signal heightMeasured(string path, real width, real height)

    onWantedChanged: if (card && width > 0) heightMeasured(card.path, width, wanted)
    onWidthChanged: if (card && width > 0) heightMeasured(card.path, width, wanted)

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
        height: root.wraps ? root.headingHeight : parent.height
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
        opacity: root.wraps ? 0 : 1  // still measured: a hidden row would have no width

        Repeater {
            model: root.card ? root.card.itemKeys : []  // see CardProxy.itemKeys

            ItemBadge {
                entry: root.entries.slice(index, index + 1).pop()
                badgeHeight: root.height
                maxWidth: Math.max(0, root.width / 2)
                touch: !root.wraps  // the row is only transparent then, and would still be hit
                onPicked: (index, key) => root.itemPicked(index, key)
            }
        }
    }

    Flow {
        id: lines

        objectName: "badgeLines"
        x: root.sidePadding
        y: root.topLine
        width: Math.max(0, root.width - 2 * root.sidePadding)
        visible: root.wraps
        spacing: 8

        Repeater {
            model: root.wraps && root.card ? root.card.itemKeys : []

            ItemBadge {
                objectName: "lineBadge"
                entry: root.entries.slice(index, index + 1).pop()
                badgeHeight: root.lineHeight - 8
                maxWidth: lines.width
                onPicked: (index, key) => root.itemPicked(index, key)
            }
        }
    }

    Text {
        id: headingText

        objectName: "headingText"
        anchors.left: glyph.right
        anchors.leftMargin: glyph.visible ? 8 : 0
        anchors.right: root.wraps ? parent.right : badges.left
        anchors.rightMargin: 8
        height: root.wraps ? root.headingHeight : parent.height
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
