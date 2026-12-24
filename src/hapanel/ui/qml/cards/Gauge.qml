import QtQuick
import QtQuick.Shapes

// A gauge card: a half circle drawn with Qt Quick Shapes, the value text and the name. `card` is a
// CardProxy. Without a needle a value arc of 180 * fraction degrees is drawn in valueColor over a
// base arc; with a needle the level bands are arcs and a needle is rotated by 180 * fraction.
// A press is reported as a gesture name for the main view to send. All text is plain text. The radius comes from the item
// size. The base arc takes the state-inactive colour from the `theme` context property when there is
// one (the card itself is the page colour). Every pixel value here is UNVERIFIED against a browser dump.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale

    // A press on this card, for the main view (see PressArea.qml).
    signal pressBegan()
    signal gesture(string name, real seconds)
    signal pressEnded()

    readonly property real sidePadding: 12
    readonly property real topPadding: 8
    readonly property real arcWidth: 10
    readonly property real valueHeight: 24
    readonly property real nameHeight: 18
    readonly property real valueFontSize: 18
    readonly property real nameFontSize: 12
    readonly property real needleWidth: 3
    // isFinite first: Math.min(1, NaN) is NaN, so the clamp alone would pass a NaN on.
    readonly property real fraction: card && isFinite(card.fraction)
        ? Math.max(0, Math.min(1, card.fraction)) : 0
    readonly property bool hasNeedle: card ? card.needle : false
    readonly property var levels: card ? card.levels : []
    readonly property string valueColor: card ? card.valueColor : "transparent"
    readonly property string trackColor: typeof theme !== "undefined" ? theme.stateInactive : "#333333"
    readonly property real centerX: width / 2
    readonly property real centerY: Math.max(0, height - nameHeight - valueHeight - topPadding)
    readonly property real arcRadius: Math.max(0,
        Math.min((width - 2 * sidePadding) / 2, centerY - topPadding) - arcWidth / 2)

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Item {
        objectName: "gaugeBody"
        anchors.fill: parent

        Shape {
            objectName: "baseArc"
            anchors.fill: parent

            ShapePath {
                strokeColor: root.trackColor
                strokeWidth: root.arcWidth
                fillColor: "transparent"
                capStyle: ShapePath.FlatCap

                PathAngleArc {
                    centerX: root.centerX
                    centerY: root.centerY
                    radiusX: root.arcRadius
                    radiusY: root.arcRadius
                    startAngle: 180
                    sweepAngle: 180
                }
            }
        }

        Repeater {
            model: root.hasNeedle ? root.levels : []

            Shape {
                objectName: "levelArc"
                anchors.fill: parent

                ShapePath {
                    strokeColor: modelData.color
                    strokeWidth: root.arcWidth
                    fillColor: "transparent"
                    capStyle: ShapePath.FlatCap

                    PathAngleArc {
                        centerX: root.centerX
                        centerY: root.centerY
                        radiusX: root.arcRadius
                        radiusY: root.arcRadius
                        startAngle: 180 + 180 * modelData.start
                        sweepAngle: 180 * Math.max(0, modelData.end - modelData.start)
                    }
                }
            }
        }

        Shape {
            objectName: "valueArc"
            anchors.fill: parent
            visible: !root.hasNeedle

            ShapePath {
                strokeColor: root.valueColor
                strokeWidth: root.arcWidth
                fillColor: "transparent"
                capStyle: ShapePath.FlatCap

                PathAngleArc {
                    centerX: root.centerX
                    centerY: root.centerY
                    radiusX: root.arcRadius
                    radiusY: root.arcRadius
                    startAngle: 180
                    sweepAngle: 180 * root.fraction
                }
            }
        }

        // The needle points left at fraction 0 and is turned about the arc centre.
        Item {
            objectName: "needle"
            x: root.centerX
            y: root.centerY
            width: 0
            height: 0
            visible: root.hasNeedle
            transformOrigin: Item.TopLeft
            rotation: 180 * root.fraction

            Shape {
                ShapePath {
                    strokeColor: "transparent"
                    fillColor: root.valueColor

                    startX: 0
                    startY: -root.needleWidth

                    PathLine {
                        x: -root.arcRadius
                        y: 0
                    }

                    PathLine {
                        x: 0
                        y: root.needleWidth
                    }

                    PathLine {
                        x: 0
                        y: -root.needleWidth
                    }
                }
            }
        }

        Text {
            objectName: "valueText"
            x: root.sidePadding
            y: root.centerY
            width: parent.width - 2 * root.sidePadding
            height: root.valueHeight
            text: root.card ? root.card.valueText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.valueFontSize
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "nameText"
            x: root.sidePadding
            y: root.centerY + root.valueHeight
            width: parent.width - 2 * root.sidePadding
            height: root.nameHeight
            text: root.card ? root.card.name : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: root.nameFontSize
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }
    }

    Loader {
        objectName: "feedbackLoader"
        anchors.fill: parent
        active: root.card ? root.card.interactive : false
        sourceComponent: Component {
            PressArea {
                onBegan: root.pressBegan()
                onGesture: (name, seconds) => root.gesture(name, seconds)
                onEnded: root.pressEnded()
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
