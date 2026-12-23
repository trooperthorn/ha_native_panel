import QtQuick

// The weatherwise card: the optional title, the radar picture of the card's camera (from the
// `stills` image provider, as in PictureEntity.qml) or, without one, a fixed message,
// the label of the forecast kind, a row of forecast slots (time, condition glyph, temperature, low,
// chance of precipitation) and a fixed note line. The engine builds every text, and the strip comes
// only with a metro view. Every Text is Text.PlainText and one line, and all but the icon glyph are
// elided: Home Assistant text never meets a markup parser. The card is inert (no touch handler).
// `card` is a CardProxy; `forecastSlots` is a list of plain maps. Every pixel
// value here is UNVERIFIED against a browser dump (M3.13).
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    // Pixel values the design does not give (UNVERIFIED).
    readonly property real padding: 16
    readonly property real frameWidth: 1
    readonly property real frameRadius: 8
    readonly property real titleHeight: 24
    readonly property real titleFontSize: 16
    readonly property real messageHeight: 20
    readonly property real messageFontSize: 14
    readonly property real labelHeight: 18
    readonly property real labelFontSize: 12
    readonly property real timeHeight: 18
    readonly property real glyphHeight: 32
    readonly property real glyphFontSize: 24
    readonly property real tempHeight: 20
    readonly property real tempFontSize: 14
    readonly property real detailHeight: 16
    readonly property real detailFontSize: 12
    readonly property real noteHeight: 18
    readonly property real markSize: 6
    readonly property real markMargin: 2
    readonly property color markColor: "#ffcc00"
    readonly property string slash: "/"
    readonly property bool hasSlot: card ? card.stillSlot >= 0 : false
    readonly property bool hasImage: hasSlot && card.stillGeneration > 0
    // The picture takes what the texts leave.
    readonly property real textHeight: (titleText.visible ? titleHeight : 0)
        + (messageText.visible ? messageHeight : 0) + (labelText.visible ? labelHeight : 0)
        + stripArea.height + (noteLine.visible ? noteHeight : 0)
    readonly property var slots: card ? card.forecastSlots : []
    readonly property real slotWidth: slots.length > 0 ? stripArea.width / slots.length : 0
    readonly property real stripHeight: timeHeight + glyphHeight + tempHeight + 2 * detailHeight

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Rectangle {
        objectName: "radarBody"
        x: root.markMargin
        y: root.markMargin
        width: parent.width - 2 * root.markMargin
        height: parent.height - 2 * root.markMargin
        color: "transparent"
        radius: root.frameRadius
        border.width: root.frameWidth
        border.color: root.card ? root.card.stateColor : "transparent"

        Column {
            id: body

            x: root.padding
            y: root.padding / 2
            width: Math.max(0, parent.width - 2 * root.padding)

            Text {
                id: titleText

                objectName: "radarTitle"
                width: parent.width
                height: root.titleHeight
                visible: text !== ""
                text: root.card ? root.card.title : ""
                color: root.card ? root.card.nameColor : "transparent"
                font.pixelSize: root.titleFontSize
                font.bold: true
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }

            Text {
                id: messageText

                objectName: "radarMessage"
                width: parent.width
                height: root.messageHeight
                visible: text !== ""
                text: root.card ? root.card.radarMessage : ""
                color: root.card ? root.card.stateColor : "transparent"
                font.pixelSize: root.messageFontSize
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }

            Loader {
                objectName: "radarLoader"
                width: parent.width
                height: root.hasImage ? Math.max(0, root.height - 2 * root.markMargin - root.padding - root.textHeight) : 0
                active: root.hasImage
                sourceComponent: Component {
                    Image {
                        objectName: "radarImage"
                        source: 'image://stills/' + root.card.stillSlot + root.slash + root.card.stillGeneration
                        fillMode: Image.PreserveAspectCrop
                        cache: false
                        smooth: true
                        clip: true
                    }
                }
            }

            Text {
                id: labelText

                objectName: "stripLabel"
                width: parent.width
                height: root.labelHeight
                visible: text !== ""
                text: root.card ? root.card.stripLabel : ""
                color: root.card ? root.card.stateColor : "transparent"
                font.pixelSize: root.labelFontSize
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }

            Item {
                id: stripArea

                objectName: "forecastStrip"
                width: parent.width
                height: root.slots.length > 0 ? root.stripHeight : 0
                visible: root.slots.length > 0

                Repeater {
                    model: root.slots

                    Item {
                        id: slotItem

                        property var slot: modelData

                        objectName: "forecastSlot"
                        x: index * root.slotWidth
                        width: root.slotWidth
                        height: root.stripHeight

                        Text {
                            objectName: "slotTime"
                            width: parent.width
                            height: root.timeHeight
                            text: slotItem.slot.time
                            color: root.card ? root.card.stateColor : "transparent"
                            font.pixelSize: root.detailFontSize
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }

                        Text {
                            objectName: "slotGlyph"
                            y: root.timeHeight
                            width: parent.width
                            height: root.glyphHeight
                            text: slotItem.slot.glyph
                            color: root.card ? root.card.iconColor : "transparent"
                            font.family: "Material Design Icons"
                            font.pixelSize: root.glyphFontSize
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }

                        Text {
                            objectName: "slotTemperature"
                            y: root.timeHeight + root.glyphHeight
                            width: parent.width
                            height: root.tempHeight
                            text: slotItem.slot.temperature
                            color: root.card ? root.card.nameColor : "transparent"
                            font.pixelSize: root.tempFontSize
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }

                        Text {
                            objectName: "slotLow"
                            y: root.timeHeight + root.glyphHeight + root.tempHeight
                            width: parent.width
                            height: root.detailHeight
                            text: slotItem.slot.low
                            color: root.card ? root.card.stateColor : "transparent"
                            font.pixelSize: root.detailFontSize
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }

                        Text {
                            objectName: "slotPrecipitation"
                            y: root.timeHeight + root.glyphHeight + root.tempHeight + root.detailHeight
                            width: parent.width
                            height: root.detailHeight
                            text: slotItem.slot.precipitation
                            color: root.card ? root.card.stateColor : "transparent"
                            font.pixelSize: root.detailFontSize
                            horizontalAlignment: Text.AlignHCenter
                            verticalAlignment: Text.AlignVCenter
                            elide: Text.ElideRight
                            maximumLineCount: 1
                            textFormat: Text.PlainText
                        }
                    }
                }
            }

            Text {
                id: noteLine

                objectName: "noteText"
                width: parent.width
                height: root.noteHeight
                visible: text !== ""
                text: root.card ? root.card.noteText : ""
                color: root.card ? root.card.stateColor : "transparent"
                font.pixelSize: root.labelFontSize
                verticalAlignment: Text.AlignVCenter
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }
        }
    }

    Rectangle {
        objectName: "staleMark"
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.margins: root.markMargin
        width: root.markSize
        height: root.markSize
        radius: root.markSize / 2
        color: root.markColor
        visible: root.stale
    }
}
