import QtQuick
import QtQuick.Shapes

// A windrose card: the title, ring circles with their percentages, a cross, one stroked arc per
// engine segment, the N E S W labels, the calm share in a coloured centre, one speed bar per wind
// speed sensor with its Beaufort classes, a note line and a stale mark. `card` is a CardProxy. The
// engine computes every centre, radius, angle, width and label place in card pixels and clamps
// them inside the card (C56), so nothing is computed from data here. Each arc is a stroked
// PathAngleArc with a flat cap and no fill. The card is inert: no touch handler. All text is plain
// text. Every pixel value here is UNVERIFIED against a browser dump (M3.13).
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real padding: 16
    readonly property real titleHeight: 32
    readonly property real titleFontSize: 14
    readonly property real labelSize: 20
    readonly property real labelFontSize: 16
    readonly property real smallFontSize: 11
    readonly property color lineColor: "#a0a0a0"  // the fork's line colour
    readonly property real calmTextShare: 0.7  // the calm text's size as a share of the centre's radius
    readonly property real barNameHeight: 20
    readonly property real barHeight: 18
    readonly property real barNumberHeight: 14
    readonly property real barFontSize: 12
    readonly property real barGap: 8
    readonly property real noteHeight: 16
    readonly property real ringOpacity: 0.4
    readonly property real calmWidth: 48
    readonly property real staleMargin: 6
    readonly property real staleSize: 8
    readonly property real ringWidth: 1
    readonly property real centerX: card ? card.roseCx : 0
    readonly property real centerY: card ? card.roseCy : 0
    readonly property var segments: card ? card.roseSegments : []
    readonly property var rings: card ? card.roseRings : []
    readonly property var labels: card ? card.roseLabels : []
    readonly property var ringLabels: card ? card.roseRingLabels : []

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
                border.color: root.lineColor
                opacity: root.ringOpacity
            }
        }

        Rectangle {
            objectName: "crossLine"
            x: root.centerX - width / 2
            y: root.centerY
            width: root.card ? 2 * root.card.roseRadius : 0
            height: root.ringWidth
            color: root.lineColor
            opacity: root.ringOpacity
            visible: root.card ? root.card.hasData : false
        }

        Rectangle {
            objectName: "crossLine"
            x: root.centerX
            y: root.centerY - height / 2
            width: root.ringWidth
            height: root.card ? 2 * root.card.roseRadius : 0
            color: root.lineColor
            opacity: root.ringOpacity
            visible: root.card ? root.card.hasData : false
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
                color: root.card ? root.card.nameColor : "transparent"
                font.pixelSize: root.labelFontSize
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }
        }

        Repeater {
            model: root.ringLabels

            Text {
                objectName: "ringLabel"
                x: modelData.x - root.calmWidth / 2
                y: modelData.y - root.labelSize / 2
                width: root.calmWidth
                height: root.labelSize
                text: modelData.text
                color: root.card ? root.card.nameColor : "transparent"
                font.pixelSize: root.smallFontSize
                horizontalAlignment: Text.AlignHCenter
                verticalAlignment: Text.AlignVCenter
                maximumLineCount: 1
                textFormat: Text.PlainText
            }
        }

        Rectangle {
            objectName: "calmDisc"
            x: root.centerX - radius
            y: root.centerY - radius
            width: 2 * radius
            height: 2 * radius
            radius: root.card ? root.card.roseHole : 0
            color: root.card ? root.card.calmColor : "transparent"
            visible: root.card ? root.card.hasData : false
        }

        Text {
            objectName: "calmText"
            x: root.centerX - root.calmWidth / 2
            y: root.centerY - root.labelSize / 2
            width: root.calmWidth
            height: root.labelSize
            visible: text !== ""
            text: root.card ? root.card.calmText : ""
            color: root.card ? root.card.calmTextColor : "transparent"
            font.pixelSize: root.card ? Math.max(1, Math.min(root.titleFontSize, root.card.roseHole * root.calmTextShare)) : 1
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "noteText"
            x: root.padding
            y: parent.height - root.noteHeight
            width: parent.width - 2 * root.padding
            height: root.noteHeight
            visible: text !== ""
            text: root.card ? root.card.noteText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.smallFontSize
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Repeater {
            model: root.card ? root.card.speedBars : []

            Item {
                id: speedBar

                property var bar: modelData

                objectName: "speedBar"
                x: bar.x
                y: bar.y
                width: bar.width
                height: root.barNameHeight + root.barHeight + root.barNumberHeight

                Text {
                    objectName: "barName"
                    width: Math.max(0, parent.width - barUnit.width - root.barGap)
                    height: root.barNameHeight
                    text: speedBar.bar.name
                    color: root.card ? root.card.nameColor : "transparent"
                    font.pixelSize: root.barFontSize
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    id: barUnit

                    objectName: "barUnit"
                    x: parent.width - width
                    height: root.barNameHeight
                    text: speedBar.bar.unit
                    color: root.card ? root.card.nameColor : "transparent"
                    font.pixelSize: root.barFontSize
                    verticalAlignment: Text.AlignVCenter
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Repeater {
                    model: speedBar.bar.cells

                    Item {
                        objectName: "barCell"
                        x: modelData.x - speedBar.bar.x
                        y: root.barNameHeight
                        width: modelData.width
                        height: root.barHeight

                        Rectangle {
                            objectName: "barFill"
                            anchors.fill: parent
                            color: modelData.color
                            border.width: root.ringWidth
                            border.color: root.lineColor
                        }

                        Text {
                            objectName: "barPercent"
                            anchors.fill: parent
                            text: modelData.percent
                            color: modelData.textColor
                            font.pixelSize: root.barFontSize
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }

                        Text {
                            objectName: "barNumber"
                            x: (parent.width - width) / 2
                            y: parent.height
                            height: root.barNumberHeight
                            text: modelData.label
                            color: root.card ? root.card.nameColor : "transparent"
                            font.pixelSize: root.smallFontSize
                            verticalAlignment: Text.AlignVCenter
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }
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
