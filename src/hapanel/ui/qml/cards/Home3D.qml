import QtQuick

// The home card: the house of the Homescape plan seen from a fixed camera, and one press area
// per room rectangle and per device mark. This file is the 2D shell. The picture is HomeScene.qml, the only file
// that imports QtQuick3D; it is loaded only when the window draws with OpenGL, so under the
// software backend (the tests) and while the backend is still unknown the card is its
// background, its press areas, its labels and marks and its note. The press areas need no picking: the camera is
// orthographic, so a room rectangle on the floor is the same rectangle turned by `homeYaw`
// about the card's centre and squashed by the sine of `homePitch` (present.home.project in
// the engine is the same sum). A tap on a room is `itemPicked` (see ItemPress.qml); a
// rectangle whose `index` is -1 takes no touch. The note is the engine's fixed words when
// there is no plan. `card` is a CardProxy. Nothing here moves. Every pixel value here is
// UNVERIFIED on the real panel.
Rectangle {
    id: root

    property QtObject card: null
    property bool stale: false  // set by the main view; a small mark while the data is stale
    readonly property real markSize: 8
    readonly property var labels: card ? card.homeLabels : []
    readonly property var marks: card ? card.homeMarks : []
    // For an item whose entry is gone, until the number of items follows.
    readonly property var none: ({
        x: 0, y: 0, size: 0, glyph: "", color: "#000000", active: false, index: -1, key: "",
        name: "", detail: "", lit: false
    })
    readonly property real scale3d: card ? card.homeScale : 0  // pixels per metre

    signal itemPicked(int index, string key)

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false
    color: card ? card.background : "transparent"
    clip: true

    Loader {
        objectName: "sceneLoader"
        anchors.fill: parent
        active: root.visible && GraphicsInfo.api === GraphicsInfo.OpenGL && root.scale3d > 0
        source: "HomeScene.qml"
        onLoaded: item.card = root.card
    }

    Item {
        objectName: "homePlan"
        x: root.width / 2
        y: root.height / 2
        transform: [
            Rotation {
                angle: root.card ? root.card.homeYaw : 0
            },
            Scale {
                yScale: Math.sin((root.card ? root.card.homePitch : 0) * Math.PI / 180)
            }
        ]

        Repeater {
            model: root.card ? root.card.homeRooms : []

            ItemPress {
                x: (modelData.x - root.card.homeX) * root.scale3d
                y: (modelData.z - root.card.homeZ) * root.scale3d
                width: modelData.w * root.scale3d
                height: modelData.d * root.scale3d
                entry: modelData
                onPicked: (index, key) => root.itemPicked(index, key)
            }
        }
    }

    Repeater {
        model: root.labels.length

        Column {
            readonly property var label: root.labels.slice(index, index + 1).pop() || root.none
            objectName: "homeLabel"
            x: root.width / 2 + label.x - width / 2
            y: root.height / 2 + label.y - height / 2

            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                spacing: 4

                Rectangle {
                    objectName: "homeLit"
                    anchors.verticalCenter: parent.verticalCenter
                    visible: label.lit
                    width: 8
                    height: 8
                    radius: 4
                    color: "#ffc107"
                    border.color: "#80000000"
                    border.width: 1
                }

                Text {
                    objectName: "homeLabelName"
                    text: label.name
                    color: "#ffffff"
                    style: Text.Outline
                    styleColor: "#b0000000"
                    font.pixelSize: 13
                    font.weight: Font.Medium
                    textFormat: Text.PlainText
                }
            }

            Text {
                objectName: "homeLabelDetail"
                anchors.horizontalCenter: parent.horizontalCenter
                visible: text !== ""
                text: label.detail
                color: "#ffffff"
                style: Text.Outline
                styleColor: "#b0000000"
                font.pixelSize: 12
                textFormat: Text.PlainText
            }
        }
    }

    Repeater {
        model: root.marks.length

        ItemPress {
            readonly property var mark: root.marks.slice(index, index + 1).pop() || root.none
            objectName: "homeMark"
            x: root.width / 2 + mark.x - mark.size / 2
            y: root.height / 2 + mark.y - mark.size / 2
            width: mark.size
            height: mark.size
            entry: mark
            over: true  // a room
            onPicked: (index, key) => root.itemPicked(index, key)

            Rectangle {
                anchors.centerIn: parent
                z: -1
                width: Math.min(parent.width, 34)
                height: width
                radius: width / 2
                color: mark.active ? "#e6202020" : "#a0202020"
                border.width: 1
                border.color: mark.active ? mark.color : "#40ffffff"

                Text {
                    objectName: "homeMarkGlyph"
                    anchors.centerIn: parent
                    text: mark.glyph
                    color: mark.color
                    font.family: "Material Design Icons"
                    font.pixelSize: parent.width * 0.62
                    textFormat: Text.PlainText
                }
            }
        }
    }

    Text {
        objectName: "homeNote"
        anchors.fill: parent
        visible: text !== ""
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
