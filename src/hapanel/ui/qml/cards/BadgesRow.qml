import QtQuick

// The view badges row above the sections: the entity badges centred on one line, on a transparent
// background. `card` is a CardProxy for the synthetic `<view>.badges` path; the badges come from
// `card.items` and are drawn by ItemBadge. A tap on a badge is `itemPicked`. The row spans the engine
// rectangle (the viewport width at the top); its height is layout.BADGES_HEIGHT (UNVERIFIED, a
// test keeps them equal), zero while no badge shows, and the card is then not visible.
Rectangle {
    id: root

    property QtObject card: null
    signal itemPicked(int index, string key)

    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property var entries: card ? card.items : []
    readonly property real badgesHeight: 56
    // Pixel values the design does not give (UNVERIFIED against a browser dump).
    readonly property real badgeSpacing: 16

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Row {
        id: badgeRow

        objectName: "badgeRow"
        anchors.horizontalCenter: parent.horizontalCenter
        height: parent.height
        spacing: root.badgeSpacing

        Repeater {
            model: root.card ? root.card.itemKeys : []  // see CardProxy.itemKeys

            ItemBadge {
                entry: root.entries.slice(index, index + 1).pop()
                badgeHeight: root.height
                maxWidth: Math.max(0, root.width)
                reach: root.badgeSpacing / 2
                onPicked: (index, key) => root.itemPicked(index, key)
            }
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
