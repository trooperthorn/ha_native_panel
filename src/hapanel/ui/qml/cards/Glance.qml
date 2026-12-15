import QtQuick

// A glance card: an optional title and a grid of cells, each with the name, the icon glyph and
// the state text of one entity. `card` is a CardProxy; cells come from `card.items`. The cells are
// inert: no touch handler anywhere. All text is plain text, single line and elided. A part of a
// cell (name, icon, state) is drawn and takes its height only when the engine gave it text, which
// follows the show_name, show_icon and show_state flags. The pixel values below are layout.py's
// GLANCE_* constants (a test keeps them equal) and are UNVERIFIED against a browser dump.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real titleHeight: 72.8
    readonly property real padTop: 16
    readonly property real padBottom: 4
    readonly property real rowGap: 12
    readonly property real nameHeight: 22.4
    readonly property real iconHeight: 56
    readonly property real stateHeight: 20
    readonly property real sidePadding: 16
    readonly property int columnCount: card ? Math.max(1, card.columns) : 1
    readonly property var cells: card ? card.items : []
    readonly property bool hasTitle: card ? card.title !== "" : false
    readonly property bool hasName: cells.some(function(cell) { return cell.name !== "" })
    readonly property bool hasIcon: cells.some(function(cell) { return cell.icon !== "" })
    readonly property bool hasState: cells.some(function(cell) { return cell.stateText !== "" })
    readonly property real cellHeight: (hasName ? nameHeight : 0) + (hasIcon ? iconHeight : 0)
        + (hasState ? stateHeight : 0)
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
        y: 20
        width: parent.width - 2 * root.sidePadding
        height: 28.8
        visible: root.hasTitle
        text: root.card ? root.card.title : ""
        color: root.card ? root.card.nameColor : "transparent"
        font.pixelSize: 24
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Item {
        objectName: "glanceGrid"
        x: root.sidePadding
        y: root.hasTitle ? root.titleHeight : root.padTop
        width: parent.width - 2 * root.sidePadding
        height: parent.height - y - root.padBottom

        Repeater {
            model: root.cells

            Item {
                objectName: "glanceCell" + index
                x: (index % root.columnCount) * root.cellWidth
                y: Math.floor(index / root.columnCount) * (root.cellHeight + root.rowGap)
                width: root.cellWidth
                height: root.cellHeight

                Text {
                    objectName: "cellName"
                    width: parent.width
                    height: root.nameHeight
                    visible: root.hasName
                    text: modelData.name
                    color: modelData.nameColor
                    font.pixelSize: 14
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
                    text: modelData.iconGlyph
                    color: modelData.iconColor
                    font.family: "Material Design Icons"
                    font.pixelSize: 28
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "cellState"
                    y: (root.hasName ? root.nameHeight : 0) + (root.hasIcon ? root.iconHeight : 0)
                    width: parent.width
                    height: root.stateHeight
                    visible: root.hasState
                    text: modelData.stateText
                    color: modelData.stateColor
                    font.pixelSize: 12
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
