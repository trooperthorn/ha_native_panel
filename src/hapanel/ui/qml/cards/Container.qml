import QtQuick

// A stack, grid or vertical-stack-in-card. It holds no data and draws nothing: every child is a
// card of its own with the absolute rectangle the engine sent, and MainView creates each nested
// child inside `body`, an item that sits at the origin of the card layer (it is shifted back by
// the container's own position), so the child's engine rectangle is its position as it is. The
// container itself only occupies its rectangle. It has no touch handler. `stale` is set by the
// main view for every card; a container draws no mark.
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

    Item {
        id: bodyItem

        objectName: "containerBody"
        x: -root.x
        y: -root.y
        width: root.width
        height: root.height
    }
}
