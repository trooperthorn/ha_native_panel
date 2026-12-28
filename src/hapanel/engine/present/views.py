"""Frozen per-card view models, the card tree and the card delta (GUI-DESIGN.md 1.4, 2.3, E1).

A `CardView` is everything QML needs to draw one card: its rectangle, whether it is shown and
inert, its colours and the plain text of its fields. `TileView` carries a tile (icon name, name,
state text, controls); `PlaceholderView` carries every other card in M3.2, with a type name
taken from the registry key set (else the literal "unsupported type") and the model's fixed
reason, cleaned and capped, so no free Home Assistant text reaches the GUI through either. The
`type` of a view (and of the tree) is the component key the GUI loads: "tile", "placeholder",
"heading", "glance", "entities", "badges" or "container", never the card's own type, so a card
whose tile config is invalid loads the placeholder.
`EntitiesView` (M3.4 part 2) carries the title, the icon with its glyph and the rows from
`present.rows.build_rows` as `ItemView`s; the presenter draws a native `entities` card with it.
A reason can name a config word (a condition kind); the GUI draws it as Text.PlainText only.

`CardView.fields()` flattens a view to the names a delta uses: `rect`, `visible`, `interactive`,
`background`, `icon_color`, `name_color`, `state_color` and the subclass's own fields.
`diff_fields(old, new)` returns the changed names with their new values, in a fixed order.
`CardDelta(path, changes)` holds those as a tuple of (name, value) pairs so the frame stays
immutable all the way down. `CardTree` lists every card of a frame as three parallel tuples:
paths, types and parent paths (a section path for a top-level card, the container's path for a
card nested in a stack, grid or vertical-stack-in-card).

`ContainerView` (M3.5 part 2) is a stack, grid or vertical-stack-in-card: its rectangle, no frame
(transparent), inert, `child_paths`, the paths of its direct children in config order (at most
`layout.MAX_CONTAINER_CHILDREN`), and the cleaned `title` of its header. It holds no store data:
each child has its own view with its own absolute rectangle, so the GUI positions no card itself.
`SubtreeUpdate(root, removed, tree, views)` is the additive structural update of M3.5 part 2 (D42):
the paths below `root` that left the tree, and the `CardTree` entries and views of those that joined
it, parents first. The root itself stays; its own field changes ride as a delta. The receiver
removes `removed`, adds `views` (each with its parent from `tree`), then applies the frame's deltas.

`HorizonView` (M3.10, horizon-view slice) is the horizon card. With Home Assistant's location it
carries the drawing and the texts of `present.sky`: the sun's curve, the sun, the moon with its lit
part, and the fields the card asks for. Without a location it is the simple card: the sunrise and
sunset times and the next event as 12 hour text in Home Assistant's zone, a day and night arc and
the sun marker, all from `present.sunarc` out of the `sun.sun` state. The marker stands at the
state's `last_updated`, never the clock. A missing, unavailable or malformed `sun.sun` gives the
fixed note `Sun data not available`. While the sun is up the sunrise shown is tomorrow's, about a
minute off today's.

`FlowView` (M3.10, flow-view slice) is the power flow card: grid, solar, battery, home and up to 8
individual devices with their sizes, a computed home balance (`present.flow`) and one straight line
per flow, along its direction, with the pace of its dot. No state of charge. An unavailable node
uses the disabled colours (D40). Note `Some devices are not shown` when the individual list was cut
by a bound.

`WeatherView` (M3.5 part 5) is the weather-forecast card, current conditions only: the condition
icon (the `weather` row of the icon table, the frontend's weather states) with its glyph, the
translated condition, the `temperature` attribute with its `temperature_unit` (rounded to 0 places
when `round_temperature` is true, as the frontend's `maximumFractionDigits`) and the `humidity`
attribute with "%". A missing attribute is an empty text. The card asks for no forecast
subscription; a config that does not set `show_forecast: false` is drawn current-only and logged
once (current-only by design: the forecast strip belongs to the radar card, D17). Press feedback
follows the actions rule of the bubble button.

`MarkdownView` (M3.6 part 1) is the markdown card: the cleaned `title`, `blocks` (the
`engine.markdown` tokenizer's `MdBlock`s, plain word runs only), `template_stale` and `error_text`
(empty, or the fixed "Template error"; the server's text never reaches a view). Inert; `text_only`
makes the background transparent.

`ClockView` (M3.5 part 4) is the clock card: `time_text`, `date_text` and `show_seconds`, formatted
here by `engine.clocktext` from the `now` the presenter was given, in the card's `time_zone`, else
Home Assistant's, else the host's (D43). It is inert and holds nothing from the store.

`PictureView` (M3.7, picture-view slice) is a `picture-entity` card of a `camera.*` entity (any
other entity stays a placeholder, a stated gap): the cleaned `name`, the `state_text`, the
`show_name` and `show_state` flags (both default true, as hui-picture-entity-card), the camera
`icon_glyph` and the still state the presenter owns: `slot` (an integer the presenter assigns per
card, never an entity id), `generation` (0 until a still arrived), `has_still` and `age_text`
(`still_age_text`, empty while the still is under 30 s old). `allowlisted` says whether the entity
is on the camera allowlist; the card never asks for a still otherwise. It is inert (a tap does
nothing; live video is shown only in pop-ups) and holds no image bytes: they travel apart from the
frame.

The `dimmed` flag and the card-mod `text` colour of `CardStyle` are not view fields. The tile's
name and state colours are (D40): off and unavailable draw both in disabled-text-color, other
states use primary-text-color and secondary-text-color, all from the theme.

`HeadingView` (M3.4 part 2) carries the heading text, its style ("title" or "subtitle"), the
configured icon with its glyph, and `items`: the entity badges as `ItemView`s. Badges are the
`badges` list followed by the legacy `entities` list (the frontend's migration order); a string is
an entity id, a map is drawn when its `type` is absent or "entity", any other type is skipped and
logged once as a fixed line. Each badge's own `visibility` is evaluated. A heading draws on a
transparent background (hui-heading-card). An item that takes a tap carries its `index` and
`key` (`present.taps`), here and in the other cards with items; the card itself takes none, so
`interactive` stays false. `GlanceView` carries the title, the column count and
one `ItemView` per entity; a malformed element is skipped, never raised. The presenter draws both
(M3.4 part 3).

`BadgesView` (M3.4 part 2, view-badges slice) is the row of view badges above the sections: one
per presented view that has any badge, at the synthetic path `<view.node_path>.badges`, with the
visible entity badges as `ItemView`s in config order. Defaults: show_name false, show_state true,
show_icon true. Each badge's `CardNode.visibility` is evaluated with its entity as host
(`badge_shown`); a badge whose visibility the importer cut short stays visible; a placeholder
badge is skipped and one fixed line is logged. The row is transparent; its badges take a tap.

`HomeView` is the home card, the panel's own `custom:hapanel-home`: the boxes of the house in
metres (`home_boxes`, at most `home.MAX_BOXES`), one entry per room rectangle that takes or
refuses a touch (`home_rooms`, with the `index` and `key` of `present.taps`), and the scale,
centre and angles of the fixed camera (`home.fit` for the card's size, of the whole house or
of the room the card's `focus` names). The importer's schema
has checked the types; an entry that lacks a number is left out, every number is clamped to
`plan.MAX_METRES` and a colour that is not one is the wall colour. `note` is the card's fixed
words when there is no plan.

`MapView` is the map card, a degraded built-in `map`: one raster tile around the first of its
`entities` (`map_spot`, zoom by `geo.best_tile`), the place of the entity inside the tile as
`pin_x` and `pin_y` (0 to 1), its GPS accuracy or zone radius as `pin_radius` (a share of the
tile's width) and three texts: the state, the distance from Home Assistant's own location and
the time since the last change. The tile is the still of `slot`; `has_still` is true only while
the still held is the one of the tile the entity is on now, so the pin never sits on another
tile. `note` is what the empty map area says. The coordinates themselves are in no view and in
no log line. The card takes no tap.

`BubbleButtonView` (M3.5 part 3) is the inert bubble-card room button (`card_type: button`, not a
slider): icon with glyph, name, state line, the card-mod colours of the tile (D40), except that it
alone keeps the `card-off` grey while it is off (`card_style(..., room=True)`), and
`sub_buttons`, a bounded tuple of `SubButtonView(icon, icon_glyph, state_text, shown)`. Field rules,
cited to the local fork `ha_card_bubble` src/: name and icon default to shown (components/base-card/
changes.js:64-65); the state line shows only what `state_content` or the legacy keys `show_state`,
`show_attribute`, `show_last_changed` name, and a `button_type: state` card has its domain's line by
default (tools/state-content.js:85-143); a sub-button reads its own `entity`, else the card's
(components/sub-button/utils.js:23-57), shows its icon by default and its `visibility`
(utils.js:287-289) decides `shown`. Sub-buttons come from a list or the sectioned map `main` then
`bottom` (sub-button/create.js:28-32). A sub-button that is not shown stays in the
tuple with `shown` false, so a visibility flip is one delta. `interactive` is true only when the
model's actions for the card are not all `none` or `refused` and the entity is not unavailable
(GUI-DESIGN.md 2.4, press feedback); QML draws the overlay and sends nothing.
"""

import logging
import math
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, fields, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from typing import Any, Final, cast

from hapanel.engine.clocktext import (
    date_text,
    load_zone,
    local_time,
    parts_date_text,
    resolve_zone,
    time_text,
)
from hapanel.engine.format import MAX_TEXT, MAX_UNIT, clean_text, measure_text, state_text
from hapanel.engine.ha.calendar import (
    MAX_CALENDARS,
    MAX_LOCATION,
    MAX_SUMMARY,
    CalendarEvent,
    CalendarSnapshot,
    card_calendars,
)
from hapanel.engine.ha.forecast import (
    EntityForecast,
    ForecastEntry,
    ForecastSnapshot,
    forecast_type,
)
from hapanel.engine.ha.history import (
    MAX_KWH,
    EnergySnapshot,
    HistorySeries,
    HistorySnapshot,
    card_entities,
    history_hours,
    rose_entities,
    rose_speed_item,
    rose_speeds,
    split_hour,
    stat_params,
)
from hapanel.engine.ha.plan import MAX_RECTS
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.stills import image_path, tile_source
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.ha.templates import TemplateResult, has_template
from hapanel.engine.icons import glyph_for, icon_for
from hapanel.engine.importer.cards import REGISTRY, CardClass
from hapanel.engine.importer.model import CardNode
from hapanel.engine.layout import (
    HORIZON_PADDING,
    HORIZON_TITLE_HEIGHT,
    ROSE_BAR_HEIGHT,
    glance_columns,
    glance_elements,
    radar_has_strip,
)
from hapanel.engine.markdown import MdBlock, tokenize
from hapanel.engine.present.astro import Place, place_of
from hapanel.engine.present.charts import (
    MAX_BARS,
    Bar,
    ChartBox,
    Polyline,
    StatPoint,
    matched_axis,
    nice_axis,
    sane_box,
    series_polylines,
    stacked_bars,
    time_ticks,
    y_range,
)
from hapanel.engine.present.controls import (
    ALARM_CARDS,
    ControlView,
    build_controls,
    is_bubble_slider,
    is_control_card,
    row_controls,
)
from hapanel.engine.present.flow import FlowEdge, FlowNode, flow_geometry, read_flow
from hapanel.engine.present.geo import best_tile, distance_m, distance_text, tile_metres
from hapanel.engine.present.home import (
    HOME_FOCUS_METRES,
    HOME_PITCH,
    HOME_YAW,
    MAX_BOXES,
    WALL_COLOR,
    fit,
    metres,
)
from hapanel.engine.present.home_live import (
    Camera,
    HomeGlow,
    HomeLabel,
    HomeLamp,
    HomeMark,
    HomeScreen,
    home_state,
)
from hapanel.engine.present.items import (
    DEFAULT_CONTENT,
    MAX_ITEMS,
    MAX_NAME,
    ItemView,
    age_text,
    entity_item,
    entity_name,
    state_active,
    state_content_text,
    visible_items,
)
from hapanel.engine.present.rose import (
    MAX_ROSE_SAMPLES,
    RangeCounts,
    RoseBar,
    RoseBins,
    RoseLabel,
    RoseRing,
    RoseSegment,
    SpeedScale,
    beaufort_color,
    bin_wind,
    count_ranges,
    custom_ranges,
    empty_bins,
    known_unit,
    rose_bar,
    rose_geometry,
    speed_scale,
    step_bar,
    text_color_on,
)
from hapanel.engine.present.rows import build_rows
from hapanel.engine.present.sky import SkyCell, SkyDisc, SkyShape, sky
from hapanel.engine.present.sunarc import sun_arc, sun_times
from hapanel.engine.present.taps import ItemTap, heading_badges, item_taps
from hapanel.engine.theme import ThemeTokens, card_style, named_colour, parse_colour
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext, evaluate

log = logging.getLogger(__name__)

TILE_TYPE: Final = "tile"
HEADING_TYPE: Final = "heading"
GLANCE_TYPE: Final = "glance"
BADGES_TYPE: Final = "badges"
ENTITIES_TYPE: Final = "entities"
BUBBLE_TYPE: Final = "bubble"
CLOCK_TYPE: Final = "clock"
WEATHER_TYPE: Final = "weather"
MARKDOWN_TYPE: Final = "markdown"
PICTURE_TYPE: Final = "picture"
PICTURE_GLANCE_TYPE: Final = "picture_glance"
MAX_PICTURE_GLANCE_ITEMS: Final = 8  # default, open to change: entity icons drawn per card
PICTURE_GLANCE_EMPTY_ICON: Final = "mdi:image-off-outline"  # the empty image area's glyph
NO_SLOT: Final = -1  # a picture-glance card with no valid image path has no still slot
MAP_TYPE: Final = "map"
MAP_NOTE_NONE: Final = "No location"  # fixed words: the entity has no usable coordinates
MAP_NOTE_OFF: Final = "Map not available"  # tiles are off in the config, or no picture is fetched
MAP_NOTE_WAITING: Final = "Waiting for the map"  # shown until the tile is there
HOME_TYPE: Final = "home"
HOME_MAX_SCALE: Final = 1000.0  # pixels per metre at most (default, open to change)
GAUGE_TYPE: Final = "gauge"
GRAPH_TYPE: Final = "graph"
ENERGY_TYPE: Final = "energy"
CALENDAR_TYPE: Final = "calendar"
RADAR_TYPE: Final = "radar"
RADAR_MESSAGE: Final = "Radar not available on this display"  # fixed words; the frame's text
RADAR_MESSAGE_WAITING: Final = "Waiting for the radar picture"
RADAR_MESSAGE_OLD: Final = "Radar picture is out of date"
RADAR_OLD_SECONDS: Final = 900.0  # a picture fetched longer ago than this says so
RADAR_LABELS: Final = {  # the kind of forecast the strip shows
    "hourly": "Hourly forecast", "twice_daily": "Twice daily forecast", "daily": "Daily forecast",
}
RADAR_NEXT_HOURS: Final = "Next 12 hours"  # the time of an outlook with no temperature
RADAR_NOTE_NO_ENTITY: Final = "No weather entity"  # none configured or named, or not in HA
RADAR_NOTE_UNSUPPORTED: Final = "Forecast not supported"  # the entity has no forecast feature
RADAR_NOTE_UNAVAILABLE: Final = "Forecast not available"  # refused, malformed, past or gone
RADAR_NOTE_WAITING: Final = "Waiting for forecast"  # nothing reported yet
RADAR_DEFAULT_COUNT: Final = 12  # slots when `hourly_count` is not usable (the fork's default)
RADAR_MAX_COUNT: Final = 48  # slots at most, whatever `hourly_count` says
RADAR_MIN_SLOT_WIDTH: Final = 72.0  # px a slot needs (UNVERIFIED: no browser dump yet)
RADAR_PAD: Final = 16.0  # px of card padding each side of the strip (UNVERIFIED)
_RADAR_PERIODS: Final = {  # how long one entry covers, in hours
    "hourly": 1, "twice_daily": 12, "daily": 24,
}
WINDROSE_TYPE: Final = "windrose"
WINDROSE_NOTE_EMPTY: Final = "No wind history"  # fixed words; HA's text never reaches a view
WINDROSE_NOTE_CUT: Final = "Some wind history is missing"  # truncated or capped history
WINDROSE_NOTE_UNSUPPORTED: Final = "Wind data not supported"  # unusable unit or attribute entity
HORIZON_TYPE: Final = "horizon"
HORIZON_NOTE_UNAVAILABLE: Final = "Sun data not available"  # fixed words; HA's text never shows
HORIZON_NOTE_NO_EVENT: Final = "No sunrise or sunset today"  # the polar case, neither event near
HORIZON_TEXT_HEIGHT: Final = 64.0  # px below the arc for the times and the next event (UNVERIFIED)
FLOW_TYPE: Final = "flow"
FLOW_ICONS: Final = {  # the glyph of each node kind without a usable icon of its own
    "grid": "mdi:transmission-tower", "solar": "mdi:solar-power", "battery": "mdi:battery",
    "home": "mdi:home", "individual": "mdi:power-plug",
}
FLOW_NOTE_CUT: Final = "Some devices are not shown"  # fixed words; more individuals than the bound
FLOW_NOTE_EMPTY: Final = "No power flow entities"  # no usable `entities` option
MAX_CALENDAR_ROWS: Final = 60  # rows (day headings and events) per card (default, open to change)
CALENDAR_ERROR: Final = "Calendar not available"  # fixed words; HA's text never reaches a view
CALENDAR_CUT: Final = "Some events may be missing"  # a bound or a bad date dropped events
CALENDAR_EMPTY: Final = "No events"
CALENDAR_ALL_DAY: Final = "All day"
CALENDAR_TODAY: Final = "Today"
CALENDAR_NO_TITLE: Final = "No title"  # an event whose summary is empty
ROW_DAY: Final = "day"
ROW_EVENT: Final = "event"
TEMPLATE_ERROR: Final = "Template error"  # fixed words; the server's text never reaches a view
STYLE_TITLE: Final = "title"
STYLE_SUBTITLE: Final = "subtitle"
TRANSPARENT: Final = "transparent"
MAX_AXIS_UNIT: Final = 8
NO_BAR: Final = -1.0  # a tile without a bar gauge
MAX_FEATURES: Final = 16
# (time, date) text heights of a digital clock by `clock_size` (hui-clock-card-digital.ts of
# frontend 20260826.7, where the seconds and AM/PM are smaller than the rest).
CLOCK_SIZES: Final = {"small": (24.0, 12.0), "medium": (48.0, 16.0), "large": (64.0, 24.0)}
# The glyph colour by condition, from the main part of the picture the browser draws
# (weatherSVGStyles in data/weather.ts of frontend 20260826.7).
WEATHER_COLOURS: Final = {
    "sunny": "#fdd93c", "clear-night": "#fcf497", "partlycloudy": "#fdd93c",
    "cloudy": "#d4d4d4", "fog": "#d4d4d4", "windy": "#d4d4d4", "windy-variant": "#d4d4d4",
    "rainy": "#30b3ff", "pouring": "#30b3ff", "hail": "#30b3ff", "snowy": "#f9f9f9",
    "snowy-rainy": "#30b3ff", "lightning": "#fdd93c", "lightning-rainy": "#fdd93c",
    "exceptional": "#ffa600",
}
PLACEHOLDER_TYPE: Final = "placeholder"
CONTAINER_TYPE: Final = "container"
UNSUPPORTED_TYPE: Final = "unsupported type"
REASON_NOT_DRAWN: Final = "not drawn in this build"
UNAVAILABLE: Final = "unavailable"
MAX_REASON: Final = 120
STILL_AGE_SHOWN: Final = 30.0  # seconds; a younger still carries no age marker (GUI-DESIGN 2.5)
MAX_STILL_AGE: Final = 1.0e7  # seconds; a larger age is clamped, so the text stays short
MAX_SUB_BUTTONS: Final = 16  # UNVERIFIED: the fork sets no limit; this bounds one card's work
MAX_SEGMENTS: Final = 16  # UNVERIFIED: the frontend sets no limit; this bounds one card's work
MAX_SEGMENT_LABEL: Final = 24  # UNVERIFIED: a longer label is cut
MAX_GRAPH_SERIES: Final = 12  # series per statistics-graph card; the palette has this many colours
# Statistics-graph geometry in card pixels. Every number is UNVERIFIED until the M3.13 dump.
GRAPH_PAD: Final = 16.0  # padding left, right, top and bottom of the plot area
GRAPH_TITLE_HEIGHT: Final = 32.0  # the title line, when the card has a title
GRAPH_Y_LABEL_WIDTH: Final = 44.0  # room left of the axis box for the y labels
# With two axes each side gets this instead, for labels that carry a unit ("15,000 W").
GRAPH_Y_DUAL_WIDTH: Final = 60.0
GRAPH_DUAL_MIN_PLOT: Final = 120.0  # a card too narrow to keep this plot width keeps one axis
GRAPH_X_LABEL_HEIGHT: Final = 20.0  # room below the axis box for the time ticks
ROSE_LEAST: Final = 120.0  # px of height a rose keeps before a speed bar is drawn
GRAPH_LEGEND_HEIGHT: Final = 24.0  # one legend row below the time ticks
# The frontend's chart colours --color-1 to --color-12 (hass_frontend 20260930.5, in order).
GRAPH_PALETTE: Final = (
    "#4269d0", "#f4bd4a", "#ff725c", "#6cc5b0", "#a463f2", "#ff8ab7",
    "#9c6b4e", "#97bbf5", "#01ab63", "#094bad", "#c99000", "#d84f3e",
)  # fmt: skip
# The energy-usage bars' colours: the frontend's default `--energy-*-color` values (hass_frontend
# 20260930.5). The frontend sets a second `--energy-grid-return-color` (#a280db) in its dark-theme
# variable block (next to the dark codemirror colours and the inverted map filter), so it is the
# dark value; this module does not use it, and every dark-mode value is UNVERIFIED.
ENERGY_COLOR_TO_BATTERY: Final = "#f06292"
ENERGY_COLOR_TO_GRID: Final = "#8353d1"
ENERGY_COLOR_USED_SOLAR: Final = "#ff9800"
ENERGY_COLOR_USED_BATTERY: Final = "#4db6ac"
ENERGY_COLOR_USED_GRID: Final = "#488fc2"
# The bar categories in the frontend's order (energy usage graph, series `order`), with the fixed
# English legend words (default, open to change; HA text never reaches the legend).
ENERGY_CATEGORIES: Final = (
    ("to_battery", "Battery in", ENERGY_COLOR_TO_BATTERY),
    ("to_grid", "Grid return", ENERGY_COLOR_TO_GRID),
    ("used_solar", "Solar", ENERGY_COLOR_USED_SOLAR),
    ("used_battery", "Battery out", ENERGY_COLOR_USED_BATTERY),
    ("used_grid", "Grid", ENERGY_COLOR_USED_GRID),
)
_BASE_FIELDS: Final = frozenset({"path", "type"})
_logged: set[str] = set()


@dataclass(frozen=True, slots=True)
class Rect:
    x: float
    y: float
    width: float
    height: float


NO_RECT: Final = Rect(0.0, 0.0, 0.0, 0.0)


@dataclass(frozen=True, slots=True)
class ViewStyle:
    """The colours that change with an entity state; the rest comes from the theme."""

    background: str
    icon_color: str
    name_color: str
    state_color: str


@dataclass(frozen=True, slots=True)
class CardView:
    path: str
    type: str  # the component key: tile, placeholder, heading, glance
    rect: Rect
    visible: bool
    interactive: bool
    style: ViewStyle

    def fields(self) -> dict[str, Any]:
        """The flat field names a delta uses, with their current values."""
        out: dict[str, Any] = {}
        for item in fields(self):
            if item.name in _BASE_FIELDS:
                continue
            value = getattr(self, item.name)
            if isinstance(value, ViewStyle):
                out["background"] = value.background
                out["icon_color"] = value.icon_color
                out["name_color"] = value.name_color
                out["state_color"] = value.state_color
            else:
                out[item.name] = value
        return out


@dataclass(frozen=True, slots=True)
class TileView(CardView):
    icon: str  # the resolved "mdi:" name from icon_for, or "" for none
    icon_glyph: str  # its one-character glyph, or "" when the table has no such name
    name: str
    state_text: str
    controls: tuple[ControlView, ...] = ()  # its features, drawn by the tile
    vertical: bool = False  # the icon above the centred name
    slot: int = NO_SLOT  # the still slot of its entity picture
    has_still: bool = False  # that picture is shown in place of the icon
    bar_level: float = NO_BAR  # the filled part of its bar gauge, 0 to 1
    bar_color: str = ""
    bar_inline: bool = False  # beside the name, whatever the number of feature rows below


@dataclass(frozen=True, slots=True)
class PlaceholderView(CardView):
    type_name: str  # a registry key or "unsupported type"
    reason: str  # the model's fixed reason, cleaned and capped


@dataclass(frozen=True, slots=True)
class HeadingView(CardView):
    heading: str  # the text, cleaned and capped, or "" for none
    heading_style: str  # "title" or "subtitle"
    icon: str  # the resolved "mdi:" name, or "" for none
    icon_glyph: str  # its one-character glyph, or "" when the table has no such name
    items: tuple[ItemView, ...]  # the entity badges that are visible, in order


@dataclass(frozen=True, slots=True)
class GlanceView(CardView):
    title: str  # cleaned and capped, or "" for none
    columns: int  # at least 1
    items: tuple[ItemView, ...]  # one per valid entity element, in order


@dataclass(frozen=True, slots=True)
class BadgesView(CardView):
    items: tuple[ItemView, ...]  # the view badges that are visible, in config order


@dataclass(frozen=True, slots=True)
class EntitiesView(CardView):
    title: str  # cleaned and capped, or "" for none
    icon: str  # the resolved "mdi:" name, or "" for none
    icon_glyph: str  # its one-character glyph, or "" when the table has no such name
    items: tuple[ItemView, ...]  # the drawn rows, in order (see present.rows)


@dataclass(frozen=True, slots=True)
class ContainerView(CardView):
    child_paths: tuple[str, ...]  # the direct children's paths, in config order
    title: str  # cleaned and capped, or "" for none


@dataclass(frozen=True, slots=True)
class SubButtonView:
    icon: str  # the resolved "mdi:" name, or "" for none
    icon_glyph: str  # its one-character glyph, or "" when the table has no such name
    state_text: str  # "" unless the sub-button shows a state line
    shown: bool  # its `visibility` holds
    color: str = "#ffffff"  # of the icon and the text, whatever the card's own entity does


@dataclass(frozen=True, slots=True)
class BubbleButtonView(CardView):
    icon: str  # the resolved "mdi:" name, or "" for none
    icon_glyph: str  # its one-character glyph, or "" when the table has no such name
    name: str  # "" when `show_name` is false
    state_text: str  # "" when the card shows no state line
    sub_buttons: tuple[SubButtonView, ...]  # at most MAX_SUB_BUTTONS, config order
    controls: tuple[ControlView, ...] = ()  # of a slider: the one that fills the button


@dataclass(frozen=True, slots=True)
class ClockView(CardView):
    time_text: str  # "5:05 PM", or "17:05" for time_format "24"; seconds when show_seconds
    date_text: str  # by the card's `date_format`, e.g. "Monday 14 December"; "" without one
    show_seconds: bool  # the engine ticks once a second instead of once a minute
    time_size: float = 40.0  # pixels
    date_size: float = 14.0


@dataclass(frozen=True, slots=True)
class WeatherView(CardView):
    icon: str  # the resolved "mdi:weather-..." name, or "" for none
    icon_glyph: str  # its one-character glyph, or "" when the table has no such name
    name: str
    state_text: str  # the condition, translated
    temperature_text: str  # "" without a temperature attribute
    humidity_text: str  # "" without a humidity attribute


@dataclass(frozen=True, slots=True)
class MarkdownView(CardView):
    title: str  # cleaned and capped, or "" for none
    blocks: tuple[MdBlock, ...]  # the tokenized content: plain word runs, never markup
    template_stale: bool  # a templated card with no result yet, or whose last result is stale
    error_text: str  # "" or the fixed TEMPLATE_ERROR


@dataclass(frozen=True, slots=True)
class PictureView(CardView):
    slot: int  # assigned by the presenter in model order, per model hash; never an entity id
    generation: int  # 0 until the first still arrived, then the fetcher's counter
    has_still: bool  # generation > 0
    age_text: str  # "" under 30 s, else "N s", "N min" or "N h" (`still_age_text`)
    name: str
    state_text: str
    show_name: bool  # default true
    show_state: bool  # default true
    allowlisted: bool  # the entity is on the camera allowlist
    icon_glyph: str  # the camera icon's one-character glyph, or "" when the table has none


@dataclass(frozen=True, slots=True)
class PictureGlanceView(CardView):
    title: str  # cleaned and capped, or "" for none
    items: tuple[ItemView, ...]  # the entity icons with state, at most `MAX_PICTURE_GLANCE_ITEMS`
    slot: int  # the still slot of a card with a valid image path, else `NO_SLOT`
    generation: int  # 0 until the first image arrived, then the fetcher's counter
    has_still: bool  # generation > 0
    icon_glyph: str  # the empty image area's glyph, or "" when the table has none
    fit_mode: str = "cover"  # how the image fills the card: "cover", "contain" or "fill"


@dataclass(frozen=True, slots=True)
class MapSpot:
    """Where a located entity is drawn. Never logged."""

    place: Place
    source: str  # the tile it is on (`stills.tile_source`)
    x: float  # inside that tile, 0 to 1 from its left edge
    y: float  # and from its top edge
    radius: float  # its accuracy or zone radius as a share of the tile's width; 0 for none


@dataclass(frozen=True, slots=True)
class MapView(CardView):
    slot: int  # the still slot of its tile, else `NO_SLOT`
    generation: int  # 0 until the tile the entity is on now arrived, then the fetcher's counter
    has_still: bool  # generation > 0
    pin_x: float  # `MapSpot.x`
    pin_y: float
    pin_radius: float
    state_text: str  # the zone the entity is in, or its state
    distance_text: str  # from Home Assistant's own location; "" when that is unknown
    changed_text: str  # "5 minutes ago"; "" without a clock
    note: str  # what the empty map area says: one of the MAP_NOTE_* words


@dataclass(frozen=True, slots=True)
class HomeBox:
    x: float  # the centre, metres
    y: float
    z: float
    sx: float  # the size
    sy: float
    sz: float
    color: str


@dataclass(frozen=True, slots=True)
class HomeRoom:
    """One floor rectangle of a room, in plan metres."""

    x: float
    z: float
    w: float
    d: float
    index: int  # what the GUI reports for a tap (see present.taps); -1 takes no touch
    key: str


@dataclass(frozen=True, slots=True)
class HomeView(CardView):
    home_boxes: tuple[HomeBox, ...]
    home_rooms: tuple[HomeRoom, ...]
    home_scale: float  # logical pixels per metre; 0 when there is nothing to draw
    home_x: float  # the plan point at the card's centre, metres
    home_z: float
    home_yaw: float  # the camera, degrees
    home_pitch: float
    note: str  # fixed words when there is no plan, else ""
    # What the states show, see `present.home_live`.
    home_lamps: tuple[HomeLamp, ...] = ()
    home_glows: tuple[HomeGlow, ...] = ()
    home_screens: tuple[HomeScreen, ...] = ()
    home_marks: tuple[HomeMark, ...] = ()
    home_labels: tuple[HomeLabel, ...] = ()


@dataclass(frozen=True, slots=True)
class GaugeLevel:
    start: float  # 0..1 along the arc
    end: float  # 0..1, at least start
    color: str  # `#rrggbb` or `#aarrggbb`, from the allowlist
    label: str  # plain text, capped; "" for none


@dataclass(frozen=True, slots=True)
class GaugeView(CardView):
    name: str
    value_text: str  # the number with its unit, or the fixed state word when not available
    fraction: float  # 0..1, the clamped position of the value on the arc
    needle: bool  # draw a needle with level bands instead of a filled arc
    value_color: str  # the arc (or needle) colour
    levels: tuple[GaugeLevel, ...]  # the bands of a needle gauge; () without a needle
    available: bool  # a real numeric value; false draws the disabled look (D40)


@dataclass(frozen=True, slots=True)
class GraphSeries:
    name: str  # entity name rule (configured name, friendly name, id), capped, plain text
    color: str  # `#rrggbb` from `GRAPH_PALETTE`
    polylines: tuple[tuple[float, ...], ...]  # flat x, y pairs in card pixels, inside the plot


@dataclass(frozen=True, slots=True)
class GraphTick:
    pos: float  # x (time tick) or y (value label) in card pixels
    text: str


@dataclass(frozen=True, slots=True)
class GraphView(CardView):
    title: str
    plot: Rect  # the axis box in card pixels; every polyline point lies inside it
    series: tuple[GraphSeries, ...]
    y_labels: tuple[GraphTick, ...]
    x_ticks: tuple[GraphTick, ...]
    show_legend: bool
    has_data: bool  # at least one polyline
    note: str = ""  # how old the data is, once a refresh has been missed
    y_labels_right: tuple[GraphTick, ...] = ()  # the second unit's labels; () with one axis
    y_color: str = ""  # the left labels' colour; "" is the theme's
    y_color_right: str = ""


@dataclass(frozen=True, slots=True)
class EnergyLegendEntry:
    name: str  # a fixed English word
    color: str  # `#rrggbb`


@dataclass(frozen=True, slots=True)
class EnergyView(CardView):
    title: str
    plot: Rect  # the axis box in card pixels; every bar lies inside it
    bars: tuple[Bar, ...]  # one per hour with data, at most `MAX_BARS`
    legend: tuple[EnergyLegendEntry, ...]  # the categories that have a bar, in drawing order
    y_labels: tuple[GraphTick, ...]  # bottom, middle, top, each with the kWh unit
    x_ticks: tuple[GraphTick, ...]
    show_legend: bool
    has_data: bool  # at least one bar
    note: str = ""  # how old the data is, once a refresh has been missed


@dataclass(frozen=True, slots=True)
class CalendarRow:
    kind: str  # `day` (a heading) or `event`
    text: str  # the weekday (or `Today`), or the event summary, plain text
    time_text: str  # the date for a heading (`March 15`), the time or `All day` for an event
    location: str  # "" when none
    color: str  # `#rrggbb` from `GRAPH_PALETTE` for an event, "" for a heading
    when: str = ""  # `today` or "" (a later day, or no clock)


@dataclass(frozen=True, slots=True)
class CalendarView(CardView):
    title: str
    rows: tuple[CalendarRow, ...]  # at most `MAX_CALENDAR_ROWS`
    # `CALENDAR_ERROR` when a calendar of the card failed, else `CALENDAR_CUT` when events or
    # calendars were dropped, else ""
    error: str
    has_data: bool  # at least one row
    empty_text: str  # `CALENDAR_EMPTY` when the snapshot is in, nothing failed and no row, else ""


@dataclass(frozen=True, slots=True)
class ForecastSlot:
    time_text: str  # an hour ("5:00 PM") or a day name ("Mon", "Mon night")
    icon_glyph: str  # the weather condition glyph, "" when the condition is unknown
    temperature_text: str
    low_text: str  # "" unless the entry has a low
    precipitation_text: str  # "" unless the entry has a chance of precipitation


@dataclass(frozen=True, slots=True)
class RadarView(CardView):
    title: str
    message: str  # one of the fixed `RADAR_MESSAGE*`, or "" with a current picture
    strip_label: str  # one of `RADAR_LABELS`, or "" when no kind is known or there is no strip
    slots: tuple[ForecastSlot, ...]
    note: str  # one of the fixed `RADAR_NOTE_*` words, or ""
    slot: int = -1  # the still slot of the radar picture, `NO_SLOT` without a camera
    generation: int = 0  # 0 until the first picture


@dataclass(frozen=True, slots=True)
class WindroseView(CardView):
    title: str
    cx: float  # centre of the rose in card pixels
    cy: float
    radius: float  # outer edge
    hole: float  # radius of the calm centre
    rings: tuple[RoseRing, ...]
    segments: tuple[RoseSegment, ...]  # thick arcs, at most 192 (624 in step ranges)
    labels: tuple[RoseLabel, ...]  # N E S W
    ring_labels: tuple[RoseLabel, ...]  # each ring's percentage
    calm_text: str  # the calm share in the centre, `12%`, when the rose has data, else ""
    calm_color: str  # the centre's `#rrggbb`, class 0
    calm_text_color: str
    speed_bars: tuple[RoseBar, ...]  # one per speed entity with data, below the rose
    has_data: bool  # the rose is drawn (an all-calm rose has no arc)
    # "" while the history is unknown, else one of the WINDROSE_NOTE_* words or ""
    note: str


@dataclass(frozen=True, slots=True)
class HorizonView(CardView):
    title: str
    plot: Rect  # the arc box in card pixels; every point and the marker lie inside it
    sunrise_text: str  # "6:31 AM", or "" without a sunrise within a day
    sunset_text: str
    next_text: str  # "Sunset 5:32 PM", the earlier event, or ""
    horizon: Polyline  # the horizon line, empty without data
    day: tuple[Polyline, ...]  # above the line, at most two pieces
    night: tuple[Polyline, ...]  # below the line
    has_marker: bool
    marker_x: float  # the sun on the curve, 0 without a marker
    marker_y: float
    has_data: bool  # `sun.sun` was usable
    # "" or one of the HORIZON_NOTE_* words
    note: str
    # The full card (`present.sky`), in card pixels; the arc fields above are empty with it.
    sky_shapes: tuple[SkyShape, ...] = ()
    sky_discs: tuple[SkyDisc, ...] = ()
    sky_lit: tuple[SkyShape, ...] = ()
    sky_cells: tuple[SkyCell, ...] = ()  # `icon` is a glyph here


@dataclass(frozen=True, slots=True)
class FlowView(CardView):
    title: str
    plot: Rect  # the node area in card pixels; every node and edge lies inside it
    nodes: tuple[FlowNode, ...]  # placed, with their colours; () without usable entities
    edges: tuple[FlowEdge, ...]  # straight, circle centre to circle centre, along the flow
    has_data: bool  # at least one node
    # "" or one of the FLOW_NOTE_* words
    note: str


@dataclass(frozen=True, slots=True)
class CardDelta:
    path: str
    changes: tuple[tuple[str, Any], ...]  # changed field names with their new values


@dataclass(frozen=True, slots=True)
class CardTree:
    paths: tuple[str, ...]
    types: tuple[str, ...]
    parents: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SubtreeUpdate:
    """The paths below `root` that left the tree and those that joined it (D42)."""

    root: str
    removed: tuple[str, ...]  # paths no longer in the tree
    tree: CardTree  # the added paths with their types and parents, parents first
    views: tuple[CardView, ...]  # one per added path, in the same order


def safe_type(node_type: object) -> str:
    """The node's type if it is a registry key, else "unsupported type"."""
    return node_type if isinstance(node_type, str) and node_type in REGISTRY else UNSUPPORTED_TYPE


def diff_fields(old: CardView, new: CardView) -> tuple[tuple[str, Any], ...]:
    """The fields of `new` that differ from `old`, in the view's field order."""
    before = old.fields()
    return tuple((name, value) for name, value in new.fields().items() if before.get(name) != value)


def merge_deltas(
    first: tuple[CardDelta, ...], second: tuple[CardDelta, ...]
) -> tuple[CardDelta, ...]:
    """Deltas in order of first appearance; a later value of the same field wins."""
    merged: dict[str, dict[str, Any]] = {}
    for delta in (*first, *second):
        target = merged.setdefault(delta.path, {})
        target.update(delta.changes)
    return tuple(CardDelta(path, tuple(changes.items())) for path, changes in merged.items())


def merge_structure(
    deltas: tuple[CardDelta, ...],
    subtrees: tuple[SubtreeUpdate, ...],
    new_deltas: tuple[CardDelta, ...],
    new_subtrees: tuple[SubtreeUpdate, ...],
) -> tuple[tuple[CardDelta, ...], tuple[SubtreeUpdate, ...]]:
    """Join a held update with a newer one. A receiver applies the subtrees in order and then the
    deltas, so a held delta for a path that a newer subtree removed or added again is dropped (the
    newer view already holds the current values); the newer deltas follow the held ones."""
    touched = {p for sub in new_subtrees for p in (*sub.removed, *sub.tree.paths)}
    kept = tuple(d for d in deltas if d.path not in touched)
    return merge_deltas(kept, new_deltas), (*subtrees, *new_subtrees)


def tile_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store_state: EntityState | None,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
    *,
    slot: int = NO_SLOT,
    generation: int = 0,
    now: datetime | None = None,
) -> TileView:
    """The view of a tile, or of a card drawn as one with its controls (`is_control_card`), which
    takes a touch on its controls only. A missing entity reads as unavailable and inert."""
    entity = node.fields.get("entity")
    entity_id = entity if isinstance(entity, str) else ""
    if store_state is None:
        style = card_style(UNAVAILABLE, tokens)
        text = "Unavailable"
    else:
        style = card_style(store_state, tokens)
        content = node.fields.get("state_content")
        if content is None and not is_control_card(node):
            content = DEFAULT_CONTENT.get(entity_id.partition(".")[0])
        text = state_content_text(
            store_state, content, registries, translations,
            entity_name(node.fields.get("name"), store_state, entity_id, registries), now,
        )
    own = is_control_card(node)
    if not own and node.fields.get("hide_state") is True:
        text = ""
    colour = None  # a configured colour wins over the theme's rule while the entity is active
    if store_state is not None and state_active(store_state):
        colour = named_colour(node.fields.get("color"), tokens)
    bar = bar_gauge(node, store_state, tokens)
    configured = node.fields.get("icon")
    icon = icon_for(
        configured if isinstance(configured, str) else None,
        store_state,
        registries.entities.get(entity_id),
        entity_id,
    )
    return TileView(
        path=node.path,
        type=TILE_TYPE,
        rect=rect,
        visible=visible,
        interactive=style.interactive and not own,
        style=ViewStyle(style.background, colour or style.icon, style.name_text, style.state_text),
        icon=icon,
        icon_glyph=glyph_for(icon, codepoints or {}),
        name=entity_name(node.fields.get("name"), store_state, entity_id, registries),
        state_text=text,
        controls=tuple(
            replace(control.view, glyph=glyph_for(control.view.icon, codepoints or {}))
            if node.type in ALARM_CARDS else control.view
            for control in build_controls(node, store_state)
        ),
        vertical=node.type == TILE_TYPE and node.fields.get("vertical") is True,
        slot=slot,
        has_still=slot != NO_SLOT and generation > 0,
        bar_level=NO_BAR if bar is None else bar[0],
        bar_color="" if bar is None else bar[1],
        bar_inline=bar is not None and node.fields.get("features_position") == "inline",
    )


def bar_gauge(
    node: CardNode, store_state: EntityState | None, tokens: ThemeTokens
) -> tuple[float, str] | None:
    """(level 0 to 1, colour) of a tile's `bar-gauge` feature, None without one. A battery takes
    its level's colour, any other entity the configured or the primary colour."""
    features = node.fields.get("features")
    if node.type != TILE_TYPE or not isinstance(features, list | tuple):
        return None
    feature = next(
        (f for f in features[:MAX_FEATURES] if isinstance(f, Mapping)
         and f.get("type") == "bar-gauge"), None,
    )
    if feature is None:
        return None
    value = _finite(store_state.state) if store_state is not None else None
    low, high = _finite(feature.get("min")), _finite(feature.get("max"))
    low, high = 0.0 if low is None else low, 100.0 if high is None else high
    level = 0.0
    if value is not None and high > low:
        level = round(min(1.0, max(0.0, (value - low) / (high - low))), 4)
    colour = named_colour(node.fields.get("color"), tokens)
    if colour is None and store_state is not None and (
        store_state.attributes.get("device_class") == "battery"
    ):
        colour = (
            named_colour("green", tokens) if level >= 0.7
            else named_colour("orange", tokens) if level >= 0.3 else named_colour("red", tokens)
        )
    return level, colour or tokens.primary_color


def wants_picture(node: CardNode) -> bool:
    """True for a tile set to show its entity's picture."""
    return node.type == TILE_TYPE and node.fields.get("show_entity_picture") is True


def tile_picture(node: CardNode, store_state: EntityState | None) -> str | None:
    """The uploaded image a tile shows for its entity (a person's photo), else None. Only a strict
    /api/image/serve/ path passes (`image_path`); any other picture leaves the icon."""
    if store_state is None or not wants_picture(node):
        return None
    picture = store_state.attributes.get("entity_picture")
    return image_path(picture) if isinstance(picture, str) else None


def placeholder_view(
    node: CardNode, rect: Rect, visible: bool, tokens: ThemeTokens
) -> PlaceholderView:
    """The view of any card that is not drawn natively yet, or whose config is invalid."""
    name = safe_type(node.type)
    reason = node.reason if isinstance(node.reason, str) and node.reason else REASON_NOT_DRAWN
    return PlaceholderView(
        path=node.path,
        type=PLACEHOLDER_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(
            tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
        ),
        type_name=name,
        reason=clean_text(reason, MAX_REASON),
    )


def _radar_count(node: CardNode, width: float) -> int:
    """The slots of the strip: `hourly_count` (default 12) up to 48 and up to what the width
    holds at `RADAR_MIN_SLOT_WIDTH`, at least 1."""
    raw = node.fields.get("hourly_count")
    wanted = (
        raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 1
        else RADAR_DEFAULT_COUNT
    )
    fits = math.floor(max(width - 2 * RADAR_PAD, 0.0) / RADAR_MIN_SLOT_WIDTH)
    return max(1, min(wanted, RADAR_MAX_COUNT, fits))


def _entry_start(entry: ForecastEntry, zone: tzinfo) -> datetime | None:
    try:
        start = datetime.fromisoformat(entry.datetime)
    except ValueError:
        return None
    try:
        return start.replace(tzinfo=zone) if start.tzinfo is None else start.astimezone(zone)
    except OverflowError:  # year 1 or 9999 does not survive the zone shift: skip the entry
        return None


def _ended(start: datetime, period: timedelta, now: datetime) -> bool | None:
    """Whether the period that began at `start` ended by `now`, compared in UTC so a clock
    change cannot move the end. None when the end cannot be held (the entry is skipped)."""
    try:
        return start.astimezone(UTC) + period <= now
    except OverflowError:
        return None


def _radar_slot(
    entry: ForecastEntry, start: datetime, kind: str, codepoints: Mapping[str, int]
) -> ForecastSlot:
    if kind == "hourly":
        when = time_text(start)
    else:
        when = date_text(start).split(",")[0][:3]
        if kind == "twice_daily" and entry.is_daytime is False:
            when += " night"
    condition = entry.condition
    if condition == "sunny" and entry.is_daytime is False:
        condition = "clear-night"
    icon = (
        icon_for(None, EntityState("weather.forecast", condition), None) if condition else ""
    )
    return ForecastSlot(
        when,
        glyph_for(icon, codepoints) if icon else "",
        "",
        "",
        "",
    )


def radar_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    tokens: ThemeTokens,
    entity_id: str | None,
    state: EntityState | None,
    snapshot: ForecastSnapshot | None,
    now: datetime | None,
    time_zone: str | None,
    codepoints: Mapping[str, int] | None = None,
    *,
    slot: int = NO_SLOT,
    generation: int = 0,
    age: float = 0.0,
    translations: Translations | None = None,
) -> RadarView:
    """The view of the weatherwise card: a frame, the title, the picture of its camera (`slot`, from
    `[cameras] radar`) or a fixed message and, when the card shows the hourly strip (D17), the
    forecast of `entity_id` (`[weather] forecast_entity`, else the first live weather-forecast
    card's entity, default, open to change).

    The kind comes from the forecast held, else from the entity's `supported_features`
    (`forecast_type`); the label says which. Entries whose period has ended before `now` are
    dropped (none are when `now` is None), the rest are shown in order, at most `_radar_count`.
    Hourly times are in Home Assistant's zone, daily ones are day names. A bound never makes a
    `note`: only a missing entity, no forecast feature, a refused or fully past forecast, an
    unavailable entity with nothing held, or no answer yet do. A missing or unavailable entity takes
    the unavailable colours. The card is inert and every text is built here or cleaned."""
    title_raw = node.fields.get("title")
    title = clean_text(title_raw.strip(), MAX_NAME) if isinstance(title_raw, str) else ""
    has_strip = radar_has_strip(node)
    # A card without the strip shows no weather and is not indexed for the entity, so it keeps
    # the normal colours.
    unavailable = has_strip and (
        entity_id is None or state is None or state.state == UNAVAILABLE
    )
    if unavailable:
        card = card_style(UNAVAILABLE, tokens)
        style = ViewStyle(card.background, card.icon, card.name_text, card.state_text)
    else:
        style = ViewStyle(
            tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
        )
    label = ""
    note = ""
    slots: tuple[ForecastSlot, ...] = ()
    if has_strip:
        held: EntityForecast | None = None
        if snapshot is not None and entity_id is not None:
            held = next((f for f in snapshot.forecasts if f.entity_id == entity_id), None)
        features = state.attributes.get("supported_features") if state is not None else None
        kind = held.forecast_type if held is not None else forecast_type(features)
        if kind in RADAR_LABELS:
            label = RADAR_LABELS[kind]
        if entity_id is None or state is None:  # no card names one, or Home Assistant lacks it
            note = RADAR_NOTE_NO_ENTITY
        elif held is not None and kind in _RADAR_PERIODS:
            slots = _radar_slots(
                node, rect, held, state, now, time_zone, codepoints or {}, translations
            )
            if any(shown.time_text == RADAR_NEXT_HOURS for shown in slots):
                label = ""  # the slot says it
            note = "" if slots else RADAR_NOTE_UNAVAILABLE
        elif (
            snapshot is not None and entity_id in snapshot.unsupported
        ) or (state is not None and not unavailable and kind is None and features is not None):
            note = RADAR_NOTE_UNSUPPORTED
        elif unavailable or (snapshot is not None and entity_id in snapshot.errors):
            note = RADAR_NOTE_UNAVAILABLE
        else:
            note = RADAR_NOTE_WAITING
    if slot == NO_SLOT:
        message = RADAR_MESSAGE
    elif not generation:
        message = RADAR_MESSAGE_WAITING
    else:
        message = RADAR_MESSAGE_OLD if age > RADAR_OLD_SECONDS else ""
    return RadarView(
        path=node.path, type=RADAR_TYPE, rect=rect, visible=visible, interactive=False,
        style=style, title=title,
        message=message,
        strip_label=label, slots=slots, note=note, slot=slot, generation=generation,
    )


def _radar_slots(
    node: CardNode,
    rect: Rect,
    held: EntityForecast,
    state: EntityState | None,
    now: datetime | None,
    time_zone: str | None,
    codepoints: Mapping[str, int],
    translations: Translations | None,
) -> tuple[ForecastSlot, ...]:
    zone = load_zone(time_zone) or UTC
    unit = state.attributes.get("temperature_unit") if state is not None else None
    period = timedelta(hours=_RADAR_PERIODS[held.forecast_type])
    dated: list[tuple[datetime, ForecastEntry]] = []
    for entry in held.entries:
        start = _entry_start(entry, zone)
        if start is None:
            continue
        if now is not None:
            ended = _ended(start, period, now)
            if ended is None or ended:
                continue
        # Neither a usable temperature nor a condition: no slot.
        if measure_text(entry.temperature, unit, 0) == "" and entry.condition is None:
            continue
        dated.append((start, entry))
    dated.sort(key=lambda pair: pair[0])
    out: list[ForecastSlot] = []
    for start, entry in dated[: _radar_count(node, rect.width)]:
        base = _radar_slot(entry, start, held.forecast_type, codepoints)
        temperature = measure_text(entry.temperature, unit, 0)
        if temperature == "" and entry.condition is not None:  # the condition in words instead
            temperature = state_text(
                EntityState("weather.forecast", entry.condition), None, translations
            )
            if held.forecast_type == "twice_daily" and len(held.entries) == 1:
                base = replace(base, time_text=RADAR_NEXT_HOURS)
        out.append(replace(
            base,
            temperature_text=temperature,
            low_text=measure_text(entry.templow, unit, 0),
            precipitation_text=measure_text(entry.precipitation_probability, "%", 0),
        ))
    return tuple(out)


def container_view(
    node: CardNode, rect: Rect, visible: bool, tokens: ThemeTokens, child_paths: tuple[str, ...]
) -> ContainerView:
    """The view of a stack, grid or vertical-stack-in-card: a transparent, inert rectangle that
    names its children. Nothing from the store reaches it; from the config only its `title`."""
    title = node.fields.get("title")
    return ContainerView(
        path=node.path,
        type=CONTAINER_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(TRANSPARENT, tokens.state_icon, tokens.primary_text, tokens.secondary_text),
        child_paths=child_paths,
        title=clean_text(title.strip(), MAX_NAME) if isinstance(title, str) else "",
    )


_LOG_LINES: Final = {
    "view": "views: view badge that is not an entity badge is not drawn; skipped",
    "weather_forecast": "views: weather-forecast draws current conditions only, not its forecast",
    "gauge_range": "views: gauge min is not below max; the needle stays at the start",
    "clock_zone": "views: clock time_zone is not a known zone; using the next zone",
    "picture_glance_cut": "views: picture-glance entities cut to the bound; the rest not drawn",
}


def _log_once(kind: str) -> None:
    if kind in _logged:
        return
    _logged.add(kind)
    log.warning(
        "%s",
        _LOG_LINES.get(
            kind, "views: heading badge of a type other than entity is not drawn; skipped"
        ),
    )


def _bounded(value: object) -> list[object]:
    return list(value[:MAX_ITEMS]) if isinstance(value, list | tuple) else []


def _touch(item: ItemView, index: int, taps: Mapping[int, ItemTap]) -> ItemView:
    """The item with its key and, when it takes a tap, the index the GUI reports."""
    tap = taps.get(index)
    if tap is None:
        return item
    return replace(item, index=-1 if tap.spec is None else index, key=tap.key)


def _is_entity_badge(badge: object) -> bool:
    if isinstance(badge, str):
        return True
    if not isinstance(badge, Mapping):
        return False
    kind = badge.get("type")
    return kind is None or kind == "entity"


def heading_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    ctx: EvalContext,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
    keep: Collection[str] = (),
    now: datetime | None = None,
) -> HeadingView:
    """The view of a heading: text, optional icon and the visible entity badges.

    Only entity badges are drawn. A non-map, non-string badge or one of another type is skipped and
    one fixed line is logged for the process. The text colour follows the style (title in
    primary-text-color, subtitle in secondary-text-color; UNVERIFIED against hui-heading-card).

    `keep` names badges whose `visibility` the importer cut short (`badges[2]`, `entities[0]`, the
    index in that list): such a badge stays visible, as a card does."""
    fields_ = node.fields
    taps = item_taps(node, store)
    drawn: list[tuple[int, object]] = []
    for index, (name, badge) in enumerate(heading_badges(fields_)):
        if _is_entity_badge(badge):
            if name in keep and isinstance(badge, Mapping):
                badge = {k: v for k, v in badge.items() if k != "visibility"}
            drawn.append((index, badge))
        else:
            _log_once("type")
    items = tuple(
        _touch(entity_item(
            badge,
            store,
            registries,
            tokens,
            translations,
            codepoints,
            show_name=False,
            show_state=not (isinstance(badge, Mapping) and badge.get("show_state") is False),
            show_icon=not (isinstance(badge, Mapping) and badge.get("show_icon") is False),
            now=now,
            defaults=True,
        ), index, taps)
        for index, badge in drawn[:MAX_ITEMS]
        if visible_items((badge,), store, ctx)
    )
    text = fields_.get("heading")
    style = fields_.get("heading_style")
    subtitle = style == STYLE_SUBTITLE
    configured = fields_.get("icon")
    icon = icon_for(configured if isinstance(configured, str) else None, None, None, "")
    return HeadingView(
        path=node.path,
        type=HEADING_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(
            TRANSPARENT,
            tokens.state_icon,
            tokens.secondary_text if subtitle else tokens.primary_text,
            tokens.secondary_text,
        ),
        heading=clean_text(text.strip(), MAX_NAME) if isinstance(text, str) else "",
        heading_style=STYLE_SUBTITLE if subtitle else STYLE_TITLE,
        icon=icon,
        icon_glyph=glyph_for(icon, codepoints or {}),
        items=items,
    )


def badge_shown(
    node: CardNode, store: EntityStore, ctx: EvalContext, keep: Collection[str] = ()
) -> bool:
    """Whether a view badge is drawn: not a placeholder and its `visibility` holds (host = its
    entity). A badge named in `keep` (its conditions cut short by the importer) stays visible."""
    if node.card_class is CardClass.PLACEHOLDER:
        return False
    if node.path in keep:
        return True
    host = node.fields.get("entity")
    return evaluate(node.visibility, host if isinstance(host, str) else None, store, ctx)


def badges_view(
    row: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    ctx: EvalContext,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
    keep: Collection[str] = (),
    now: datetime | None = None,
) -> BadgesView:
    """The view of the view-badges `row`, whose children are the badges: the visible entity
    badges, in config order.

    At most `MAX_ITEMS` badges are considered. A placeholder badge is skipped and one fixed line
    is logged for the process."""
    items: list[ItemView] = []
    taps = item_taps(row, store)
    for index, node in enumerate(row.children[:MAX_ITEMS]):
        if node.card_class is CardClass.PLACEHOLDER:
            _log_once("view")
            continue
        if not badge_shown(node, store, ctx, keep):
            continue
        fields_ = node.fields
        items.append(
            _touch(entity_item(
                fields_,
                store,
                registries,
                tokens,
                translations,
                codepoints,
                show_name=fields_.get("show_name") is True,
                show_state=fields_.get("show_state") is not False,
                show_icon=fields_.get("show_icon") is not False,
                now=now,
                defaults=True,
            ), index, taps)
        )
    return BadgesView(
        path=row.path,
        type=BADGES_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(TRANSPARENT, tokens.state_icon, tokens.primary_text, tokens.secondary_text),
        items=tuple(items),
    )


def _flag(value: object) -> bool:
    return value is not False


def glance_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
) -> GlanceView:
    """The view of a glance: a title and a grid of name, icon and state per entity.

    show_name, show_state and show_icon default to true; a per-entity `show_state: false` is
    honoured. Entity `visibility` is not evaluated (a glance entity has no schema for it)."""
    fields_ = node.fields
    entities = glance_elements(fields_)
    show_name = _flag(fields_.get("show_name"))
    show_state = _flag(fields_.get("show_state"))
    show_icon = _flag(fields_.get("show_icon"))
    taps = item_taps(node, store)
    items = tuple(
        _touch(entity_item(
            element,
            store,
            registries,
            tokens,
            translations,
            codepoints,
            show_name=show_name,
            show_state=show_state
            and not (isinstance(element, Mapping) and element.get("show_state") is False),
            show_icon=show_icon,
        ), index, taps)
        for index, element in enumerate(entities)
    )
    title = fields_.get("title")
    return GlanceView(
        path=node.path,
        type=GLANCE_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(tokens.card_background, tokens.state_icon, tokens.primary_text,
                        tokens.secondary_text),
        title=clean_text(title.strip(), MAX_NAME) if isinstance(title, str) else "",
        columns=glance_columns(fields_.get("columns"), len(items)),
        items=items,
    )


def entities_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    ctx: EvalContext,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
    now: datetime | None = None,
) -> EntitiesView:
    """The view of an entities card: title, optional icon and its rows (`rows.build_rows`).

    A row takes a tap, and its controls their own touch. It uses the card background."""
    fields_ = node.fields
    title = fields_.get("title")
    configured = fields_.get("icon")
    icon = icon_for(configured if isinstance(configured, str) else None, None, None, "")
    taps = item_taps(node, store)
    return EntitiesView(
        path=node.path,
        type=ENTITIES_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(
            tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
        ),
        title=clean_text(title.strip(), MAX_NAME) if isinstance(title, str) else "",
        icon=icon,
        icon_glyph=glyph_for(icon, codepoints or {}),
        items=build_rows(fields_.get("entities"), store, registries, tokens, ctx, translations,
                         codepoints, row_controls(node, store), now,
                         lambda row, index: _touch(row, index, taps)),
    )


# --- the bubble-card room button (ha_card_bubble src/) -------------------------------------------

_LEGACY_KEYS: Final = ("show_state", "show_attribute", "attribute", "show_last_changed",
                       "show_last_updated")
_ALIASES: Final = {"last-changed": "last_changed", "last-updated": "last_updated"}


def _opt(config: Mapping[str, Any], key: str, default: object) -> object:
    """`config[key] ?? default`."""
    value = config.get(key)
    return default if value is None else value


def content_keys(config: Mapping[str, Any], entity_id: str, *, card: bool) -> list[str]:
    """The state line keys of a card or sub-button config, as tools/state-content.js
    `resolveStateContent` (:134-146): `state_content` wins, else the legacy `show_*` keys, else a
    `button_type: state` card shows what Home Assistant does for the domain.
    An empty list is no line."""
    content = config.get("state_content")
    if content is not None:
        raw = [content] if isinstance(content, str) else _bounded(content)
        keys = [item.strip() for item in raw if isinstance(item, str) and item.strip()]
        return [_ALIASES.get(k, k) for k in keys]
    if any(config.get(key) is not None for key in _LEGACY_KEYS):
        state_button = card and config.get("button_type") == "state"
        out: list[str] = []
        if _opt(config, "show_state", state_button):
            out.append("state")
        attribute = config.get("attribute")
        attribute = attribute.strip() if isinstance(attribute, str) else ""
        shown_attribute = _opt(config, "show_attribute", state_button) and attribute
        changed = ["last_changed"] if _opt(config, "show_last_changed", False) else []
        updated = ["last_updated"] if _opt(config, "show_last_updated", False) else []
        if card:  # state-content.js:97-107: attribute, then the times
            out += ([attribute] if shown_attribute else []) + changed + updated
        else:  # the times, then the attribute (:108-114)
            out += changed + updated + ([attribute] if shown_attribute else [])
        return out
    if not card or config.get("button_type") != "state":
        return []
    return list(DEFAULT_CONTENT.get(entity_id.partition(".")[0], ("state",)))


def _line(
    config: Mapping[str, Any],
    entity_id: str,
    store: EntityStore,
    registries: Registries,
    translations: Translations | None,
    name: str,
    *,
    card: bool,
    now: datetime | None,
) -> str:
    keys = content_keys(config, entity_id, card=card)
    if not keys or not entity_id:
        return ""
    state = store.get(entity_id)
    if state is None:
        return "Unavailable"
    return clean_text(
        state_content_text(state, keys, registries, translations, name, now), MAX_TEXT
    )


def sub_button_configs(raw: object) -> list[tuple[str, Mapping[str, Any]]]:
    """The (name, config) of each sub-button, `main` before `bottom`, at most MAX_SUB_BUTTONS
    positions looked at. A list is the main section (sub-button/changes.js:15-17); the name is
    the path under the card (`sub_button[2]`, `sub_button.bottom[0]`), the key the importer's
    side table uses. A group (`group` key) or a non-map is skipped."""
    sections: list[tuple[str, object]]
    if isinstance(raw, Mapping):
        sections = [(f"sub_button.{key}", raw.get(key)) for key in ("main", "bottom")]
    else:
        sections = [("sub_button", raw)]
    out: list[tuple[str, Mapping[str, Any]]] = []
    budget = MAX_SUB_BUTTONS
    for prefix, items in sections:
        taken = _bounded(items)[:budget]
        budget -= len(taken)
        for index, item in enumerate(taken):
            if isinstance(item, Mapping) and not isinstance(item.get("group"), list | tuple):
                out.append((f"{prefix}[{index}]", item))
    return out


def acts(node: CardNode) -> bool:
    """Whether a press on the card, not on one of its controls, does something."""
    return any(
        entry.spec.kind not in ("none", "refused") and not entry.path.startswith("controls[")
        for entry in node.actions
    )


# tools/utils.js isStateOn and isStateRequiringAttention of the fork.
_BUBBLE_ON: Final = frozenset({
    "on", "open", "opening", "closing", "cleaning", "true", "home", "playing", "locked",
    "unlocked", "occupied", "available", "running", "active", "connected", "online", "mowing",
    "edgecut", "starting", "heat", "cool", "dry", "heat_cool", "fan_only", "auto", "alarm",
    "error",
})


def _bubble_fill(
    fields_: Mapping[str, Any], state: EntityState | None, tokens: ThemeTokens
) -> str | None:
    """The fill of a `button_type: switch` button (the default with an entity) while it is on, as
    changes.js changeButton; None otherwise. A light takes the accent colour too."""
    if state is None or (fields_.get("button_type") or "switch") != "switch":
        return None
    raw = state.state.lower()
    if raw in ("unlocked", "error"):
        return tokens.error
    unit = state.attributes.get("unit_of_measurement")
    if state.entity_id.startswith("water_heater."):
        on = raw not in ("off", "unknown", UNAVAILABLE)
    else:
        on = raw in _BUBBLE_ON or bool(_finite(raw)) or (
            isinstance(unit, str) and "\u00b0" in unit
        )
    if not on or raw == UNAVAILABLE:
        return None
    return tokens.accent_color


def bubble_button_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    ctx: EvalContext,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
    keep: Collection[str] = (),
    now: datetime | None = None,
) -> BubbleButtonView:
    """The view of a bubble-card room button; see the module docstring for the field rules.

    `keep` names sub-buttons whose `visibility` the importer cut short (`sub_button[1]`,
    `sub_button.main[0]`): such a sub-button stays shown. A card with no `entity` (a name-only
    button) takes the neutral colours and an empty state line; an entity the store does not know
    reads unavailable and inert."""
    fields_ = node.fields
    entity = fields_.get("entity")
    entity_id = entity if isinstance(entity, str) else ""
    state = store.get(entity_id) if entity_id else None
    entry = registries.entities.get(entity_id)
    style = card_style(state if entity_id and state is not None else
                       UNAVAILABLE if entity_id else "unknown", tokens, room=True)
    name = entity_name(fields_.get("name"), state, entity_id, registries)
    configured = fields_.get("icon")
    icon = icon_for(configured if isinstance(configured, str) else None, state, entry, entity_id)
    subs: list[SubButtonView] = []
    for sub_name, config in sub_button_configs(fields_.get("sub_button")):
        own = config.get("entity") if "entity" in config else entity_id
        sub_id = own if isinstance(own, str) else ""
        sub_state = store.get(sub_id) if sub_id else None
        sub_icon = config.get("icon")
        resolved = icon_for(
            sub_icon if isinstance(sub_icon, str) else None,
            sub_state,
            registries.entities.get(sub_id),
            sub_id,
        )
        show_icon = _flag(config.get("show_icon"))
        shown = sub_name in keep or evaluate(config.get("visibility"), sub_id or None, store, ctx)
        subs.append(
            SubButtonView(
                icon=resolved if show_icon else "",
                icon_glyph=glyph_for(resolved, codepoints or {}) if show_icon else "",
                state_text=_line(
                    config, sub_id, store, registries, translations,
                    entity_name(config.get("name"), sub_state, sub_id, registries),
                    card=False, now=now,
                ),
                shown=shown,
                color=tokens.primary_text,
            )
        )
    show_icon = _flag(fields_.get("show_icon"))
    drawn = ViewStyle(style.background, style.icon, style.name_text, style.state_text)
    slider = is_bubble_slider(node)
    fill = None if slider else _bubble_fill(fields_, state, tokens)
    if fill is not None:  # the icon has the accent colour otherwise
        drawn = ViewStyle(fill, *(tokens.primary_text,) * 3)
    elif slider and not style.dimmed:  # over its own blue fill
        drawn = ViewStyle(style.background, *(tokens.primary_text,) * 3)
    return BubbleButtonView(
        path=node.path,
        type=BUBBLE_TYPE,
        rect=rect,
        visible=visible,
        interactive=style.interactive and acts(node) and not slider,
        style=drawn,
        icon=icon if show_icon else "",
        icon_glyph=glyph_for(icon, codepoints or {}) if show_icon else "",
        name=name if _flag(fields_.get("show_name")) else "",
        state_text=_line(
            {**fields_, "button_type": "state"} if slider else fields_,
            entity_id, store, registries, translations, name, card=True, now=now,
        ),
        sub_buttons=tuple(subs),
        controls=tuple(c.view for c in build_controls(node, state)[:1]) if slider else (),
    )


def clock_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    tokens: ThemeTokens,
    now: datetime | None,
    ha_zone: str | None = None,
) -> ClockView:
    """The view of a clock card: the text only, formatted here from the injected `now`.

    The zone is the card's own `time_zone` if it names a known zone, else `ha_zone` (Home
    Assistant's, once known), else the host's local zone (D43). An unknown card zone is logged
    once with fixed words and skipped. The date is what the card's `date_format` tokens ask for,
    and empty without them. With no `now` the texts are empty. The card is inert."""
    config = node.fields
    card_zone = config.get("time_zone")
    if card_zone not in (None, "") and load_zone(card_zone) is None:
        _log_once("clock_zone")
    seconds = config.get("show_seconds") is True
    if now is None:
        time, date = "", ""
    else:
        local = local_time(now, resolve_zone(card_zone, ha_zone))
        time = time_text(local, config.get("time_format"), seconds)
        date = parts_date_text(local, config.get("date_format"))
    size = config.get("clock_size")
    time_size, date_size = CLOCK_SIZES.get(
        size if isinstance(size, str) else "", CLOCK_SIZES["small"]
    )
    # A card of fewer rows than the size wants still shows both lines.
    fit = min(1.0, max(0.1, rect.height / ((time_size + date_size) * 1.25 + 2)))
    return ClockView(
        path=node.path,
        type=CLOCK_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(
            TRANSPARENT if config.get("no_background") is True else tokens.card_background,
            tokens.state_icon, tokens.primary_text, tokens.secondary_text,
        ),
        time_size=round(time_size * fit, 1),
        date_size=round(date_size * fit, 1),
        time_text=time,
        date_text=date,
        show_seconds=seconds,
    )


def markdown_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    tokens: ThemeTokens,
    result: TemplateResult | None,
) -> MarkdownView:
    """The view of a markdown card: `content` tokenized into blocks of plain word runs.

    Content without Jinja is tokenized as given and `result` is not read. Templated content is the
    last text of `result` (kept while `result.stale`, which sets `template_stale`). A result with an
    error gives no blocks and the fixed `TEMPLATE_ERROR`; no result yet gives no blocks and
    `template_stale`. `text_only` draws on a transparent background. `show_empty` is not evaluated
    (default, open to change: the card stays visible). The card is inert."""
    config = node.fields
    content = config.get("content")
    stale = False
    error = ""
    text = ""
    if isinstance(content, str) and has_template(content):
        if result is None:
            stale = True
        elif result.error:
            error = TEMPLATE_ERROR
        else:
            stale = result.stale
            text = result.text or ""
    elif isinstance(content, str):
        text = content
    title = config.get("title")
    return MarkdownView(
        path=node.path,
        type=MARKDOWN_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(
            TRANSPARENT if config.get("text_only") is True else tokens.card_background,
            tokens.state_icon,
            tokens.primary_text,
            tokens.secondary_text,
        ),
        title=clean_text(title.strip(), MAX_NAME) if isinstance(title, str) else "",
        blocks=tokenize(text).blocks if text else (),
        template_stale=stale,
        error_text=error,
    )


def weather_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
) -> WeatherView:
    """The view of a weather-forecast card: current conditions only (see the module docstring).

    An entity the store does not know, or one that is unavailable, reads as "Unavailable" with no
    temperature or humidity and takes the unavailable colours."""
    config = node.fields
    entity = config.get("entity")
    entity_id = entity if isinstance(entity, str) else ""
    state = store.get(entity_id) if entity_id else None
    entry = registries.entities.get(entity_id)
    if config.get("show_forecast") is not False:
        _log_once("weather_forecast")
    if state is None:
        style = card_style(UNAVAILABLE, tokens)
        condition = "Unavailable"
        attributes: Mapping[str, Any] = {}
    else:
        style = card_style(state, tokens)
        condition = state_text(state, entry, translations)
        attributes = state.attributes
    icon = icon_for(None, state, entry, entity_id)
    rounded = 0 if config.get("round_temperature") is True else None
    return WeatherView(
        path=node.path,
        type=WEATHER_TYPE,
        rect=rect,
        visible=visible,
        interactive=style.interactive and acts(node),
        style=ViewStyle(
            style.background, WEATHER_COLOURS.get(state.state if state else "", style.icon),
            style.name_text, style.state_text,
        ),
        icon=icon,
        icon_glyph=glyph_for(icon, codepoints or {}),
        name=entity_name(config.get("name"), state, entity_id, registries),
        state_text=condition,
        temperature_text=measure_text(
            attributes.get("temperature"), attributes.get("temperature_unit"), rounded
        ),
        humidity_text=measure_text(attributes.get("humidity"), "%"),
    )


def still_age_text(age_seconds: float) -> str:
    """The age marker of a still: "" under 30 s, "N s" under 60 s, then "N min", then "N h".
    Fixed words; a negative or non-finite age reads as fresh."""
    if not isinstance(age_seconds, int | float) or isinstance(age_seconds, bool):
        return ""
    if not age_seconds == age_seconds or age_seconds < STILL_AGE_SHOWN:  # NaN or young
        return ""
    age = min(age_seconds, MAX_STILL_AGE)
    if age < 60:
        return f"{int(age)} s"
    if age < 3600:
        return f"{int(age // 60)} min"
    return f"{int(age // 3600)} h"


def picture_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store_state: EntityState | None,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
    *,
    slot: int = 0,
    generation: int = 0,
    age_seconds: float = 0.0,
    allowlisted: bool = False,
) -> PictureView:
    """The view of a picture-entity card of a camera. A missing entity reads as unavailable."""
    config = node.fields
    entity = config.get("entity")
    entity_id = entity if isinstance(entity, str) else ""
    if store_state is None:
        style = card_style(UNAVAILABLE, tokens)
        text = "Unavailable"
    else:
        style = card_style(store_state, tokens)
        text = state_text(store_state, registries.entities.get(entity_id), translations)
    icon = icon_for(None, store_state, registries.entities.get(entity_id), entity_id)
    generation = generation if isinstance(generation, int) and generation > 0 else 0
    return PictureView(
        path=node.path,
        type=PICTURE_TYPE,
        rect=rect,
        visible=visible,
        interactive=acts(node),  # a tap shows the camera alone, or its information
        style=ViewStyle(style.background, style.icon, style.name_text, style.state_text),
        slot=slot,
        generation=generation,
        has_still=generation > 0,
        age_text=still_age_text(age_seconds) if generation > 0 else "",
        name=entity_name(config.get("name"), store_state, entity_id, registries),
        state_text=text,
        show_name=config.get("show_name") is not False,
        show_state=config.get("show_state") is not False,
        allowlisted=allowlisted,
        icon_glyph=glyph_for(icon, codepoints or {}),
    )


def picture_glance_image(node: CardNode) -> str | None:
    """The uploaded image path of a picture-glance card that the panel may fetch, else None.

    Only `image` is read, and only a strict /api/image/serve/ path passes (`image_path`). When
    `camera_image`, `image_entity` or `state_image` is set, Home Assistant shows that instead, so
    the card has no image path (a stated gap, default, open to change)."""
    fields_ = node.fields
    if any(fields_.get(key) for key in ("camera_image", "image_entity", "state_image")):
        return None
    return image_path(fields_.get("image"))


def picture_glance_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
    *,
    slot: int = NO_SLOT,
    generation: int = 0,
) -> PictureGlanceView:
    """The view of a picture-glance card: its title and the entity icons with state. The icons
    take a tap (`present.taps`), the image none.

    The image itself is the still of `slot`; without one the image area stays empty. A missing
    entity reads as Unavailable in the disabled colours (D40). As in Home Assistant, a state text
    is shown only when `show_state` is true on the card or on the entity; else the icon alone
    shows the state by its colour. `fit_mode` is "contain" or "fill" only when the card says
    exactly that, else "cover"."""
    fields_ = node.fields
    elements = glance_elements(fields_)
    if len(elements) > MAX_PICTURE_GLANCE_ITEMS:
        _log_once("picture_glance_cut")
    show_state = fields_.get("show_state") is True
    taps = item_taps(node, store)
    items = tuple(
        _touch(entity_item(
            element, store, registries, tokens, translations, codepoints,
            show_state=show_state or (
                isinstance(element, Mapping) and element.get("show_state") is True
            ),
        ), index, taps)
        for index, element in enumerate(elements[:MAX_PICTURE_GLANCE_ITEMS])
    )
    title = fields_.get("title")
    fit_mode = fields_.get("fit_mode")
    generation = generation if isinstance(generation, int) and generation > 0 else 0
    return PictureGlanceView(
        path=node.path,
        type=PICTURE_GLANCE_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(tokens.card_background, tokens.state_icon, tokens.primary_text,
                        tokens.secondary_text),
        title=clean_text(title.strip(), MAX_NAME) if isinstance(title, str) else "",
        items=items,
        slot=slot,
        generation=generation,
        has_still=generation > 0,
        icon_glyph=glyph_for(PICTURE_GLANCE_EMPTY_ICON, codepoints or {}),
        fit_mode=fit_mode if fit_mode in ("contain", "fill") else "cover",
    )


def map_entity(node: CardNode) -> str:
    """The entity a map card shows: the first of its `entities`, or "" for none."""
    entities = node.fields.get("entities")
    first = entities[0] if isinstance(entities, list | tuple) and entities else None
    if isinstance(first, Mapping):
        first = first.get("entity")
    return first if isinstance(first, str) else ""


def map_spot(state: EntityState | None) -> MapSpot | None:
    """The tile and the spot of an entity with usable `latitude` and `longitude`, else None."""
    if state is None:
        return None
    place = place_of(state.attributes.get("latitude"), state.attributes.get("longitude"))
    if place is None:
        return None
    zoom, column, row, x, y = best_tile(place)
    source = tile_source(zoom, column, row)
    if source is None:
        return None
    metres = _finite(state.attributes.get("radius"))  # a zone
    if metres is None:
        metres = _finite(state.attributes.get("gps_accuracy"))
    width = tile_metres(place.latitude, zoom)
    radius = min(max(metres or 0.0, 0.0) / width, 1.0) if width > 0 else 0.0
    return MapSpot(place, source, x, y, radius)


def map_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    state: EntityState | None,
    spot: MapSpot | None,
    registries: Registries,
    tokens: ThemeTokens,
    translations: Translations | None = None,
    *,
    slot: int = NO_SLOT,
    generation: int = 0,
    home: Place | None = None,
    miles: bool = False,
    now: datetime | None = None,
) -> MapView:
    """The view of a map card. `spot` is `map_spot(state)`; `slot` is `NO_SLOT` when no tile is
    fetched for it. A missing entity reads as Unavailable."""
    generation = generation if isinstance(generation, int) and generation > 0 else 0
    if state is None:
        text, changed = "Unavailable", ""
    else:
        text = state_text(state, registries.entities.get(state.entity_id), translations)
        changed = ""
        if now is not None and state.last_changed > 0:
            changed = age_text(now.timestamp() - state.last_changed)
    if spot is None:
        note = MAP_NOTE_NONE
    else:
        note = MAP_NOTE_OFF if slot == NO_SLOT else MAP_NOTE_WAITING
    return MapView(
        path=node.path,
        type=MAP_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(tokens.card_background, tokens.state_icon, tokens.primary_text,
                        tokens.secondary_text),
        slot=slot,
        generation=generation,
        has_still=generation > 0,
        pin_x=spot.x if spot is not None else 0.0,
        pin_y=spot.y if spot is not None else 0.0,
        pin_radius=spot.radius if spot is not None else 0.0,
        state_text=text,
        distance_text=(
            distance_text(distance_m(home, spot.place), miles)
            if home is not None and spot is not None else ""
        ),
        changed_text=changed,
        note=note,
    )


def _house(
    node: CardNode, rect: Rect, taps: Mapping[int, ItemTap],
) -> tuple[tuple[HomeBox, ...], tuple[HomeRoom, ...], Camera]:
    """What of the home card no state changes: its boxes, its rooms and its camera."""
    boxes: list[dict[str, float]] = []
    colors: list[str] = []
    for entry in (node.fields.get("boxes") or ())[:MAX_BOXES]:
        box = metres(entry, ("x", "y", "z", "sx", "sy", "sz"))
        if box is not None:
            boxes.append(box)
            colors.append(parse_colour(entry.get("color"), WALL_COLOR))
    rooms: list[HomeRoom] = []
    focus = node.fields.get("focus")
    near: list[dict[str, float]] = []
    for index, entry in enumerate((node.fields.get("rooms") or ())[:MAX_RECTS]):
        spot, tap = metres(entry, ("x", "z", "w", "d")), taps.get(index)
        if spot is not None and focus and entry.get("area") == focus:
            near.append({
                "x": spot["x"] + spot["w"] / 2, "y": 0.0, "z": spot["z"] + spot["d"] / 2,
                "sx": spot["w"] + 2 * HOME_FOCUS_METRES, "sy": 0.0,
                "sz": spot["d"] + 2 * HOME_FOCUS_METRES,
            })
        if spot is not None and tap is not None:
            rooms.append(
                HomeRoom(**spot, index=-1 if tap.spec is None else index, key=tap.key)
            )
    scale, centre_x, centre_z = fit(near or boxes, rect.width, rect.height)
    return (
        tuple(HomeBox(**box, color=color) for box, color in zip(boxes, colors, strict=True)),
        tuple(rooms),
        Camera(min(scale, HOME_MAX_SCALE), centre_x, centre_z, rect.width, rect.height),
    )


def home_view(
    node: CardNode, rect: Rect, visible: bool, store: EntityStore, registries: Registries,
    tokens: ThemeTokens, translations: Translations | None,
    codepoints: Mapping[str, int] | None, taps: Mapping[int, ItemTap],
    last: HomeView | None = None,
) -> HomeView:
    """The view of the home card. `taps` is `item_taps(node, store)`: a room rectangle without
    an entry there is left out, one whose tap is None takes no touch. With a `focus`, the area
    of a room of the card, the camera is centred on that area's rectangles and shows them with
    `HOME_FOCUS_METRES` around them; otherwise, and for an area of no room, the whole house.
    `last` is the view made of this same node before: when the rectangle is the same too, the
    house and the camera are taken from it, so a new state only reads the states."""
    if last is not None and last.rect == rect:
        boxes, rooms = last.home_boxes, last.home_rooms
        camera = Camera(last.home_scale, last.home_x, last.home_z, rect.width, rect.height)
    else:
        boxes, rooms, camera = _house(node, rect, taps)
    state = home_state(
        node.fields, camera, store, registries, tokens, translations, codepoints, taps
    )
    note = node.fields.get("note")
    return HomeView(
        path=node.path,
        type=HOME_TYPE,
        rect=rect,
        visible=visible,
        interactive=False,
        style=ViewStyle(tokens.card_background, tokens.state_icon, tokens.primary_text,
                        tokens.secondary_text),
        home_boxes=boxes,
        home_rooms=rooms,
        home_scale=camera.scale,
        home_x=camera.x,
        home_z=camera.z,
        home_yaw=HOME_YAW,
        home_pitch=HOME_PITCH,
        note=clean_text(note, MAX_TEXT) if isinstance(note, str) else "",
        home_lamps=state.lamps,
        home_glows=state.glows,
        home_screens=state.screens,
        home_marks=state.marks,
        home_labels=state.labels,
    )


_GAUGE_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_SEVERITY_KEYS: Final = ("green", "yellow", "red")


def _finite(value: object) -> float | None:
    """`value` as a finite float; None for a bool, a non-number or NaN and infinities."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    if isinstance(value, str):
        text = value.strip()
        if len(text) > MAX_TEXT or not _GAUGE_NUMBER.fullmatch(text):
            return None
        value = text
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _fraction(value: float, low: float, high: float) -> float:
    """Where `value` lies between `low` and `high`, within 0..1; 0 for an empty range."""
    if not low < high or value <= low:
        return 0.0
    if value >= high:
        return 1.0
    span = high - low
    if math.isfinite(span):
        result = (value - low) / span
    else:  # the span overflowed: halve every term
        result = (value / 2 - low / 2) / (high / 2 - low / 2)
    return min(1.0, max(0.0, result)) if math.isfinite(result) else 0.0


def _gauge_segments(raw: object, tokens: ThemeTokens) -> list[tuple[float, str, str]]:
    """(from, colour, label) of the valid segments, at most MAX_SEGMENTS, sorted by `from`."""
    variables = {
        "success-color": tokens.success_color, "warning-color": tokens.warning_color,
        "info-color": tokens.info_color, "error-color": tokens.error,
        "primary-color": tokens.primary_color,
    }
    out: list[tuple[float, str, str]] = []
    for segment in _bounded(raw)[:MAX_SEGMENTS]:
        if not isinstance(segment, Mapping):
            continue
        start = _finite(segment.get("from"))
        if start is None:
            continue
        label = segment.get("label")
        out.append((
            start,
            parse_colour(segment.get("color"), tokens.info_color, variables),
            clean_text(label.strip(), MAX_SEGMENT_LABEL) if isinstance(label, str) else "",
        ))
    out.sort(key=lambda item: item[0])
    return out


def _gauge_severity(raw: object, tokens: ThemeTokens) -> list[tuple[float, str]]:
    """(from, colour) of the severity map, sorted; [] unless every set key is a finite number."""
    if not isinstance(raw, Mapping):
        return []
    colours = {
        "green": tokens.success_color, "yellow": tokens.warning_color, "red": tokens.error,
    }
    out: list[tuple[float, str]] = []
    for key in _SEVERITY_KEYS:
        if key in raw:
            number = _finite(raw[key])
            if number is None:
                return []
            out.append((number, colours[key]))
    out.sort(key=lambda item: item[0])
    return out


def _gauge_levels(
    starts: list[tuple[float, str, str]], low: float, high: float, tokens: ThemeTokens
) -> tuple[GaugeLevel, ...]:
    """Bands from sorted (from, colour, label); the part below the first `from` is `info`."""
    levels: list[GaugeLevel] = []
    fractions = [_fraction(value, low, high) for value, _c, _l in starts]
    if starts and fractions[0] > 0:
        levels.append(GaugeLevel(0.0, fractions[0], tokens.info_color, ""))
    for index, (_value, colour, label) in enumerate(starts):
        end = fractions[index + 1] if index + 1 < len(starts) else 1.0
        levels.append(GaugeLevel(fractions[index], end, colour, label))
    if not levels:
        levels.append(GaugeLevel(0.0, 1.0, tokens.info_color, ""))
    return tuple(levels)


def _gauge_value_colour(
    value: float,
    segments: list[tuple[float, str, str]],
    severity: list[tuple[float, str]],
    tokens: ThemeTokens,
) -> str:
    """The frontend's order without a needle: segments, then severity, then normal (info)."""
    if segments:
        chosen = tokens.info_color
        for start, colour, _label in segments:
            if value >= start:
                chosen = colour
        return chosen
    if severity:
        if value < severity[0][0]:
            return tokens.info_color
        chosen = severity[0][1]
        for start, colour in severity:
            if value >= start:
                chosen = colour
        return chosen
    return tokens.info_color


def gauge_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store_state: EntityState | None,
    registries: Registries,
    tokens: ThemeTokens,
) -> GaugeView:
    """The view of a gauge card.

    The value is the state, or the `attribute` when set; `min` and `max` default to 0 and 100 and
    a pair with min >= max gives fraction 0 (logged once). An entity that is missing, unavailable,
    unknown, off or not numeric is not `available`: the fixed state word, the disabled text colour
    and the state icon colour for the arc and needle, never red (D40). Severity red applies only to
    a real number."""
    config = node.fields
    entity = config.get("entity")
    entity_id = entity if isinstance(entity, str) else ""
    name = entity_name(config.get("name"), store_state, entity_id, registries)
    raw = store_state.state if store_state is not None else "unavailable"
    number: float | None = None
    shown: object = None  # the value as the entity gave it, so "60" does not become "60.0"
    unit = config.get("unit")
    if raw not in ("unavailable", "unknown", "off") and store_state is not None:
        attribute = config.get("attribute")
        if isinstance(attribute, str) and attribute:
            shown = store_state.attributes.get(attribute)
        else:
            shown = raw
            if not isinstance(unit, str):
                unit = store_state.attributes.get("unit_of_measurement")
        number = _finite(shown)
    needle = config.get("needle") is True
    if number is None:
        word = {"off": "Off", "unknown": "Unknown"}.get(raw, "Unavailable")
        if raw not in ("unavailable", "unknown", "off") and store_state is not None:
            word = "Unknown"
        style = card_style("off" if raw == "off" else UNAVAILABLE, tokens)
        return GaugeView(
            path=node.path, type=GAUGE_TYPE, rect=rect, visible=visible, interactive=False,
            style=ViewStyle(style.background, style.icon, style.name_text, style.state_text),
            name=name, value_text=word, fraction=0.0, needle=needle,
            value_color=tokens.state_icon, levels=(), available=False,
        )  # fmt: skip
    low = _finite(config.get("min"))
    high = _finite(config.get("max"))
    low = 0.0 if low is None else low
    high = 100.0 if high is None else high
    if not low < high:
        _log_once("gauge_range")
    entry = registries.entities.get(entity_id)
    precision = entry.display_precision if entry is not None else None
    segments = _gauge_segments(config.get("segments"), tokens)
    severity = _gauge_severity(config.get("severity"), tokens)
    if needle:
        starts = segments or [(value, colour, "") for value, colour in severity]
        levels = _gauge_levels(starts, low, high, tokens)
        colour = tokens.info_color
    else:
        levels = ()
        colour = _gauge_value_colour(number, segments, severity, tokens)
    style = card_style(store_state, tokens)
    return GaugeView(
        path=node.path, type=GAUGE_TYPE, rect=rect, visible=visible,
        interactive=style.interactive and acts(node),
        style=ViewStyle(style.background, style.icon, style.name_text, style.state_text),
        name=name,
        value_text=measure_text(shown, unit, precision) or "Unknown",
        fraction=_fraction(number, low, high), needle=needle, value_color=colour,
        levels=levels, available=True,
    )  # fmt: skip


def _y_ticks(
    labels: tuple[tuple[float, str], ...], span: tuple[float, float], box: ChartBox, unit: str = ""
) -> tuple[GraphTick, ...]:
    low, high = span
    return tuple(
        GraphTick(round(box.y + box.height * (1 - (value - low) / (high - low)), 2), text + unit)
        for value, text in labels
    )


def _graph_box(
    width: float, height: float, has_title: bool, legend: bool, dual: bool = False
) -> ChartBox:
    top = GRAPH_PAD + (GRAPH_TITLE_HEIGHT if has_title else 0.0)
    # `has_title`: a title or an age note, which stands on the same line.
    bottom = GRAPH_PAD + GRAPH_X_LABEL_HEIGHT + (GRAPH_LEGEND_HEIGHT if legend else 0.0)
    left = GRAPH_Y_DUAL_WIDTH if dual else GRAPH_Y_LABEL_WIDTH
    right = GRAPH_Y_DUAL_WIDTH if dual else 0.0
    return ChartBox(
        GRAPH_PAD + left,
        top,
        max(0.0, width - 2 * GRAPH_PAD - left - right),
        max(0.0, height - top - bottom),
    )


def graph_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    tokens: ThemeTokens,
    snapshot: Mapping[tuple[str, str], tuple[StatPoint, ...]],
    fetched_at: float | None,
    time_zone: str | None,
    registries: Registries | None = None,
    note: str = "",
) -> GraphView:
    """The view of a statistics-graph card from the fetched series (C56, E20).

    The time range ends at `fetched_at` (epoch seconds, the fetch time, not the live clock, so an
    idle panel sends no deltas) and starts `days_to_show` days earlier. Series follow the card's
    entities in order, one per (entity, stat type) the snapshot holds, at most `MAX_GRAPH_SERIES`;
    a name is the configured name, else the friendly name, else the id, with the stat type added
    when the card has more than one. Colours come from `GRAPH_PALETTE`. Coordinates come from
    `present.charts`, so they are finite and inside `plot`. Without a fetch time or any usable
    point `has_data` is false and there are no polylines, labels or ticks.

    Two axes: when the series that draw a line have exactly two units between them, each one
    known, the card sets no `unit` or `max_y_axis` and the plot keeps `GRAPH_DUAL_MIN_PLOT`, the
    first series' unit gets the left axis and the other unit the right one (`y_labels_right`),
    each over its own values. A `min_y_axis` is the bottom of the left axis and the right one
    starts at the round step at or below it (with `fit_y_data` each still widens to its own
    values), so a card can start both at 0; the frontend, with its one axis, starts both series
    at that value too. The right labels stand on the left axis's grid
    lines (`charts.matched_axis`). A side's labels take the series colour when that side has one
    series (`y_color`, `y_color_right`)."""
    config = node.fields
    _period, types, days = stat_params(config)
    title_raw = config.get("title")
    title = clean_text(title_raw.strip(), MAX_NAME) if isinstance(title_raw, str) else ""
    legend = config.get("hide_legend") is not True
    picked: list[tuple[str, tuple[StatPoint, ...], str]] = []
    for sid, configured in card_entities(config):
        for stat_type in types:
            points = snapshot.get((sid, stat_type))
            if not points:
                continue
            name = entity_name(configured, store.get(sid), sid, registries)
            if len(types) > 1:
                name = clean_text(f"{name} {stat_type}", MAX_NAME)
            picked.append((name, points, _series_unit(store.get(sid))))
    picked = picked[:MAX_GRAPH_SERIES]
    end = fetched_at if fetched_at is not None and math.isfinite(fetched_at) else None
    t_range = (end - days * 86400.0, end) if end is not None else None
    # Whether a series draws a line does not depend on the span or the box.
    units = list(dict.fromkeys(
        unit for _name, points, unit in picked
        if t_range and series_polylines(points, t_range, (0.0, 1.0), ChartBox(0.0, 0.0, 1.0, 1.0))
    ))
    own = config.get("unit")
    dual = (
        len(units) == 2
        and all(units)
        and not (isinstance(own, str) and own.strip())
        and config.get("max_y_axis") is None
        and rect.width - 2 * GRAPH_PAD - 2 * GRAPH_Y_DUAL_WIDTH >= GRAPH_DUAL_MIN_PLOT
    )
    box = ChartBox(
        *sane_box(_graph_box(rect.width, rect.height, bool(title or note), legend, dual))
    )
    plot = Rect(box.x, box.y, box.width, box.height)
    series: list[GraphSeries] = []
    y_labels: tuple[GraphTick, ...] = ()
    y_labels_right: tuple[GraphTick, ...] = ()
    x_ticks: tuple[GraphTick, ...] = ()
    if t_range and picked:
        spans: dict[str, tuple[float, float]] = {}
        if dual:
            floor = _finite(config.get("min_y_axis"))
            left, right = (
                y_range(
                    [p.value for _name, points, unit in picked if unit == side for p in points],
                    floor, None, config.get("fit_y_data") is True,
                )
                for side in units
            )
            left, labels = nice_axis(left, floor is None)
            right, right_labels = matched_axis(right, len(labels) - 1)
            spans = {units[0]: left, units[1]: right}
        else:
            span = y_range(
                [p.value for _name, points, _unit in picked for p in points],
                _finite(config.get("min_y_axis")),
                _finite(config.get("max_y_axis")),
                config.get("fit_y_data") is True,
            )
            left, labels = nice_axis(
                span, _finite(config.get("min_y_axis")) is None,
                _finite(config.get("max_y_axis")) is None,
            )
        for index, (name, points, unit) in enumerate(picked):
            lines = series_polylines(points, t_range, spans.get(unit, left), box)
            series.append(GraphSeries(
                name, GRAPH_PALETTE[index % len(GRAPH_PALETTE)],
                tuple(line.points for line in lines),
            ))
        if any(item.polylines for item in series):
            if dual:
                y_labels = _y_ticks(labels, left, box, _unit_suffix(units[0]))
                suffix = _unit_suffix(units[1])
                y_labels_right = tuple(
                    GraphTick(tick.pos, text + suffix)
                    for tick, (_value, text) in zip(y_labels, right_labels, strict=True)
                )
            else:
                shared = _graph_unit(config, [sid for sid, _name in card_entities(config)], store)
                y_labels = _y_ticks(labels, left, box, shared)
            x_ticks = tuple(GraphTick(x, text) for x, text in time_ticks(
                t_range, box, time_zone or "UTC"))
    has_data = any(item.polylines for item in series)
    y_colors = ["", ""]
    if dual and has_data:
        for side, unit in enumerate(units):
            mine = [item.color for item, drawn in zip(series, picked, strict=True)
                    if drawn[2] == unit]
            y_colors[side] = mine[0] if len(mine) == 1 else ""
    return GraphView(
        path=node.path, type=GRAPH_TYPE, rect=rect, visible=visible, interactive=False,
        style=ViewStyle(
            tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
        ),
        title=title, plot=plot, series=tuple(series) if has_data else (),
        y_labels=y_labels, x_ticks=x_ticks, show_legend=legend, has_data=has_data,
        note=note, y_labels_right=y_labels_right, y_color=y_colors[0], y_color_right=y_colors[1],
    )


def _series_unit(state: EntityState | None) -> str:
    """The entity's unit, cleaned and capped; "" when it is not known."""
    unit = state.attributes.get("unit_of_measurement") if state else None
    return clean_text(unit.strip(), MAX_AXIS_UNIT) if isinstance(unit, str) else ""


def _unit_suffix(text: str) -> str:
    return text if text in ("%", "\u00b0") else f" {text}"


def _graph_unit(config: Mapping[str, Any], ids: list[str], store: EntityStore) -> str:
    """The unit after the value labels: the card's `unit`, else the one every entity has; ""
    when they differ or one is not known."""
    own = config.get("unit")
    if isinstance(own, str) and own.strip():
        units: set[object] = {own}
    else:
        states = [store.get(sid) for sid in ids]
        units = {s.attributes.get("unit_of_measurement") if s else None for s in states}
    unit = units.pop() if len(units) == 1 else None
    if not isinstance(unit, str) or not unit.strip():
        return ""
    return _unit_suffix(clean_text(unit.strip(), MAX_AXIS_UNIT))


def _hourly_sums(
    snapshot: EnergySnapshot, ids: tuple[str, ...], start: float, end: float
) -> dict[float, float]:
    """The summed `change` of `ids` per hour start inside [start, end), each value finite,
    at least 0 and at most `MAX_KWH` (the split treats negatives as 0 too)."""
    sums: dict[float, float] = {}
    for sid in dict.fromkeys(ids):
        for point in snapshot.series.get((sid, "change"), ()):
            t = point.t
            value = point.value
            if (
                not isinstance(t, int | float) or not math.isfinite(t) or not start <= t < end
                or isinstance(value, bool) or not isinstance(value, int | float)
                or not math.isfinite(value)
            ):
                continue
            sums[t] = min(sums.get(t, 0.0) + min(max(float(value), 0.0), MAX_KWH), MAX_KWH)
    return sums


def energy_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    tokens: ThemeTokens,
    snapshot: EnergySnapshot | None,
    time_zone: str | None,
    now: datetime | None = None,
    note: str = "",
) -> EnergyView:
    """The view of an energy-usage-graph card from today's energy statistics (C56, E18).

    Per hour the summed `change` of each prefs group goes through `split_hour`. The bars follow
    the frontend: `to_battery` and `to_grid` are the summed charge and export drawn below zero
    (the frontend negates both; the design text names only `to_grid`), then `used_solar`,
    `used_battery` and `used_grid` above it. The day window is the snapshot's. Coordinates come
    from `present.charts` (`y_range` with zero included, then `stacked_bars` and `time_ticks`),
    so they are finite and inside `plot`. The legend lists the categories with a bar. Without a
    snapshot or any usable hour `has_data` is false and there are no bars, labels, ticks or
    legend. `show_legend` is false only when the card sets `show_legend: false`, as the frontend
    does; then the plot box is taller, as for a statistics graph without a legend."""
    title_raw = node.fields.get("title")
    title = clean_text(title_raw.strip(), MAX_NAME) if isinstance(title_raw, str) else ""
    show_legend = node.fields.get("show_legend") is not False
    box = ChartBox(*sane_box(_graph_box(rect.width, rect.height, bool(title or note), show_legend)))
    plot = Rect(box.x, box.y, box.width, box.height)
    bars: tuple[Bar, ...] = ()
    legend: tuple[EnergyLegendEntry, ...] = ()
    y_labels: tuple[GraphTick, ...] = ()
    x_ticks: tuple[GraphTick, ...] = ()
    if snapshot is not None and (now is None or now < snapshot.day_end):  # not yesterday's bars
        t_range = (snapshot.day_start.timestamp(), snapshot.day_end.timestamp())
        prefs = snapshot.prefs
        sums = {
            name: _hourly_sums(snapshot, ids, *t_range)
            for name, ids in (
                ("from_grid", prefs.from_grid), ("to_grid", prefs.to_grid),
                ("solar", prefs.solar), ("to_battery", prefs.to_battery),
                ("from_battery", prefs.from_battery),
            )
        }  # fmt: skip
        hours = sorted({t for per in sums.values() for t in per})[-MAX_BARS:]
        buckets: list[tuple[float, tuple[tuple[float | None, str], ...]]] = []
        extremes: list[float | None] = []
        for t in hours:
            got = {name: per.get(t, 0.0) for name, per in sums.items()}
            split = split_hour(
                got["from_grid"], got["to_grid"], got["solar"], got["to_battery"],
                got["from_battery"],
            )
            values = {
                "to_battery": -got["to_battery"], "to_grid": -got["to_grid"],
                "used_solar": split.used_solar, "used_battery": split.used_battery,
                "used_grid": split.used_grid,
            }  # fmt: skip
            buckets.append((t, tuple((values[n], c) for n, _word, c in ENERGY_CATEGORIES)))
            extremes.append(sum(v for v in values.values() if v > 0))
            extremes.append(sum(v for v in values.values() if v < 0))
        span, labels = nice_axis(y_range(extremes, include_zero=True))
        bars = stacked_bars(buckets, t_range, span, box)
        if bars:
            drawn = {seg.color for bar in bars for seg in bar.segments}
            legend = tuple(
                EnergyLegendEntry(word, color)
                for _name, word, color in ENERGY_CATEGORIES
                if color in drawn
            )
            y_labels = _y_ticks(labels, span, box, " kWh")
            x_ticks = tuple(GraphTick(x, text) for x, text in time_ticks(
                t_range, box, time_zone or "UTC"))
    return EnergyView(
        path=node.path, type=ENERGY_TYPE, rect=rect, visible=visible, interactive=False,
        style=ViewStyle(
            tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
        ),
        title=title, plot=plot, bars=bars, legend=legend, y_labels=y_labels, x_ticks=x_ticks,
        show_legend=show_legend, has_data=bool(bars), note=note,
    )


def _event_span(
    event: CalendarEvent, zone: tzinfo
) -> tuple[bool, datetime, date, date, datetime | None, datetime | None] | None:
    """(all_day, start instant, first day, last day, local start, local end) of an event, the
    days being local and inclusive. An all-day end is exclusive; a timed event ending exactly at
    local midnight does not cover that day. None when a time does not parse or lies outside the
    range datetime can hold (the event is skipped)."""
    try:
        if event.all_day:
            first = date.fromisoformat(event.start[:10])
            end = date.fromisoformat(event.end[:10])
            last = max(first, end - timedelta(days=1))
            return True, datetime.combine(first, time(), tzinfo=zone), first, last, None, None
        start = datetime.fromisoformat(event.start)
        end_at = datetime.fromisoformat(event.end)
        start = start if start.tzinfo else start.replace(tzinfo=UTC)
        end_at = end_at if end_at.tzinfo else end_at.replace(tzinfo=UTC)
        local_start, local_end = start.astimezone(zone), end_at.astimezone(zone)
        last = local_end.date()
        if local_end > local_start and local_end.time() == time():
            last -= timedelta(days=1)
    except (ValueError, OverflowError):
        return None
    return False, start, local_start.date(), last, local_start, local_end


def calendar_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    tokens: ThemeTokens,
    snapshot: CalendarSnapshot | None,
    time_zone: str | None,
    now: datetime | None = None,
) -> CalendarView:
    """The view of a calendar card: the seven-day list of its own calendars' events (E19, M3.9).

    Events are grouped by local day inside the snapshot's window (days without events get no
    heading); all-day events come first, then timed ones by start, then by summary (a timed
    event continuing from an earlier day is timed, so it follows the all-day events). A multi-day
    event appears on each day it covers inside the window: all-day and middle days show `All day`,
    the first day shows the start (and the end when it is the same day), the last day shows
    "Until <end>". Day labels are fixed English names and times 12 hour, as the clock card. At most
    `MAX_CALENDAR_ROWS` rows; a heading is added only with room for its first event. The colour is
    `GRAPH_PALETTE` by the calendar's index on the card, as the frontend does by index; the
    registry's calendar colour option is ignored (a stated gap). A calendar of the card that
    reported an error sets the fixed `CALENDAR_ERROR`; otherwise events dropped by a bound or for
    a date that cannot be held, or a card listing more entries than are read, set the fixed
    `CALENDAR_CUT`, so a cut list never passes for a whole one. `now` drops the days before today
    (an old snapshot still holds them) and marks today's rows, so the view changes with the
    snapshot and at local midnight; a snapshot whose window has wholly passed is never called
    empty. The card is inert; every text is cleaned again."""
    title_raw = node.fields.get("title")
    title = clean_text(title_raw.strip(), MAX_NAME) if isinstance(title_raw, str) else ""
    zone = load_zone(time_zone) or UTC
    calendars = card_calendars(node)
    rows: list[CalendarRow] = []
    error = ""
    known_empty = False
    today = now.astimezone(zone).date() if now is not None else None
    if snapshot is not None:
        error = CALENDAR_ERROR if any(c in snapshot.errors for c in calendars) else ""
        by_id = dict(snapshot.events)
        # Empty is known only when every calendar of the card answered (a cut sets `error`).
        known_empty = all(c in by_id or c in snapshot.errors for c in calendars)
        raw = node.fields.get("entities")
        listed = len(raw) if isinstance(raw, (list, tuple)) else 0
        cut = snapshot.truncated or (len(calendars) == MAX_CALENDARS and listed > MAX_CALENDARS)
        first_day = snapshot.window[0].astimezone(zone).date()
        last_day = snapshot.window[1].astimezone(zone).date() - timedelta(days=1)
        if today is not None:
            first_day = max(first_day, today)
        known_empty = known_empty and first_day <= last_day
        days: dict[date, list[tuple[Any, ...]]] = {}
        for index, calendar in enumerate(calendars):
            for event in by_id.get(calendar, ()):
                span = _event_span(event, zone)
                if span is None:
                    cut = True
                    continue
                all_day, start, first, last, local_start, local_end = span
                summary = clean_text(event.summary, MAX_SUMMARY).strip() or CALENDAR_NO_TITLE
                location = clean_text(event.location, MAX_LOCATION).strip()
                color = GRAPH_PALETTE[index % len(GRAPH_PALETTE)]
                day = max(first, first_day)
                while day <= min(last, last_day):
                    if all_day or local_start is None or local_end is None:
                        text = CALENDAR_ALL_DAY
                    elif day == first and day == last:
                        text = f"{time_text(local_start)} - {time_text(local_end)}"
                    elif day == first:
                        text = time_text(local_start)
                    elif day == last:
                        text = f"Until {time_text(local_end)}"
                    else:
                        text = CALENDAR_ALL_DAY
                    key = (not all_day, start, summary, index)
                    days.setdefault(day, []).append(
                        (key, CalendarRow(ROW_EVENT, summary, text, location, color))
                    )
                    day += timedelta(days=1)
        for day in sorted(days):
            when = "today" if day == today else ""
            if len(rows) + 2 > MAX_CALENDAR_ROWS:
                cut = True
                break
            weekday, _, date_part = date_text(datetime.combine(day, time())).partition(", ")
            name = CALENDAR_TODAY if when == "today" else weekday
            rows.append(CalendarRow(ROW_DAY, name, date_part, "", "", when))
            for _key, row in sorted(days[day], key=lambda pair: pair[0]):
                if len(rows) >= MAX_CALENDAR_ROWS:
                    cut = True
                    break
                rows.append(replace(row, when=when))
        if cut and not error:
            error = CALENDAR_CUT
    return CalendarView(
        path=node.path, type=CALENDAR_TYPE, rect=rect, visible=visible, interactive=False,
        style=ViewStyle(
            tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
        ),
        title=title, rows=tuple(rows), error=error, has_data=bool(rows),
        empty_text=CALENDAR_EMPTY if known_empty and not rows and not error else "",
    )


# One cached binning per windrose card path and per further speed bar: (snapshot, unit,
# compensation, direction id, speed id, hours, scale, bins or range counts). The scale holds the
# output unit and the step ranges. The snapshot is compared by identity, so 40000 points are never
# compared or binned again on a wind sensor change.
RoseCache = dict[str, tuple[Any, ...]]


def _history_series(snapshot: HistorySnapshot, entity_id: str, hours: int) -> HistorySeries | None:
    """The series of `entity_id` for `hours`, else the one fetched for the longest period (two
    cards sharing a sensor are fetched once, with the longer period), else None (unknown)."""
    exact = snapshot.get(entity_id, hours)
    if exact is not None:
        return exact
    longest = max(
        (key for key in snapshot.series if key[0] == entity_id), key=lambda key: key[1],
        default=None,
    )
    return snapshot.series[longest] if longest is not None else None


def _rose_inputs(
    node: CardNode, store: EntityStore, snapshot: HistorySnapshot | None
) -> tuple[HistorySeries, HistorySeries, str | None, float, str, str, int, bool] | str:
    """The inputs of a binning, or the note that explains why there are none."""
    direction_id, speed_id = rose_entities(node.fields)
    if direction_id is None or speed_id is None:
        return WINDROSE_NOTE_UNSUPPORTED
    hours, cut = history_hours(node.fields)
    if snapshot is None:
        return ""
    direction = _history_series(snapshot, direction_id, hours)
    speed = _history_series(snapshot, speed_id, hours)
    if direction is None or speed is None:
        return ""
    state = store.get(speed_id)
    unit = state.attributes.get("unit_of_measurement") if state is not None else None
    if not known_unit(unit):
        return WINDROSE_NOTE_UNSUPPORTED
    wind = node.fields.get("wind_direction_entity")
    raw = wind.get("direction_compensation") if isinstance(wind, Mapping) else None
    comp = (_finite(raw) if isinstance(raw, int | float) else None) or 0.0
    return direction, speed, str(unit), comp, direction_id, speed_id, hours, cut


def windrose_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    tokens: ThemeTokens,
    snapshot: HistorySnapshot | None,
    cache: RoseCache | None = None,
) -> WindroseView:
    """The view of a windrose card from the fetched history (M3.10, C56).

    Direction and speed series of the card's entities are binned by `present.rose.bin_wind` with the
    speed unit of the speed sensor's `unit_of_measurement` (an unknown unit is never guessed: the
    note says so) and the Beaufort table of the entity's `output_speed_unit`, or by `count_ranges`
    when that entity asks for step ranges. Each speed bar counts into what its own entity asks for
    (`speed_scale`), its unit label cut to `MAX_UNIT`. The geometry comes from `rose_geometry`
    inside the card box, so it is finite and clamped. `cache` (the presenter's, one entry per card
    path and further speed bar) keeps the bins of the last snapshot, so a wind sensor change that
    alters neither the snapshot nor the unit bins nothing. Notes are fixed words: "" while either
    series is unknown, `No wind history` when the history is known and holds no usable sample, `Some
    wind history is missing` when a fetch was truncated, the period was cut to the fetch bound or
    more than `MAX_ROSE_SAMPLES` points were cut, `Wind data not supported` for an unusable unit or
    an `attribute` entity."""
    title_raw = node.fields.get("title")
    title = clean_text(title_raw.strip(), MAX_NAME) if isinstance(title_raw, str) else ""
    top = GRAPH_PAD + (GRAPH_TITLE_HEIGHT if title else 0.0)
    # A short card keeps its rose and drops the last bars.
    room = rect.height - top - GRAPH_PAD - ROSE_LEAST
    speeds = rose_speeds(node.fields)[:max(0, int(room // ROSE_BAR_HEIGHT))]
    bars_height = len(speeds) * ROSE_BAR_HEIGHT
    box = ChartBox(*sane_box(ChartBox(
        GRAPH_PAD, top, max(0.0, rect.width - 2 * GRAPH_PAD),
        max(0.0, rect.height - top - GRAPH_PAD - bars_height),
    )))
    bins: RoseBins | RangeCounts | None = None
    speed_bars: list[RoseBar] = []
    note = ""
    inputs = _rose_inputs(node, store, snapshot)
    if isinstance(inputs, str):
        note = inputs
    else:
        direction, speed, unit, comp, direction_id, speed_id, hours, cut = inputs

        def binned(
            slot: str, series: HistorySeries, unit: str | None, sid: str, asked: SpeedScale
        ) -> RoseBins | RangeCounts | None:
            key = (snapshot, unit, comp, direction_id, sid, hours, asked)
            hit = cache.get(slot) if cache is not None else None
            if hit is not None and hit[0] is key[0] and hit[1:7] == key[1:]:
                return cast("RoseBins | RangeCounts | None", hit[7])
            turns = [(p.t, p.state) for p in direction.points]
            winds = [(p.t, p.state) for p in series.points]
            made = (
                count_ranges(turns, winds, unit, comp, asked) if asked.step
                else bin_wind(turns, winds, unit, comp, output_unit=asked.unit)
            )
            if cache is not None:
                cache[slot] = (*key, made)
            return made

        # The rose is counted as its own entity asks, like that entity's bar (the card's).
        rose_scale = speed_scale(rose_speed_item(node.fields))
        bins = binned(node.path, speed, unit, speed_id, rose_scale)
        for entity_id, config in speeds:
            state = store.get(entity_id)
            attributes = state.attributes if state is not None else {}
            series = speed if entity_id == speed_id else (
                _history_series(snapshot, entity_id, hours) if snapshot is not None else None
            )
            asked = speed_scale(config)
            found: RoseBins | RangeCounts | None = None
            if entity_id == speed_id and asked == rose_scale:
                found = bins
            elif series is not None:
                other = unit if entity_id == speed_id else attributes.get("unit_of_measurement")
                found = binned(
                    f"{node.path}#{entity_id}#{asked.unit}:{asked.step}:{asked.max}", series,
                    other if isinstance(other, str) else None, entity_id, asked,
                )
            if found is None or found.total == 0:
                continue
            name = config.get("name") or attributes.get("friendly_name")
            # A label of custom ranges would name the Beaufort classes drawn in their place.
            label = None if custom_ranges(config) else config.get("output_speed_unit_label")
            name = clean_text(name, MAX_NAME) if isinstance(name, str) else ""
            # Cut as a unit: the QML gives the name the width the unit leaves.
            label = clean_text(label, MAX_UNIT) if isinstance(label, str) else ""
            top_of_bar = box.y + box.height + len(speed_bars) * ROSE_BAR_HEIGHT
            full = config.get("windspeed_bar_full") is not False
            scale = str(config.get("bar_render_scale") or "")
            speed_bars.append(
                step_bar(
                    found, name, box.x, top_of_bar, box.width, full, scale, unit_label=label
                ) if isinstance(found, RangeCounts) else rose_bar(
                    found, name, box.x, top_of_bar, box.width, full, scale,
                    output_unit=asked.unit, unit_label=label,
                )
            )
        if cut or direction.truncated or speed.truncated or max(
            len(direction.points), len(speed.points)
        ) > MAX_ROSE_SAMPLES:
            note = WINDROSE_NOTE_CUT
        elif bins is None or bins.total == 0:
            note = WINDROSE_NOTE_EMPTY
    geometry = rose_geometry(bins if bins is not None else empty_bins(), box)
    drawn = geometry.radius > 0
    calm = beaufort_color(0)
    return WindroseView(
        path=node.path, type=WINDROSE_TYPE, rect=rect, visible=visible, interactive=False,
        style=ViewStyle(
            tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
        ),
        title=title, cx=geometry.cx, cy=geometry.cy, radius=geometry.radius, hole=geometry.hole,
        rings=geometry.rings, segments=geometry.segments, labels=geometry.labels,
        ring_labels=geometry.ring_labels,
        calm_text=f"{round(geometry.calm_percent)}%" if drawn else "",
        calm_color=calm, calm_text_color=text_color_on(calm),
        speed_bars=tuple(speed_bars) if drawn else (),
        has_data=drawn, note=note,
    )


def horizon_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    tokens: ThemeTokens,
    ha_zone: str | None = None,
    now: datetime | None = None,
    place: Place | None = None,
    codepoints: Mapping[str, int] | None = None,
) -> HorizonView:
    """The view of a horizon card (M3.10, C56).

    With `now` and Home Assistant's location (`place`) it is the full card of `present.sky`.
    Without them it is a simple arc from `sun.sun`, which does not depend on the clock. Times are
    in `ha_zone` (Home Assistant's, UTC when unknown)."""
    title_raw = node.fields.get("title")
    title = clean_text(title_raw.strip(), MAX_NAME) if isinstance(title_raw, str) else ""
    top = GRAPH_PAD + (GRAPH_TITLE_HEIGHT if title else 0.0)
    x, y, w, h = sane_box(ChartBox(
        GRAPH_PAD, top, max(0.0, rect.width - 2 * GRAPH_PAD),
        max(0.0, rect.height - top - GRAPH_PAD - HORIZON_TEXT_HEIGHT),
    ))
    box = ChartBox(x, y, w, h)
    style = ViewStyle(
        tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
    )
    zone = load_zone(ha_zone) or UTC
    if now is not None and place is not None:
        raised = node.fields.get("elevation")
        drawn = sky(
            now, place if raised is None else replace(place, height=max(0.0, float(raised))), zone,
            ChartBox(HORIZON_PADDING, HORIZON_PADDING + (HORIZON_TITLE_HEIGHT if title else 0.0),
                     max(0.0, rect.width - 2 * HORIZON_PADDING), max(0.0, rect.height)),
            node.fields.get("fields"), node.fields.get("moon") is not False,
        )
        cells = tuple(
            replace(c, icon=glyph_for(c.icon, codepoints or {}) if c.icon else "")
            for c in drawn.cells
        )
        return HorizonView(
            path=node.path, type=HORIZON_TYPE, rect=rect, visible=visible, interactive=False,
            style=style, title=title, plot=Rect(x, y, w, h), sunrise_text="", sunset_text="",
            next_text="", horizon=Polyline(()), day=(), night=(), has_marker=False,
            marker_x=0.0, marker_y=0.0, has_data=True, note="",
            sky_shapes=drawn.shapes, sky_discs=drawn.discs, sky_lit=drawn.lit, sky_cells=cells,
        )
    times = sun_times(store.get("sun.sun"), zone)
    if times is None:
        return HorizonView(
            path=node.path, type=HORIZON_TYPE, rect=rect, visible=visible, interactive=False,
            style=style, title=title, plot=Rect(x, y, w, h), sunrise_text="", sunset_text="",
            next_text="", horizon=Polyline(()), day=(), night=(), has_marker=False,
            marker_x=0.0, marker_y=0.0, has_data=False, note=HORIZON_NOTE_UNAVAILABLE,
        )
    arc = sun_arc(times, box)
    events = [(label, at) for label, at in (("Sunrise", times.rising), ("Sunset", times.setting))
              if at is not None]
    soonest = min(events, key=lambda event: event[1], default=None)
    marker = arc.marker
    return HorizonView(
        path=node.path, type=HORIZON_TYPE, rect=rect, visible=visible, interactive=False,
        style=style, title=title, plot=Rect(x, y, w, h),
        sunrise_text=time_text(times.rising) if times.rising is not None else "",
        sunset_text=time_text(times.setting) if times.setting is not None else "",
        next_text=f"{soonest[0]} {time_text(soonest[1])}" if soonest is not None else "",
        horizon=arc.horizon, day=arc.day, night=arc.night, has_marker=marker is not None,
        marker_x=marker[0] if marker is not None else 0.0,
        marker_y=marker[1] if marker is not None else 0.0, has_data=True,
        note="" if events else HORIZON_NOTE_NO_EVENT,
    )


def flow_view(
    node: CardNode,
    rect: Rect,
    visible: bool,
    store: EntityStore,
    registries: Registries,
    tokens: ThemeTokens,
    codepoints: Mapping[str, int] | None = None,
) -> FlowView:
    """The view of a power flow card (M3.10, C56): node values and flows from the store.

    Nothing here reads the clock. Every node and edge stays inside the plot box under the padding.
    A node whose entity is unavailable, unknown or missing, and a home value that cannot be
    summed, use the disabled text colour, never red (D40)."""
    title_raw = node.fields.get("title")
    title = clean_text(title_raw.strip(), MAX_NAME) if isinstance(title_raw, str) else ""
    top = GRAPH_PAD + (GRAPH_TITLE_HEIGHT if title else 0.0)
    x, y, w, h = sane_box(ChartBox(
        GRAPH_PAD, top, max(0.0, rect.width - 2 * GRAPH_PAD),
        max(0.0, rect.height - top - GRAPH_PAD),
    ))
    style = ViewStyle(
        tokens.card_background, tokens.state_icon, tokens.primary_text, tokens.secondary_text
    )
    data = read_flow(node.fields, store, registries)
    placed, edges = flow_geometry(data.nodes, ChartBox(x, y, w, h), data.flows, node.fields)
    coloured = tuple(
        replace(
            n,
            name_color=tokens.secondary_text if n.available else tokens.disabled_text,
            value_color=tokens.primary_text if n.available else tokens.disabled_text,
            icon_color=n.color if n.available else tokens.disabled_text,
            color=n.color if n.available else tokens.disabled_text,
            icon_glyph=glyph_for(n.icon, codepoints or {})
            or glyph_for(FLOW_ICONS[n.key.rstrip("0123456789")], codepoints or {}),
        )
        for n in placed
    )
    note = FLOW_NOTE_CUT if data.cut else "" if coloured else FLOW_NOTE_EMPTY
    return FlowView(
        path=node.path, type=FLOW_TYPE, rect=rect, visible=visible, interactive=False,
        style=style, title=title, plot=Rect(x, y, w, h), nodes=coloured, edges=edges,
        has_data=bool(coloured), note=note,
    )
