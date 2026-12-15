import QtQuick

// An entities card: an optional title line with an optional icon, then one row per drawn row of
// `card.items` (kinds from the engine: entity, attribute, toggle, divider, section, unsupported).
// `card` is a CardProxy. Everything is inert: no touch handler anywhere, and a toggle is drawn as
// plain shapes (a track and a knob) that do nothing. All text is plain text, one line and elided.
// Row heights are fixed, not measured: the engine sets the card height from the same numbers
// (layout.rows_height), so the values from titleHeight to sectionHeight are layout.py's
// ENTITIES_* constants and a test keeps them equal. Every pixel value here, those included, is
// UNVERIFIED against a browser dump (M3.13). The values from sidePadding on have no layout.py
// counterpart (side padding, the title line, the toggle shapes and the font sizes).
// Off and unavailable rows use the engine's disabled colours, never red (D40).
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real titleHeight: 72.8
    readonly property real padTop: 16
    readonly property real padBottom: 16
    readonly property real rowHeight: 40
    readonly property real dividerHeight: 17
    readonly property real sectionHeight: 48
    readonly property real sidePadding: 16
    readonly property real titleTop: 20
    readonly property real titleLineHeight: 28.8
    readonly property real titleFontSize: 24
    readonly property real textFontSize: 14
    readonly property real glyphFontSize: 24
    readonly property real glyphWidth: 24
    readonly property real iconGap: 16
    readonly property real toggleWidth: 36
    readonly property real toggleTrackHeight: 14
    readonly property real toggleKnobSize: 20
    readonly property real stateGap: 8
    readonly property var rowItems: card ? card.items : []
    readonly property bool hasTitle: card ? card.title !== "" : false
    readonly property bool hasIcon: card ? card.iconGlyph !== "" : false
    readonly property real rowsTop: hasTitle ? titleHeight : padTop

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Text {
        objectName: "entitiesGlyph"
        x: root.sidePadding
        y: root.titleTop
        width: root.glyphWidth
        height: root.titleLineHeight
        visible: root.hasTitle && root.hasIcon
        text: root.card ? root.card.iconGlyph : ""
        color: root.card ? root.card.iconColor : "transparent"
        font.family: "Material Design Icons"
        font.pixelSize: root.glyphFontSize
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        textFormat: Text.PlainText
    }

    Text {
        objectName: "entitiesTitle"
        x: root.hasIcon ? root.sidePadding + root.glyphWidth + root.iconGap : root.sidePadding
        y: root.titleTop
        width: parent.width - x - root.sidePadding
        height: root.titleLineHeight
        visible: root.hasTitle
        text: root.card ? root.card.title : ""
        color: root.card ? root.card.nameColor : "transparent"
        font.pixelSize: root.titleFontSize
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Column {
        objectName: "entitiesRows"
        x: 0
        y: root.rowsTop
        width: parent.width

        Repeater {
            model: root.rowItems

            Item {
                id: row

                readonly property bool isDivider: modelData.kind === "divider"
                readonly property bool isSection: modelData.kind === "section"
                readonly property bool isToggle: modelData.kind === "toggle"
                readonly property real contentWidth: width - 2 * root.sidePadding

                objectName: "entitiesRow" + index
                width: root.width
                height: isDivider ? root.dividerHeight : (isSection ? root.sectionHeight : root.rowHeight)

                Rectangle {
                    objectName: "rowDivider"
                    x: root.sidePadding
                    y: Math.floor(parent.height / 2)
                    width: row.contentWidth
                    height: 1
                    visible: row.isDivider
                    color: modelData.iconColor
                    opacity: 0.5
                }

                Text {
                    objectName: "rowSection"
                    x: root.sidePadding
                    width: row.contentWidth
                    height: parent.height
                    visible: row.isSection
                    text: row.isSection ? modelData.name : ""
                    color: modelData.nameColor
                    font.pixelSize: root.textFontSize
                    font.bold: true
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "rowGlyph"
                    x: root.sidePadding
                    width: root.glyphWidth
                    height: parent.height
                    visible: !row.isDivider && !row.isSection && text !== ""
                    text: modelData.iconGlyph
                    color: modelData.iconColor
                    font.family: "Material Design Icons"
                    font.pixelSize: root.glyphFontSize
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "rowName"
                    x: root.sidePadding + root.glyphWidth + root.iconGap
                    width: Math.max(0, row.contentWidth - root.glyphWidth - root.iconGap
                        - (row.isToggle ? root.toggleWidth + root.stateGap
                            : (rowState.visible ? rowState.width + root.stateGap : 0)))
                    height: parent.height
                    visible: !row.isDivider && !row.isSection
                    text: row.isDivider || row.isSection ? "" : modelData.name
                    color: modelData.nameColor
                    font.pixelSize: root.textFontSize
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    id: rowState

                    objectName: "rowState"
                    x: parent.width - root.sidePadding - width
                    width: Math.min(implicitWidth, row.contentWidth / 2)
                    height: parent.height
                    visible: !row.isDivider && !row.isSection && !row.isToggle && text !== ""
                    text: modelData.stateText
                    color: modelData.stateColor
                    font.pixelSize: root.textFontSize
                    horizontalAlignment: Text.AlignRight
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                // The toggle: a track and a knob, plain shapes, inert.
                Item {
                    objectName: "rowToggle"
                    x: parent.width - root.sidePadding - root.toggleWidth
                    y: Math.floor((parent.height - root.toggleKnobSize) / 2)
                    width: root.toggleWidth
                    height: root.toggleKnobSize
                    visible: row.isToggle

                    Rectangle {
                        objectName: "toggleTrack"
                        y: Math.floor((parent.height - root.toggleTrackHeight) / 2)
                        width: parent.width
                        height: root.toggleTrackHeight
                        radius: height / 2
                        color: modelData.iconColor
                        opacity: modelData.active ? 0.6 : 0.3
                    }

                    Rectangle {
                        objectName: "toggleKnob"
                        x: modelData.active ? parent.width - width : 0
                        width: root.toggleKnobSize
                        height: root.toggleKnobSize
                        radius: width / 2
                        color: modelData.iconColor
                    }
                }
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
}
