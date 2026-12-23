import QtQuick
import QtQuick.Shapes

// A horizon card. The full card is drawn from `skyShapes`, `skyDiscs`, `skyLit` and `skyCells`: the
// engine's lines and filled areas, the sun and the moon's disc, the moon's lit part and the texts.
// Without Home Assistant's location it is the simple card: the title, the horizon line, the day curve above it and the night
// curve below it, the sun marker, the sunrise and sunset texts, the next event and a note line.
// `card` is a CardProxy. The engine computes every point and the marker in card pixels and clamps
// them inside `card.plot` (C56), so the polylines go to PathPolyline as they are: stroked, no
// fill, no SVG path string. A note ("Sun data not available", "No sunrise or sunset today")
// replaces the arc and the marker. The marker is a Rectangle circle. The card is inert: no touch
// handler. All text is plain text. Every pixel value here is UNVERIFIED against a browser dump
// (M3.13).
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real padding: 16
    readonly property real titleHeight: 32
    readonly property real titleFontSize: 14
    readonly property real textHeight: 20
    readonly property real textFontSize: 12
    readonly property real lineWidth: 2
    readonly property real horizonWidth: 1
    readonly property real horizonOpacity: 0.4
    readonly property real nightOpacity: 0.6
    readonly property real markerSize: 12
    readonly property real staleMargin: 6
    readonly property real staleSize: 8
    readonly property real cellTextSize: 16
    readonly property real cellGlyphSize: 22
    readonly property real cellLabelHeight: 20
    readonly property bool noted: card ? card.noteText !== "" : false
    readonly property real boxX: card ? card.plot.x : 0
    readonly property real boxY: card ? card.plot.y : 0
    readonly property real boxWidth: card ? card.plot.width : 0
    readonly property real boxHeight: card ? card.plot.height : 0

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Item {
        objectName: "horizonBody"
        anchors.fill: parent

        Text {
            objectName: "horizonTitle"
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
            model: root.noted ? [] : (root.card ? root.card.arcHorizon : [])

            Shape {
                objectName: "horizonLine"
                anchors.fill: parent
                opacity: root.horizonOpacity

                ShapePath {
                    strokeColor: root.card ? root.card.stateColor : "transparent"
                    strokeWidth: root.horizonWidth
                    fillColor: "transparent"

                    PathPolyline {
                        path: modelData
                    }
                }
            }
        }

        Repeater {
            model: root.noted ? [] : (root.card ? root.card.arcDay : [])

            Shape {
                objectName: "dayArc"
                anchors.fill: parent

                ShapePath {
                    strokeColor: root.card ? root.card.iconColor : "transparent"
                    strokeWidth: root.lineWidth
                    fillColor: "transparent"
                    joinStyle: ShapePath.RoundJoin

                    PathPolyline {
                        path: modelData
                    }
                }
            }
        }

        Repeater {
            model: root.noted ? [] : (root.card ? root.card.arcNight : [])

            Shape {
                objectName: "nightArc"
                anchors.fill: parent
                opacity: root.nightOpacity

                ShapePath {
                    strokeColor: root.card ? root.card.stateColor : "transparent"
                    strokeWidth: root.lineWidth
                    fillColor: "transparent"
                    joinStyle: ShapePath.RoundJoin

                    PathPolyline {
                        path: modelData
                    }
                }
            }
        }

        Rectangle {
            objectName: "sunMarker"
            x: (root.card ? root.card.sunX : 0) - root.markerSize / 2
            y: (root.card ? root.card.sunY : 0) - root.markerSize / 2
            width: root.markerSize
            height: root.markerSize
            radius: root.markerSize / 2
            color: root.card ? root.card.iconColor : "transparent"
            visible: root.card ? (root.card.hasMarker && !root.noted) : false
        }

        Repeater {
            model: root.card ? root.card.skyShapes : []

            Shape {
                objectName: "skyShape"
                anchors.fill: parent

                ShapePath {
                    strokeColor: modelData.stroke
                    strokeWidth: root.horizonWidth
                    fillColor: modelData.fill

                    PathPolyline {
                        path: modelData.points
                    }
                }
            }
        }

        Repeater {
            model: root.card ? root.card.skyDiscs : []

            Rectangle {
                objectName: "skyDisc"
                x: modelData.x - modelData.radius
                y: modelData.y - modelData.radius
                width: 2 * modelData.radius
                height: 2 * modelData.radius
                radius: modelData.radius
                color: modelData.color
                border.color: modelData.border
                border.width: root.horizonWidth
            }
        }

        Repeater {
            model: root.card ? root.card.skyLit : []

            Shape {
                objectName: "skyLit"
                anchors.fill: parent

                ShapePath {
                    strokeColor: modelData.stroke
                    fillColor: modelData.fill

                    PathPolyline {
                        path: modelData.points
                    }
                }
            }
        }

        Repeater {
            model: root.card ? root.card.skyCells : []

            Column {
                objectName: "skyCell"
                x: modelData.x
                y: modelData.y
                width: modelData.width

                Text {
                    objectName: "skyGlyph"
                    width: parent.width
                    height: root.cellLabelHeight
                    visible: text !== ""
                    text: modelData.glyph
                    color: root.card ? root.card.nameColor : "transparent"
                    font.family: "Material Design Icons"
                    font.pixelSize: root.cellGlyphSize
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "skyLabel"
                    width: parent.width
                    height: root.cellLabelHeight
                    visible: modelData.glyph === ""
                    text: modelData.label
                    color: root.card ? root.card.stateColor : "transparent"
                    font.pixelSize: root.textFontSize
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "skyValue"
                    width: parent.width
                    text: modelData.value
                    color: root.card ? root.card.nameColor : "transparent"
                    font.pixelSize: root.cellTextSize
                    horizontalAlignment: Text.AlignHCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "skySecond"
                    width: parent.width
                    visible: text !== ""
                    text: modelData.second
                    color: root.card ? root.card.nameColor : "transparent"
                    font.pixelSize: root.cellTextSize
                    horizontalAlignment: Text.AlignHCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }
            }
        }

        Text {
            objectName: "noteText"
            x: root.boxX
            y: root.boxY
            width: root.boxWidth
            height: root.boxHeight
            visible: text !== ""
            text: root.card ? root.card.noteText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.textFontSize
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "sunriseText"
            x: root.padding
            y: root.boxY + root.boxHeight
            width: (parent.width - 2 * root.padding) / 2
            height: root.textHeight
            text: root.card ? root.card.sunriseText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.textFontSize
            horizontalAlignment: Text.AlignLeft
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "sunsetText"
            x: root.padding + (parent.width - 2 * root.padding) / 2
            y: root.boxY + root.boxHeight
            width: (parent.width - 2 * root.padding) / 2
            height: root.textHeight
            text: root.card ? root.card.sunsetText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.textFontSize
            horizontalAlignment: Text.AlignRight
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            objectName: "nextText"
            x: root.padding
            y: root.boxY + root.boxHeight + root.textHeight
            width: parent.width - 2 * root.padding
            height: root.textHeight
            visible: text !== ""
            text: root.card ? root.card.nextText : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: root.textFontSize
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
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
