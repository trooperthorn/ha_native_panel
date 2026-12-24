import QtQuick

// A stack, grid or vertical-stack-in-card. It draws only its title, if it has one, in the header
// band the engine left above the children (layout.py CONTAINER_TITLE_HEIGHT): every child is a
// card of its own with the absolute rectangle the engine sent, and MainView creates each nested
// child inside `body`, an item that sits at the origin of the card layer (it is shifted back by
// the container's own position), so the child's engine rectangle is its position as it is. It has
// no touch handler. `stale` is set by the main view for every card; a container draws no mark.
Item {
    id: root

    property QtObject card: null
    property bool stale: false
    property alias body: bodyItem

    objectName: card ? "card:" + card.path : "card"
    x: card ? card.rect.x : 0
    y: card ? card.rect.y : 0
    width: card ? card.rect.width : 0
    height: card ? card.rect.height : 0
    visible: card ? card.visible : false

    Text {
        objectName: "containerTitle"
        x: 16
        y: 24
        width: parent.width - 32
        height: 28.8
        visible: text !== ""
        text: root.card ? root.card.title : ""
        color: root.card ? root.card.nameColor : "transparent"
        font.pixelSize: 24
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
        maximumLineCount: 1
        textFormat: Text.PlainText
    }

    Item {
        id: bodyItem

        objectName: "containerBody"
        x: -root.x
        y: -root.y
        width: root.width
        height: root.height
    }
}
