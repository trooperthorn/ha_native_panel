import QtQuick

// A digit keypad for the panel PIN and the alarm code. The digits stay in this item, are shown as
// dots only, and are cleared as soon as they are handed on. `entered` carries them once.
Column {
    id: root

    property int fewest: 4
    property int most: 12
    property string digits: ""
    readonly property bool dark: power.dark

    // Half a code must not wait for the next person.
    onDarkChanged: digits = ""

    signal entered(string code)

    function press(key) {
        if (key === "Clear") {
            digits = ""
        } else if (key === "OK") {
            if (digits.length >= fewest) {
                var code = digits
                digits = ""
                entered(code)
            }
        } else if (digits.length < most) {
            digits = digits + key
        }
    }

    objectName: "keypad"
    spacing: 12

    Row {
        objectName: "dots"
        anchors.horizontalCenter: parent.horizontalCenter
        height: 24
        spacing: 12

        Repeater {
            model: root.digits.length

            Rectangle {
                width: 16
                height: 16
                radius: 8
                color: "white"
            }
        }
    }

    Grid {
        anchors.horizontalCenter: parent.horizontalCenter
        columns: 3
        spacing: 12

        Repeater {
            model: ["1", "2", "3", "4", "5", "6", "7", "8", "9", "Clear", "0", "OK"]

            DialogKey {
                objectName: "key" + modelData
                width: 112
                strong: modelData === "OK"
                label: modelData
                onPicked: root.press(modelData)
            }
        }
    }
}
