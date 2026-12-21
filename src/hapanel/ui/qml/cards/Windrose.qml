import QtQuick
import QtQuick.Shapes

// A windrose card (degraded): the title, ring circles, one stroked arc per engine segment, the
// N E S W labels, the calm text in the centre, a legend of coloured squares with fixed English
// words, a note line and a stale mark. `card` is a CardProxy. The engine computes every centre,
// radius, angle, width and label place in card pixels and clamps them inside the card (C56), so
// nothing is computed from data here. Each arc is a stroked PathAngleArc with a flat cap and no
// fill. The calm text sits in a box wider than the hole so it is never cut. The legend wraps onto
// further lines (growing upward) instead of being clipped. The card is inert: no touch handler. All text is plain text. Every pixel value here is
// UNVERIFIED against a browser dump (M3.13).
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real padding: 16
    readonly property real titleHeight: 32
    readonly property real titleFontSize: 14
    readonly property real labelSize: 16
    readonly property real labelFontSize: 11
    readonly property real noteHeight: 16
    readonly property real legendHeight: 24
    readonly property real legendSquare: 10
    readonly property real legendGap: 12
    readonly property real legendEntrySpacing: 4
    readonly property real ringOpacity: 0.4
    readonly property real calmWidth: 96  // wide enough for the calm text; the hole is far smaller
    readonly property real staleMargin: 6
    readonly property real staleSize: 8
    readonly property real ringWidth: 1
    readonly property real centerX: card ? card.roseCx : 0
    readonly property real centerY: card ? card.roseCy : 0
    readonly property real holeRadius: card ? card.roseHole : 0
    readonly property var segments: card ? card.roseSegments : []
    readonly property var rings: card ? card.roseRings : []
    readonly property var labels: card ? card.roseLabels : []

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Item {
        objectName: "roseBody"
        anchors.fill: parent

        Text {
            objectName: "roseTitle"
            x: root.padding
            y: root.padding / 2
            width: parent.width - 2 * root.padding
            height: root.titleHeight
            visible: text !== ""
            text: root.card ? root.card.title : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: root.titleFontSize
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Repeater {
            model: root.rings

            Rectangle {
                objectName: "roseRing"
                x: root.centerX - modelData.radius
                y: root.centerY - modelData.radius
                width: 2 * modelData.radius
                height: 2 * modelData.radius
                radius: modelData.radius
                color: "transparent"
                border.width: root.ringWidth
                border.color: root.card ? root.card.stateColor : "transparent"
                opacity: root.ringOpacity
            }
        }

        Repeater {
            model: root.segments

            Shape {
                objectName: "roseArc"
                anchors.fill: parent

                ShapePath {
                    strokeColor: modelData.color
                    strokeWidth: modelData.width
                    fillColor: "transparent"
                    capStyle: ShapePath.FlatCap

                    PathAngleArc {
                        centerX: modelData.cx
                        centerY: modelData.cy
                        radiusX: modelData.radius
                        radiusY: modelData.radius
                        startAngle: modelData.start
                        sweepAngle: modelData.sweep
                    }
                }
            }
        }

        Repeater {
            model: root.labels

            Text {
                objectName: "roseLabel"
                x: modelData.x - root.labelSize / 2
                y: modelData.y - root.labelSize / 2
                width: root.labelSize
                height: root.labelSize
                text: modelData.text
                color: root.card ? root.card.stateColor : "transparent"
                font.pixelSize: root.labelFontSize
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }
        }

        Text {
            objectName: "calmText"
            x: root.centerX - root.calmWidth / 2
            y: root.centerY - root.labelSize / 2
            width: root.calmWidth
            height: root.labelSize
            visible: text !== ""
            text: root.card ? root.card.calmText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.labelFontSize
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "noteText"
            x: root.padding
            y: parent.height - root.legendHeight - root.noteHeight
            width: parent.width - 2 * root.padding
            height: root.noteHeight
            visible: text !== ""
            text: root.card ? root.card.noteText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.labelFontSize
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Flow {
            objectName: "roseLegend"
            x: root.padding
            y: parent.height - height
            width: parent.width - 2 * root.padding
            spacing: root.legendGap
            visible: root.card ? root.card.hasData : false

            Repeater {
                model: root.card ? root.card.legendItems : []

                Row {
                    objectName: "legendEntry"
                    height: root.legendHeight
                    spacing: root.legendEntrySpacing

                    Rectangle {
                        objectName: "legendSquare"
                        anchors.verticalCenter: parent.verticalCenter
                        width: root.legendSquare
                        height: root.legendSquare
                        color: modelData.color
                    }

                    Text {
                        objectName: "legendName"
                        height: root.legendHeight
                        text: modelData.name
                        color: root.card ? root.card.stateColor : "transparent"
                        font.pixelSize: root.labelFontSize
                        verticalAlignment: Text.AlignVCenter
                        elide: Text.ElideRight
                        maximumLineCount: 1
                        textFormat: Text.PlainText
                    }
                }
            }
        }
    }

    Rectangle {
        objectName: "staleMark"
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.margins: root.staleMargin
        width: root.staleSize
        height: root.staleSize
        radius: root.staleSize / 2
        color: "#ffcc00"
        visible: root.stale
    }
}
