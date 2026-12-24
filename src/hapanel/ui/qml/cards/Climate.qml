import QtQuick
import QtQuick.Shapes

// A thermostat or a humidifier: the name, a dial and the controls below it. `card` is a
// CardProxy. The engine gives the arcs (`roseSegments`: the track, then the coloured parts) and
// the discs (`skyDiscs`: the measured value, then the set points) in card pixels. A press on
// the dial is reported as a gesture name; the controls are a ControlStrip. All text is plain text.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    signal control(int index, string label, real value)

    // A press on this card, for the main view (see PressArea.qml).
    signal pressBegan()
    signal gesture(string name, real seconds)
    signal pressEnded()

    readonly property real dialRadius: card ? card.roseRadius : 0
    readonly property real centerX: card ? card.roseCx : 0
    readonly property real centerY: card ? card.roseCy : 0
    // The widest text that fits between the arcs.
    readonly property real textWidth: Math.max(0, 2 * dialRadius - 40)

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Text {
        objectName: "nameText"
        x: 16
        y: 8
        width: parent.width - 32
        height: 28
        text: root.card ? root.card.name : ""
        color: root.card ? root.card.nameColor : "transparent"
        font.pixelSize: 16
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Repeater {
        model: root.card ? root.card.roseSegments : []

        Shape {
            objectName: "dialArc"
            anchors.fill: parent

            ShapePath {
                strokeColor: modelData.color
                strokeWidth: modelData.width
                fillColor: "transparent"
                capStyle: ShapePath.RoundCap

                PathAngleArc {
                    centerX: modelData.cx
                    centerY: modelData.cy
                    radiusX: modelData.radius
                    radiusY: modelData.radius
                    startAngle: modelData.start
                    sweepAngle: modelData.sweep
                }
            }
        }
    }

    Repeater {
        model: root.card ? root.card.skyDiscs : []

        Rectangle {
            objectName: "dialDisc"
            x: modelData.x - modelData.radius
            y: modelData.y - modelData.radius
            width: 2 * modelData.radius
            height: 2 * modelData.radius
            radius: modelData.radius
            color: modelData.color
            border.color: modelData.border
            border.width: 2
        }
    }

    Text {
        objectName: "stateText"
        x: root.centerX - width / 2
        y: root.centerY - 58
        width: root.textWidth
        height: 22
        text: root.card ? root.card.stateText : ""
        color: root.card ? root.card.valueColor : "transparent"
        font.pixelSize: 16
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Text {
        objectName: "valueText"
        x: root.centerX - width / 2
        y: root.centerY - 32
        width: root.textWidth
        height: 56
        text: root.card ? root.card.valueText : ""
        color: root.card ? root.card.nameColor : "transparent"
        font.pixelSize: 50
        fontSizeMode: Text.HorizontalFit  // a range is wider than one number
        minimumPixelSize: 20
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Text {
        objectName: "noteText"
        x: root.centerX - width / 2
        y: root.centerY + 28
        width: root.textWidth
        height: 22
        text: root.card ? root.card.noteText : ""
        color: root.card ? root.card.stateColor : "transparent"
        font.pixelSize: 15
        horizontalAlignment: Text.AlignHCenter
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
