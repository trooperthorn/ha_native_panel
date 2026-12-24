import QtQuick

// A media player: its album art or its icon, its name and state, what plays, the source and sound
// mode, and the controls below. The art is drawn only when the decoder has finished the very
// picture the engine means, so a new song never shows the art of the one before. `card` is a CardProxy. A press on the face is
// reported as a gesture name; the controls are a ControlStrip. All
// text is plain text.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    signal control(int index, string label, real value)

    // A press on this card, for the main view (see PressArea.qml).
    signal pressBegan()
    signal gesture(string name, real seconds)
    signal pressEnded()

    readonly property real textX: 88
    readonly property string slash: "/"
    readonly property bool hasArt: card
        ? card.hasStill && card.stillGeneration === card.engineGeneration : false

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Rectangle {
        objectName: "mediaBadge"
        x: 12
        y: 12
        width: 64
        height: 64
        radius: 8
        color: "#333333"
        clip: true
        visible: iconGlyph.text !== "" || root.hasArt

        Text {
            id: iconGlyph

            objectName: "iconGlyph"
            anchors.fill: parent
            visible: !root.hasArt
            text: root.card ? root.card.iconGlyph : ""
            color: root.card ? root.card.valueColor : "transparent"
            font.family: "Material Design Icons"
            font.pixelSize: 38
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            maximumLineCount: 1
            textFormat: Text.PlainText
        }

        Loader {
            objectName: "artLoader"
            anchors.fill: parent
            active: root.hasArt
            sourceComponent: Component {
                Image {
                    objectName: "stillImage"
                    source: 'image://stills/' + root.card.stillSlot + root.slash + root.card.stillGeneration
                    fillMode: Image.PreserveAspectFit
                    cache: false
                    smooth: true
                    mipmap: true
                }
            }
        }
    }

    Text {
        objectName: "nameText"
        x: root.textX
        y: 12
        width: stateLabel.x - x - 8
        height: 18
        text: root.card ? root.card.name : ""
        color: root.card ? root.card.stateColor : "transparent"
        font.pixelSize: 13
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Text {
        id: stateLabel

        objectName: "stateText"
        x: root.width - width - 20
        y: 10
        width: Math.min(implicitWidth, root.width / 3)
        height: 22
        text: root.card ? root.card.stateText : ""
        color: root.card ? root.card.valueColor : "transparent"
        font.pixelSize: 16
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Text {
        objectName: "titleText"
        x: root.textX
        y: 31
        width: root.width - x - 16
        height: 26
        text: root.card ? root.card.title : ""
        color: root.card ? root.card.nameColor : "transparent"
        font.pixelSize: 20
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Text {
        objectName: "noteText"
        x: root.textX
        y: 58
        width: root.width - x - 16
        height: 18
        text: root.card ? root.card.noteText : ""
        color: root.card ? root.card.stateColor : "transparent"
        font.pixelSize: 14
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Text {
        objectName: "sourceText"
        x: root.textX
        y: 78
        width: root.width - x - 16
        height: 18
        text: root.card ? root.card.sourceText : ""
        color: root.card ? root.card.stateColor : "transparent"
        font.pixelSize: 14
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    ControlStrip {
        id: strip

        x: 12
        y: root.height - height - 12
        width: root.width - 24
        height: implicitHeight
        visible: rows > 0
        controls: root.card ? root.card.controls : []
        onPicked: (index, label, value) => root.control(index, label, value)
    }

    Loader {
        objectName: "feedbackLoader"
        anchors.fill: parent
        // The face only: the controls below have a touch of their own.
        anchors.bottomMargin: strip.visible ? strip.height + 24 : 0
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
