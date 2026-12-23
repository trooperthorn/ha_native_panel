import QtQuick
import QtQuick.Shapes

// The power flow card: the title, one straight line per flow with a dot that runs along it, one
// circle per node with its glyph and values, the name beside the circle, a note line and a stale
// mark. `card` is a CardProxy. The engine places every node and line in card pixels and clamps
// them inside the card (C56), and says how long a dot takes (0: no dot). The dots are the only
// thing that moves, and only while the card is on the screen (`moving`). The card is inert (no touch handler). An
// unavailable node arrives with the disabled colours from the engine (never red). All text is
// plain text. Every pixel value here is UNVERIFIED against a browser dump (M3.13).
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    property bool moving: true  // set by the main view: false while dark or scrolled away
    readonly property real padding: 16
    readonly property real titleHeight: 32
    readonly property real titleFontSize: 14
    readonly property real nameFontSize: 12
    readonly property real nameHeight: 16  // the engine keeps this much of a node for the name
    readonly property real valueFontSize: 13
    readonly property real smallFontSize: 11  // two values in one circle
    readonly property real glyphFontSize: 22
    readonly property real smallGlyphFontSize: 18  // above two values
    readonly property real circleBorder: 2
    readonly property real edgeWidth: 1.5
    readonly property real idleOpacity: 0.3
    readonly property real dotSize: 8
    readonly property real noteFontSize: 12
    readonly property real staleMargin: 6
    readonly property real staleSize: 8
    readonly property real compactBelow: 56  // a smaller circle has no room for a value
    readonly property color nodeFill: card ? card.background : "transparent"
    readonly property bool hasNodes: card ? card.hasData : false
    // True when any node is too narrow for its texts (many individual devices in a narrow card).
    readonly property bool squeezed: card ? card.flowNodes.some(n => Math.min(n.width, n.height - nameHeight) < compactBelow) : false
    readonly property string shownNote: {
        var note = card ? card.noteText : "";
        if (!squeezed)
            return note;
        // The fixed words come first so an elided long engine note never cuts them off.
        return note !== "" ? "Some values do not fit; " + note : "Some values do not fit";
    }

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Item {
        objectName: "flowBody"
        anchors.fill: parent

        Text {
            objectName: "flowTitle"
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
            model: root.card ? root.card.flowEdges : []

            Item {
                id: edge

                objectName: "flowEdge"
                anchors.fill: parent

                Shape {
                    anchors.fill: parent
                    opacity: modelData.active ? 1 : root.idleOpacity

                    ShapePath {
                        strokeColor: modelData.active ? modelData.color : root.card.stateColor
                        strokeWidth: root.edgeWidth
                        fillColor: "transparent"
                        startX: modelData.x1
                        startY: modelData.y1

                        PathLine {
                            x: modelData.x2
                            y: modelData.y2
                        }
                    }
                }

                Rectangle {
                    id: dot

                    objectName: "flowDot"
                    width: root.dotSize
                    height: root.dotSize
                    radius: root.dotSize / 2
                    color: modelData.color
                    visible: modelData.seconds > 0

                    ParallelAnimation {
                        running: dot.visible && root.moving
                        loops: Animation.Infinite

                        NumberAnimation {
                            target: dot
                            property: "x"
                            from: modelData.x1 - root.dotSize / 2
                            to: modelData.x2 - root.dotSize / 2
                            duration: modelData.seconds * 1000
                        }

                        NumberAnimation {
                            target: dot
                            property: "y"
                            from: modelData.y1 - root.dotSize / 2
                            to: modelData.y2 - root.dotSize / 2
                            duration: modelData.seconds * 1000
                        }
                    }
                }
            }
        }

        Repeater {
            model: root.card ? root.card.flowNodes : []

            Item {
                id: node

                readonly property real diameter: Math.max(0, Math.min(node.width, node.height - root.nameHeight))
                readonly property bool compact: node.diameter < root.compactBelow
                readonly property bool nameFirst: modelData.key === "solar"
                readonly property bool two: modelData.extra !== ""

                objectName: "flowNode"
                x: modelData.x
                y: modelData.y
                width: modelData.width
                height: modelData.height

                // Opaque: the lines run from centre to centre and end at the circle.
                Rectangle {
                    objectName: "flowCircle"
                    x: (node.width - node.diameter) / 2
                    y: node.nameFirst ? root.nameHeight : 0
                    width: node.diameter
                    height: node.diameter
                    radius: node.diameter / 2
                    color: root.nodeFill
                    border.color: modelData.color
                    border.width: root.circleBorder

                    Column {
                        anchors.centerIn: parent
                        width: parent.width - 8 * root.circleBorder  // the circle is narrower at the values

                        Text {
                            objectName: "flowGlyph"
                            width: parent.width
                            text: modelData.glyph
                            color: modelData.iconColor
                            font.family: "Material Design Icons"
                            font.pixelSize: node.two ? root.smallGlyphFontSize : root.glyphFontSize
                            horizontalAlignment: Text.AlignHCenter
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }

                        Text {
                            objectName: "flowValue"
                            width: parent.width
                            visible: !node.compact
                            text: modelData.value
                            color: modelData.valueColor
                            font.pixelSize: node.two ? root.smallFontSize : root.valueFontSize
                            fontSizeMode: Text.HorizontalFit
                            minimumPixelSize: 8
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }

                        Text {
                            objectName: "flowExtra"
                            width: parent.width
                            visible: !node.compact && node.two
                            text: modelData.extra
                            color: modelData.valueColor
                            font.pixelSize: root.smallFontSize
                            fontSizeMode: Text.HorizontalFit
                            minimumPixelSize: 8
                            horizontalAlignment: Text.AlignHCenter
                            elide: Text.ElideRight
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }
                    }
                }

                // The name has the card colour behind it, so a line never runs through it.
                Rectangle {
                    objectName: "flowNodeFill"
                    x: (node.width - width) / 2
                    y: node.nameFirst ? 0 : node.diameter
                    width: Math.min(node.width, nameText.implicitWidth)
                    height: node.height - node.diameter
                    color: root.nodeFill
                }

                Text {
                    id: nameText

                    objectName: "flowName"
                    y: node.nameFirst ? 0 : node.diameter
                    width: node.width
                    height: node.height - node.diameter
                    text: modelData.name
                    color: modelData.nameColor
                    font.pixelSize: root.nameFontSize
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }
            }
        }

        // The note sits in the bottom padding while nodes are drawn, and in the middle of the node
        // area when there are none.
        Text {
            objectName: "noteText"
            x: root.padding
            y: root.hasNodes ? parent.height - root.padding : (root.card ? root.card.plot.y : 0)
            width: parent.width - 2 * root.padding
            height: root.hasNodes ? root.padding : (root.card ? root.card.plot.height : 0)
            visible: text !== ""
            text: root.shownNote
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: root.noteFontSize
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
