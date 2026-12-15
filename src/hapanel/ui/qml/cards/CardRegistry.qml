import QtQuick

// The fixed registry of card components: a tile is a Tile, every other type is a Placeholder.
// `component(type)` takes the view's component key and never yields a URL; an unknown key gets
// the Placeholder. MainView creates each card with Component.createObject.
QtObject {
    readonly property Component tile: Component {
        Tile {}
    }
    readonly property Component placeholder: Component {
        Placeholder {}
    }

    function component(type) {
        return type === "tile" ? tile : placeholder
    }
}
