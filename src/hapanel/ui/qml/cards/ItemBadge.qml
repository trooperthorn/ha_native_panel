import QtQuick

// A badge: an optional icon glyph, an optional name and an optional state text on one line. A
// heading badge never has a name (its `name` is empty); a view badge has one when show_name is
// true. `entry` is a plain map from the proxy's `items` list (name, stateText, iconGlyph,
// iconColor, nameColor, stateColor, index,
// label). A tap is ItemPress's and comes out as `picked`; its area is `reach` wider than the badge
// on every side, so a finger finds a badge that is an icon only. All text is plain text, single line and elided. The width is
// the content width, capped by `maxWidth`; `badgeHeight` is set by the card that holds it.
Item {
    id: root

    property var entry: null
    property real badgeHeight: 32
    property real maxWidth: 160
    property real reach: 4  // at most half the space to the next badge
    property bool touch: true
    // Pixel sizes the design does not give (UNVERIFIED against a browser dump).
    readonly property real glyphSize: 18
    readonly property real textSize: 14
    readonly property real gap: 4

    signal picked(int index, string name)

    objectName: "itemBadge"
    height: badgeHeight
    width: Math.min(maxWidth, row.implicitWidth)

    ItemPress {
        anchors.fill: parent
        anchors.margins: -root.reach
        entry: root.entry
        touch: root.touch
        onPicked: (index, name) => root.picked(index, name)
    }

    Row {
        id: row

        height: parent.height
        spacing: root.gap

        Text {
            objectName: "badgeGlyph"
            height: parent.height
            visible: text !== ""
            text: root.entry ? root.entry.iconGlyph : ""
            color: root.entry ? root.entry.iconColor : "transparent"
            font.family: "Material Design Icons"
            font.pixelSize: root.glyphSize
            verticalAlignment: Text.AlignVCenter
            textFormat: Text.PlainText
        }

        Text {
            objectName: "badgeName"
            height: parent.height
            width: Math.min(implicitWidth, root.maxWidth - x)
            visible: text !== ""
            text: root.entry && root.entry.name ? root.entry.name : ""
            color: root.entry && root.entry.nameColor ? root.entry.nameColor : "transparent"
            font.pixelSize: root.textSize
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "badgeText"
            height: parent.height
            width: Math.min(implicitWidth, root.maxWidth - x)
            visible: text !== ""
            text: root.entry ? root.entry.stateText : ""
            color: root.entry ? root.entry.stateColor : "transparent"
            font.pixelSize: root.textSize
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }
    }
}
