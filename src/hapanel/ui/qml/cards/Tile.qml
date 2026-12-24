import QtQuick

// A tile: icon area, name and state text on the card-mod background, features as controls.
// `card` is a CardProxy. All text is plain text. A press is reported as a
// gesture name for the main view to send; with interactive false the touch area does not exist.
Rectangle {
    id: root

    property QtObject card: null

    // A press on this card, for the main view (see PressArea.qml).
    signal pressBegan()
    signal gesture(string name, real seconds)
    signal pressEnded()
    signal control(int index, string label, real value)
    // True while the connection is down and the values shown are the last ones received.
    property bool stale: false
    // A person's photo, once the decoder has it.
    readonly property bool hasPhoto: card ? card.hasStill && card.stillGeneration > 0 : false
    readonly property real iconSize: hasPhoto && stacked ? 48 : 32
    readonly property string slash: "/"
    readonly property bool hasBar: card ? card.barLevel >= 0 : false
    readonly property bool compact: height < 100 && !stacked  // one row: a feature beside the name
    readonly property bool barBeside: hasBar && !stacked && (compact || card.barInline)
    readonly property bool inlineFeature: barBeside || (compact && strip.rows > 0)
    readonly property bool stacked: card ? card.isVertical : false  // the icon above the name

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"

    Rectangle {
        id: iconArea

        objectName: "iconArea"
        x: root.stacked ? (root.width - width) / 2 : 8
        y: 8
        width: root.iconSize
        height: root.iconSize
        // The coloured square stays as the fallback for an icon name with no glyph.
        color: card ? card.iconColor : "transparent"
        visible: iconGlyph.text === "" && !root.hasPhoto
    }

    // The glyph fills the icon area; the square above hides while there is one.
    Text {
        id: iconGlyph

        objectName: "iconGlyph"
        x: iconArea.x
        y: iconArea.y
        width: iconArea.width
        height: iconArea.height
        visible: text !== "" && !root.hasPhoto
        text: root.card ? root.card.iconGlyph : ""
        color: root.card ? root.card.iconColor : "transparent"
        font.family: "Material Design Icons"
        font.pixelSize: 28
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        textFormat: Text.PlainText
    }

    Loader {
        objectName: "photoLoader"
        x: iconArea.x
        y: iconArea.y
        width: iconArea.width
        height: iconArea.height
        active: root.hasPhoto
        sourceComponent: Component {
            Item {
                id: photo

                clip: true

                Image {
                    objectName: "stillImage"
                    anchors.fill: parent
                    source: 'image://stills/' + root.card.stillSlot + root.slash + root.card.stillGeneration
                    fillMode: Image.PreserveAspectCrop
                    cache: false
                    smooth: true
                    mipmap: true
                }

                // A ring in the card's colour covers the corners, so the photo is round. On a
                // translucent card colour the corners show through.
                Rectangle {
                    objectName: "photoRing"
                    anchors.centerIn: parent
                    width: photo.width * 1.5
                    height: width
                    radius: width / 2
                    color: "transparent"
                    border.width: photo.width / 4
                    border.color: root.color
                }
            }
        }
    }

    Column {
        x: root.stacked ? 8 : 48
        y: iconArea.y + (root.stacked ? iconArea.height + 6 : Math.max(-6, (iconArea.height - height) / 2))
        width: (root.inlineFeature ? root.width / 2 : root.width) - x - 8
        spacing: stateLine.lineCount > 1 ? 0 : 2

        Text {
            objectName: "nameText"
            width: parent.width
            text: root.card ? root.card.name : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: 14
            horizontalAlignment: root.stacked ? Text.AlignHCenter : Text.AlignLeft
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            id: stateLine

            objectName: "stateText"
            width: parent.width
            text: root.card ? root.card.stateText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: 12
            horizontalAlignment: root.stacked ? Text.AlignHCenter : Text.AlignLeft
            elide: Text.ElideRight
            // A text too long for one line takes a second; three lines do not fit a tile.
            wrapMode: Text.WordWrap
            maximumLineCount: root.stacked ? 1 : 2
            textFormat: Text.PlainText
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

    // The bar gauge: a track filled up to the value. It takes no touch of its own.
    Rectangle {
        objectName: "barTrack"
        visible: root.hasBar
        x: root.barBeside ? root.width / 2 : 12
        y: root.barBeside ? 7 : root.height - height - 12
        width: root.width - x - 12
        height: strip.rowHeight
        radius: 6
        color: "transparent"
        clip: true

        Rectangle {
            width: parent.width
            height: parent.height
            radius: 6
            opacity: 0.2
            color: root.card && root.card.barColor !== "" ? root.card.barColor : "transparent"
        }

        Rectangle {
            objectName: "barFill"
            width: root.card ? parent.width * Math.max(0, root.card.barLevel) : 0
            height: parent.height
            radius: 6
            color: root.card && root.card.barColor !== "" ? root.card.barColor : "transparent"
        }
    }

    // The tile's features. An inline feature sits beside the name, else each row is below it.
    ControlStrip {
        id: strip

        readonly property bool inline: root.compact
        readonly property real barRoom: root.hasBar && !root.barBeside ? rowHeight + rowGap : 0

        x: inline ? root.width / 2 : 12
        y: inline ? 7 : root.height - height - 12 - barRoom
        width: root.width - x - 12
        height: implicitHeight
        maxRows: inline ? (root.hasBar ? 0 : 1) : Math.floor((root.height - barRoom - (root.stacked ? 90 : 56)) / (rowHeight + rowGap))
        visible: rows > 0
        controls: root.card ? root.card.controls : []
        onPicked: (index, label, value) => root.control(index, label, value)
    }

    Loader {
        objectName: "feedbackLoader"
        // Beside or above the controls: a tap on a control is not a tap on the tile.
        anchors.fill: parent
        anchors.rightMargin: strip.visible && strip.inline ? root.width - strip.x : 0
        anchors.bottomMargin: strip.visible && !strip.inline ? strip.height + strip.barRoom + 12 : 0
        active: root.card ? root.card.interactive : false
        sourceComponent: Component {
            PressArea {
                iconRight: iconGlyph.x + iconGlyph.width
                onBegan: root.pressBegan()
                onGesture: (name, seconds) => root.gesture(name, seconds)
                onEnded: root.pressEnded()
            }
        }
    }
}
