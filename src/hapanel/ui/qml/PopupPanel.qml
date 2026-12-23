import QtQuick

// The surface above the main view: a pop-up, or another view at full size. `port` is the
// PopupPort. The cards are a second MainView over the pop-up's own ViewRoot. A tap outside the
// panel closes it, as the Close key does.
Item {
    id: root

    property QtObject port: null
    property bool dataStale: false
    property string reconnectText: ""
    property bool lit: true
    readonly property real displayScale: port ? port.reporter.displayScale : 1

    objectName: "popupPanel"

    Rectangle {
        id: scrim

        objectName: "popupScrim"
        anchors.fill: parent
        color: "#b0000000"

        TapHandler {
            onTapped: (eventPoint) => {
                if (!panel.contains(panel.mapFromItem(scrim, eventPoint.position))) {
                    root.port.close()
                }
            }
        }
    }

    Rectangle {
        id: panel

        objectName: "popupBox"
        anchors.centerIn: parent
        width: root.port && root.port.wide
            ? parent.width : Math.min(parent.width - 32, 560 * root.displayScale)
        height: root.port && root.port.wide
            ? parent.height
            : Math.min(parent.height - 32, bar.height + Math.max(
                160, (cardsView.contentBottom + cardsView.bottomPadding) * root.displayScale))
        radius: root.port && root.port.wide ? 0 : 12
        clip: true
        color: "#111111"

        Item {
            id: bar

            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: parent.top
            height: 88

            Text {
                objectName: "popupTitle"
                anchors.left: parent.left
                anchors.leftMargin: 24
                anchors.right: closeKey.left
                anchors.rightMargin: 16
                anchors.verticalCenter: parent.verticalCenter
                text: root.port ? root.port.title : ""
                color: "white"
                font.pixelSize: 26
                elide: Text.ElideRight
                maximumLineCount: 1
                textFormat: Text.PlainText
            }

            Text {
                objectName: "liveFailed"
                anchors.left: parent.left
                anchors.leftMargin: 24
                anchors.bottom: parent.bottom
                anchors.bottomMargin: 4
                visible: root.port ? root.port.liveFailed : false
                text: "Live video unavailable"
                color: "#ffcc00"
                font.pixelSize: 14
                textFormat: Text.PlainText
            }

            DialogKey {
                id: closeKey

                objectName: "popupClose"
                anchors.right: parent.right
                anchors.rightMargin: 12
                anchors.verticalCenter: parent.verticalCenter
                visible: root.port ? root.port.dismissable : false
                label: "Close"
                onPicked: root.port.close()
            }
        }

        MainView {
            id: cardsView

            anchors.left: parent.left
            anchors.right: parent.right
            anchors.top: bar.bottom
            anchors.bottom: parent.bottom
            cards: root.port ? root.port.cards : null
            reporter: root.port ? root.port.reporter : null
            actions: root.port ? root.port.gestures : null
            dataStale: root.dataStale
            reconnectText: root.reconnectText
            lit: root.lit
        }
    }
}
