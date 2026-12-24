import QtQuick

// A picture-glance card: the uploaded image, and a dim strip along the bottom with the title and
// one icon with its state text per entity. `card` is a CardProxy. Its `fitMode` scales the image:
// "cover" covers the card (cropped), "contain" shows it whole with the card background in the
// bands, "fill" stretches it. The image comes only from the `stills` image provider, by the card's
// slot and the generation the decoder has finished (`stillGeneration`, 0 until the first one), so
// its source never names a host or a file; the Loader makes the Image only once there is one.
// Until then, and when a decode is refused, the image area stays empty (the engine's empty-area
// glyph on the card background). A tap on an entity icon is `itemPicked` (see ItemPress.qml); the
// image takes none. All text is plain text. Pixel sizes the design does not give are UNVERIFIED.
Rectangle {
    id: root

    property QtObject card: null
    signal itemPicked(int index, string key)

    // True while the connection is down and the values shown are the last ones received.
    property bool stale: false
    // The separator of the image id, kept as a property so the source stays a plain concatenation.
    readonly property string slash: "/"
    readonly property real sidePadding: 8
    readonly property real stripHeight: 36
    readonly property real glyphSize: 40
    readonly property real itemGlyphSize: 20
    readonly property real itemSpacing: 12
    readonly property real markSize: 8
    readonly property color stripColor: "#99000000"
    readonly property bool hasImage: card ? card.stillGeneration > 0 : false
    readonly property var entries: card ? card.items : []
    // The entity row may use the right two thirds of the strip (the title keeps the left third).
    // With many entities the gaps shrink first, then each state text gets an equal share of what
    // the glyphs and gaps leave, and elides past it. A row that still does not fit is clipped.
    readonly property real rowMaxWidth: Math.max(0, width * 2 / 3 - 2 * sidePadding)
    readonly property real rowFreeWidth: Math.max(0,
        rowMaxWidth - entries.length * (itemGlyphSize + itemInnerSpacing))
    readonly property real itemGap: entries.length > 1
        ? Math.min(itemSpacing, rowFreeWidth / (entries.length - 1)) : 0
    readonly property real stateMaxWidth: entries.length > 0
        ? Math.max(0, (rowFreeWidth - (entries.length - 1) * itemGap) / entries.length) : 0
    readonly property real itemInnerSpacing: 4

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Item {
        id: pictureGlanceBody

        objectName: "pictureGlanceBody"
        anchors.fill: parent
    }

    Text {
        objectName: "emptyGlyph"
        anchors.fill: parent
        visible: !root.hasImage && text !== ""
        text: root.card ? root.card.iconGlyph : ""
        color: root.card ? root.card.iconColor : "transparent"
        font.family: "Material Design Icons"
        font.pixelSize: root.glyphSize
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        textFormat: Text.PlainText
    }

    Loader {
        objectName: "stillLoader"
        anchors.fill: parent
        active: root.hasImage
        sourceComponent: Component {
            Image {
                objectName: "stillImage"
                source: 'image://stills/' + root.card.stillSlot + root.slash + root.card.stillGeneration
                fillMode: root.card.fitMode === "contain" ? Image.PreserveAspectFit
                    : root.card.fitMode === "fill" ? Image.Stretch : Image.PreserveAspectCrop
                cache: false
                smooth: true
            }
        }
    }

    Rectangle {
        objectName: "infoStrip"
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        height: root.stripHeight
        color: root.stripColor
        // From the data, not from titleText.visible: that reads false while the card is hidden, and
        // the strip would then never come back.
        visible: (root.card ? root.card.title !== "" : false) || root.entries.length > 0

        Text {
            id: titleText

            objectName: "titleText"
            anchors.left: parent.left
            anchors.leftMargin: root.sidePadding
            anchors.verticalCenter: parent.verticalCenter
            width: Math.max(0, parent.width / 3 - root.sidePadding)
            visible: root.card ? root.card.title !== "" : false
            text: root.card ? root.card.title : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: 14
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Item {
            objectName: "entityArea"
            anchors.right: parent.right
            anchors.rightMargin: root.sidePadding
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            width: Math.min(entityRow.width, root.rowMaxWidth)
            clip: true

            Row {
                id: entityRow

                objectName: "entityRow"
                anchors.left: parent.left
                anchors.verticalCenter: parent.verticalCenter
                spacing: root.itemGap

                Repeater {
                    model: root.card ? root.card.itemKeys : []  // see CardProxy.itemKeys

                    // As tall as the strip, so a finger finds an icon.
                    Item {
                        id: place

                        readonly property var entry: root.entries.slice(index, index + 1).pop()

                        objectName: "entityItem" + index
                        width: face.width
                        height: root.stripHeight

                        ItemPress {
                            anchors.fill: parent
                            anchors.leftMargin: -root.itemGap / 2
                            anchors.rightMargin: -root.itemGap / 2
                            entry: place.entry
                            onPicked: (index, key) => root.itemPicked(index, key)
                        }

                        Row {
                            id: face

                            anchors.verticalCenter: parent.verticalCenter
                            spacing: root.itemInnerSpacing

                            Text {
                                objectName: "entityGlyph"
                                visible: text !== ""
                                text: place.entry ? place.entry.iconGlyph : ""
                                color: place.entry ? place.entry.iconColor : "transparent"
                                font.family: "Material Design Icons"
                                font.pixelSize: root.itemGlyphSize
                                verticalAlignment: Text.AlignVCenter
                                textFormat: Text.PlainText
                            }

                            Text {
                                objectName: "entityState"
                                visible: text !== ""
                                text: place.entry ? place.entry.stateText : ""
                                width: Math.min(implicitWidth, root.stateMaxWidth)
                                color: place.entry ? place.entry.stateColor : "transparent"
                                font.pixelSize: 12
                                verticalAlignment: Text.AlignVCenter
                                elide: Text.ElideRight
                                maximumLineCount: 1
                                textFormat: Text.PlainText
                            }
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
        anchors.margins: 6
        width: root.markSize
        height: root.markSize
        radius: root.markSize / 2
        color: "#ffcc00"
        visible: root.stale
    }
}
