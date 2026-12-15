import QtQuick

// A heading badge: an optional icon glyph and an optional state text on one line. `entry` is a
// plain map from the proxy's `items` list (stateText, iconGlyph, iconColor, stateColor). The badge
// is inert: it has no touch handler. All text is plain text, single line and elided. The width is
// the content width, capped by `maxWidth`; `badgeHeight` is set by the card that holds it.
Item {
    id: root

    property var entry: null
    property real badgeHeight: 32
    property real maxWidth: 160
    // Pixel sizes the design does not give (UNVERIFIED against a browser dump).
    readonly property real glyphSize: 18
    readonly property real textSize: 14
    readonly property real gap: 4

    objectName: "itemBadge"
    height: badgeHeight
    width: Math.min(maxWidth, row.implicitWidth)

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
