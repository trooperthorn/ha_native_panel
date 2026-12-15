import QtQuick

// The main view: a Flickable that flicks vertically only and stops at its bounds, with no pinch
// handler. Each card item sits at its engine rectangle. `cards` is the ViewRoot (one CardProxy
// per card), `reporter` the ViewportReporter that tells the engine the viewport size. Cards are
// created from the fixed registry with Component.createObject and destroyed on every rebuild.
// `reconnectText` is the fixed status line ("reconnecting since HH:MM", empty when not drawn) and
// `dataStale` marks every card: the values stay on screen while the socket is down.
Item {
    id: root

    property QtObject cards: null
    property QtObject reporter: null
    property string reconnectText: ""
    property bool dataStale: false
    property var items: []
    property real contentBottom: 0
    readonly property real bottomPadding: 8
    // [display] scale, from the reporter (1.0 without one). The card layer is scaled by it, so
    // the engine's logical rectangles are drawn at physical size.
    readonly property real displayScale: reporter ? reporter.displayScale : 1.0

    objectName: "mainView"

    function clearCards() {
        items.forEach(function(item) {
            item.destroy()
        })
        items = []
        contentBottom = 0
    }

    onDataStaleChanged: {
        items.forEach(function(item) {
            item.stale = dataStale
        })
    }

    function updateBottom() {
        var low = 0
        items.forEach(function(item) {
            if (item.visible) {
                low = Math.max(low, item.y + item.height)
            }
        })
        contentBottom = low
    }

    function rebuild() {
        clearCards()
        if (!cards || !registry.item) {
            return
        }
        var made = []
        cards.paths.forEach(function(path) {
            var proxy = cards.proxy(path)
            if (!proxy) {
                return
            }
            var item = registry.item.component(proxy.cardType).createObject(
                flick.contentItem, {"card": proxy})
            if (!item) {
                return
            }
            item.stale = root.dataStale
            item.yChanged.connect(updateBottom)
            item.heightChanged.connect(updateBottom)
            item.visibleChanged.connect(updateBottom)
            made = made.concat([item])
        })
        items = made
        updateBottom()
    }

    function report() {
        if (reporter) {
            reporter.report(flick.width, flick.height)
        }
    }

    Loader {
        id: registry

        objectName: "cardRegistry"
        source: "cards/CardRegistry.qml"

        onLoaded: root.rebuild()
    }

    Connections {
        target: root.cards

        function onRebuilt() {
            root.rebuild()
        }

        function onCleared() {
            root.clearCards()
        }
    }

    Flickable {
        id: flick

        objectName: "mainFlick"
        anchors.fill: parent
        clip: true
        flickableDirection: Flickable.VerticalFlick
        boundsBehavior: Flickable.StopAtBounds
        contentWidth: width
        contentHeight: (root.contentBottom + root.bottomPadding) * root.displayScale

        // Cards sit at logical rectangles; the width and height reported below stay physical.
        contentItem.transform: Scale {
            origin.x: 0
            origin.y: 0
            xScale: root.displayScale
            yScale: root.displayScale
        }

        onWidthChanged: root.report()
        onHeightChanged: root.report()
    }

    Text {
        objectName: "reconnectLine"
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.margins: 6
        visible: root.reconnectText !== ""
        text: root.reconnectText
        color: "#ffcc00"
        font.pixelSize: 14
        textFormat: Text.PlainText
        z: 10
    }

    Component.onCompleted: {
        root.report()
        root.rebuild()
    }
}
