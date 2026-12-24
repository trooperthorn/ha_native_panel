import QtQuick

// A map card: one map tile around an entity, a pin where it is, a circle for its GPS accuracy or
// zone radius, and below the map up to three lines of text (state, distance from home, time of the
// last change). The tile comes only from the `stills` image provider, by the card's slot and the
// generation the decoder has finished, and it is drawn, with the pin on it, only when that is the
// very tile the engine means: after a move to another tile the pin never sits on the old one.
// Until then the map area says the engine's fixed words. The tile is drawn as a square, stretched,
// so the pin's place (0 to 1 inside the tile) is a share of its side. The line at the bottom
// names where the map comes from, as the tile licence asks. The card is inert (no touch handler)
// and every Text is Text.PlainText. `card` is a CardProxy. Every pixel value and colour here is
// UNVERIFIED on the real panel.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    // The separator of the image id, kept as a property so the source stays a plain concatenation.
    readonly property string slash: "/"
    readonly property real textHeight: 96  // layout.MAP_TEXT_HEIGHT
    readonly property real rowHeight: 28
    readonly property real sidePadding: 12
    readonly property real pinSize: 16
    readonly property real markSize: 8
    readonly property color pinColor: "#2196f3"
    readonly property color circleColor: "#332196f3"
    // Generation 0 is no picture: without that test the first tile would be asked for as 0
    // between the two changes of one update (hasStill, then the engine's generation).
    readonly property bool hasImage: card
        ? card.stillGeneration > 0
            && card.hasStill && card.stillGeneration === card.engineGeneration : false

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Item {
        id: mapArea

        objectName: "mapArea"
        anchors.top: parent.top
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.max(0, Math.min(root.width, root.height - root.textHeight))
        height: width
        clip: true

        Loader {
            objectName: "tileLoader"
            anchors.fill: parent
            active: root.hasImage
            sourceComponent: Component {
                Image {
                    objectName: "tileImage"
                    source: 'image://stills/' + root.card.stillSlot + root.slash + root.card.stillGeneration
                    fillMode: Image.Stretch
                    cache: false
                    smooth: true
                }
            }
        }

        Rectangle {
            objectName: "pinCircle"
            visible: root.hasImage && root.card.pinRadius > 0
            width: root.card ? 2 * root.card.pinRadius * mapArea.width : 0
            height: width
            radius: width / 2
            x: (root.card ? root.card.pinX * mapArea.width : 0) - width / 2
            y: (root.card ? root.card.pinY * mapArea.height : 0) - height / 2
            color: root.circleColor
            border.color: root.pinColor
            border.width: 1
        }

        Rectangle {
            objectName: "pin"
            visible: root.hasImage
            width: root.pinSize
            height: root.pinSize
            radius: root.pinSize / 2
            x: (root.card ? root.card.pinX * mapArea.width : 0) - width / 2
            y: (root.card ? root.card.pinY * mapArea.height : 0) - height / 2
            color: root.pinColor
            border.color: "#ffffff"
            border.width: 2
        }

        Text {
            objectName: "mapNote"
            anchors.fill: parent
            visible: !root.hasImage
            text: root.card ? root.card.noteText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: 16
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Rectangle {
            objectName: "attributionBox"
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            visible: root.hasImage
            width: Math.min(parent.width, attribution.implicitWidth + 8)
            height: 16
            color: "#b3ffffff"

            Text {
                id: attribution

                objectName: "attribution"
                anchors.fill: parent
                anchors.leftMargin: 4
                anchors.rightMargin: 4
                text: "(c) OpenStreetMap contributors"
                color: "#000000"
                font.pixelSize: 10
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }
        }
    }

    Column {
        objectName: "mapText"
        anchors.top: mapArea.bottom
        anchors.topMargin: 6
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.leftMargin: root.sidePadding
        anchors.rightMargin: root.sidePadding

        Repeater {
            model: [
                {"label": "State", "value": root.card ? root.card.stateText : ""},
                {"label": "From home", "value": root.card ? root.card.distanceText : ""},
                {"label": "Last changed", "value": root.card ? root.card.changedText : ""}
            ]

            Item {
                objectName: "mapRow" + index
                width: parent ? parent.width : 0
                height: root.rowHeight
                visible: modelData.value !== ""

                Text {
                    objectName: "rowLabel"
                    anchors.left: parent.left
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width / 2 - 8
                    text: modelData.label
                    color: root.card ? root.card.stateColor : "transparent"
                    font.pixelSize: 16
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    textFormat: Text.PlainText
                }

                Text {
                    objectName: "rowValue"
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    width: parent.width / 2 - 8
                    horizontalAlignment: Text.AlignRight
                    text: modelData.value
                    color: root.card ? root.card.nameColor : "transparent"
                    font.pixelSize: 16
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
        width: root.markSize
        height: root.markSize
        radius: root.markSize / 2
        color: "#ffcc00"
        visible: root.stale
    }
}
