import QtQuick
import QtQuick.Shapes

// A statistics-graph card: the title, one polyline per series run drawn with Qt Quick Shapes, plain
// text y labels and time ticks, and a legend of coloured squares and names. `card` is a CardProxy.
// Every point comes from the engine in card pixels and lies inside `card.plot` (C56), so the
// polylines are given to PathPolyline as they are: no SVG path string, no fill, so the triangulator never
// runs on HA data. The card is inert: no touch handler. All text is plain text. Every pixel value
// here is UNVERIFIED against a browser dump (M3.13). A graph of two units has a second column of
// y labels right of the plot (`card.yLabelsRight`), on the same grid lines; `card.yColor` and
// `card.yColorRight` colour a column like its one series, and are empty for the theme colour.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real padding: 16
    readonly property real titleHeight: 32
    readonly property real labelHeight: 16
    readonly property real tickWidth: 64
    readonly property real legendHeight: 24
    readonly property real legendSquare: 10
    readonly property real legendGap: 12
    readonly property real lineWidth: 2
    readonly property real gridOpacity: 0.2
    readonly property real labelFontSize: 11
    readonly property real titleFontSize: 14
    readonly property real plotX: card ? card.plot.x : 0
    readonly property real plotRight: card ? card.plot.x + card.plot.width : 0
    readonly property real plotBottom: card ? card.plot.y + card.plot.height : 0
    readonly property bool twoAxes: card ? card.yLabelsRight.length > 0 : false
    readonly property bool hasData: card ? card.hasData : false
    readonly property var series: card ? card.series : []

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Item {
        objectName: "graphBody"
        anchors.fill: parent

        Text {
            objectName: "graphTitle"
            x: root.padding
            y: root.padding / 2
            width: parent.width - 2 * root.padding - (ageNote.visible ? ageNote.width + 8 : 0)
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

        Text {
            id: ageNote

            objectName: "noteText"
            anchors.right: parent.right
            anchors.rightMargin: root.padding
            y: root.padding / 2
            width: Math.min(implicitWidth, root.width / 2)
            height: root.titleHeight
            visible: text !== ""
            text: root.card ? root.card.noteText : ""
            color: "#ffcc00"
            font.pixelSize: root.labelFontSize
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Repeater {
            model: root.hasData && root.card ? root.card.yLabels : []

            Rectangle {
                objectName: "gridLine"
                x: root.plotX
                y: modelData.pos
                width: root.card ? root.card.plot.width : 0
                height: 1
                color: root.card ? root.card.stateColor : "transparent"
                opacity: root.gridOpacity
            }
        }

        // One delegate per series, one Shape per polyline of the series.
        Repeater {
            model: root.series

            Item {
                id: seriesItem

                readonly property string lineColor: modelData.color

                anchors.fill: parent

                Repeater {
                    model: modelData.polylines

                    Shape {
                        objectName: "graphLine"
                        anchors.fill: parent

                        ShapePath {
                            strokeColor: seriesItem.lineColor
                            strokeWidth: root.lineWidth
                            fillColor: "transparent"
                            joinStyle: ShapePath.RoundJoin

                            PathPolyline {
                                path: modelData
                            }
                        }
                    }
                }
            }
        }

        Repeater {
            model: root.hasData && root.card ? root.card.yLabels : []

            Text {
                objectName: "yLabel"
                x: Math.max(0, root.plotX - root.tickWidth - 4)
                y: modelData.pos - root.labelHeight / 2
                width: Math.max(0, Math.min(root.tickWidth, root.plotX - 4))
                height: root.labelHeight
                text: modelData.text
                color: root.card ? root.card.yColor || root.card.stateColor : "transparent"
                font.pixelSize: root.labelFontSize
                horizontalAlignment: Text.AlignRight
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }
        }

        Repeater {
            model: root.hasData && root.card ? root.card.yLabelsRight : []

            Text {
                objectName: "yLabelRight"
                x: root.plotRight + 4
                y: modelData.pos - root.labelHeight / 2
                width: Math.max(0, root.width - x - 4)
                height: root.labelHeight
                text: modelData.text
                color: root.card ? root.card.yColorRight || root.card.stateColor : "transparent"
                font.pixelSize: root.labelFontSize
                horizontalAlignment: Text.AlignLeft
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }
        }

        Repeater {
            model: root.hasData && root.card ? root.card.xTicks : []

            Text {
                objectName: "xTick"
                // Not left of the plot, where the lowest value stands, nor right of it when
                // the right axis has its lowest value there.
                x: Math.max(root.plotX, Math.min(modelData.pos - width / 2, root.twoAxes ? root.plotRight - width : modelData.pos))
                y: root.plotBottom + 2
                width: Math.min(implicitWidth, root.tickWidth)
                height: root.labelHeight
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

        Row {
            objectName: "graphLegend"
            x: root.padding
            y: parent.height - root.legendHeight
            height: root.legendHeight
            spacing: root.legendGap
            visible: root.card ? root.card.showLegend && root.series.length > 0 : false

            Repeater {
                model: root.series

                Row {
                    objectName: "legendEntry"
                    height: root.legendHeight
                    spacing: 4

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
        anchors.margins: 6
        width: 8
        height: 8
        radius: 4
        color: "#ffcc00"
        visible: root.stale
    }
}
