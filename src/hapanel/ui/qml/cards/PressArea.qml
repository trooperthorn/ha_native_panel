import QtQuick

// The touch area of a card and its press feedback. It names a gesture and nothing else: `tap`,
// `hold`, or `icon_tap` and `icon_hold` when the press began left of `iconRight`. A hold is
// reported on release with its length, so the engine can ignore a stuck contact; a press that
// becomes a flick reports nothing. `began` and `ended` bracket every press. An
// area that lies `over` others keeps its press from them.
Rectangle {
    id: root

    property real iconRight: 0
    property bool over: false
    property bool onIcon: false
    property bool held: false
    property bool dropped: false
    property bool open: false
    property string word: ""
    property real startedAt: 0

    signal began()
    signal gesture(string name, real seconds)
    signal ended()

    function finish() {
        if (!open) {
            return
        }
        open = false
        var found = dropped ? "" : (word !== "" ? word : (held ? "hold" : ""))
        if (found !== "") {
            gesture(onIcon ? "icon_" + found : found, (Date.now() - startedAt) / 1000)
        }
        ended()
    }

    objectName: "pressOverlay"
    color: "white"
    opacity: press.pressed ? 0.15 : 0

    TapHandler {
        id: press

        objectName: "pressHandler"
        gesturePolicy: root.over ? TapHandler.ReleaseWithinBounds : TapHandler.DragThreshold
        onPressedChanged: {
            if (pressed) {
                root.finish()
                root.onIcon = point.position.x < root.iconRight
                root.held = false
                root.dropped = false
                root.word = ""
                root.startedAt = Date.now()
                root.open = true
                root.began()
            } else {
                // Deferred: the tap or the cancel of this press may still be on its way.
                Qt.callLater(root.finish)
            }
        }
        onTapped: root.word = "tap"
        onLongPressed: root.held = true
        onCanceled: root.dropped = true
    }

    Component.onDestruction: {
        if (open) {
            open = false
            ended()
        }
    }
}
