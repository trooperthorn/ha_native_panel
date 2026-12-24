import QtQuick

// The controls of a card or of the information panel, each at the row and column the engine gave
// it. `controls` is a list of plain maps. A control reports its index, its label (the engine
// checks that both still belong together) and, for a slider, its value; nothing here knows a
// service. A slider follows the finger and reports once, when it is let go; until Home Assistant
// answers it then shows the old value again, because that is still the true one.
Item {
    id: root

    property var controls: []
    property real rowHeight: 42
    property real rowGap: 12
    property bool bare: false  // sliders are a fill only: the card writes over them
    property int maxRows: 100  // rows past it are not drawn
    readonly property int rows: {
        var last = controls.slice(-1).pop()
        return last ? Math.min(last.row + 1, maxRows) : 0
    }

    signal picked(int index, string label, real value)

    objectName: "controlStrip"
    implicitHeight: rows > 0 ? rows * (rowHeight + rowGap) - rowGap : 0

    Repeater {
        // A count and not the list, so a changed value updates a control instead of replacing the
        // one under the finger.
        model: root.controls.length

        Rectangle {
            id: cell

            readonly property var entry: root.controls.slice(index, index + 1).pop()
            readonly property bool sliding: entry ? entry.kind === "slider" : false
            readonly property string glyph: entry && entry.glyph ? entry.glyph : ""
            // A play key needs no word, and a narrow cell has no room for one.
            readonly property bool iconOnly: glyph !== "" && !sliding
                && (entry.kind === "button" || width < 90)
            readonly property real slot: root.width / (entry ? entry.columns : 1)
            property real dragged: NaN
            readonly property real shown: !sliding ? 0 : isNaN(dragged) ? entry.value : dragged

            function valueAt(x) {
                var part = Math.max(0, Math.min(1, x / width)) * (entry.high - entry.low)
                if (entry.step > 0) {
                    part = Math.round(part / entry.step) * entry.step
                }
                return Math.min(entry.high, entry.low + part)
            }

            objectName: "control" + index
            visible: entry ? entry.row < root.maxRows : false
            x: entry ? entry.column * slot : 0
            y: entry ? entry.row * (root.rowHeight + root.rowGap) : 0
            width: slot - (entry && entry.column + 1 < entry.columns ? 8 : 0)
            height: root.rowHeight
            radius: 8
            clip: true
            color: root.bare ? "transparent" : entry && entry.active ? "#03a9f4" : "#3a3a3a"
            opacity: press.pressed && !sliding ? 0.7 : 1

            Rectangle {
                objectName: "controlFill"
                visible: cell.sliding
                width: cell.sliding
                    ? parent.width * (cell.shown - cell.entry.low) / (cell.entry.high - cell.entry.low)
                    : 0
                height: parent.height
                radius: 8
                color: "#0288d1"
            }

            Text {
                objectName: "controlGlyph"
                x: cell.iconOnly ? (parent.width - width) / 2
                    : label.x + (label.width - label.contentWidth) / 2 - width - 4
                width: 24
                height: parent.height
                visible: text !== ""
                text: cell.glyph
                color: "white"
                font.family: "Material Design Icons"
                font.pixelSize: cell.iconOnly ? 26 : 20
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                textFormat: Text.PlainText
            }

            Text {
                id: label

                objectName: "controlText"
                anchors.fill: parent
                anchors.margins: 4
                anchors.leftMargin: cell.glyph !== "" ? 30 : 4
                visible: !cell.iconOnly && !root.bare
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                text: !cell.entry ? ""
                    : isNaN(cell.dragged) ? cell.entry.label + (cell.sliding ? " " + cell.entry.text : "")
                    : cell.entry.label
                color: "white"
                font.pixelSize: 16
                elide: Text.ElideRight
                textFormat: Text.PlainText
            }

            TapHandler {
                id: press

                enabled: !root.bare  // the card's own icon and texts lie over the fill
                onTapped: (eventPoint) => root.picked(
                    index, cell.entry.label, cell.sliding ? cell.valueAt(eventPoint.position.x) : 0)
            }

            DragHandler {
                target: null
                enabled: cell.sliding
                yAxis.enabled: false
                // The page may not take a slide over once it has begun.
                grabPermissions: PointerHandler.CanTakeOverFromAnything
                onCentroidChanged: {
                    if (active) {
                        cell.dragged = cell.valueAt(centroid.position.x)
                    }
                }
                onActiveChanged: {
                    if (!active && !isNaN(cell.dragged)) {
                        var value = cell.dragged
                        cell.dragged = NaN
                        root.picked(index, cell.entry.label, value)
                    }
                }
            }
        }
    }
}
