import QtQuick

// The touch of one drawn item: a badge, a glance cell, a picture-glance icon or an entities row.
// `entry` is the item's map; one whose `index` is -1 takes no touch and has no press area at all.
// A tap reports the index and the `key`, by which the engine knows that the list did not change
// under the finger. A hold and a flick report nothing.
Loader {
    id: root

    property var entry: null
    property bool touch: true  // false for a copy that is not shown
    property bool over: false  // see PressArea.qml

    signal picked(int index, string key)

    objectName: "itemPress"
    active: touch && entry ? entry.index >= 0 : false
    sourceComponent: Component {
        PressArea {
            radius: 4
            over: root.over
            onGesture: (name, seconds) => {
                if (name === "tap") {
                    root.picked(root.entry.index, root.entry.key)
                }
            }
        }
    }
}
