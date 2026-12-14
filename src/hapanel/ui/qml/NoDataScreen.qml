import QtQuick

// The no-data screens: three fixed strings chosen by the engine's layer kind.
Rectangle {
    id: root

    property string kind: "token_rejected"

    objectName: "noDataScreen"
    color: "black"

    Text {
        objectName: "message"
        anchors.centerIn: parent
        width: parent.width - 160
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        color: "white"
        font.pixelSize: 48
        textFormat: Text.PlainText
        text: {
            if (root.kind === "banned")
                return "This address is banned by Home Assistant. Retrying every 5 minutes.";
            if (root.kind === "admin_refused")
                return "The token belongs to an administrator. The panel will not run with it.";
            return "Token rejected. Install a new token with hapanel-set-token.";
        }
    }
}
