import QtQuick
import QtQuick.Shapes

// A static power flow card (degraded): the title, one straight stroked edge from each node to the
// home node, one circle per node with its glyph, the name, value and second value texts, a note line and a
// stale mark. `card` is a CardProxy. The engine places every node and edge in card pixels and
// clamps them inside the card (C56), so nothing is computed from data here. The card is still:
// nothing moves, there is no flow direction and no dots, and it is inert (no touch handler). An
// unavailable node arrives with the disabled colours from the engine (never red). All text is
// plain text. Every pixel value here is UNVERIFIED against a browser dump (M3.13).
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real padding: 16
    readonly property real titleHeight: 32
    readonly property real titleFontSize: 14
    readonly property real nameFontSize: 11
    readonly property real valueFontSize: 13
    readonly property real glyphFontSize: 20
    readonly property real circleBorder: 2
    readonly property real circleSize: 28
    readonly property real minTextWidth: 40  // a text column narrower than this is not drawn
    readonly property real textGap: 6
    readonly property real edgeWidth: 1.5
    readonly property real edgeOpacity: 0.5
    readonly property real noteFontSize: 12
    readonly property real staleMargin: 6
    readonly property real staleSize: 8
    readonly property real compactBelow: circleSize + textGap + minTextWidth
    readonly property color nodeFill: card ? card.background : "transparent"
    readonly property bool hasNodes: card ? card.hasData : false
    // True when any node is too narrow for its texts (many individual devices in a narrow card).
    readonly property bool squeezed: card ? card.flowNodes.some(n => n.width < compactBelow) : false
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

            Shape {
                objectName: "flowEdge"
                anchors.fill: parent
                opacity: root.edgeOpacity

                ShapePath {
                    strokeColor: root.card ? root.card.stateColor : "transparent"
                    strokeWidth: root.edgeWidth
                    fillColor: "transparent"

                    PathPolyline {
                        path: modelData
                    }
                }
            }
        }

        Repeater {
            model: root.card ? root.card.flowNodes : []

            Item {
                id: node

                // The circle sits at the left of the node. A node too narrow for it and a readable
                // text column shows the circle alone, centred, and the card says so in its note.
                readonly property bool compact: modelData.width < root.compactBelow
                readonly property real diameter: Math.min(root.circleSize, modelData.width, modelData.height)
                readonly property real textX: node.diameter + root.textGap
                readonly property real textWidth: Math.max(0, node.width - node.textX)
                // A compact unavailable node has no texts to say so: its circle takes the disabled colour.
                readonly property color circleColor: node.compact && !modelData.available ? modelData.nameColor : modelData.iconColor
                readonly property real lineHeight: node.height / 3
                // A map entity with only `production` has no value text: its text takes the value line.
                readonly property string valueText: modelData.value !== "" ? modelData.value : modelData.extra
                readonly property string extraText: modelData.value !== "" ? modelData.extra : ""

                objectName: "flowNode"
                x: modelData.x
                y: modelData.y
                width: modelData.width
                height: modelData.height

                // The node hides the part of an edge that runs under it, so an edge ends at the node.
                Rectangle {
                    objectName: "flowNodeFill"
                    anchors.fill: parent
                    color: root.nodeFill
                }

                Rectangle {
                    objectName: "flowCircle"
                    x: node.compact ? (node.width - node.diameter) / 2 : 0
                    y: (node.height - node.diameter) / 2
                    width: node.diameter
                    height: node.diameter
                    radius: node.diameter / 2
                    color: "transparent"
                    border.color: node.circleColor
                    border.width: root.circleBorder

                    Text {
                        objectName: "flowGlyph"
                        anchors.fill: parent
                        text: modelData.glyph
                        color: node.circleColor
                        font.family: "Material Design Icons"
                        font.pixelSize: root.glyphFontSize
                        horizontalAlignment: Text.AlignHCenter
                        verticalAlignment: Text.AlignVCenter
                        maximumLineCount: 1
                        textFormat: Text.PlainText
                    }
                }

                Text {
                    objectName: "flowName"
                    x: node.textX
                    y: 0
                    width: node.textWidth
                    height: node.lineHeight
                    visible: !node.compact
                    text: modelData.name
                    color: modelData.nameColor
                    font.pixelSize: root.nameFontSize
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "flowValue"
                    x: node.textX
                    y: node.lineHeight
                    width: node.textWidth
                    height: node.lineHeight
                    visible: !node.compact
                    text: node.valueText
                    color: modelData.valueColor
                    font.pixelSize: root.valueFontSize
                    verticalAlignment: Text.AlignVCenter
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "flowExtra"
                    x: node.textX
                    y: 2 * node.lineHeight
                    width: node.textWidth
                    height: node.lineHeight
                    visible: !node.compact
                    text: node.extraText
                    color: modelData.valueColor
                    font.pixelSize: root.nameFontSize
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
