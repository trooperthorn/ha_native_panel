import QtQuick

// The fixed registry of card components: tile, heading, glance and the view badges row have their
// own components, every other type is a Placeholder.
// `component(type)` takes the view's component key and never yields a URL; an unknown key gets
// the Placeholder. MainView creates each card with Component.createObject.
QtObject {
    readonly property Component tile: Component {
        Tile {}
    }
    readonly property Component heading: Component {
        Heading {}
    }
    readonly property Component glance: Component {
        Glance {}
    }
    readonly property Component badges: Component {
        BadgesRow {}
    }
    readonly property Component placeholder: Component {
        Placeholder {}
    }

    function component(type) {
        if (type === "tile") {
            return tile
        }
        if (type === "heading") {
            return heading
        }
        if (type === "glance") {
            return glance
        }
        if (type === "badges") {
            return badges
        }
        return placeholder
    }
}
