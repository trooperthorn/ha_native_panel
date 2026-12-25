import QtQuick

// The fixed registry of card components: tile, the bubble room button, heading, glance, entities,
// the view badges row, the clock, the weather card, the markdown card, the camera picture card, the picture-glance card, the gauge, the statistics graph, the energy-usage graph, the calendar week list, the windrose, the horizon, the radar card (the weatherwise placeholder with the forecast strip), the static power flow, the climate dial, the media player, the remote, the receiver display, the map card, the home card and the container (stack, grid, vertical-stack-in-card) have their own
// components, every other type is a Placeholder.
// `component(type)` takes the view's component key and never yields a URL; an unknown key gets
// the Placeholder. MainView creates each card with Component.createObject.
QtObject {
    readonly property Component tile: Component {
        Tile {}
    }
    readonly property Component bubble: Component {
        BubbleButton {}
    }
    readonly property Component heading: Component {
        Heading {}
    }
    readonly property Component glance: Component {
        Glance {}
    }
    readonly property Component entities: Component {
        Entities {}
    }
    readonly property Component badges: Component {
        BadgesRow {}
    }
    readonly property Component clock: Component {
        Clock {}
    }
    readonly property Component weather: Component {
        Weather {}
    }
    readonly property Component markdown: Component {
        Markdown {}
    }
    readonly property Component container: Component {
        Container {}
    }
    readonly property Component picture: Component {
        PictureEntity {}
    }
    readonly property Component picture_glance: Component {
        PictureGlance {}
    }
    readonly property Component gauge: Component {
        Gauge {}
    }
    readonly property Component graph: Component {
        StatisticsGraph {}
    }
    readonly property Component energy: Component {
        EnergyUsageGraph {}
    }
    readonly property Component calendar: Component {
        CalendarList {}
    }
    readonly property Component windrose: Component {
        Windrose {}
    }
    readonly property Component horizon: Component {
        Horizon {}
    }
    readonly property Component radar: Component {
        Radar {}
    }
    readonly property Component flow: Component {
        PowerFlow {}
    }
    readonly property Component climate: Component {
        Climate {}
    }
    readonly property Component media: Component {
        Media {}
    }
    readonly property Component remote: Component {
        Remote {}
    }
    readonly property Component receiver: Component {
        Receiver {}
    }
    readonly property Component map: Component {
        LocationMap {}
    }
    readonly property Component home: Component {
        Home3D {}
    }
    readonly property Component placeholder: Component {
        Placeholder {}
    }

    function component(type) {
        if (type === "tile") {
            return tile
        }
        if (type === "bubble") {
            return bubble
        }
        if (type === "heading") {
            return heading
        }
        if (type === "glance") {
            return glance
        }
        if (type === "entities") {
            return entities
        }
        if (type === "badges") {
            return badges
        }
        if (type === "clock") {
            return clock
        }
        if (type === "weather") {
            return weather
        }
        if (type === "markdown") {
            return markdown
        }
        if (type === "container") {
            return container
        }
        if (type === "picture") {
            return picture
        }
        if (type === "picture_glance") {
            return picture_glance
        }
        if (type === "gauge") {
            return gauge
        }
        if (type === "graph") {
            return graph
        }
        if (type === "energy") {
            return energy
        }
        if (type === "calendar") {
            return calendar
        }
        if (type === "windrose") {
            return windrose
        }
        if (type === "horizon") {
            return horizon
        }
        if (type === "radar") {
            return radar
        }
        if (type === "flow") {
            return flow
        }
        if (type === "climate") {
            return climate
        }
        if (type === "media") {
            return media
        }
        if (type === "remote") {
            return remote
        }
        if (type === "receiver") {
            return receiver
        }
        if (type === "map") {
            return map
        }
        if (type === "home") {
            return home
        }
        return placeholder
    }
}
