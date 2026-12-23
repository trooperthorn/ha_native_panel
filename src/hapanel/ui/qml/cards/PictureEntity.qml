import QtQuick

// A picture-entity card of a camera: the latest decoded still scaled to cover the card, an age
// marker once the still is old, and the name and state on a dim strip along the bottom. Before the
// first decoded still the card shows the camera icon (a plain text glyph) on its background.
// `card` is a CardProxy. The image comes only from the `stills` image provider, by the card's slot
// and the generation the decoder has finished (`stillGeneration`, 0 until the first one), so its
// source never names a host or a file; the Loader makes the Image only once there is one, which
// keeps the provider from being asked for an id it does not hold yet. All text is plain text. The
// card reports a gesture; the engine then shows the camera alone. In a pop-up the live picture is
// put into `liveSlot` from Python (`ui/video.py`). Pixel sizes the design does not give are
// UNVERIFIED.
Rectangle {
    id: root

    property QtObject card: null

    // A press on this card, for the main view (see PressArea.qml).
    signal pressBegan()
    signal gesture(string name, real seconds)
    signal pressEnded()
    // True while the connection is down and the values shown are the last ones received.
    property bool stale: false
    // The separator of the image id, kept as a property so the source stays a plain concatenation.
    readonly property string slash: "/"
    readonly property real sidePadding: 8
    readonly property real stripHeight: 28
    readonly property real glyphSize: 40
    readonly property real markSize: 8
    readonly property color stripColor: "#99000000"
    readonly property bool hasImage: card ? card.stillGeneration > 0 : false

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Item {
        id: pictureBody

        objectName: "pictureBody"
        anchors.fill: parent
    }

    Text {
        objectName: "cameraGlyph"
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
                fillMode: Image.PreserveAspectCrop
                cache: false
                smooth: true
            }
        }
    }

    Item {
        objectName: "liveSlot"
        anchors.fill: parent
    }

    Rectangle {
        objectName: "infoStrip"
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        height: root.stripHeight
        color: root.stripColor
        visible: nameText.visible || stateText.visible || ageText.visible

        Text {
            id: nameText

            objectName: "nameText"
            anchors.left: parent.left
            anchors.leftMargin: root.sidePadding
            anchors.verticalCenter: parent.verticalCenter
            width: Math.max(0, parent.width / 2 - root.sidePadding)
            visible: root.card ? root.card.showName && text !== "" : false
            text: root.card ? root.card.name : ""
            color: root.card ? root.card.nameColor : "transparent"
            font.pixelSize: 14
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            id: stateText

            objectName: "stateText"
            anchors.right: parent.right
            anchors.rightMargin: root.sidePadding
            anchors.verticalCenter: parent.verticalCenter
            width: Math.max(0, parent.width / 3 - root.sidePadding)
            horizontalAlignment: Text.AlignRight
            visible: root.card ? root.card.showState && text !== "" : false
            text: root.card ? root.card.stateText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: 12
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Text {
            id: ageText

            objectName: "ageText"
            anchors.right: stateText.visible ? stateText.left : parent.right
            anchors.rightMargin: root.sidePadding
            anchors.verticalCenter: parent.verticalCenter
            visible: text !== ""
            text: root.card ? root.card.ageText : ""
            color: root.card ? root.card.stateColor : "transparent"
            font.pixelSize: 12
            elide: Text.ElideRight
            maximumLineCount: 1
            textFormat: Text.PlainText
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

    Loader {
        objectName: "feedbackLoader"
        anchors.fill: parent
        active: root.card ? root.card.interactive : false
        sourceComponent: Component {
            PressArea {
                iconRight: 0
                onBegan: root.pressBegan()
                onGesture: (name, seconds) => root.gesture(name, seconds)
                onEnded: root.pressEnded()
            }
        }
    }
}
