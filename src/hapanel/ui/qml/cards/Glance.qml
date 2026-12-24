import QtQuick

// A glance card: an optional title and a grid of cells, each with the name, the icon glyph and
// the state text of one entity. `card` is a CardProxy; cells come from `card.items`. A tap on
// a cell is `itemPicked` (see ItemPress.qml). All text is plain text, single line and elided. A part of a
// cell (name, icon, state) is drawn only when the engine gave it text, which follows the show_name,
// show_icon and show_state flags. The cell height is not worked out here: it is the engine's, taken
// from the card height (top + rows * (cell + gap) + bottom), so the cells follow the engine's rows
// whatever the card flags are. The values from titleHeight to stateHeight are layout.py's
// GLANCE_* constants (a test keeps them equal); every pixel value here is UNVERIFIED against a
// browser dump.
Rectangle {
    id: root

    property QtObject card: null
    signal itemPicked(int index, string key)

    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real titleHeight: 72.8
    readonly property real padTop: 16
    readonly property real padBottom: 4
    readonly property real rowGap: 12
    readonly property real nameHeight: 22.4
    readonly property real iconHeight: 56
    readonly property real stateHeight: 20
    // No layout.py counterpart (UNVERIFIED): side padding, the inline title and the font sizes.
    readonly property real sidePadding: 16
    readonly property real titleTop: 20
    readonly property real titleLineHeight: 28.8
    readonly property real titleFontSize: 24
    readonly property real nameFontSize: 14
    readonly property real glyphFontSize: 28
    readonly property real stateFontSize: 12
    readonly property int columnCount: card ? Math.max(1, card.columns) : 1
    readonly property var cells: card ? card.items : []
    readonly property bool hasTitle: card ? card.title !== "" : false
    readonly property bool hasName: cells.some(function(cell) { return cell.name !== "" })
    readonly property bool hasIcon: cells.some(function(cell) { return cell.icon !== "" })
    readonly property bool hasState: cells.some(function(cell) { return cell.stateText !== "" })
    readonly property real gridTop: hasTitle ? titleHeight : padTop
    readonly property int rowCount: Math.ceil(cells.length / columnCount)
    readonly property real cellHeight: rowCount > 0
        ? Math.max(0, (height - gridTop - padBottom) / rowCount - rowGap) : 0
    readonly property real cellWidth: Math.max(0, (width - 2 * sidePadding) / columnCount)

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Text {
        objectName: "glanceTitle"
        x: root.sidePadding
        y: root.titleTop
        width: parent.width - 2 * root.sidePadding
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

    Item {
        objectName: "glanceGrid"
        x: root.sidePadding
        y: root.gridTop
        width: parent.width - 2 * root.sidePadding
        height: parent.height - y - root.padBottom

        Repeater {
            model: root.card ? root.card.itemKeys : []  // see CardProxy.itemKeys

            Item {
                id: cell

                readonly property var entry: root.cells.slice(index, index + 1).pop()

                objectName: "glanceCell" + index
                x: (index % root.columnCount) * root.cellWidth
                y: Math.floor(index / root.columnCount) * (root.cellHeight + root.rowGap)
                width: root.cellWidth
                height: root.cellHeight

                ItemPress {
                    anchors.fill: parent
                    entry: cell.entry
                    onPicked: (index, key) => root.itemPicked(index, key)
                }

                Text {
                    objectName: "cellName"
                    width: parent.width
                    height: root.nameHeight
                    visible: root.hasName
                    text: cell.entry ? cell.entry.name : ""
                    color: cell.entry ? cell.entry.nameColor : "transparent"
                    font.pixelSize: root.nameFontSize
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "cellGlyph"
                    y: root.hasName ? root.nameHeight : 0
                    width: parent.width
                    height: root.iconHeight
                    visible: root.hasIcon && text !== ""
                    text: cell.entry ? cell.entry.iconGlyph : ""
                    color: cell.entry ? cell.entry.iconColor : "transparent"
                    font.family: "Material Design Icons"
                    font.pixelSize: root.glyphFontSize
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "cellState"
                    y: parent.height - root.stateHeight
                    width: parent.width
                    height: root.stateHeight
                    visible: root.hasState
                    text: cell.entry ? cell.entry.stateText : ""
                    color: cell.entry ? cell.entry.stateColor : "transparent"
                    font.pixelSize: root.stateFontSize
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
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
