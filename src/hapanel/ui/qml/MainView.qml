import QtQuick

// The main view: a Flickable that flicks vertically only and stops at its bounds, with no pinch
// handler. Each card item sits at its engine rectangle. `cards` is the ViewRoot (one CardProxy
// per card), `reporter` the ViewportReporter that tells the engine the viewport size. Cards are
// created from the fixed registry with Component.createObject and destroyed on every rebuild.
Item {
    id: root

    property QtObject cards: null
    property QtObject reporter: null
    property var items: []
    property real contentBottom: 0
    readonly property real bottomPadding: 8

    objectName: "mainView"

    function clearCards() {
        items.forEach(function(item) {
            item.destroy()
        })
        items = []
        contentBottom = 0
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
        contentHeight: root.contentBottom + root.bottomPadding

        onWidthChanged: root.report()
        onHeightChanged: root.report()
    }

    Component.onCompleted: {
        root.report()
        root.rebuild()
    }
}
