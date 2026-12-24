import QtQuick

// The main view: a Flickable that flicks vertically only and stops at its bounds, with no pinch
// handler. Each card item sits at its engine rectangle. `cards` is the ViewRoot (one CardProxy
// per card), `reporter` the ViewportReporter that tells the engine the viewport size. Cards are
// created from the fixed registry with Component.createObject and destroyed on every rebuild. A
// card whose tree parent is a container is created inside that container's `body`, so it keeps the
// absolute rectangle the engine sent; when the engine replaces a subtree (`subtreeChanged`) only
// the removed cards are destroyed and the added ones created. `entries` holds one {path, item}
// pair per card, parents before their children.
// `reconnectText` is the fixed status line ("reconnecting since HH:MM", empty when not drawn) and
// The Flickable also tells the reporter the visible window (contentY, height) when a movement
// ends and when its size changes.
// `dataStale` marks every card: the values stay on screen while the socket is down.
Item {
    id: root

    property QtObject cards: null
    property QtObject reporter: null
    // The ActionPort: takes a card path with a gesture, a control or an item, never a service.
    property QtObject actions: null
    // The card under the first finger; a second finger on another card is not listened to.
    property string pressPath: ""
    property string reconnectText: ""
    property var notices: []  // fixed lines below it: the token's end, a failed import
    property bool dataStale: false
    property bool lit: true  // false while the panel is dark: nothing moves then
    property var entries: []
    property bool completed: false
    property real contentBottom: 0
    readonly property real bottomPadding: 8
    // [display] scale, from the reporter (1.0 without one). The card layer is scaled by it, so
    // the engine's logical rectangles are drawn at physical size.
    readonly property real displayScale: reporter ? reporter.displayScale : 1.0

    objectName: "mainView"

    function clearCards() {
        entries.forEach(function(entry) {
            entry.item.destroy()
        })
        entries = []
        pressPath = ""
        contentBottom = 0
    }

    onDataStaleChanged: {
        entries.forEach(function(entry) {
            entry.item.stale = dataStale
        })
    }

    onLitChanged: updateMotion()

    // A card with something that moves (it has `moving`) does so only while it can be seen: an
    // animation behind a dark screen or below the fold would draw frames all night.
    function updateMotion() {
        var top = flick.contentY / displayScale
        var bottom = top + flick.height / displayScale
        entries.forEach(function(entry) {
            if (entry.item.moving !== undefined) {
                var rect = entry.item.card.rect
                entry.item.moving = lit && rect.y < bottom && rect.y + rect.height > top
            }
        })
    }

    function updateBottom() {
        var low = 0
        entries.forEach(function(entry) {
            if (entry.item.visible) {
                low = Math.max(low, entry.item.y + entry.item.height)
            }
        })
        contentBottom = low
        updateMotion()
    }

    // The item a card is created in: the `body` of its container when its tree parent is one of
    // `made`, else the card layer.
    function holderOf(made, path) {
        var parentPath = cards.parentOf(path)
        var holder = flick.contentItem
        made.forEach(function(entry) {
            if (entry.path === parentPath && entry.item.body) {
                holder = entry.item.body
            }
        })
        return holder
    }

    function makeEntry(made, path) {
        var proxy = cards.proxy(path)
        if (!proxy) {
            return null
        }
        var item = registry.item.component(proxy.cardType).createObject(
            holderOf(made, path), {"card": proxy})
        if (!item) {
            return null
        }
        item.stale = root.dataStale
        if (item.heightMeasured) {
            item.heightMeasured.connect(root.reportHeight)
            // What it measured while it was being created went out before the connection.
            root.reportHeight(path, item.width, item.wanted)
        }
        if (item.gesture) {
            item.pressBegan.connect(function() {
                if (root.pressPath === "") {
                    root.pressPath = path
                }
            })
            item.gesture.connect(function(name, seconds) {
                if (root.pressPath === path && root.actions) {
                    root.actions.cardGesture(path, name, seconds)
                }
            })
            item.pressEnded.connect(function() {
                if (root.pressPath === path) {
                    root.pressPath = ""
                }
            })
        }
        if (item.control) {
            item.control.connect(function(index, label, value) {
                if (root.actions) {
                    root.actions.cardControl(path, index, label, value)
                }
            })
        }
        if (item.itemPicked) {
            item.itemPicked.connect(function(index, name) {
                if (root.actions) {
                    root.actions.cardItem(path, index, name)
                }
            })
        }
        item.yChanged.connect(updateBottom)
        item.heightChanged.connect(updateBottom)
        item.visibleChanged.connect(updateBottom)
        return {"path": path, "item": item}
    }

    // A card's measured height, on its way to the engine (the reporter gates it).
    function reportHeight(path, width, height) {
        if (reporter) {
            reporter.reportHeight(path, width, height)
        }
    }

    function rebuild() {
        clearCards()
        if (reporter) {
            reporter.resetHeights()
        }
        if (!cards || !registry.item) {
            return
        }
        var made = []
        cards.paths.forEach(function(path) {
            var entry = makeEntry(made, path)
            if (entry) {
                made = made.concat([entry])
            }
        })
        entries = made
        updateBottom()
    }

    // The engine replaced the cards below a container: destroy the removed ones, create the added
    // ones (parents first). Every other card keeps its item.
    function replaceSubtree(removed, added) {
        if (!cards || !registry.item) {
            return
        }
        var kept = []
        entries.forEach(function(entry) {
            if (removed.indexOf(entry.path) >= 0) {
                if (root.pressPath === entry.path) {
                    root.pressPath = ""
                }
                entry.item.destroy()
            } else {
                kept = kept.concat([entry])
            }
        })
        added.forEach(function(path) {
            var entry = makeEntry(kept, path)
            if (entry) {
                kept = kept.concat([entry])
            }
        })
        entries = kept
        updateBottom()
    }

    function report() {
        updateMotion()
        if (reporter) {
            reporter.report(flick.width, flick.height)
            reporter.reportScroll(flick.contentY, flick.height)
        }
    }

    // The visible part of the scroll area, for the stills poller; the reporter gates it to a
    // change of a pixel or more.
    function reportScroll() {
        updateMotion()
        if (reporter) {
            reporter.reportScroll(flick.contentY, flick.height)
        }
    }

    Loader {
        id: registry

        objectName: "cardRegistry"
        source: "cards/CardRegistry.qml"

        // Build once: here when the registry loads after the view completed, else on completion.
        onLoaded: if (root.completed) root.rebuild()
    }

    Connections {
        target: root.cards

        function onRebuilt() {
            root.rebuild()
        }

        function onCleared() {
            root.clearCards()
        }

        function onSubtreeChanged(rootPath, removed, added) {
            root.replaceSubtree(removed, added)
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
        onMovementEnded: root.reportScroll()
    }

    // The status lines, on a dark ground so that they can be read over a card.
    Rectangle {
        objectName: "statusBox"
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.margins: 4
        width: statusLines.width + 16
        height: statusLines.height + 8
        radius: 6
        color: "#e6202020"
        visible: root.reconnectText !== "" || root.notices.length > 0
        z: 10

        Column {
            id: statusLines

            x: 8
            y: 4
            spacing: 2

            Text {
                objectName: "reconnectLine"
                visible: root.reconnectText !== ""
                text: root.reconnectText
                color: "#ffcc00"
                font.pixelSize: 14
                textFormat: Text.PlainText
            }

            Repeater {
                model: root.notices

                Text {
                    objectName: "noticeText"
                    text: modelData
                    color: "#ffcc00"
                    font.pixelSize: 14
                    textFormat: Text.PlainText
                }
            }
        }
    }

    Component.onCompleted: {
        root.completed = true
        root.report()
        root.rebuild()
    }
}
