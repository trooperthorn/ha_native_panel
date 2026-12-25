"""The main view: Tile, Heading, Glance, Entities, Container, Placeholder; engine geometry."""

import dataclasses
import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from test_layer_screens import QML_DIR, Loaded, _frame

from hapanel.engine.config import Config
from hapanel.engine.layer import Content
from hapanel.engine.present.charts import Bar, BarSegment, Polyline
from hapanel.engine.present.faces import ClimateView, MediaView
from hapanel.engine.present.flow import FlowEdge, FlowNode
from hapanel.engine.present.items import ItemView
from hapanel.engine.present.receiver import DigitBar, Readout, ReceiverView
from hapanel.engine.present.remote import RemoteKey, RemoteView
from hapanel.engine.present.rose import (
    RoseBar,
    RoseBarCell,
    RoseLabel,
    RoseRing,
    RoseSegment,
)
from hapanel.engine.present.views import (
    BadgesView,
    BubbleButtonView,
    CalendarRow,
    CalendarView,
    CardTree,
    CardView,
    ClockView,
    ContainerView,
    EnergyLegendEntry,
    EnergyView,
    EntitiesView,
    FlowView,
    ForecastSlot,
    GaugeLevel,
    GaugeView,
    GlanceView,
    GraphSeries,
    GraphTick,
    GraphView,
    HeadingView,
    HomeBox,
    HomeRoom,
    HomeView,
    HorizonView,
    MapView,
    MarkdownView,
    PictureGlanceView,
    PictureView,
    PlaceholderView,
    RadarView,
    Rect,
    SubButtonView,
    TileView,
    ViewStyle,
    WeatherView,
    WindroseView,
)
from hapanel.engine.runtime import MeasuredHeight, PanelRuntime, ScrollWindow, Viewport
from test_runtime_fake import (
    BETA_CARD,
    GAMMA_CARD,
    ManualClock,
    _hiding_scenario,
    _scenario,
    _switches,
)

DOOR_WRAPPER = "views[0].sections[1].cards[8]"  # conditional on binary_sensor.fx_alpha_door
DOOR_CHILD = DOOR_WRAPPER + ".card"  # its tile, drawn in the wrapper's cell
DOOR_NEXT = "views[0].sections[1].cards[9]"  # the card after the wrapper
LIGHTS = "views[0].sections[4].cards[1].card"  # the "Lights on" list of the auto-entities wrapper
LIGHTS_NEXT = "views[0].sections[4].cards[2]"  # the card after it, in the same column
WAIT_MS = 10000
LOGICAL_WIDTH = 1920  # the fake runtime's viewport, so the report changes nothing
WINDOW_HEIGHT = 3000
QUARTER_PX = 0.5
# The view type (component key) to the objectName of a child that only its component has. Each
# slice that adds a card component adds its row here.
INSIDE_BY_TYPE = {
    "tile": "nameText",
    "bubble": "bubbleBody",
    "heading": "headingText",
    "glance": "glanceGrid",
    "entities": "entitiesRows",
    "badges": "badgeRow",
    "clock": "clockBody",
    "weather": "weatherBody",
    "markdown": "markdownBody",
    "container": "containerBody",
    "picture": "pictureBody",
    "picture_glance": "pictureGlanceBody",
    "gauge": "gaugeBody",
    "graph": "graphBody",
    "energy": "energyBody",
    "calendar": "calendarBody",
    "windrose": "roseBody",
    "horizon": "horizonBody",
    "radar": "radarBody",
    "flow": "flowBody",
    "climate": "valueText",
    "media": "mediaBadge",
    "remote": "remoteKey",
    "receiver": "digitBar",
    "map": "mapArea",
    "home": "homePlan",
    "placeholder": "typeText",
}
# View types whose component is not in the registry yet: the card is made with the Placeholder.
# A slice that adds a view type before its component lists it here.
NO_COMPONENT_YET: dict[str, str] = {}


def _drain() -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def _tile_view(interactive: bool = True, state_text: str = "On", glyph: str = "") -> TileView:
    return TileView(
        "p0", "tile", Rect(10.0, 20.0, 180.0, 56.0), True, interactive,
        ViewStyle("#242424", "#ffcc00", "#f0f0f0", "#b0b0b0"),
        "mdi:lightbulb", glyph, "Lamp <b>one</b>", state_text,
    )  # fmt: skip


def _placeholder_view() -> PlaceholderView:
    return PlaceholderView(
        "p1", "placeholder", Rect(5.0, 6.0, 120.0, 80.0), True, False,
        ViewStyle("#1a1a1a", "#666666", "#f0f0f0", "#b0b0b0"),
        "markdown", "not drawn in this build",
    )  # fmt: skip


def _picture_view(
    generation: int = 0, age_text: str = "", show_name: bool = True, show_state: bool = True
) -> PictureView:
    return PictureView(
        path="k0", type="picture", rect=Rect(10.0, 20.0, 320.0, 180.0), visible=True,
        interactive=False, style=ViewStyle("#242424", "#ffcc00", "#f0f0f0", "#b0b0b0"),
        slot=3, generation=generation, has_still=generation > 0, age_text=age_text,
        name="Porch <b>cam</b>", state_text="Idle", show_name=show_name,
        show_state=show_state, allowlisted=True, icon_glyph=chr(0xF0567),
    )  # fmt: skip


def _picture_glance_view(
    generation: int = 0, count: int = 3, title: str = "Yard <b>x</b>", fit_mode: str = "cover"
) -> PictureGlanceView:
    items = tuple(
        ItemView(
            "entity", f"E{i}", f"S{i} <i>x</i>", "mdi:x", chr(0xF050F + i),
            "#44739e", "#f0f0f0", f"#b0b0b{i}", True,
        )
        for i in range(count)
    )  # fmt: skip
    return PictureGlanceView(
        path="pg0", type="picture_glance", rect=Rect(10.0, 20.0, 320.0, 180.0), visible=True,
        interactive=False, style=ViewStyle("#242424", "#ffcc00", "#f0f0f0", "#b0b0b0"),
        title=title, items=items, slot=4, generation=generation, has_still=generation > 0,
        icon_glyph=chr(0xF0567), fit_mode=fit_mode,
    )  # fmt: skip


def _badge(state: str, glyph: str = "", name: str = "") -> ItemView:
    return ItemView(
        "entity", name, state, "mdi:x" if glyph else "", glyph,
        "#44739e", "#f0f0f0", "#b0b0b0", True,
    )  # fmt: skip


def _heading_view(items: tuple[ItemView, ...] = (), text: str = "Now <b>x</b>") -> HeadingView:
    return HeadingView(
        "h0", "heading", Rect(0.0, 0.0, 400.0, 56.0), True, False,
        ViewStyle("transparent", "#44739e", "#f0f0f0", "#b0b0b0"),
        text, "title", "", "", items,
    )  # fmt: skip


def _badges_view(items: tuple[ItemView, ...] = (), width: float = 400.0) -> BadgesView:
    return BadgesView(
        "views[0].badges", "badges", Rect(0.0, 0.0, width, 56.0), True, False,
        ViewStyle("transparent", "#44739e", "#f0f0f0", "#b0b0b0"),
        items,
    )  # fmt: skip


def _glance_view(count: int = 3, columns: int = 2, title: str = "") -> GlanceView:
    from hapanel.engine import layout

    # The card height is the engine's, which the cells follow.
    height = layout._glance_height(
        {"entities": ["sensor.x"] * count, "columns": columns, "title": title or None}
    )
    items = tuple(
        _badge(f"{20 + i} <i>C</i>", chr(0xF050F), f"Sensor {i} <b>b</b>") for i in range(count)
    )
    return GlanceView(
        "g0", "glance", Rect(0.0, 0.0, 400.0, height), True, False,
        ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0"),
        title, columns, items,
    )  # fmt: skip


def _gauge_view(
    fraction: float = 0.5,
    needle: bool = False,
    available: bool = True,
    levels: tuple[GaugeLevel, ...] = (),
) -> GaugeView:
    name_color = "#f0f0f0" if available else "#6f6f6f"
    return GaugeView(
        "ga0", "gauge", Rect(0.0, 0.0, 200.0, 112.0), True, False,
        ViewStyle("#242424", "#44739e", name_color, name_color),
        "Hall <b>gauge</b>", "42 %" if available else "Unavailable", fraction, needle,
        "#43a047" if available else "#5c5c5c", levels, available,
    )  # fmt: skip


def _graph_view(
    lines: tuple[tuple[float, ...], ...] = ((20.0, 150.0, 120.0, 60.0, 260.0, 100.0),),
    names: tuple[str, ...] = ("Power <b>one</b>",),
) -> GraphView:
    series = tuple(
        GraphSeries(name, "#44739e", lines if i == 0 else ()) for i, name in enumerate(names)
    )
    return GraphView(
        "gr0", "graph", Rect(0.0, 0.0, 300.0, 240.0), True, False,
        ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0"),
        "Energy <b>t</b>", Rect(20.0, 48.0, 264.0, 124.0), series,
        (GraphTick(172.0, "0 <b>W</b>"), GraphTick(48.0, "9 W")),
        (GraphTick(20.0, "Mon"), GraphTick(284.0, "Tue")), True, True,
    )  # fmt: skip


def _energy_view(has_data: bool = True) -> EnergyView:
    bars = (
        (
            Bar(30.0, 12.0, (
                BarSegment(60.0, 40.0, "#488fc2"), BarSegment(100.0, 20.0, "#4db6ac"))),
            Bar(60.0, 12.0, (
                BarSegment(80.0, 30.0, "#488fc2"), BarSegment(110.0, 10.0, "#8353d1"))),
        )
        if has_data
        else ()
    )
    return EnergyView(
        "en0", "energy", Rect(0.0, 0.0, 300.0, 240.0), True, False,
        ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0"),
        "Usage <b>t</b>", Rect(20.0, 48.0, 264.0, 124.0), bars,
        (EnergyLegendEntry("Grid", "#488fc2"), EnergyLegendEntry("Solar <b>", "#4db6ac"))
        if has_data
        else (),
        (GraphTick(172.0, "0 kWh"), GraphTick(48.0, "2 kWh")) if has_data else (),
        (GraphTick(20.0, "00"), GraphTick(284.0, "12")) if has_data else (),
        True, has_data,
    )  # fmt: skip


def _windrose_view(
    has_data: bool = True, note: str = "", title: str = "Wind <b>t</b>"
) -> WindroseView:
    segments = (
        (
            RoseSegment(150.0, 110.0, 30.0, 20.0, -99.0, 18.0, "#66c2a5"),
            RoseSegment(150.0, 110.0, 50.0, 20.0, -99.0, 18.0, "#fc8d62"),
            RoseSegment(150.0, 110.0, 30.0, 20.0, 0.0, 18.0, "#66c2a5"),
        )
        if has_data
        else ()
    )
    return WindroseView(
        "wr0", "windrose", Rect(0.0, 0.0, 300.0, 240.0), True, False,
        ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0"),
        title, 150.0, 110.0, 70.0, 12.0,
        (RoseRing(35.0, 50.0), RoseRing(70.0, 100.0)) if has_data else (),
        segments,
        (
            RoseLabel("N", 150.0, 30.0), RoseLabel("E", 230.0, 110.0),
            RoseLabel("S", 150.0, 190.0), RoseLabel("W", 70.0, 110.0),
        ),
        (RoseLabel("50%", 174.7, 134.7),) if has_data else (),
        "12%" if has_data else "", "#3333ff", "#ffffff",
        (
            RoseBar("Wind <b>s</b>", "Beaufort", 16.0, 190.0, 268.0, (
                RoseBarCell(16.0, 100.0, "#3333ff", "#ffffff", "0", "38%"),
                RoseBarCell(116.0, 168.0, "#66c2a5", "#000000", "1", ""),
            )),
        ) if has_data else (),
        has_data, note,
    )  # fmt: skip


def _flow_node(
    key: str, name: str, value: str, x: float, y: float, available: bool = True, extra: str = ""
) -> FlowNode:
    return FlowNode(
        key, name, value, extra, available, x, y, 90.0, 96.0,
        "#b0b0b0" if available else "#6f6f6f", "#f0f0f0" if available else "#6f6f6f",
        "#ff9800" if available else "#6f6f6f", "\U000F0001",
        "#ff9800" if available else "#6f6f6f",
    )


def _flow_view(
    nodes: tuple[FlowNode, ...] | None = None, note: str = "", title: str = "Flow <b>t</b>"
) -> FlowView:
    if nodes is None:
        nodes = (
            _flow_node("grid", "Grid", "300 W", 16.0, 136.0),
            _flow_node("solar", "Solar <b>x</b>", "Unavailable", 106.0, 40.0, False),
            _flow_node("home", "Home", "1100 W", 106.0, 136.0, True, "5 W"),
        )
    edges = tuple(
        FlowEdge((n.x + 45.0, n.y + 40.0, 151.0, 176.0), "#ff9800", n.available,
                 2.0 if n.available else 0.0)
        for n in nodes if n.key != "home"
    )
    return FlowView(
        "fl0", "flow", Rect(0.0, 0.0, 300.0, 240.0), True, False,
        ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0"),
        title, Rect(16.0, 40.0, 268.0, 184.0), nodes, edges, bool(nodes), note,
    )  # fmt: skip


def _horizon_view(
    has_data: bool = True, note: str = "", title: str = "Sun <b>t</b>"
) -> HorizonView:
    day = (Polyline((20.0, 100.0, 60.0, 60.0, 100.0, 40.0, 140.0, 60.0, 180.0, 100.0)),)
    night = (Polyline((180.0, 100.0, 220.0, 120.0, 260.0, 100.0)),)
    return HorizonView(
        "hz0", "horizon", Rect(0.0, 0.0, 300.0, 200.0), True, False,
        ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0"),
        title, Rect(16.0, 40.0, 268.0, 80.0),
        "6:31 AM" if has_data else "", "5:32 PM" if has_data else "",
        "Sunset 5:32 PM" if has_data else "",
        Polyline((16.0, 100.0, 284.0, 100.0)) if has_data else Polyline(()),
        day if has_data else (), night if has_data else (),
        has_data, 100.0 if has_data else 0.0, 40.0 if has_data else 0.0, has_data, note,
    )  # fmt: skip


def _calendar_view(
    rows: tuple[CalendarRow, ...] | None = None, error: str = "", empty_text: str = ""
) -> CalendarView:
    if rows is None:
        rows = (
            CalendarRow("day", "Today", "January 5", "", "", "today"),
            CalendarRow(
                "event", "Dentist <b>tags</b>", "9:00 AM - 10:00 AM", "Main St <i>1</i>", "#488fc2"
            ),
            CalendarRow("event", "Holiday", "All day", "", "#4db6ac"),
            CalendarRow("day", "Tuesday", "January 6", "", ""),
            CalendarRow("event", "Call", "Until 10:00 AM", "", "#8353d1"),
        )
    return CalendarView(
        "cal0", "calendar", Rect(0.0, 0.0, 300.0, 240.0), True, False,
        ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0"),
        "Week <b>t</b>", rows, error, bool(rows), empty_text,
    )  # fmt: skip


def _entities_view(items: tuple[ItemView, ...], title: str = "Plugs <b>x</b>") -> EntitiesView:
    from hapanel.engine import layout

    # The card height is the engine's: the title or the top padding, the rows and the bottom one.
    height = layout.rows_height(title, [item.kind for item in items])
    return EntitiesView(
        "e0", "entities", Rect(0.0, 0.0, 400.0, height), True, False,
        ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0"),
        title, "mdi:x", chr(0xF0335), items,
    )  # fmt: skip


def _row(
    kind: str, name: str = "", state: str = "", glyph: str = "", active: bool = False
) -> ItemView:
    return ItemView(
        kind, name, state, "mdi:x" if glyph else "", glyph,
        "#44739e", "#f0f0f0", "#b0b0b0", active,
    )  # fmt: skip


def test_an_entity_rows_control_reports_its_own_index(card: Any) -> None:
    from hapanel.engine.present.controls import ControlView

    buttons = tuple(
        ControlView("button", label, column=n, columns=2, index=5 + n)
        for n, label in enumerate(("Open", "Close"))
    )
    entities = card("Entities.qml", _entities_view((
        replace(_row("toggle", "Plug", active=True),
                controls=(ControlView("button", "Toggle", index=2),)),
        replace(_row("entity", "Shade", "Open"), controls=buttons),
        _row("entity", "Temp", "20"),
    )))
    heard: list[tuple[Any, ...]] = []
    entities.item.control.connect(lambda *used: heard.append(used))
    strips = [s for s in entities.find_all("rowStrip") if s.isVisible()]
    assert len(strips) == 1
    strips[0].picked.emit(1, "Close", 0.0)
    assert heard == [(6, "Close", 0.0)]
    assert [s.isVisible() for s in entities.find_all("rowState")] == [False, False, True]
    assert [s.isVisible() for s in entities.find_all("rowToggleArea")] == [True, False, False]
    assert entities.messages == []


def _container_view(
    path: str = "c0",
    rect: Rect | None = None,
    children: tuple[str, ...] = (),
    title: str = "",
) -> ContainerView:
    return ContainerView(
        path, "container", rect or Rect(100.0, 200.0, 300.0, 120.0), True, False,
        ViewStyle("transparent", "#44739e", "#f0f0f0", "#b0b0b0"),
        children, title,
    )  # fmt: skip


def _bubble_view(
    interactive: bool = True, shown: tuple[bool, ...] = (True, False)
) -> BubbleButtonView:
    subs = tuple(
        SubButtonView("mdi:fan", chr(0xF0210), f"<i>{i}</i>", on) for i, on in enumerate(shown)
    )
    return BubbleButtonView(
        "b0", "bubble", Rect(10.0, 20.0, 249.0, 56.0), True, interactive,
        ViewStyle("#242424", "#ffcc00", "#f0f0f0", "#b0b0b0"),
        "mdi:lightbulb", chr(0xF0335), "Room <b>1</b>", "On",
        subs,
    )  # fmt: skip


def _walk(root: Any) -> list[Any]:
    """`root` and every item below it, Repeater delegates included."""
    found: list[Any] = []
    stack = [root]
    while stack:
        item = stack.pop()
        found.append(item)
        stack.extend(reversed(item.childItems()))
    return found


class Card:
    """One card component created from its file with a dummy CardProxy, warnings captured."""

    def __init__(
        self, name: str, view: CardView, properties: dict[str, Any] | None = None
    ) -> None:
        # Without QtQuick imported, PySide6 wraps the made item as a plain QObject, which has no
        # childItems().
        import PySide6.QtQuick  # noqa: F401
        from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQml import QQmlComponent, QQmlEngine

        from hapanel.ui.proxy import CardProxy

        self.messages: list[str] = []
        self._qobject = QObject
        qInstallMessageHandler(lambda _mode, _ctx, message: self.messages.append(message))
        self.app = QGuiApplication.instance() or QGuiApplication([])
        self.proxy = CardProxy(view)  # the owner holds it: QML does not
        self.engine = QQmlEngine()
        self.engine_destroyed = False
        self.engine.destroyed.connect(self._mark_destroyed)
        self.engine.warnings.connect(lambda ws: self.messages.extend(w.toString() for w in ws))
        # Keep the component, and make the parentless item ours: otherwise the item can be
        # collected as soon as the component or the JS engine lets go of it (CI qt job).
        self.component = QQmlComponent(
            self.engine, QUrl.fromLocalFile(str(QML_DIR / "cards" / name))
        )
        component = self.component
        assert component.status() == QQmlComponent.Status.Ready, component.errorString()
        made = component.createWithInitialProperties(
            {"card": self.proxy} if properties is None else properties
        )
        assert made is not None, component.errorString()
        QQmlEngine.setObjectOwnership(made, QQmlEngine.ObjectOwnership.CppOwnership)
        self.item: Any = made

    def _mark_destroyed(self, *_args: Any) -> None:
        self.engine_destroyed = True

    def find(self, name: str) -> Any:
        found = self.find_all(name)
        return found[0] if found else None

    def find_all(self, name: str) -> list[Any]:
        """Every item called `name` below the root. A Repeater delegate has a visual parent but no
        QObject parent, so QObject.findChild would never reach it: walk `childItems()`."""
        return [item for item in self.items() if item.objectName() == name]

    def items(self) -> list[Any]:
        found: list[Any] = []
        stack = [self.item]
        while stack:
            item = stack.pop()
            found.append(item)
            stack.extend(reversed(item.childItems()))
        return found

    def close(self) -> None:
        from PySide6.QtCore import qInstallMessageHandler

        try:
            self.item.deleteLater()
            _drain()
            self.engine.deleteLater()
            _drain()
            assert self.engine_destroyed, "the engine's deferred delete did not run"
        finally:
            qInstallMessageHandler(None)


@pytest.fixture
def card() -> Iterator[Any]:
    cards: list[Card] = []

    def make(name: str, view: CardView, properties: dict[str, Any] | None = None) -> Card:
        item = Card(name, view, properties)
        cards.append(item)
        return item

    yield make
    for item in cards:
        item.close()


def test_a_tile_draws_the_view_fields_as_plain_text(card: Any) -> None:
    tile = card("Tile.qml", _tile_view())
    assert tile.messages == []
    item = tile.item
    assert (item.property("x"), item.property("y")) == (10.0, 20.0)
    assert (item.property("width"), item.property("height")) == (180.0, 56.0)
    assert item.property("color").name() == "#242424"
    assert tile.find("iconArea").property("color").name() == "#ffcc00"
    name = tile.find("nameText")
    assert name.property("text") == "Lamp <b>one</b>"
    assert name.property("color").name() == "#f0f0f0"
    assert _qml_true(name, "textFormat === Text.PlainText")
    state = tile.find("stateText")
    assert state.property("text") == "On"
    assert state.property("color").name() == "#b0b0b0"
    assert _qml_true(state, "textFormat === Text.PlainText")


def test_a_tile_without_a_glyph_keeps_the_coloured_square(card: Any) -> None:
    tile = card("Tile.qml", _tile_view())
    assert tile.messages == []
    glyph = tile.find("iconGlyph")
    assert bool(glyph.property("visible")) is False
    assert bool(tile.find("iconArea").property("visible")) is True


def test_a_tile_with_a_glyph_draws_it_in_the_icon_colour_and_hides_the_square(card: Any) -> None:
    from hapanel.engine.icons import MDI_FONT_FAMILY

    tile = card("Tile.qml", _tile_view(glyph=chr(0xF0335)))
    assert tile.messages == []
    glyph = tile.find("iconGlyph")
    assert glyph.property("text") == chr(0xF0335)
    assert bool(glyph.property("visible")) is True
    assert glyph.property("color").name() == "#ffcc00"
    assert glyph.property("font").family() == MDI_FONT_FAMILY
    assert _qml_true(glyph, "textFormat === Text.PlainText")
    assert bool(tile.find("iconArea").property("visible")) is False


def test_a_glyph_delta_switches_the_square_and_fires_icon_glyph_changed_once(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    tile = card("Tile.qml", _tile_view())
    spy = QSignalSpy(tile.proxy.iconGlyphChanged)
    assert tile.proxy.apply([("icon_glyph", chr(0xF0335))]) == ["iconGlyph"]
    assert spy.count() == 1
    assert bool(tile.find("iconGlyph").property("visible")) is True
    assert bool(tile.find("iconArea").property("visible")) is False
    assert tile.proxy.apply([("icon_glyph", chr(0xF0335))]) == []
    assert spy.count() == 1
    tile.proxy.apply([("icon_glyph", "")])
    assert bool(tile.find("iconArea").property("visible")) is True
    assert tile.messages == []


def test_a_tile_shows_a_translated_state_as_plain_text_without_a_warning(card: Any) -> None:
    tile = card("Tile.qml", _tile_view(state_text="Open <i>now</i>"))
    assert tile.messages == []
    state = tile.find("stateText")
    assert state.property("text") == "Open <i>now</i>"
    assert _qml_true(state, "textFormat === Text.PlainText")


def test_a_tile_shows_the_stale_mark_only_while_stale(card: Any) -> None:
    tile = card("Tile.qml", _tile_view())
    mark = tile.find("staleMark")
    assert bool(mark.property("visible")) is False
    tile.item.setProperty("stale", True)
    assert bool(mark.property("visible")) is True
    assert tile.find("nameText").property("text") == "Lamp <b>one</b>"  # values stay
    tile.item.setProperty("stale", False)
    assert bool(mark.property("visible")) is False
    assert tile.messages == []


def test_a_tile_has_press_feedback_only_when_interactive(card: Any) -> None:
    live = card("Tile.qml", _tile_view(True))
    assert live.find("feedbackLoader").property("item") is not None
    inert = card("Tile.qml", _tile_view(False))
    assert inert.messages == []
    assert inert.find("feedbackLoader").property("item") is None


def test_a_bubble_button_draws_the_view_fields_as_plain_text(card: Any) -> None:
    room = card("BubbleButton.qml", _bubble_view())
    assert room.messages == []
    item = room.item
    assert (item.property("x"), item.property("y")) == (10.0, 20.0)
    assert (item.property("width"), item.property("height")) == (249.0, 56.0)
    assert item.property("color").name() == "#242424"
    name = room.find("nameText")
    assert name.property("text") == "Room <b>1</b>"
    assert _qml_true(name, "textFormat === Text.PlainText")
    assert room.find("stateText").property("text") == "On"
    glyph = room.find("iconGlyph")
    assert glyph.property("text") == chr(0xF0335)
    assert glyph.property("color").name() == "#ffcc00"
    assert _qml_true(glyph, "textFormat === Text.PlainText")


def test_a_bubble_button_draws_a_sub_button_only_while_it_is_shown(card: Any) -> None:
    room = card("BubbleButton.qml", _bubble_view(shown=(True, False, True)))
    subs = room.find_all("subButton")
    assert [bool(s.property("visible")) for s in subs] == [True, False, True]
    texts = room.find_all("subState")
    assert [t.property("text") for t in texts] == ["<i>0</i>", "<i>1</i>", "<i>2</i>"]
    for text in texts + room.find_all("subGlyph"):
        assert _qml_true(text, "textFormat === Text.PlainText")
    flipped = tuple(dataclasses.replace(s, shown=not s.shown) for s in _bubble_view().sub_buttons)
    assert room.proxy.apply([("sub_buttons", flipped)]) == ["subButtons"]
    assert len(room.find_all("subButton")) == 2
    assert [bool(s.property("visible")) for s in room.find_all("subButton")] == [False, True]
    assert room.messages == []


def test_a_bubble_slider_is_a_fill_behind_the_text(card: Any) -> None:
    from hapanel.engine.present.controls import ControlView

    plain = card("BubbleButton.qml", _bubble_view())
    assert not plain.find("bubbleSlider").property("visible")
    slider = ControlView("slider", "Value", 0, value=12, low=0, high=48, step=1, text="12 A")
    view = dataclasses.replace(_bubble_view(interactive=False), controls=(slider,))
    rate = card("BubbleButton.qml", view)
    shown = _Shown(rate)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/bubble-slider.png")
        fill = rate.find("controlFill")
        assert fill.isVisible() and fill.height() == 56
        assert fill.width() == pytest.approx(249 / 4, abs=0.5)
        assert not rate.find("controlText").isVisible()
        assert rate.find("nameText").isVisible()
        heard: list[tuple[Any, ...]] = []
        rate.item.control.connect(lambda *used: heard.append(used))
        rate.find("bubbleSlider").picked.emit(0, "Value", 24.0)
        assert heard == [(0, "Value", 24.0)]
    assert rate.messages == []


def test_a_bubble_button_has_press_feedback_only_when_interactive(card: Any) -> None:
    live = card("BubbleButton.qml", _bubble_view(True))
    assert live.find("feedbackLoader").property("item") is not None
    inert = card("BubbleButton.qml", _bubble_view(False))
    assert inert.messages == []
    assert inert.find("feedbackLoader").property("item") is None
    assert inert.find_all("pressOverlay") == []


def test_a_tile_follows_a_delta_on_its_proxy(card: Any) -> None:
    tile = card("Tile.qml", _tile_view())
    tile.proxy.apply([("state_text", "Off"), ("background", "#1a1a1a")])
    assert tile.find("stateText").property("text") == "Off"
    assert tile.item.property("color").name() == "#1a1a1a"
    assert tile.find("nameText").property("text") == "Lamp <b>one</b>"
    assert tile.messages == []


def test_a_tile_text_colours_follow_the_proxy_and_change_once_on_a_delta(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    tile = card("Tile.qml", _tile_view())
    name, state = tile.find("nameText"), tile.find("stateText")
    name_spy = QSignalSpy(name.colorChanged)
    state_spy = QSignalSpy(state.colorChanged)
    fired = tile.proxy.apply([("name_color", "#727272"), ("state_color", "#727272")])
    assert fired == ["nameColor", "stateColor"]
    assert name.property("color").name() == "#727272"
    assert state.property("color").name() == "#727272"
    assert (name_spy.count(), state_spy.count()) == (1, 1)
    # The same colours again change nothing.
    assert tile.proxy.apply([("name_color", "#727272"), ("state_color", "#727272")]) == []
    assert (name_spy.count(), state_spy.count()) == (1, 1)
    assert tile.messages == []


def test_a_placeholder_draws_a_frame_with_the_type_and_reason(card: Any) -> None:
    box = card("Placeholder.qml", _placeholder_view())
    assert box.messages == []
    assert box.find("typeText").property("text") == "markdown"
    reason = box.find("reasonText")
    assert reason.property("text") == "not drawn in this build"
    assert _qml_true(reason, "textFormat === Text.PlainText")
    assert _qml_true(box.find("typeText"), "textFormat === Text.PlainText")
    assert box.find("feedbackLoader") is None


def test_a_picture_card_shows_the_camera_icon_until_a_still_is_decoded(card: Any) -> None:
    pic = card("PictureEntity.qml", _picture_view(age_text="45 s"))
    item = pic.item
    assert (item.property("x"), item.property("y")) == (10.0, 20.0)
    assert (item.property("width"), item.property("height")) == (320.0, 180.0)
    assert item.property("color").name() == "#242424"
    glyph = pic.find("cameraGlyph")
    assert bool(glyph.property("visible")) is True
    assert glyph.property("text") == chr(0xF0567)
    assert _qml_true(glyph, "textFormat === Text.PlainText")
    assert pic.find("stillImage") is None  # no Image, so the provider is not asked yet
    assert pic.messages == []
    name = pic.find("nameText")
    assert name.property("text") == "Porch <b>cam</b>"
    assert _qml_true(name, "textFormat === Text.PlainText")
    assert pic.find("stateText").property("text") == "Idle"
    age = pic.find("ageText")
    assert age.property("text") == "45 s" and bool(age.property("visible")) is True
    assert _qml_true(age, "textFormat === Text.PlainText")
    assert pic.find("feedbackLoader").property("item") is None  # a card without an action
    text = (QML_DIR / "cards" / "PictureEntity.qml").read_text(encoding="utf-8")
    assert "Handler" not in text and "MouseArea" not in text
    # The decoder finished generation 2 for this slot: the Image appears, drawn from the provider.
    assert pic.proxy.set_still_generation(2)
    pic.app.processEvents()
    image = pic.find("stillImage")
    assert image is not None
    assert image.property("source").toString() == "image://stills/3/2"
    assert bool(image.property("cache")) is False
    assert _qml_true(image, "fillMode === Image.PreserveAspectCrop")
    assert bool(pic.find("cameraGlyph").property("visible")) is False
    assert not pic.proxy.set_still_generation(2)  # an equal or older generation changes nothing
    assert not pic.proxy.set_still_generation(1)
    pic.proxy.apply([("age_text", ""), ("show_name", False), ("show_state", False)])
    assert bool(pic.find("ageText").property("visible")) is False
    assert bool(pic.find("nameText").property("visible")) is False
    assert bool(pic.find("stateText").property("visible")) is False


def test_a_picture_glance_has_no_image_until_a_still_is_decoded(card: Any) -> None:
    pic = card("PictureGlance.qml", _picture_glance_view())
    assert pic.messages == []
    assert (pic.item.property("x"), pic.item.property("y")) == (10.0, 20.0)
    assert pic.find("pictureGlanceBody") is not None
    assert pic.find("stillImage") is None  # the provider is not asked before a decode
    assert bool(pic.find("emptyGlyph").property("visible")) is True
    # The decoder holds image 4/2: the card's engine answers image://stills from a provider.
    from PySide6.QtGui import QColor, QImage

    from hapanel.ui.stills import StillsProvider

    provider = StillsProvider()
    still = QImage(8, 6, QImage.Format.Format_RGB32)
    still.fill(QColor("#336699"))
    provider.put(4, 2, still)
    pic.engine.addImageProvider("stills", provider)
    assert pic.proxy.set_still_generation(2)
    pic.app.processEvents()
    images = pic.find_all("stillImage")
    assert len(images) == 1
    assert images[0].property("source").toString() == "image://stills/4/2"
    assert bool(images[0].property("cache")) is False
    assert _qml_true(images[0], "fillMode === Image.PreserveAspectCrop")
    assert _qml_true(images[0], "status === Image.Ready")
    assert bool(pic.find("emptyGlyph").property("visible")) is False
    assert not pic.proxy.set_still_generation(1)
    assert pic.messages == []
    text = (QML_DIR / "cards" / "PictureGlance.qml").read_text(encoding="utf-8")
    assert "Handler" not in text and "MouseArea" not in text


@pytest.mark.parametrize(
    ("fit_mode", "fill_mode"),
    [("contain", "Image.PreserveAspectFit"), ("fill", "Image.Stretch")],
)
def test_a_picture_glance_draws_its_still_by_its_fit_mode(
    card: Any, fit_mode: str, fill_mode: str
) -> None:
    pic = card("PictureGlance.qml", _picture_glance_view(fit_mode=fit_mode))
    from PySide6.QtGui import QColor, QImage

    from hapanel.ui.stills import StillsProvider

    provider = StillsProvider()
    still = QImage(8, 6, QImage.Format.Format_RGB32)
    still.fill(QColor("#336699"))
    provider.put(4, 2, still)
    pic.engine.addImageProvider("stills", provider)
    assert pic.proxy.set_still_generation(2)
    pic.app.processEvents()
    images = pic.find_all("stillImage")
    assert len(images) == 1
    assert _qml_true(images[0], f"fillMode === {fill_mode}")
    assert _qml_true(images[0], "status === Image.Ready")
    # The bands a contained picture leaves show the card background; the strip stays at the bottom.
    assert pic.item.property("color").name() == "#242424"
    strip = pic.find("infoStrip")
    assert strip.property("height") == 36.0
    assert strip.property("y") + strip.property("height") == pic.item.property("height")
    assert pic.messages == []


def test_the_press_areas_of_a_picture_glance_are_as_tall_as_its_strip(card: Any) -> None:
    view = _picture_glance_view()
    items = tuple(
        dataclasses.replace(item, index=i, key=item.name) for i, item in enumerate(view.items)
    )
    pic = card("PictureGlance.qml", dataclasses.replace(view, items=items))
    _drain()
    with _Shown(pic):
        presses = pic.find_all("itemPress")
        assert len(presses) == 3 and len(pic.find_all("pressOverlay")) == 3
        assert all(p.height() == 36 and p.width() >= 20 for p in presses)
    assert pic.messages == []


def test_a_picture_glance_draws_three_entities_with_glyph_state_and_colours(card: Any) -> None:
    from PySide6.QtCore import QPointF

    view = _picture_glance_view()
    pic = card("PictureGlance.qml", view)
    _drain()
    with _Shown(pic):
        glyphs = pic.find_all("entityGlyph")
        states = pic.find_all("entityState")
        assert len(glyphs) == len(states) == 3
        assert [bool(g.property("visible")) for g in glyphs] == [True, True, True]
        # Left to right in the view's order.
        xs = [float(g.mapToItem(pic.item, QPointF(0.0, 0.0)).x()) for g in glyphs]
        assert len(set(xs)) == 3 and xs == sorted(xs)  # laid out, strictly left to right
    for glyph, state, item in zip(glyphs, states, view.items, strict=True):
        assert glyph.property("text") == item.icon_glyph
        assert glyph.property("color").name() == item.icon_color
        assert state.property("text") == item.state_text
        assert state.property("color").name() == item.state_color
        assert _qml_true(glyph, "textFormat === Text.PlainText")
        assert _qml_true(state, "textFormat === Text.PlainText")
    title = pic.find("titleText")
    assert title.property("text") == "Yard <b>x</b>"
    assert _qml_true(title, "textFormat === Text.PlainText")
    assert not any("Handler" in i.metaObject().className() for i in pic.items())
    assert pic.messages == []


def test_a_title_only_picture_glance_shows_its_strip_after_being_hidden(card: Any) -> None:
    view = dataclasses.replace(_picture_glance_view(count=0), visible=False)
    pic = card("PictureGlance.qml", view)
    with _Shown(pic):
        strip = pic.find("infoStrip")
        assert bool(strip.property("visible")) is False  # its card is hidden
        assert pic.proxy.apply([("visible", True)]) == ["visible"]
        pic.app.processEvents()
        assert bool(strip.property("visible")) is True
        assert bool(pic.find("titleText").property("visible")) is True
        assert pic.proxy.apply([("title", "")]) == ["title"]
        pic.app.processEvents()
        assert bool(strip.property("visible")) is False
    assert pic.messages == []


def test_many_picture_glance_entities_stay_in_the_right_two_thirds(card: Any) -> None:
    from PySide6.QtCore import QPointF

    pic = card("PictureGlance.qml", _picture_glance_view(count=8))
    _drain()
    with _Shown(pic):
        width = float(pic.item.property("width"))
        area = pic.find("entityArea")
        left = float(area.mapToItem(pic.item, QPointF(0.0, 0.0)).x())
        assert left >= width / 3 - 0.01
        assert left + float(area.property("width")) <= width
        glyphs = pic.find_all("entityGlyph")
        assert len(glyphs) == 8
        xs = [float(g.mapToItem(pic.item, QPointF(0.0, 0.0)).x()) for g in glyphs]
        assert xs == sorted(xs) and min(xs) >= width / 3 - 0.01
        assert max(xs) + 20.0 <= width  # the last glyph is inside the card too
    assert pic.messages == []


def test_a_picture_glance_items_delta_fires_only_items_changed(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    pic = card("PictureGlance.qml", _picture_glance_view())
    spy = QSignalSpy(pic.proxy.itemsChanged)
    other = QSignalSpy(pic.proxy.titleChanged)
    new = _picture_glance_view(count=2).items
    assert pic.proxy.apply([("items", new)]) == ["items"]
    pic.app.processEvents()
    assert (spy.count(), other.count()) == (1, 0)
    assert len(pic.find_all("entityState")) == 2
    assert pic.proxy.apply([("items", new)]) == []
    assert spy.count() == 1
    assert pic.messages == []


def test_the_reporter_gates_the_scroll_window_to_a_pixel_and_drops_bad_values() -> None:
    from hapanel.ui.viewport import ViewportReporter

    sent: list[Any] = []
    reporter = ViewportReporter(sent.append)
    for top, height in [(-1.0, 100.0), (0.0, 0.0), (0.0, -5.0), (float("nan"), 100.0)]:
        reporter.reportScroll(top, height)
    reporter.reportScroll(0.0, float("inf"))
    assert sent == []
    reporter.reportScroll(0.0, 800.0)
    reporter.reportScroll(0.5, 800.4)  # under a pixel in both numbers
    reporter.reportScroll(0.0, 800.0)
    assert sent == [ScrollWindow(0.0, 800.0)]
    reporter.reportScroll(1.0, 800.0)
    reporter.reportScroll(1.0, 801.0)
    assert sent == [ScrollWindow(0.0, 800.0), ScrollWindow(1.0, 800.0), ScrollWindow(1.0, 801.0)]


def test_the_viewport_size_is_reported_through_the_reporter(tmp_path: Path) -> None:
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    sent: list[Viewport | ScrollWindow] = []
    model = LayerModel()
    reporter = ViewportReporter(sent.append)
    view_root = ViewRoot()
    window = Loaded("Main.qml", model, {"viewRoot": view_root, "viewportReporter": reporter})
    try:
        model.apply(_frame(Content.FULL))
        window.app.processEvents()
        flick = _flick(window)
        sizes = [m for m in sent if isinstance(m, Viewport)]
        assert sizes
        assert sizes[-1] == Viewport(flick.width(), flick.height())
        assert all(m.width > 0 and m.height > 0 for m in sizes)
        # The visible window goes out with the size: the top of the scroll area and its height.
        windows = [m for m in sent if isinstance(m, ScrollWindow)]
        assert windows and windows[-1] == ScrollWindow(0.0, flick.height())
        assert window.messages == []
    finally:
        window.close()


def test_the_reporter_drops_sizes_the_engine_cannot_use() -> None:
    from hapanel.ui.viewport import ViewportReporter

    sent: list[Viewport] = []
    reporter = ViewportReporter(sent.append)
    for width, height in [(0.0, 10.0), (10.0, 0.0), (-1.0, 5.0), (float("nan"), 5.0)]:
        reporter.report(width, height)
    reporter.report(float("inf"), 5.0)
    assert sent == []
    reporter.report(1280.0, 800.0)
    assert sent == [Viewport(1280.0, 800.0)]


def _qml_true(item: Any, expression: str) -> bool:
    """Evaluate `expression` in `item`'s own QML context. PySide has no converter for enum
    properties such as Text.textFormat, so they are compared inside QML (CI qt job)."""
    from PySide6.QtQml import QQmlEngine, QQmlExpression

    context = QQmlEngine.contextForObject(item)
    assert context is not None
    expr = QQmlExpression(context, item, expression)
    result = expr.evaluate()
    value = result[0] if isinstance(result, tuple) else result
    assert not expr.hasError(), expr.error().toString()
    return value is True


def _flick(window: Loaded) -> Any:
    from PySide6.QtQuick import QQuickItem

    view = window.find("mainLoader").property("item")
    assert view is not None
    # Hold the view's wrapper for the window's life: dropping it can delete the item under us.
    window.keep.append(view)
    flick = view.findChild(QQuickItem, "mainFlick")
    assert flick is not None
    window.keep.append(flick)
    return flick


@pytest.fixture
def loaded() -> Iterator[Any]:
    items: list[Loaded] = []

    def load(name: str, model: Any = None, context: dict[str, Any] | None = None) -> Loaded:
        item = Loaded(name, model, context)
        items.append(item)
        return item

    yield load
    for item in items:
        item.close()


def test_the_main_view_places_every_card_at_its_engine_rectangle_and_ignores_taps(
    tmp_path: Path, loaded: Any
) -> None:
    from PySide6.QtCore import QEventLoop, QObject, QPoint, QPointF, Qt, QTimer, Slot
    from PySide6.QtQuick import QQuickItem
    from PySide6.QtTest import QTest

    from hapanel.engine.present.frame import UiFrame
    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    scenario = _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}])
    clock = ManualClock()
    bridge = UiBridge()
    runtime = PanelRuntime(
        Config(), _switches(scenario), tmp_path / "state", BridgeSink(bridge), clock,
        sleep=clock.sleep,
    )  # fmt: skip
    model = LayerModel()
    view_root = ViewRoot()
    reporter = ViewportReporter(runtime.ui_input)
    bridge.route(model, None, view_root)
    window = loaded("Main.qml", model, {"viewRoot": view_root, "viewportReporter": reporter})
    window.root.setWidth(LOGICAL_WIDTH)
    window.root.setHeight(WINDOW_HEIGHT)
    window.app.processEvents()
    loop = QEventLoop()
    engine_rects: dict[str, Rect] = {}
    engine_types: dict[str, str] = {}
    engine_interactive: dict[str, bool] = {}

    class Watcher(QObject):
        @Slot(object)
        def got(self, frame: object) -> None:
            # Queued after the bridge routed the frame, so the view root and the items are done.
            if not isinstance(frame, UiFrame) or frame.layer.content is not Content.FULL:
                return
            if frame.tree is not None:
                for view in frame.views:
                    engine_rects[view.path] = view.rect
                    engine_types[view.path] = view.type
                    engine_interactive[view.path] = view.interactive
            if engine_rects and model.property("screen") == "main" and view_root.paths:
                loop.quit()

    watcher = Watcher()
    bridge.frame.connect(watcher.got, Qt.ConnectionType.QueuedConnection)
    try:
        runtime.start()
        QTimer.singleShot(WAIT_MS, loop.quit)
        loop.exec()
        window.app.processEvents()
        _drain()
        assert engine_rects
        flick = _flick(window)
        view = window.find("mainLoader").property("item")
        assert _qml_true(flick, "flickableDirection === Flickable.VerticalFlick")
        assert _qml_true(flick, "boundsBehavior === Flickable.StopAtBounds")
        assert flick.property("contentWidth") == flick.width()
        tiles = 0
        bottom = 0.0
        seen_types: set[str] = set()
        for path in engine_rects:
            item = view.findChild(QQuickItem, f"card:{path}")
            assert item is not None, path
            # The rectangle the engine sent last: a measured card's height arrives after the tree.
            sent = view_root.proxy(path).property("rect")
            rect = Rect(sent.x(), sent.y(), sent.width(), sent.height())
            origin = item.mapToItem(flick, QPointF(0.0, 0.0))
            assert abs(origin.x() - rect.x) <= QUARTER_PX, path
            assert abs(origin.y() - rect.y) <= QUARTER_PX, path
            assert abs(item.width() - rect.width) <= QUARTER_PX, path
            assert abs(item.height() - rect.height) <= QUARTER_PX, path
            # The registry: each view type makes its own component (later slices add rows).
            inside = (INSIDE_BY_TYPE | NO_COMPONENT_YET)[engine_types[path]]
            assert item.findChild(QObject, inside) is not None, path
            seen_types.add(engine_types[path])
            tiles += engine_types[path] == "tile"
            bottom = max(bottom, rect.y + rect.height)
        assert tiles >= 1
        assert tiles < len(engine_rects)  # the synthetic scenario also has other card types
        assert {
            "tile", "bubble", "heading", "glance", "entities", "badges", "clock", "weather",
            "markdown", "container", "picture", "gauge", "graph", "energy",
            "calendar", "windrose", "horizon", "flow", "radar", "picture_glance",
        } <= seen_types
        # The M3 exit rule: the scenario draws no generic placeholder (Placeholder.qml keeps its
        # own load test above); tests/test_main_view_coverage.py names the offending path.
        assert "placeholder" not in seen_types
        assert flick.property("contentHeight") >= bottom
        # Press the first interactive tile: the feedback overlay must show, proving the click
        # landed on the tile, and the release must send nothing.
        first = next(p for p, t in engine_types.items() if t == "tile" and engine_interactive[p])
        item = view.findChild(QQuickItem, f"card:{first}")
        overlay = item.findChild(QQuickItem, "feedbackLoader").property("item")
        assert overlay is not None
        assert overlay.property("opacity") == 0
        spot = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
        point = QPoint(round(spot.x()), round(spot.y()))
        assert QTest.qWaitForWindowExposed(window.root)
        QTest.mousePress(
            window.root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point
        )
        window.app.processEvents()
        assert overlay.property("opacity") > 0
        QTest.mouseRelease(
            window.root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point
        )
        window.app.processEvents()
        assert overlay.property("opacity") == 0
        # Click a toggle of the entities card: it is drawn only, so it moves nothing and sends
        # nothing (the check on `runtime.inputs` below allows the viewport and height reports only).
        entities = next(p for p, t in engine_types.items() if t == "entities")
        card_item = view.findChild(QQuickItem, f"card:{entities}")
        toggles = [
            i for i in _walk(card_item) if i.objectName() == "rowToggle" and i.isVisible()
        ]
        assert toggles
        knob = next(i for i in _walk(toggles[0]) if i.objectName() == "toggleKnob")
        knob_x = knob.x()
        spot = toggles[0].mapToScene(QPointF(toggles[0].width() / 2, toggles[0].height() / 2))
        point = QPoint(round(spot.x()), round(spot.y()))
        QTest.mouseClick(
            window.root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point
        )
        window.app.processEvents()
        assert knob.x() == knob_x
        # Press a room button: the overlay shows and nothing is sent (the check on
        # `runtime.inputs` below allows the viewport and height reports only).
        room = next(p for p, t in engine_types.items() if t == "bubble" and engine_interactive[p])
        room_item = view.findChild(QQuickItem, f"card:{room}")
        room_overlay = room_item.findChild(QQuickItem, "feedbackLoader").property("item")
        assert room_overlay is not None and room_overlay.property("opacity") == 0
        spot = room_item.mapToScene(QPointF(room_item.width() / 2, room_item.height() / 2))
        point = QPoint(round(spot.x()), round(spot.y()))
        QTest.mousePress(
            window.root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point
        )
        window.app.processEvents()
        assert room_overlay.property("opacity") > 0
        QTest.mouseRelease(
            window.root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point
        )
        window.app.processEvents()
        assert room_overlay.property("opacity") == 0
    finally:
        runtime.stop()
    assert window.messages == []
    messages = [record.message for record in runtime.inputs]
    assert messages
    # The viewport and scroll window reports and the markdown cards' measured heights only.
    assert all(isinstance(m, Viewport | MeasuredHeight | ScrollWindow) for m in messages)
    assert Viewport(float(LOGICAL_WIDTH), float(WINDOW_HEIGHT)) in messages


def test_display_scale_two(tmp_path: Path, loaded: Any) -> None:
    from PySide6.QtCore import QEventLoop, QObject, QPointF, Qt, QTimer, Slot
    from PySide6.QtQuick import QQuickItem

    from hapanel.engine.present.frame import UiFrame
    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    scenario = _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}])
    clock = ManualClock()
    bridge = UiBridge()
    runtime = PanelRuntime(
        Config(display_scale=2.0), _switches(scenario), tmp_path / "state", BridgeSink(bridge),
        clock, sleep=clock.sleep,
    )  # fmt: skip
    model = LayerModel()
    view_root = ViewRoot()
    reporter = ViewportReporter(runtime.ui_input, 2.0)
    bridge.route(model, None, view_root)
    window = loaded("Main.qml", model, {"viewRoot": view_root, "viewportReporter": reporter})
    window.root.setWidth(LOGICAL_WIDTH)
    window.root.setHeight(WINDOW_HEIGHT)
    window.app.processEvents()
    loop = QEventLoop()

    class Watcher(QObject):
        @Slot(object)
        def got(self, frame: object) -> None:
            if isinstance(frame, UiFrame) and frame.layer.content is Content.FULL:
                if model.property("screen") == "main" and view_root.paths:
                    loop.quit()

    watcher = Watcher()
    bridge.frame.connect(watcher.got, Qt.ConnectionType.QueuedConnection)
    try:
        runtime.start()
        QTimer.singleShot(WAIT_MS, loop.quit)
        loop.exec()
        window.app.processEvents()
        assert view_root.paths
        flick = _flick(window)
        view = window.find("mainLoader").property("item")
        tiles = 0
        for path in view_root.paths:
            proxy = view_root.proxy(path)
            rect = proxy.property("rect")
            item = view.findChild(QQuickItem, f"card:{path}")
            assert item is not None, path
            origin = item.mapToScene(QPointF(0.0, 0.0))
            far = item.mapToScene(QPointF(item.width(), item.height()))
            flick_origin = flick.mapToScene(QPointF(0.0, 0.0))
            assert abs(origin.x() - flick_origin.x() - 2 * rect.x()) <= QUARTER_PX, path
            assert abs((far.x() - origin.x()) - 2 * rect.width()) <= QUARTER_PX, path
            tiles += proxy.property("cardType") == "tile"
        assert tiles >= 1
    finally:
        runtime.stop()
    assert window.messages == []
    messages = [record.message for record in runtime.inputs]
    assert Viewport(float(LOGICAL_WIDTH), float(WINDOW_HEIGHT)) in messages


def test_cards_built_after_registry_loads(tmp_path: Path) -> None:
    from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtQuick import QQuickItem

    from hapanel.engine.present.frame import ConnView, LayerView, UiFrame
    from hapanel.ui.view_root import ViewRoot

    messages: list[str] = []
    qInstallMessageHandler(lambda _mode, _ctx, message: messages.append(message))
    app = QGuiApplication.instance() or QGuiApplication([])
    view_root = ViewRoot()
    view = _tile_view()
    layer = LayerView(Content.FULL, False, False, "normal", False, None, "connected", None)
    tree = CardTree((view.path,), (view.type,), ("s",))
    view_root.apply(
        UiFrame(1, 0.0, layer, ConnView("connected", False, None), "h1", tree, (), (), (view,))
    )
    assert view_root.paths == [view.path]  # the proxies exist before the view does
    engine = QQmlEngine()
    engine.warnings.connect(lambda ws: messages.extend(w.toString() for w in ws))
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_DIR / "MainView.qml")))
    try:
        assert component.status() == QQmlComponent.Status.Ready, component.errorString()
        made = component.createWithInitialProperties({"cards": view_root})
        assert made is not None, component.errorString()
        QQmlEngine.setObjectOwnership(made, QQmlEngine.ObjectOwnership.CppOwnership)
        app.processEvents()
        card = made.findChild(QQuickItem, f"card:{view.path}")
        assert card is not None
        assert made.findChild(QObject, "nameText") is not None
        assert messages == []
        made.deleteLater()
        _drain()
    finally:
        qInstallMessageHandler(None)
        engine.deleteLater()
        _drain()


def test_a_scripted_visibility_change_hides_the_item_and_moves_its_neighbour(
    tmp_path: Path, loaded: Any
) -> None:
    from PySide6.QtCore import QEventLoop, QObject, QPointF, Qt, QTimer, Slot
    from PySide6.QtQuick import QQuickItem

    from hapanel.engine.present.frame import UiFrame
    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    event = {"c": {"light.fx_beta": {"+": {"s": "off", "lu": 1796205601.0}}}}
    door = {"c": {"binary_sensor.fx_alpha_door": {"+": {"s": "on", "lu": 1796205601.0}}}}
    scenario = _hiding_scenario(
        tmp_path, [{"at": 1.0, "event": event}, {"at": 1.0, "event": door}]
    )
    clock = ManualClock()
    bridge = UiBridge()
    runtime = PanelRuntime(
        Config(), _switches(scenario), tmp_path / "state", BridgeSink(bridge), clock,
        sleep=clock.sleep,
    )  # fmt: skip
    model = LayerModel()
    view_root = ViewRoot()
    reporter = ViewportReporter(runtime.ui_input)
    bridge.route(model, None, view_root)
    window = loaded("Main.qml", model, {"viewRoot": view_root, "viewportReporter": reporter})
    window.root.setWidth(LOGICAL_WIDTH)
    window.root.setHeight(WINDOW_HEIGHT)
    window.app.processEvents()
    loop = QEventLoop()
    seen: set[str] = set()

    class Watcher(QObject):
        @Slot(object)
        def got(self, frame: object) -> None:
            # Queued after the bridge routed the frame, so the proxies and the items are done.
            if isinstance(frame, UiFrame):
                seen.update(d.path for d in frame.cards)
                if {BETA_CARD, DOOR_CHILD} <= seen:
                    loop.quit()

    first_views: dict[str, Any] = {}

    class Recorder(QObject):
        @Slot(object)
        def got(self, frame: object) -> None:
            if isinstance(frame, UiFrame) and frame.views and not first_views:
                first_views.update({v.path: v for v in frame.views})

    watcher = Watcher()
    recorder = Recorder()
    bridge.frame.connect(recorder.got, Qt.ConnectionType.QueuedConnection)
    bridge.frame.connect(watcher.got, Qt.ConnectionType.QueuedConnection)
    try:
        runtime.start()
        QTimer.singleShot(WAIT_MS, loop.quit)
        loop.exec()
        window.app.processEvents()
        flick = _flick(window)
        view = window.find("mainLoader").property("item")
        beta_proxy = view_root.proxy(BETA_CARD)
        gamma_proxy = view_root.proxy(GAMMA_CARD)
        assert beta_proxy is not None and gamma_proxy is not None
        assert beta_proxy.property("visible") is False
        beta = view.findChild(QQuickItem, f"card:{BETA_CARD}")
        gamma = view.findChild(QQuickItem, f"card:{GAMMA_CARD}")
        assert beta is not None and gamma is not None
        assert beta.isVisible() is False
        rect = gamma_proxy.property("rect")  # a QRectF
        origin = gamma.mapToItem(flick, QPointF(0.0, 0.0))
        assert abs(origin.x() - rect.x()) <= QUARTER_PX
        assert abs(origin.y() - rect.y()) <= QUARTER_PX
        # Gamma moved into the cell beta left: its old place was after beta's, now it is beta's.
        beta_before, gamma_before = first_views[BETA_CARD].rect, first_views[GAMMA_CARD].rect
        assert gamma_before != beta_before
        assert abs(rect.x() - beta_before.x) <= QUARTER_PX
        assert abs(rect.y() - beta_before.y) <= QUARTER_PX
        assert gamma_proxy.property("visible") is True
        # The conditional's child is drawn in the wrapper's cell once the door opens, with its
        # own item, and the card after the wrapper sits below it.
        child_proxy = view_root.proxy(DOOR_CHILD)
        next_proxy = view_root.proxy(DOOR_NEXT)
        assert child_proxy is not None and next_proxy is not None
        assert view_root.parentOf(DOOR_CHILD) == DOOR_WRAPPER
        assert first_views[DOOR_CHILD].visible is False
        assert child_proxy.property("visible") is True
        child = view.findChild(QQuickItem, f"card:{DOOR_CHILD}")
        assert child is not None and child.isVisible() is True
        child_rect = child_proxy.property("rect")
        child_origin = child.mapToItem(flick, QPointF(0.0, 0.0))
        assert abs(child_origin.y() - child_rect.y()) <= QUARTER_PX
        next_rect = next_proxy.property("rect")
        assert next_rect.y() >= child_rect.y() + child_rect.height() - QUARTER_PX
        # Beta closed one row and the door opened one, so the neighbour ends where it began;
        # the door alone moving it is the next test.
        assert next_rect.y() == first_views[DOOR_NEXT].rect.y
    finally:
        runtime.stop()
    assert window.messages == []


def test_a_door_event_alone_opens_the_conditional_child_and_pushes_its_neighbour_down(
    tmp_path: Path, loaded: Any
) -> None:
    from PySide6.QtCore import QEventLoop, QObject, Qt, QTimer, Slot
    from PySide6.QtQuick import QQuickItem

    from hapanel.engine.present.frame import UiFrame
    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    door = {"c": {"binary_sensor.fx_alpha_door": {"+": {"s": "on", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": door}])
    clock = ManualClock()
    bridge = UiBridge()
    runtime = PanelRuntime(
        Config(), _switches(scenario), tmp_path / "state", BridgeSink(bridge), clock,
        sleep=clock.sleep,
    )  # fmt: skip
    model = LayerModel()
    view_root = ViewRoot()
    reporter = ViewportReporter(runtime.ui_input)
    bridge.route(model, None, view_root)
    window = loaded("Main.qml", model, {"viewRoot": view_root, "viewportReporter": reporter})
    window.root.setWidth(LOGICAL_WIDTH)
    window.root.setHeight(WINDOW_HEIGHT)
    window.app.processEvents()
    loop = QEventLoop()
    seen: set[str] = set()
    first_views: dict[str, Any] = {}

    class Watcher(QObject):
        @Slot(object)
        def got(self, frame: object) -> None:
            if isinstance(frame, UiFrame):
                if frame.views and not first_views:
                    first_views.update({v.path: v for v in frame.views})
                seen.update(d.path for d in frame.cards)
                if DOOR_CHILD in seen:
                    loop.quit()

    watcher = Watcher()
    bridge.frame.connect(watcher.got, Qt.ConnectionType.QueuedConnection)
    try:
        runtime.start()
        QTimer.singleShot(WAIT_MS, loop.quit)
        loop.exec()
        window.app.processEvents()
        view = window.find("mainLoader").property("item")
        child_proxy = view_root.proxy(DOOR_CHILD)
        next_proxy = view_root.proxy(DOOR_NEXT)
        assert child_proxy is not None and next_proxy is not None
        assert first_views[DOOR_CHILD].visible is False
        assert child_proxy.property("visible") is True
        child = view.findChild(QQuickItem, f"card:{DOOR_CHILD}")
        assert child is not None and child.isVisible() is True
        next_rect = next_proxy.property("rect")
        assert next_rect.y() > first_views[DOOR_NEXT].rect.y
    finally:
        runtime.stop()
    assert window.messages == []


# --- Heading, Glance and ItemBadge (M3.4 part 2) ----------------------------------------------


def test_a_heading_draws_literal_text_and_only_the_visible_badges(card: Any) -> None:
    heading = card("Heading.qml", _heading_view((_badge("21 <i>C</i>", chr(0xF050F)),)))
    assert heading.messages == []
    text = heading.find("headingText")
    assert text.property("text") == "Now <b>x</b>"
    assert _qml_true(text, "textFormat === Text.PlainText")
    assert _qml_true(text, "maximumLineCount === 1")
    assert heading.item.objectName() == "card:h0"
    assert heading.item.property("stale") is False
    assert len(heading.find_all("itemBadge")) == 1
    badge_text = heading.find("badgeText")
    assert badge_text.property("text") == "21 <i>C</i>"
    assert _qml_true(badge_text, "textFormat === Text.PlainText")
    assert bool(heading.find("headingGlyph").property("visible")) is False
    assert heading.item.height() == 56.0
    # Without an icon the text starts at the side padding, and the badge, the glyph and the text
    # all centre on the card's own 56 px, not on the 32 px heading constant.
    assert abs(text.x() - 8.0) <= QUARTER_PX
    badge = heading.find("itemBadge")
    assert abs(badge.height() - 56.0) <= QUARTER_PX
    assert abs((text.y() + text.height() / 2) - (badge.y() + badge.height() / 2)) <= QUARTER_PX


def test_a_hidden_badge_is_absent(card: Any) -> None:
    heading = card("Heading.qml", _heading_view((_badge("1"), _badge("2"))))
    assert len(heading.find_all("itemBadge")) == 2
    assert heading.proxy.apply([("items", (_badge("1"),))]) == ["items"]
    assert [b.property("text") for b in heading.find_all("badgeText")] == ["1"]


def test_a_badge_loads_alone_with_a_dummy_entry(card: Any) -> None:
    entry = {"stateText": "5 <b>x</b>", "iconGlyph": "", "iconColor": "#44739e",
             "stateColor": "#b0b0b0"}  # fmt: skip
    badge = card("ItemBadge.qml", _heading_view(), {"entry": entry})
    assert badge.messages == []
    text = badge.find("badgeText")
    assert text.property("text") == "5 <b>x</b>"
    assert _qml_true(text, "textFormat === Text.PlainText")
    assert bool(badge.find("badgeGlyph").property("visible")) is False


def test_a_heading_without_badges_has_none_and_a_badge_without_a_glyph_draws_no_icon(
    card: Any,
) -> None:
    none = card("Heading.qml", _heading_view())
    assert none.find_all("itemBadge") == []
    assert none.find("badges") is not None
    plain = card("Heading.qml", _heading_view((_badge("on"),)))
    assert bool(plain.find("badgeGlyph").property("visible")) is False
    assert bool(plain.find("badgeText").property("visible")) is True


def test_a_badge_change_fires_items_changed_exactly_once(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    heading = card("Heading.qml", _heading_view((_badge("1"), _badge("2"))))
    spy = QSignalSpy(heading.proxy.itemsChanged)
    changed = (_badge("1"), _badge("3"))
    assert heading.proxy.apply([("items", changed)]) == ["items"]
    assert heading.proxy.apply([("items", changed)]) == []
    assert spy.count() == 1
    texts = heading.find_all("badgeText")
    assert sorted(b.property("text") for b in texts) == ["1", "3"]


def test_items_without_an_index_have_no_touch_handler(card: Any) -> None:
    views = (("Heading.qml", _heading_view((_badge("1"),))), ("Glance.qml", _glance_view()))
    for name, view in views:
        built = card(name, view)
        visited = built.items()
        # The walk reaches the Repeater delegates: a badge or a cell is among what it visits.
        assert any(i.objectName() in ("itemBadge", "glanceCell0") for i in visited), name
        for item in visited:
            for child in [item, *item.children()]:
                assert "Handler" not in child.metaObject().className(), name


def test_a_glance_draws_literal_cells_at_the_engine_geometry(card: Any) -> None:
    from hapanel.engine import layout

    glance = card("Glance.qml", _glance_view(count=3, columns=2, title="Title <b>t</b>"))
    assert glance.messages == []
    assert glance.find("glanceTitle").property("text") == "Title <b>t</b>"
    names = glance.find_all("cellName")
    assert len(names) == 3
    assert sorted(n.property("text") for n in names) == [
        "Sensor 0 <b>b</b>", "Sensor 1 <b>b</b>", "Sensor 2 <b>b</b>",
    ]
    for item in names + glance.find_all("cellState"):
        assert _qml_true(item, "textFormat === Text.PlainText")
    cell = glance.find("glanceCell0")
    expected_cell = (
        layout.GLANCE_NAME_HEIGHT + layout.GLANCE_ICON_HEIGHT + layout.GLANCE_STATE_HEIGHT
    )
    assert abs(cell.height() - expected_cell) <= QUARTER_PX
    second_row = glance.find("glanceCell2")
    assert abs(second_row.y() - (expected_cell + layout.GLANCE_ROW_GAP)) <= QUARTER_PX
    # Two columns in 400 px with 16 px side padding: cells 184 px wide, the third wraps to row two.
    width = (400.0 - 32.0) / 2
    for index, (x, y) in enumerate(((0.0, 0.0), (width, 0.0), (0.0, expected_cell + 12.0))):
        built = glance.find(f"glanceCell{index}")
        assert abs(built.x() - x) <= QUARTER_PX and abs(built.width() - width) <= QUARTER_PX
        assert abs(built.y() - y) <= QUARTER_PX
    state = glance.find("cellState")
    assert abs(state.y() - (expected_cell - layout.GLANCE_STATE_HEIGHT)) <= QUARTER_PX
    grid = glance.find("glanceGrid")
    assert abs(grid.y() - layout.GLANCE_TITLE_HEIGHT) <= QUARTER_PX


# --- Gauge (M3.8, gauge-qml) -------------------------------------------------------------------


def _levels() -> tuple[GaugeLevel, ...]:
    return (
        GaugeLevel(0.0, 0.3, "#039be5", ""),
        GaugeLevel(0.3, 0.8, "#43a047", "ok <b>x</b>"),
        GaugeLevel(0.8, 1.0, "#db4437", ""),
    )


def _gauge_path_property(item: Any, expression: str) -> Any:
    """Read one property of the first ShapePath arc below `item` from inside QML."""
    from PySide6.QtQml import QQmlEngine, QQmlExpression

    context = QQmlEngine.contextForObject(item)
    assert context is not None
    expr = QQmlExpression(context, item, expression)
    result = expr.evaluate()
    value = result[0] if isinstance(result, tuple) else result
    assert not expr.hasError(), expr.error().toString()
    return value


def test_a_gauge_has_no_touch_handler_and_draws_plain_text(card: Any) -> None:
    gauge = card("Gauge.qml", _gauge_view())
    assert gauge.messages == []
    assert not any("Handler" in i.metaObject().className() for i in gauge.items())
    for name in ("valueText", "nameText"):
        assert _qml_true(gauge.find(name), "textFormat === Text.PlainText")
    assert gauge.find("valueText").property("text") == "42 %"
    assert gauge.find("nameText").property("text") == "Hall <b>gauge</b>"


def test_a_needle_is_rotated_by_180_times_the_fraction(card: Any) -> None:
    gauge = card("Gauge.qml", _gauge_view(fraction=0.25, needle=True, levels=_levels()))
    assert gauge.messages == []
    needle = gauge.find("needle")
    assert bool(needle.property("visible")) is True
    assert needle.property("rotation") == pytest.approx(45.0)
    assert bool(gauge.find("valueArc").property("visible")) is False
    # A delta to the fraction changes only the rotation.
    before = [(i.objectName(), i.width(), i.height()) for i in gauge.items()]
    assert gauge.proxy.apply([("fraction", 1.0)]) == ["fraction"]
    assert needle.property("rotation") == pytest.approx(180.0)
    assert [(i.objectName(), i.width(), i.height()) for i in gauge.items()] == before
    assert gauge.proxy.apply([("fraction", 1.0)]) == []


def test_a_gauge_without_a_needle_sweeps_a_value_arc(card: Any) -> None:
    gauge = card("Gauge.qml", _gauge_view(fraction=0.5))
    assert gauge.messages == []
    arc = gauge.find("valueArc")
    assert bool(arc.property("visible")) is True
    assert bool(gauge.find("needle").property("visible")) is False
    assert gauge.find_all("levelArc") == []
    assert _gauge_path_property(arc, "data[0].pathElements[0].sweepAngle") == pytest.approx(90.0)
    assert _gauge_path_property(arc, "data[0].strokeColor.toString()") == "#43a047"
    base = gauge.find("baseArc")
    assert _gauge_path_property(base, "data[0].pathElements[0].startAngle") == 180
    assert _gauge_path_property(base, "data[0].pathElements[0].sweepAngle") == 180
    gauge.proxy.apply([("fraction", 0.25)])
    assert _gauge_path_property(arc, "data[0].pathElements[0].sweepAngle") == pytest.approx(45.0)


def test_the_gauge_base_arc_shows_on_a_card_of_the_page_colour(card: Any) -> None:
    view = _gauge_view()
    gauge = card("Gauge.qml", replace(view, style=replace(view.style, background="#000000")))
    assert gauge.messages == []
    assert gauge.item.property("color").name() == "#000000"
    # No `theme` here: the fallback is the state-inactive default, not the page colour.
    base = gauge.find("baseArc")
    assert _gauge_path_property(base, "data[0].strokeColor.toString()") == "#333333"


def test_an_unavailable_gauge_draws_the_disabled_colours(card: Any) -> None:
    gauge = card("Gauge.qml", _gauge_view(fraction=0.0, available=False))
    assert gauge.messages == []
    assert gauge.find("valueText").property("text") == "Unavailable"
    for name in ("valueText", "nameText"):
        assert gauge.find(name).property("color").name() == "#6f6f6f"
    arc = gauge.find("valueArc")
    assert _gauge_path_property(arc, "data[0].strokeColor.toString()") == "#5c5c5c"
    assert _gauge_path_property(arc, "data[0].pathElements[0].sweepAngle") == 0


def test_gauge_levels_repeat_and_follow_the_proxy(card: Any) -> None:
    gauge = card("Gauge.qml", _gauge_view(needle=True, levels=_levels()))
    assert gauge.messages == []
    arcs = gauge.find_all("levelArc")
    assert len(arcs) == 3
    arc = arcs[1]
    assert _gauge_path_property(arc, "data[0].pathElements[0].startAngle") == pytest.approx(234.0)
    assert _gauge_path_property(arc, "data[0].pathElements[0].sweepAngle") == pytest.approx(90.0)
    assert _gauge_path_property(arcs[2], "data[0].strokeColor.toString()") == "#db4437"
    gauge.proxy.apply([("levels", _levels()[:1])])
    assert len(gauge.find_all("levelArc")) == 1


def test_a_gauge_renders_in_a_window_with_the_radius_from_its_size(card: Any) -> None:
    from PySide6.QtQuick import QQuickWindow

    gauge = card("Gauge.qml", _gauge_view(needle=True, fraction=0.5, levels=_levels()))
    window = QQuickWindow()
    try:
        window.resize(300, 200)
        gauge.item.setParentItem(window.contentItem())
        window.show()
        _settle(gauge.app)
        _drain()
        assert gauge.messages == []
        radius = gauge.item.property("arcRadius")
        assert 0 < radius <= gauge.item.width() / 2
        for name in ("baseArc", "valueArc"):
            assert gauge.find(name).width() == gauge.item.width()
        gauge.item.setProperty("width", 120.0)
        _settle(gauge.app)
        assert gauge.item.property("arcRadius") <= 120.0 / 2
    finally:
        gauge.item.setParentItem(None)
        window.close()
        window.deleteLater()
        _drain()


def test_a_glance_cell_without_a_glyph_draws_no_icon(card: Any) -> None:
    view = _glance_view(count=1, columns=1)
    bare = dataclasses.replace(view, title="", columns=1, items=(_badge("5", "", "Name"),))
    glance = card("Glance.qml", bare)
    assert glance.messages == []
    assert bool(glance.find("cellGlyph").property("visible")) is False


# --- BadgesRow (M3.4 part 2, view badges) ------------------------------------------------------


def test_a_badges_row_loads_clean_centres_its_badges_and_takes_the_engine_rectangle(
    card: Any,
) -> None:
    row = card(
        "BadgesRow.qml",
        _badges_view((_badge("1 <b>x</b>", chr(0xF050F)), _badge("22"), _badge("3", "", "Name"))),
    )
    assert row.messages == []
    assert row.item.objectName() == "card:views[0].badges"
    assert row.item.property("stale") is False
    assert (row.item.x(), row.item.y(), row.item.width(), row.item.height()) == (
        0.0, 0.0, 400.0, 56.0,
    )  # fmt: skip
    badges = row.find_all("itemBadge")
    assert len(badges) == 3
    inner = row.find("badgeRow")
    assert abs((inner.x() + inner.width() / 2) - 200.0) <= QUARTER_PX
    assert abs(inner.width() - (badges[-1].x() + badges[-1].width())) <= QUARTER_PX
    texts = [b.property("text") for b in row.find_all("badgeText")]
    assert texts == ["1 <b>x</b>", "22", "3"]
    names = [n for n in row.find_all("badgeName") if bool(n.property("visible"))]
    assert [n.property("text") for n in names] == ["Name"]
    for item in row.items():
        for child in [item, *item.children()]:
            assert "Handler" not in child.metaObject().className()


def test_a_hidden_badges_row_is_not_visible_and_a_new_item_list_redraws(card: Any) -> None:
    row = card("BadgesRow.qml", _badges_view((_badge("1"), _badge("2"))))
    assert row.proxy.apply([("items", (_badge("1"),))]) == ["items"]
    assert [b.property("text") for b in row.find_all("badgeText")] == ["1"]
    assert row.proxy.apply([("rect", Rect(0.0, 0.0, 400.0, 0.0)), ("visible", False)]) == [
        "rect",
        "visible",
    ]
    assert bool(row.item.property("visible")) is False
    assert row.item.height() == 0.0


ALL_ROW_KINDS = (
    _row("entity", "Lamp <b>one</b>", "On <i>now</i>", chr(0xF0335)),
    _row("attribute", "Attr", "5 W"),
    _row("toggle", "Plug <u>a</u>", "On", chr(0xF0335), True),
    _row("toggle", "Plug b", "Off", chr(0xF0335), False),
    _row("divider"),
    _row("section", "Section <b>s</b>"),
    _row("unsupported", "Not supported"),
)


def test_the_entities_card_loads_with_every_row_kind_and_draws_the_engine_geometry(
    card: Any,
) -> None:
    from PySide6.QtCore import QPointF

    from hapanel.engine import layout

    entities = card("Entities.qml", _entities_view(ALL_ROW_KINDS))
    assert entities.messages == []
    item = entities.item
    expected = layout.rows_height("Plugs <b>x</b>", [row.kind for row in ALL_ROW_KINDS])
    assert abs(item.height() - expected) <= QUARTER_PX
    assert entities.find("entitiesTitle").property("text") == "Plugs <b>x</b>"
    heights = {
        "entity": layout.ENTITIES_ROW_HEIGHT,
        "attribute": layout.ENTITIES_ROW_HEIGHT,
        "toggle": layout.ENTITIES_ROW_HEIGHT,
        "unsupported": layout.ENTITIES_ROW_HEIGHT,
        "divider": layout.ENTITIES_DIVIDER_HEIGHT,
        "section": layout.ENTITIES_SECTION_HEIGHT,
    }
    top = layout.ENTITIES_TITLE_HEIGHT
    rows = [entities.find(f"entitiesRow{i}") for i in range(len(ALL_ROW_KINDS))]
    column = entities.find("entitiesRows")
    assert abs(column.y() - top) <= QUARTER_PX
    for index, (row, view) in enumerate(zip(rows, ALL_ROW_KINDS, strict=True)):
        assert abs(row.height() - heights[view.kind]) <= QUARTER_PX, index
        assert abs(row.mapToItem(item, QPointF(0.0, 0.0)).y() - (top + sum(
            heights[v.kind] for v in ALL_ROW_KINDS[:index]
        ))) <= QUARTER_PX, index
    last = rows[-1]
    bottom = last.mapToItem(item, QPointF(0.0, 0.0)).y() + last.height()
    assert abs(bottom + layout.ENTITIES_PAD_BOTTOM - item.height()) <= QUARTER_PX
    # Markup stays literal in every text item.
    names = sorted(t.property("text") for t in entities.find_all("rowName") if t.property("text"))
    assert "Lamp <b>one</b>" in names and "Plug <u>a</u>" in names
    assert [t.property("text") for t in entities.find_all("rowSection") if t.property("text")] == [
        "Section <b>s</b>"
    ]
    for name in ("entitiesTitle", "rowName", "rowState", "rowSection", "rowGlyph"):
        for text in entities.find_all(name):
            assert _qml_true(text, "textFormat === Text.PlainText"), name
    # Four rows with a glyph or a state: the toggles draw a control and no state text.
    toggles = [t for t in entities.find_all("rowToggle") if t.isVisible()]
    assert len(toggles) == 2
    assert len([d for d in entities.find_all("rowDivider") if d.isVisible()]) == 1
    states = [t.property("text") for t in entities.find_all("rowState") if t.isVisible()]
    assert states == ["On <i>now</i>", "5 W"]


def test_an_entities_toggle_is_drawn_as_shapes_and_follows_the_active_flag(card: Any) -> None:
    on = _row("toggle", "A", "On", "", True)
    off = _row("toggle", "B", "Off", "", False)
    entities = card("Entities.qml", _entities_view((on, off), title=""))
    assert entities.messages == []
    knobs = entities.find_all("toggleKnob")
    assert len(knobs) == 2
    assert knobs[0].x() > knobs[1].x()  # the active knob sits at the right end of the track
    entities.proxy.apply([("items", (off, on))])
    knobs = entities.find_all("toggleKnob")
    assert knobs[0].x() < knobs[1].x()
    assert entities.messages == []


def test_rows_without_controls_or_an_index_take_no_touch(card: Any) -> None:
    entities = card("Entities.qml", _entities_view(ALL_ROW_KINDS))
    visited = entities.items()
    assert any(i.objectName() == "rowToggle" for i in visited)  # the walk reaches the delegates
    for item in visited:
        if any("Handler" in child.metaObject().className() for child in item.children()):
            assert item.objectName() == "rowToggleArea" and not item.isVisible()


# --- auto-entities membership and the card registry (M3.4 part 2) ------------------------------


def test_a_scripted_membership_change_updates_the_rows_and_moves_the_neighbour(
    tmp_path: Path, loaded: Any
) -> None:
    from PySide6.QtCore import QEventLoop, QObject, QPointF, Qt, QTimer, Slot
    from PySide6.QtQuick import QQuickItem

    from hapanel.engine.present.frame import UiFrame
    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    event = {"c": {"light.fx_beta": {"+": {"s": "off", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": event}])
    clock = ManualClock()
    bridge = UiBridge()
    runtime = PanelRuntime(
        Config(), _switches(scenario), tmp_path / "state", BridgeSink(bridge), clock,
        sleep=clock.sleep,
    )  # fmt: skip
    model = LayerModel()
    view_root = ViewRoot()
    reporter = ViewportReporter(runtime.ui_input)
    bridge.route(model, None, view_root)
    window = loaded("Main.qml", model, {"viewRoot": view_root, "viewportReporter": reporter})
    window.root.setWidth(LOGICAL_WIDTH)
    window.root.setHeight(WINDOW_HEIGHT)
    window.app.processEvents()
    loop = QEventLoop()
    seen: set[str] = set()
    first_views: dict[str, Any] = {}

    class Watcher(QObject):
        @Slot(object)
        def got(self, frame: object) -> None:
            if isinstance(frame, UiFrame):
                if frame.views and not first_views:
                    first_views.update({v.path: v for v in frame.views})
                seen.update(d.path for d in frame.cards)
                if LIGHTS in seen:
                    loop.quit()

    watcher = Watcher()
    bridge.frame.connect(watcher.got, Qt.ConnectionType.QueuedConnection)

    def row_names(item: Any) -> list[str]:
        return [
            str(i.property("text")) for i in _walk(item)
            if i.objectName() == "rowName" and i.property("text")
        ]

    try:
        runtime.start()
        QTimer.singleShot(WAIT_MS, loop.quit)
        loop.exec()
        window.app.processEvents()
        flick = _flick(window)
        view = window.find("mainLoader").property("item")
        lights = view.findChild(QQuickItem, f"card:{LIGHTS}")
        neighbour = view.findChild(QQuickItem, f"card:{LIGHTS_NEXT}")
        assert lights is not None and neighbour is not None
        # The list lost the beta row and is shorter; its neighbour sits where it ended.
        names = row_names(lights)
        assert len(names) == 4 and "Light beta" not in names
        assert len(first_views[LIGHTS].items) == 5
        assert view_root.proxy(LIGHTS).property("visible") is True
        rect = view_root.proxy(LIGHTS_NEXT).property("rect")  # a QRectF
        assert rect.y() < first_views[LIGHTS_NEXT].rect.y
        origin = neighbour.mapToItem(flick, QPointF(0.0, 0.0))
        assert abs(origin.y() - rect.y()) <= QUARTER_PX
        lights_rect = view_root.proxy(LIGHTS).property("rect")
        assert abs(lights.height() - lights_rect.height()) <= QUARTER_PX
        assert rect.y() >= lights_rect.y() + lights_rect.height() - QUARTER_PX
    finally:
        runtime.stop()
    assert window.messages == []


def _clock_view() -> ClockView:
    return ClockView(
        "c0", "clock", Rect(10.0, 20.0, 300.0, 100.0), True, False,
        ViewStyle("#242424", "#666666", "#f0f0f0", "#b0b0b0"),
        "9:05 AM", "Sunday, December 20", False,
    )  # fmt: skip


def _weather_view(interactive: bool = False) -> WeatherView:
    return WeatherView(
        "w0", "weather", Rect(10.0, 20.0, 400.0, 114.0), True, interactive,
        ViewStyle("#242424", "#666666", "#f0f0f0", "#b0b0b0"),
        "mdi:weather-sunny", "\U000F0599", "Home", "Sunny", "21.5 C", "40%",
    )  # fmt: skip


def _markdown_view(
    words: tuple[str, ...] = ("Hello ", "world"),
    template_stale: bool = False,
    error_text: str = "",
) -> MarkdownView:
    from hapanel.engine.markdown import MdBlock, MdWord

    block = MdBlock("p", "left", 0, "", tuple(MdWord(w) for w in words))
    return MarkdownView(
        "m0", "markdown", Rect(10.0, 20.0, 400.0, 200.0), True, False,
        ViewStyle("#242424", "#666666", "#f0f0f0", "#b0b0b0"),
        "Note", (block,), template_stale, error_text,
    )  # fmt: skip


def _registry_components() -> dict[str, str]:
    """The registry's key to the file of its component, read from CardRegistry.qml itself."""
    import re

    text = (QML_DIR / "cards" / "CardRegistry.qml").read_text(encoding="utf-8")
    components = dict(
        re.findall(r"readonly property Component (\w+): Component \{\s*(\w+) \{\}", text)
    )
    return {key: f"{name}.qml" for key, name in components.items()}


_FACE_STYLE = ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0")


def _map_view(**changes: Any) -> MapView:
    view = MapView(
        "mp0", "map", Rect(0.0, 0.0, 300.0, 396.0), True, False, _FACE_STYLE,
        slot=4, generation=0, has_still=False, pin_x=0.25, pin_y=0.5, pin_radius=0.1,
        state_text="Work <b>x</b>", distance_text="1.2 km", changed_text="5 minutes ago",
        note="Waiting for the map",
    )
    return replace(view, **changes)


def _home_view(**changes: Any) -> HomeView:
    """Two rooms side by side, 4 by 3 metres each, with their floors and one wall between
    them; the first takes a tap, the second none. The scale and the centre are `home.fit`'s."""
    from hapanel.engine.present.home import HOME_PITCH, HOME_YAW, fit

    boxes = (
        HomeBox(2.0, -0.06, 1.5, 4.0, 0.12, 3.0, "#ecdcc4"),
        HomeBox(6.0, -0.06, 1.5, 4.0, 0.12, 3.0, "#f4f5fb"),
        HomeBox(4.0, 0.19, 1.5, 0.1, 0.38, 3.1, "#f7f7fd"),
    )
    rect = Rect(0.0, 0.0, 600.0, 300.0)
    scale, centre_x, centre_z = fit(
        [dataclasses.asdict(box) for box in boxes], rect.width, rect.height
    )
    view = HomeView(
        "hm0", "home", rect, True, False, _FACE_STYLE,
        home_boxes=boxes,
        home_rooms=(
            HomeRoom(0.0, 0.0, 4.0, 3.0, 0, "Room 0"), HomeRoom(4.0, 0.0, 4.0, 3.0, -1, "Room 1"),
        ),
        home_scale=scale, home_x=centre_x, home_z=centre_z,
        home_yaw=HOME_YAW, home_pitch=HOME_PITCH, note="",
    )
    return replace(view, **changes)


def _dummy_view(key: str) -> CardView:
    return {
        "tile": _tile_view,
        "heading": _heading_view,
        "glance": _glance_view,
        "entities": lambda: _entities_view((_row("entity", "A", "on"),)),
        "badges": _badges_view,
        "container": _container_view,
        "clock": _clock_view,
        "weather": _weather_view,
        "markdown": _markdown_view,
        "bubble": _bubble_view,
        "picture": _picture_view,
        "picture_glance": _picture_glance_view,
        "gauge": _gauge_view,
        "graph": _graph_view,
        "energy": _energy_view,
        "calendar": _calendar_view,
        "windrose": _windrose_view,
        "horizon": _horizon_view,
        "radar": _radar_view,
        "flow": _flow_view,
        "climate": lambda: ClimateView(
            "cl0", "climate", Rect(0.0, 0.0, 300.0, 256.0), True, False, _FACE_STYLE,
            "Hall", "Heat", "70", "", "#ff8100", 150.0, 150.0, 90.0, (), (),
        ),
        "media": lambda: MediaView(
            "md0", "media", Rect(0.0, 0.0, 300.0, 92.0), True, False, _FACE_STYLE,
            "", "", "Den", "", "Off", "", "#44739e",
        ),
        "receiver": lambda: ReceiverView(
            "rx0", "receiver", Rect(0.0, 0.0, 300.0, 160.0), True, False, _FACE_STYLE,
            "", "HDMI1", "STRAIGHT", 180.0, (Readout("MODE", "STRAIGHT", 16.0, 14.0, 80.0),),
            (DigitBar(250.0, 60.0, 5.0, 20.0, True),),
        ),
        "remote": lambda: RemoteView(
            "rm0", "remote", Rect(0.0, 0.0, 300.0, 120.0), True, False, _FACE_STYLE,
            "TV", "", "View only", (RemoteKey("key", 12.0, 48.0, 52.0, 52.0, "", "Power"),),
        ),
        "map": _map_view,
        "home": _home_view,
        "placeholder": _placeholder_view,
    }[key]()


def test_the_registry_has_exactly_the_keys_the_tests_know() -> None:
    assert set(_registry_components()) == set(INSIDE_BY_TYPE)


@pytest.mark.parametrize("key", sorted(INSIDE_BY_TYPE))
def test_every_registry_key_loads_with_a_dummy_view_and_no_qml_warning(
    card: Any, key: str
) -> None:
    made = card(_registry_components()[key], _dummy_view(key))
    assert made.messages == []
    assert made.find(INSIDE_BY_TYPE[key]) is not None


# --- containers ------------------------------------------------------------------------------


def test_a_container_without_a_title_draws_nothing_and_has_no_touch_handler(card: Any) -> None:
    container = card("Container.qml", _container_view())
    assert container.messages == []
    item = container.item
    assert (item.property("x"), item.property("y")) == (100.0, 200.0)
    assert (item.property("width"), item.property("height")) == (300.0, 120.0)
    body = container.find("containerBody")
    # The body sits at the origin of the card layer, so a nested card's own rectangle is its place.
    assert (body.property("x"), body.property("y")) == (-100.0, -200.0)
    assert container.find_all("typeText") == []
    names = [i.objectName() for i in container.items()]
    assert names == ["card:c0", "containerTitle", "containerBody"]
    assert bool(container.find("containerTitle").property("visible")) is False
    text = (QML_DIR / "cards" / "Container.qml").read_text(encoding="utf-8")
    assert "Handler" not in text and "MouseArea" not in text
    assert container.proxy.apply([("visible", False)]) == ["visible"]
    assert bool(item.property("visible")) is False


def test_a_container_draws_its_title_as_plain_text_in_the_header(card: Any) -> None:
    from hapanel.engine import layout

    container = card("Container.qml", _container_view(title="Batteries <b>t</b>"))
    assert container.messages == []
    title = container.find("containerTitle")
    assert title.property("text") == "Batteries <b>t</b>"
    assert bool(title.property("visible")) is True
    assert _qml_true(title, "textFormat === Text.PlainText")
    assert title.y() + title.height() <= layout.CONTAINER_TITLE_HEIGHT
    assert container.proxy.apply([("title", "")]) == ["title"]
    assert bool(title.property("visible")) is False


def _nested_tile(path: str, y: float) -> TileView:
    return dataclasses.replace(_tile_view(), path=path, rect=Rect(100.0, y, 300.0, 56.0))


def test_nested_cards_sit_at_their_rectangles_and_a_subtree_swaps_only_its_own_cards() -> None:
    from PySide6.QtCore import QPointF, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtQuick import QQuickItem

    from hapanel.engine.present.frame import ConnView, LayerView, UiFrame
    from hapanel.engine.present.views import SubtreeUpdate
    from hapanel.ui.view_root import ViewRoot

    messages: list[str] = []
    qInstallMessageHandler(lambda _mode, _ctx, message: messages.append(message))
    app = QGuiApplication.instance() or QGuiApplication([])
    view_root = ViewRoot()
    layer = LayerView(Content.FULL, False, False, "normal", False, None, "connected", None)
    conn = ConnView("connected", False, None)
    first, second, third = "c0.cards[0]", "c0.cards[1]", "c0.cards[2]"
    box = _container_view("c0", Rect(100.0, 200.0, 300.0, 120.0), (first, second))
    views = (box, _nested_tile(first, 200.0), _nested_tile(second, 264.0))
    tree = CardTree(("c0", first, second), ("container", "tile", "tile"), ("s", "c0", "c0"))
    view_root.apply(UiFrame(1, 0.0, layer, conn, "h1", tree, (), (), views))
    assert view_root.parentOf(first) == "c0"
    assert view_root.proxy(first).property("parentPath") == "c0"
    engine = QQmlEngine()
    engine.warnings.connect(lambda ws: messages.extend(w.toString() for w in ws))
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_DIR / "MainView.qml")))
    try:
        assert component.status() == QQmlComponent.Status.Ready, component.errorString()
        made = component.createWithInitialProperties({"cards": view_root})
        assert made is not None, component.errorString()
        QQmlEngine.setObjectOwnership(made, QQmlEngine.ObjectOwnership.CppOwnership)
        app.processEvents()
        # Drain any deferred deletes before looking items up.
        _drain()
        flick = made.findChild(QQuickItem, "mainFlick")
        kept = made.findChild(QQuickItem, f"card:{first}")
        gone = made.findChild(QQuickItem, f"card:{second}")
        assert flick is not None and kept is not None and gone is not None
        assert kept.parentItem().objectName() == "containerBody"
        for item, y in ((kept, 200.0), (gone, 264.0)):
            origin = item.mapToItem(flick, QPointF(0.0, 0.0))
            assert abs(origin.x() - 100.0) <= QUARTER_PX
            assert abs(origin.y() - y) <= QUARTER_PX
        swap = SubtreeUpdate(
            "c0", (second,), CardTree((third,), ("tile",), ("c0",)),
            (_nested_tile(third, 264.0),),
        )
        view_root.apply(
            UiFrame(2, 0.0, layer, conn, "h1", None, (), (), (), None, (swap,))
        )
        app.processEvents()
        _drain()
        assert made.findChild(QQuickItem, f"card:{first}") is kept  # not rebuilt
        assert made.findChild(QQuickItem, f"card:{second}") is None
        added = made.findChild(QQuickItem, f"card:{third}")
        assert added is not None and added.parentItem().objectName() == "containerBody"
        origin = added.mapToItem(flick, QPointF(0.0, 0.0))
        assert abs(origin.y() - 264.0) <= QUARTER_PX
        assert view_root.paths == ["c0", first, third]
        assert messages == []
        made.deleteLater()
        _drain()
    finally:
        qInstallMessageHandler(None)
        engine.deleteLater()
        _drain()


# --- the clock -------------------------------------------------------------------------------


def test_a_clock_shows_the_engine_text_as_plain_text_and_follows_a_delta(card: Any) -> None:
    clock = card("Clock.qml", _clock_view())
    assert clock.messages == []
    assert clock.find("timeText").property("text") == "9:05 AM"
    assert clock.find("dateText").property("text") == "Sunday, December 20"
    assert clock.proxy.apply([("time_text", "9:06 AM")]) == ["timeText"]
    assert clock.find("timeText").property("text") == "9:06 AM"
    text = (QML_DIR / "cards" / "Clock.qml").read_text(encoding="utf-8")
    assert "Timer" not in text and "Handler" not in text and "MouseArea" not in text
    assert text.count("Text.PlainText") == text.count("Text {")


# --- the weather card ------------------------------------------------------------------------


def test_a_weather_card_shows_the_engine_text_as_plain_text_and_follows_a_delta(card: Any) -> None:
    weather = card("Weather.qml", _weather_view())
    assert weather.messages == []
    assert weather.find("temperatureText").property("text") == "21.5 C"
    assert weather.find("stateText").property("text") == "Sunny"
    assert weather.find("humidityText").property("text") == "40%"
    assert weather.find("nameText").property("text") == "Home"
    assert weather.find("feedbackLoader").property("item") is None  # no handler exists
    assert weather.find_all("pressOverlay") == []
    assert weather.proxy.apply([("temperature_text", "22 C")]) == ["temperatureText"]
    assert weather.find("temperatureText").property("text") == "22 C"
    assert weather.proxy.apply([("humidity_text", "")]) == ["humidityText"]
    assert bool(weather.find("humidityText").property("visible")) is False


def test_an_interactive_weather_card_draws_press_feedback_only(card: Any) -> None:
    weather = card("Weather.qml", _weather_view(interactive=True))
    assert weather.messages == []
    assert weather.find("feedbackLoader").property("item") is not None


# --- the markdown card -----------------------------------------------------------------------


def test_every_markdown_word_is_plain_text_and_hostile_words_show_literally(card: Any) -> None:
    md = card("Markdown.qml", _markdown_view(("<img src=x> ", "[a](http://e)", "<b>x</b>")))
    _drain()
    assert md.messages == []
    words = md.find_all("mdWord")
    assert [w.property("text") for w in words] == ["<img src=x>", "[a](http://e)", "<b>x</b>"]
    for word in words:
        assert _qml_true(word, "textFormat === Text.PlainText")
    assert md.find("titleText").property("text") == "Note"
    assert _qml_true(md.find("titleText"), "textFormat === Text.PlainText")


def test_a_blocks_delta_fires_blocks_changed_once(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.engine.markdown import MdBlock, MdWord

    md = card("Markdown.qml", _markdown_view())
    spy = QSignalSpy(md.proxy.blocksChanged)
    block = MdBlock("h1", "center", 0, "", (MdWord("New", bold=True),))
    assert md.proxy.apply([("blocks", (block,))]) == ["blocks"]
    assert spy.count() == 1
    assert md.proxy.apply([("blocks", (block,))]) == []
    assert spy.count() == 1
    _drain()
    assert [w.property("text") for w in md.find_all("mdWord")] == ["New"]


def test_the_error_line_and_the_stale_mark_follow_the_fields(card: Any) -> None:
    md = card("Markdown.qml", _markdown_view())
    assert md.messages == []
    assert bool(md.find("errorLine").property("visible")) is False
    assert bool(md.find("staleMark").property("visible")) is False
    assert md.proxy.apply([("error_text", "Template error")]) == ["errorText"]
    assert md.find("errorLine").property("text") == "Template error"
    assert bool(md.find("errorLine").property("visible")) is True
    assert md.proxy.apply([("template_stale", True)]) == ["templateStale"]
    assert bool(md.find("staleMark").property("visible")) is True
    md.proxy.apply([("template_stale", False)])
    assert bool(md.find("staleMark").property("visible")) is False
    md.item.setProperty("stale", True)
    assert bool(md.find("staleMark").property("visible")) is True
    assert md.find_all("pressOverlay") == []


def test_the_proxy_blocks_map_shape_and_the_word_styles_are_drawn(card: Any) -> None:
    from hapanel.engine.markdown import MdBlock, MdWord

    block = MdBlock(
        "li", "left", 1, "-",
        (MdWord("b ", bold=True), MdWord("i ", italic=True), MdWord("c", code=True)),
    )  # fmt: skip
    md = card("Markdown.qml", _markdown_view())
    md.proxy.apply([("blocks", (block,))])
    _drain()
    assert md.messages == []
    got = md.proxy.property("blocks")
    assert got[0]["kind"] == "li" and got[0]["align"] == "left"
    assert got[0]["depth"] == 1 and got[0]["marker"] == "-"
    assert [(w["text"], w["bold"], w["italic"], w["code"]) for w in got[0]["words"]] == [
        ("b ", True, False, False), ("i ", False, True, False), ("c", False, False, True),
    ]  # fmt: skip
    bold, italic, code = md.find_all("mdWord")
    assert _qml_true(bold, "font.bold") and not _qml_true(bold, "font.italic")
    assert _qml_true(italic, "font.italic") and not _qml_true(italic, "font.bold")
    assert code.property("font").family() == "monospace"
    assert code.property("font").family() != bold.property("font").family()
    marker = md.find("mdMarker")
    assert marker.property("text") == "-" and bool(marker.property("visible"))


def test_a_centred_block_with_a_line_break_is_still_centred(card: Any) -> None:
    from hapanel.engine.markdown import MdBlock, MdWord

    block = MdBlock("p", "center", 0, "", (MdWord("ab "), MdWord("\n"), MdWord("cd")))
    md = card("Markdown.qml", _markdown_view())
    md.proxy.apply([("blocks", (block,))])
    _drain()
    assert md.messages == []
    assert float(md.find("mdFlow").property("x")) > 0.0


def test_a_line_break_starts_a_new_line_and_two_leave_an_empty_one(card: Any) -> None:
    from hapanel.engine.markdown import MdBlock, MdWord

    words = ("ab", "\n", "cd", "\n", "\n", "ef")
    block = MdBlock("p", "left", 0, "", tuple(MdWord(word) for word in words))
    md = card("Markdown.qml", _markdown_view())
    md.proxy.apply([("blocks", (block,))])
    _drain()
    with _Shown(md):
        md.find("mdFlow").ensurePolished()
        _drain()
        drawn = [w for w in md.find_all("mdWord") if w.property("text") != ""]
        assert [w.x() for w in drawn] == [0.0, 0.0, 0.0]
        first, second, third = (w.y() for w in drawn)
        line = drawn[0].height()
        assert abs(second - first - line) < 1.0
        assert abs(third - second - 2 * line) < 1.0


# --- the measured-height loop (M3.6 slice md-height-report) ------------------------------------


def test_the_reporter_gates_height_reports_and_drops_unusable_ones() -> None:
    from hapanel.ui.viewport import ViewportReporter

    sent: list[Any] = []
    reporter = ViewportReporter(sent.append)
    reporter.reportHeight("m0", 400.0, 100.0)
    reporter.reportHeight("m0", 400.0, 100.5)  # a sub-pixel change is not sent
    reporter.reportHeight("m0", 400.0, 101.0)
    assert sent == [MeasuredHeight("m0", 400.0, 100.0), MeasuredHeight("m0", 400.0, 101.0)]
    for path, width, height in [
        ("m1", 0.0, 10.0), ("m1", 10.0, 0.0), ("m1", 10.0, -1.0), ("m1", float("nan"), 10.0),
        ("m1", 10.0, float("inf")), ("x" * 513, 10.0, 10.0),
    ]:  # fmt: skip
        reporter.reportHeight(path, width, height)
    assert len(sent) == 2
    reporter.reportHeight("x" * 512, 10.0, 10.0)
    assert len(sent) == 3
    reporter.resetHeights()
    reporter.reportHeight("m0", 400.0, 101.0)  # the gate forgot it
    assert len(sent) == 4


def _steps_are_a_pixel(heights: list[Any]) -> bool:
    return all(abs(a.height - b.height) >= 1.0 for a, b in zip(heights, heights[1:], strict=False))


class _Shown:
    """Context manager: put a card item in a shown QQuickWindow, settle, and tear down."""

    def __init__(self, handle: Any) -> None:
        self.handle = handle

    def __enter__(self) -> None:
        from PySide6.QtQuick import QQuickWindow

        self.window = QQuickWindow()
        self.window.resize(400, 600)
        self.handle.item.setParentItem(self.window.contentItem())
        self.window.show()
        _settle(self.handle.app)
        _drain()

    def __exit__(self, *exc: Any) -> None:
        self.handle.item.setParentItem(None)
        self.window.close()
        self.window.deleteLater()
        _drain()


def _settle(app: Any) -> None:
    """Lay out every positioner the way a frame's polish step would, deepest first, then deliver
    the signals that follow. Positioners (Column, Flow) lay out only when polished, and a plain
    processEvents does not polish; a few rounds let nested layouts settle. No sleep."""

    def polish(item: Any) -> None:
        for child in item.childItems():
            polish(child)
        item.ensurePolished()

    for _ in range(4):
        app.processEvents()
        for window in app.topLevelWindows():
            content = getattr(window, "contentItem", None)
            if content is not None:
                polish(content())
        app.processEvents()


def test_a_markdown_card_reports_once_per_change_of_a_pixel_or_more() -> None:
    from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtQuick import QQuickWindow

    from hapanel.engine.markdown import MdBlock, MdWord
    from hapanel.engine.present.frame import ConnView, LayerView, UiFrame
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    messages: list[str] = []
    qInstallMessageHandler(lambda _mode, _ctx, message: messages.append(message))
    app = QGuiApplication.instance() or QGuiApplication([])
    view_root = ViewRoot()
    layer = LayerView(Content.FULL, False, False, "normal", False, None, "connected", None)
    conn = ConnView("connected", False, None)
    view = _markdown_view()
    tree = CardTree((view.path,), ("markdown",), ("s",))
    view_root.apply(UiFrame(1, 0.0, layer, conn, "h1", tree, (), (), (view,)))
    sent: list[Any] = []
    reporter = ViewportReporter(sent.append)
    engine = QQmlEngine()
    engine.warnings.connect(lambda ws: messages.extend(w.toString() for w in ws))
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_DIR / "MainView.qml")))
    try:
        assert component.status() == QQmlComponent.Status.Ready, component.errorString()
        made = component.createWithInitialProperties(
            {"cards": view_root, "reporter": reporter}
        )
        assert made is not None, component.errorString()
        QQmlEngine.setObjectOwnership(made, QQmlEngine.ObjectOwnership.CppOwnership)
        # A Flow lays its words out only when polished, which needs a shown window.
        window = QQuickWindow()
        window.resize(800, 600)
        made.setParentItem(window.contentItem())
        window.show()
        _settle(app)
        _drain()
        heights = [m for m in sent if isinstance(m, MeasuredHeight)]
        assert heights and all(m.path == view.path and m.width == 400.0 for m in heights)
        # Every report differs from the one before it by a pixel or more.
        assert _steps_are_a_pixel(heights)
        before = len(heights)
        # An equal blocks delta changes nothing and sends nothing.
        view_root.proxy(view.path).apply([("blocks", view.blocks)])
        _settle(app)
        assert len([m for m in sent if isinstance(m, MeasuredHeight)]) == before
        # More blocks make the card taller: a new report, the last one the card's own need.
        more = view.blocks + tuple(
            MdBlock("p", "left", 0, "", (MdWord("line"),)) for _ in range(3)
        )
        view_root.proxy(view.path).apply([("blocks", more)])
        _settle(app)
        _drain()
        heights = [m for m in sent if isinstance(m, MeasuredHeight)]
        assert len(heights) > before
        item = made.findChild(QObject, f"card:{view.path}")
        assert item is not None
        assert heights[-1].height == pytest.approx(float(item.property("wanted")), abs=1.0)
        assert _steps_are_a_pixel(heights)
        assert messages == []
        made.deleteLater()
        window.close()
        window.deleteLater()
        _drain()
    finally:
        qInstallMessageHandler(None)
        engine.deleteLater()
        _drain()


def test_the_height_loop_settles_over_the_synthetic_scenario(tmp_path: Path, loaded: Any) -> None:
    import threading

    from PySide6.QtCore import QEventLoop, QObject, Qt, QTimer, Slot

    from hapanel.engine.present.frame import UiFrame
    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    scenario = _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}])
    clock = ManualClock()
    bridge = UiBridge()
    runtime = PanelRuntime(
        Config(), _switches(scenario), tmp_path / "state", BridgeSink(bridge), clock,
        sleep=clock.sleep,
    )  # fmt: skip
    model = LayerModel()
    view_root = ViewRoot()
    measured: list[MeasuredHeight] = []

    def send(message: Any) -> object:
        if isinstance(message, MeasuredHeight):
            measured.append(message)
        return runtime.ui_input(message)

    reporter = ViewportReporter(send)
    bridge.route(model, None, view_root)
    window = loaded("Main.qml", model, {"viewRoot": view_root, "viewportReporter": reporter})
    window.root.setWidth(LOGICAL_WIDTH)
    window.root.setHeight(WINDOW_HEIGHT)
    window.app.processEvents()
    loop = QEventLoop()
    rect_frames: list[int] = []

    class Watcher(QObject):
        @Slot(object)
        def got(self, frame: object) -> None:
            if not isinstance(frame, UiFrame) or frame.layer.content is not Content.FULL:
                return
            if frame.tree is None and any(
                name == "rect" for delta in frame.cards for name, _v in delta.changes
            ):
                rect_frames.append(frame.seq)
            if model.property("screen") == "main" and view_root.paths:
                loop.quit()

    def flush() -> None:
        """Run what the engine has queued (twice: a relayout is queued from an input), then
        deliver its frames to the view."""
        for _ in range(2):
            reached = threading.Event()
            engine_loop = runtime._loop
            assert engine_loop is not None
            engine_loop.call_soon_threadsafe(reached.set)
            assert reached.wait(WAIT_MS / 1000)
        window.app.processEvents()
        _drain()

    watcher = Watcher()
    bridge.frame.connect(watcher.got, Qt.ConnectionType.QueuedConnection)
    try:
        runtime.start()
        QTimer.singleShot(WAIT_MS, loop.quit)
        loop.exec()
        window.app.processEvents()
        _drain()
        assert view_root.paths
        rounds = 0
        for _ in range(6):
            sent_before, frames_before = len(measured), len(rect_frames)
            flush()
            if len(rect_frames) > frames_before:
                rounds += 1
            if len(measured) == sent_before and len(rect_frames) == frames_before:
                break
        assert rounds <= 2
        sent_settled, frames_settled = len(measured), len(rect_frames)
        flush()
        flush()
        assert len(measured) == sent_settled  # no further MeasuredHeight once it has settled
        assert len(rect_frames) == frames_settled
    finally:
        runtime.stop()
    assert window.messages == []


# --- Statistics graph (M3.8, graph-qml) ---------------------------------------------------------

_TWO_LINES = ((20.0, 150.0, 120.0, 60.0), (160.0, 100.0, 284.0, 48.0))


def test_a_graph_draws_plain_text_has_no_touch_handler_and_one_shape_per_polyline(
    card: Any,
) -> None:
    graph = card("StatisticsGraph.qml", _graph_view(_TWO_LINES, ("A <b>a</b>", "B")))
    assert graph.messages == []
    assert not any("Handler" in i.metaObject().className() for i in graph.items())
    assert len(graph.find_all("graphLine")) == len(_TWO_LINES)
    assert graph.find("graphTitle").property("text") == "Energy <b>t</b>"
    assert [t.property("text") for t in graph.find_all("yLabel")] == ["0 <b>W</b>", "9 W"]
    assert [t.property("text") for t in graph.find_all("xTick")] == ["Mon", "Tue"]
    assert [t.property("text") for t in graph.find_all("legendName")] == ["A <b>a</b>", "B"]
    assert len(graph.find_all("legendSquare")) == 2
    for name in ("graphTitle", "yLabel", "xTick", "legendName"):
        for text in graph.find_all(name):
            assert _qml_true(text, "textFormat === Text.PlainText")
    source = (QML_DIR / "cards" / "StatisticsGraph.qml").read_text(encoding="utf-8")
    assert "PathSvg" not in source and "MouseArea" not in source and "Handler" not in source


def test_a_graph_without_data_draws_no_polyline_label_or_tick(card: Any) -> None:
    view = dataclasses.replace(
        _graph_view(), series=(), y_labels=(), x_ticks=(), has_data=False
    )
    graph = card("StatisticsGraph.qml", view)
    assert graph.messages == []
    assert graph.find_all("graphLine") == []
    assert graph.find_all("yLabel") == [] and graph.find_all("xTick") == []


def test_a_graph_with_two_axes_draws_right_labels_in_the_axis_colours(card: Any) -> None:
    right = (GraphTick(172.0, "0 <b>W/m\u00b2</b>"), GraphTick(48.0, "1,000 W/m\u00b2"))
    view = dataclasses.replace(
        _graph_view(), y_labels_right=right, y_color="#4269d0", y_color_right="#f4bd4a"
    )
    graph = card("StatisticsGraph.qml", view)
    assert graph.messages == []
    labels = graph.find_all("yLabelRight")
    assert [t.property("text") for t in labels] == [tick.text for tick in right]
    for text in labels:
        assert _qml_true(text, "textFormat === Text.PlainText")
        assert text.property("color").name() == "#f4bd4a"
        assert text.property("x") == 20.0 + 264.0 + 4.0  # right of the plot
    assert [t.property("y") for t in labels] == [t.property("y") for t in graph.find_all("yLabel")]
    assert [t.property("color").name() for t in graph.find_all("yLabel")] == ["#4269d0"] * 2
    assert len(graph.find_all("gridLine")) == 2
    # The last time tick ends at the plot edge, clear of the right labels.
    tick = graph.find_all("xTick")[-1]
    assert tick.property("x") + tick.property("width") <= 284.0 + 0.01


def test_a_graph_with_one_axis_has_no_right_labels_and_the_theme_colour(card: Any) -> None:
    graph = card("StatisticsGraph.qml", _graph_view())
    assert graph.messages == []
    assert graph.find_all("yLabelRight") == []
    assert [t.property("color").name() for t in graph.find_all("yLabel")] == ["#b0b0b0"] * 2
    fired = graph.proxy.apply([("y_labels_right", (GraphTick(48.0, "9 %"),)), ("y_color", "")])
    assert fired == ["yLabelsRight"]
    assert [t.property("text") for t in graph.find_all("yLabelRight")] == ["9 %"]
    assert graph.find("yLabelRight").property("color").name() == "#b0b0b0"


def test_every_polyline_point_lies_inside_the_item_in_a_window(card: Any) -> None:
    from PySide6.QtQuick import QQuickWindow

    graph = card("StatisticsGraph.qml", _graph_view(_TWO_LINES, ("A", "B")))
    window = QQuickWindow()
    try:
        window.resize(400, 300)
        graph.item.setParentItem(window.contentItem())
        window.show()
        _settle(graph.app)
        _drain()
        assert graph.messages == []
        lines = graph.find_all("graphLine")
        assert len(lines) == len(_TWO_LINES)
        width, height = graph.item.width(), graph.item.height()
        for line in lines:
            count = _gauge_path_property(line, "data[0].pathElements[0].path.length")
            assert count >= 2
            for i in range(int(count)):
                x = _gauge_path_property(line, f"data[0].pathElements[0].path[{i}].x")
                y = _gauge_path_property(line, f"data[0].pathElements[0].path[{i}].y")
                assert 0.0 <= x <= width and 0.0 <= y <= height
    finally:
        graph.item.setParentItem(None)
        window.close()
        window.deleteLater()
        _drain()


def test_a_series_delta_rebuilds_only_this_graph(card: Any) -> None:
    first = card("StatisticsGraph.qml", _graph_view())
    other = card("StatisticsGraph.qml", _graph_view())
    assert len(first.find_all("graphLine")) == 1
    assert first.proxy.apply([("series", _graph_view(_TWO_LINES, ("A", "B")).series)]) == ["series"]
    assert len(first.find_all("graphLine")) == 2
    assert len(other.find_all("graphLine")) == 1
    assert first.proxy.apply([("series", _graph_view(_TWO_LINES, ("A", "B")).series)]) == []
    assert first.messages == [] and other.messages == []


# --- Energy-usage graph (M3.9, energy-ui) --------------------------------------------------------


def test_an_energy_card_draws_plain_text_has_no_touch_handler_and_one_rectangle_per_segment(
    card: Any,
) -> None:
    energy = card("EnergyUsageGraph.qml", _energy_view())
    assert energy.messages == []
    assert not any("Handler" in i.metaObject().className() for i in energy.items())
    assert len(energy.find_all("energyBar")) == 2
    assert len(energy.find_all("energySegment")) == 4
    assert energy.find("energyTitle").property("text") == "Usage <b>t</b>"
    assert [t.property("text") for t in energy.find_all("yLabel")] == ["0 kWh", "2 kWh"]
    assert [t.property("text") for t in energy.find_all("xTick")] == ["00", "12"]
    assert [t.property("text") for t in energy.find_all("legendName")] == ["Grid", "Solar <b>"]
    assert len(energy.find_all("legendSquare")) == 2
    assert bool(energy.find("noData").property("visible")) is False
    for name in ("energyTitle", "yLabel", "xTick", "legendName", "noData"):
        for text in energy.find_all(name):
            assert _qml_true(text, "textFormat === Text.PlainText")
    source = (QML_DIR / "cards" / "EnergyUsageGraph.qml").read_text(encoding="utf-8")
    assert "PathSvg" not in source and "MouseArea" not in source and "Handler" not in source


def test_an_energy_card_without_data_shows_the_fixed_line_and_no_bar(card: Any) -> None:
    energy = card("EnergyUsageGraph.qml", _energy_view(has_data=False))
    assert energy.messages == []
    assert energy.find_all("energyBar") == []
    assert energy.find_all("yLabel") == [] and energy.find_all("xTick") == []
    assert bool(energy.find("energyLegend").property("visible")) is False
    line = energy.find("noData")
    assert bool(line.property("visible")) is True
    assert line.property("text") == "No data"


def test_energy_segment_rectangles_sit_at_the_engine_rects_in_a_window(card: Any) -> None:
    from PySide6.QtCore import QPointF
    from PySide6.QtQuick import QQuickWindow

    view = _energy_view()
    energy = card("EnergyUsageGraph.qml", view)
    window = QQuickWindow()
    try:
        window.resize(400, 300)
        energy.item.setParentItem(window.contentItem())
        window.show()
        _settle(energy.app)
        _drain()
        assert energy.messages == []
        segments = sorted(
            energy.find_all("energySegment"),
            key=lambda s: (s.mapToItem(energy.item, QPointF(0.0, 0.0)).x(), s.property("y")),
        )
        wanted = sorted(
            (bar.x, seg.y, bar.width, seg.height) for bar in view.bars for seg in bar.segments
        )
        assert len(segments) == len(wanted)
        for item, (x, y, width, height) in zip(segments, wanted, strict=True):
            origin = item.mapToItem(energy.item, QPointF(0.0, 0.0))
            assert abs(origin.x() - x) <= QUARTER_PX
            assert abs(origin.y() - y) <= QUARTER_PX
            assert abs(item.width() - width) <= QUARTER_PX
            assert abs(item.height() - height) <= QUARTER_PX
    finally:
        energy.item.setParentItem(None)
        window.close()
        window.deleteLater()
        _drain()


def test_an_energy_bars_delta_fires_only_energy_bars_and_rebuilds_only_this_card(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.proxy import FIELDS

    first = card("EnergyUsageGraph.qml", _energy_view())
    other = card("EnergyUsageGraph.qml", _energy_view())
    spies = {names[0]: QSignalSpy(getattr(first.proxy, names[1])) for names in FIELDS.values()}
    one = (Bar(40.0, 12.0, (BarSegment(70.0, 30.0, "#488fc2"),)),)
    assert first.proxy.apply([("bars", one)]) == ["energyBars"]
    assert {name: spy.count() for name, spy in spies.items() if spy.count()} == {"energyBars": 1}
    assert len(first.find_all("energySegment")) == 1
    assert len(other.find_all("energySegment")) == 4
    assert first.proxy.apply([("bars", one)]) == []
    assert first.messages == [] and other.messages == []


# --- Calendar week list (M3.9, calendar-ui) -------------------------------------------------------


def test_a_calendar_card_lists_the_rows_in_order_as_plain_text_and_is_inert(card: Any) -> None:
    view = _calendar_view()
    calendar = card("CalendarList.qml", view)
    _drain()
    assert calendar.messages == []
    assert not any("Handler" in i.metaObject().className() for i in calendar.items())
    days = [t.property("text") for t in calendar.find_all("dayText") if t.property("text")]
    assert days == [r.text for r in view.rows if r.kind == "day"]
    rows = calendar.find_all("calendarDay") + calendar.find_all("calendarEvent")
    assert len(rows) == len(view.rows)
    # One Repeater: the drawn rows, sorted top to bottom, are the view's rows in order.
    from PySide6.QtCore import QPointF

    with _Shown(calendar):
        drawn = sorted(
            rows, key=lambda r: float(r.mapToItem(calendar.item, QPointF(0.0, 0.0)).y())
        )
        # Read while shown: an item taken out of its window reports itself as not visible.
        dots = calendar.find_all("colorDot")
        drawn_dots = [b for b in dots if bool(b.property("visible"))]
    assert [str(r.property("objectName")) == "calendarDay" for r in drawn] == [
        r.kind == "day" for r in view.rows
    ]
    events = [t.property("text") for t in calendar.find_all("eventText") if t.property("text")]
    assert events == [r.text for r in view.rows if r.kind == "event"]
    # Markup shows literally.
    assert "Dentist <b>tags</b>" in events
    assert calendar.find("titleText").property("text") == "Week <b>t</b>"
    times = [t.property("text") for t in calendar.find_all("eventTime") if t.property("text")]
    assert times == [r.time_text for r in view.rows if r.kind == "event" and r.time_text]
    places = [t.property("text") for t in calendar.find_all("eventLocation") if t.property("text")]
    assert places == ["Main St <i>1</i>"]
    assert len(dots) == len(view.rows)
    assert len(drawn_dots) == len([r for r in view.rows if r.kind == "event"])
    assert sorted(b.property("color").name().lower() for b in drawn_dots) == sorted(
        r.color.lower() for r in view.rows if r.kind == "event"
    )
    dates = [t.property("text") for t in calendar.find_all("dayDate") if t.property("text")]
    assert dates == ["January 5", "January 6"]
    for name in (
        "titleText", "dayText", "dayDate", "eventText", "eventTime", "eventLocation", "errorLine",
    ):
        for text in calendar.find_all(name):
            assert _qml_true(text, "textFormat === Text.PlainText")
            assert _qml_true(text, "maximumLineCount === 1")
    source = (QML_DIR / "cards" / "CalendarList.qml").read_text(encoding="utf-8")
    assert "PathSvg" not in source and "MouseArea" not in source and "Handler" not in source


def test_a_calendar_highlights_today_and_cuts_no_time(card: Any) -> None:
    rows = (
        CalendarRow("day", "Today", "September 29", "", "", "today"),
        CalendarRow("event", "Review", "10:00 AM - 12:30 PM", "Room 4", "#f19052", "today"),
        CalendarRow("event", "Call", "Until 10:00 AM", "", "#488fc2", "today"),
        CalendarRow("day", "Wednesday", "September 30", "", ""),
        CalendarRow("event", "A long summary that does not fit on one line", "All day", "",
                    "#f19052"),
    )
    view = dataclasses.replace(
        _calendar_view(rows), title="", rect=Rect(0.0, 0.0, 374.0, 260.0)
    )
    calendar = card("CalendarList.qml", view)
    _drain()
    assert calendar.messages == []
    shown = _Shown(calendar)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/calendar.png")
        for name in ("eventTime", "dayText", "dayDate"):
            for item in calendar.find_all(name):
                assert not item.property("truncated"), item.property("text")
        bands = [b.property("opacity") for b in calendar.find_all("dayBand") if b.isVisible()]
        assert len(bands) == 2 and max(bands) > 2 * min(bands)


def test_a_calendar_card_shows_the_fixed_error_and_empty_lines(card: Any) -> None:
    failed = card("CalendarList.qml", _calendar_view((), error="Calendar not available"))
    _drain()
    assert failed.messages == []
    line = failed.find("errorLine")
    assert bool(line.property("visible")) is True
    assert line.property("text") == "Calendar not available"
    assert bool(failed.find("emptyLine").property("visible")) is False
    empty = card("CalendarList.qml", _calendar_view((), empty_text="No events"))
    _drain()
    assert empty.find("emptyLine").property("text") == "No events"
    assert bool(empty.find("errorLine").property("visible")) is False
    assert empty.find_all("calendarDay") == [] and empty.find_all("calendarEvent") == []


def test_a_calendar_error_line_stays_inside_the_card_with_many_rows(card: Any) -> None:
    many = tuple(
        CalendarRow("event", f"Event {n}", "10:00 AM", "Room", "#488fc2") for n in range(40)
    )
    from PySide6.QtCore import QPointF

    busy = card("CalendarList.qml", _calendar_view(many, error="Calendar not available"))
    _drain()
    assert busy.messages == []
    line = busy.find("errorLine")
    assert bool(line.property("visible")) is True
    with _Shown(busy):
        top = float(line.mapToItem(busy.item, QPointF(0.0, 0.0)).y())
        first = busy.find_all("calendarEvent")[0]
        first_top = float(first.mapToItem(busy.item, QPointF(0.0, 0.0)).y())
    assert top + float(line.property("height")) <= float(busy.item.property("height"))
    assert top < first_top


def test_a_calendar_rows_delta_fires_only_calendar_rows(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.proxy import FIELDS

    first = card("CalendarList.qml", _calendar_view())
    other = card("CalendarList.qml", _calendar_view())
    spies = {names[0]: QSignalSpy(getattr(first.proxy, names[1])) for names in FIELDS.values()}
    one = (CalendarRow("event", "Only", "", "", "#488fc2"),)
    assert first.proxy.apply([("rows", one)]) == ["calendarRows"]
    assert {name: spy.count() for name, spy in spies.items() if spy.count()} == {
        "calendarRows": 1
    }
    _drain()
    assert len(first.find_all("calendarEvent")) == 1
    assert len(other.find_all("calendarEvent")) == 3
    assert first.proxy.apply([("rows", one)]) == []
    assert first.messages == [] and other.messages == []


def test_a_calendar_card_reports_its_height_and_the_loop_settles_in_a_window() -> None:
    from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtQuick import QQuickWindow

    from hapanel.engine.present.frame import ConnView, LayerView, UiFrame
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    messages: list[str] = []
    qInstallMessageHandler(lambda _mode, _ctx, message: messages.append(message))
    app = QGuiApplication.instance() or QGuiApplication([])
    view_root = ViewRoot()
    layer = LayerView(Content.FULL, False, False, "normal", False, None, "connected", None)
    conn = ConnView("connected", False, None)
    view = _calendar_view()
    tree = CardTree((view.path,), ("calendar",), ("s",))
    view_root.apply(UiFrame(1, 0.0, layer, conn, "h1", tree, (), (), (view,)))
    sent: list[Any] = []
    reporter = ViewportReporter(sent.append)
    engine = QQmlEngine()
    engine.warnings.connect(lambda ws: messages.extend(w.toString() for w in ws))
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_DIR / "MainView.qml")))
    try:
        assert component.status() == QQmlComponent.Status.Ready, component.errorString()
        made = component.createWithInitialProperties(
            {"cards": view_root, "reporter": reporter}
        )
        assert made is not None, component.errorString()
        QQmlEngine.setObjectOwnership(made, QQmlEngine.ObjectOwnership.CppOwnership)
        window = QQuickWindow()
        window.resize(800, 600)
        made.setParentItem(window.contentItem())
        window.show()
        _settle(app)
        _drain()
        heights = [m for m in sent if isinstance(m, MeasuredHeight)]
        assert heights and all(m.path == view.path for m in heights)
        assert _steps_are_a_pixel(heights)
        before = len(heights)
        view_root.proxy(view.path).apply([("rows", view.rows)])
        _settle(app)
        assert len([m for m in sent if isinstance(m, MeasuredHeight)]) == before
        more = view.rows + tuple(CalendarRow("event", "More", "", "", "#488fc2") for _ in range(3))
        view_root.proxy(view.path).apply([("rows", more)])
        _settle(app)
        _drain()
        heights = [m for m in sent if isinstance(m, MeasuredHeight)]
        assert len(heights) > before
        item = made.findChild(QObject, f"card:{view.path}")
        assert item is not None
        assert heights[-1].height == pytest.approx(float(item.property("wanted")), abs=1.0)
        assert _steps_are_a_pixel(heights)
        assert messages == []
        made.deleteLater()
        window.close()
        window.deleteLater()
        _drain()
    finally:
        qInstallMessageHandler(None)
        engine.deleteLater()
        _drain()


# --- Windrose (M3.10, wind-ui) --------------------------------------------------------------------


def test_a_windrose_card_draws_one_arc_per_segment_in_the_views_colours(card: Any) -> None:
    view = _windrose_view()
    rose = card("Windrose.qml", view)
    _drain()
    assert rose.messages == []
    arcs = rose.find_all("roseArc")
    assert len(arcs) == len(view.segments)
    for arc in arcs:
        assert _qml_true(arc, "data.length === 1")
    for colour in {seg.color for seg in view.segments}:
        drawn = sum(
            _qml_true(arc, f'data[0].strokeColor == "{colour}"') for arc in arcs
        )
        assert drawn == sum(seg.color == colour for seg in view.segments), colour
    assert len(rose.find_all("roseRing")) == len(view.rings)
    assert [t.property("text") for t in rose.find_all("roseLabel")] == ["N", "E", "S", "W"]
    assert rose.find("calmText").property("text") == "12%"
    assert [t.property("text") for t in rose.find_all("ringLabel")] == ["50%"]
    assert rose.find("barName").property("text") == "Wind <b>s</b>"
    assert [t.property("text") for t in rose.find_all("barPercent")] == ["38%", ""]
    assert [t.property("text") for t in rose.find_all("barNumber")] == ["0", "1"]
    assert not any("Handler" in i.metaObject().className() for i in rose.items())


def test_the_windrose_arcs_and_labels_stay_inside_the_card_when_shown(card: Any) -> None:
    from PySide6.QtCore import QPointF

    view = _windrose_view()
    rose = card("Windrose.qml", view)
    _drain()
    with _Shown(rose):
        width = float(rose.item.property("width"))
        height = float(rose.item.property("height"))
        arcs = rose.find_all("roseArc")
        assert len(arcs) == len(view.segments)
        for arc, seg in zip(arcs, view.segments, strict=True):
            element = "data[0].pathElements[0]."
            assert _gauge_path_property(arc, element + "centerX") == pytest.approx(seg.cx)
            assert _gauge_path_property(arc, element + "centerY") == pytest.approx(seg.cy)
            assert _gauge_path_property(arc, element + "radiusX") == pytest.approx(seg.radius)
            assert _gauge_path_property(arc, element + "radiusY") == pytest.approx(seg.radius)
            assert _gauge_path_property(arc, element + "startAngle") == pytest.approx(seg.start)
            assert _gauge_path_property(arc, element + "sweepAngle") == pytest.approx(seg.sweep)
            assert _gauge_path_property(arc, "data[0].strokeWidth") == pytest.approx(seg.width)
            assert _qml_true(arc, "data[0].capStyle === ShapePath.FlatCap")
            reach = _gauge_path_property(arc, element + "radiusX") + seg.width / 2
            cx = _gauge_path_property(arc, element + "centerX")
            cy = _gauge_path_property(arc, element + "centerY")
            assert cx - reach >= 0 and cx + reach <= width
            assert cy - reach >= 0 and cy + reach <= height
        for label in rose.find_all("roseLabel"):
            origin = label.mapToItem(rose.item, QPointF(0.0, 0.0))
            assert origin.x() >= 0 and origin.x() + label.width() <= width
            assert origin.y() >= 0 and origin.y() + label.height() <= height


def test_a_full_windrose_cuts_no_text_and_keeps_its_bars_inside(card: Any) -> None:
    from PySide6.QtCore import QPointF

    from hapanel.engine.present.charts import ChartBox
    from hapanel.engine.present.rose import bin_wind, rose_bar, rose_geometry

    samples = [(float(i), str((i * i * 7) % 360 if i % 3 else 200 + i % 40)) for i in range(300)]
    speeds = [(float(i), str((i * 13 % 90) / 10)) for i in range(300)]
    bins = bin_wind(samples, speeds, "m/s")
    assert bins is not None
    g = rose_geometry(bins, ChartBox(16.0, 16.0, 342.0, 342.0))
    view = dataclasses.replace(
        _windrose_view(title=""), rect=Rect(0.0, 0.0, 374.0, 482.0),
        cx=g.cx, cy=g.cy, radius=g.radius, hole=g.hole, rings=g.rings, segments=g.segments,
        labels=g.labels, ring_labels=g.ring_labels, calm_text=f"{round(g.calm_percent)}%",
        speed_bars=(
            rose_bar(bins, "Wind speed", 16.0, 358.0, 342.0),
            rose_bar(bins, "Wind gust", 16.0, 412.0, 342.0, False, "percentage_relative"),
        ),
    )
    rose = card("Windrose.qml", view)
    _drain()
    assert rose.messages == []
    shown = _Shown(rose)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/windrose.png")
        calm = rose.find("calmText")
        assert float(calm.property("contentWidth")) <= 2 * g.hole
        for name in ("barName", "barUnit", "barPercent", "barNumber", "ringLabel", "roseLabel"):
            for item in rose.find_all(name):
                assert not item.property("truncated"), item.property("text")
        for item in rose.find_all("barPercent"):
            assert float(item.property("contentWidth")) <= item.width()
        for item in rose.find_all("speedBar"):
            origin = item.mapToItem(rose.item, QPointF(0.0, 0.0))
            assert origin.x() >= 0 and origin.x() + item.width() <= 374.0
            assert origin.y() + item.height() <= 482.0


def test_a_windrose_note_is_shown_only_when_the_view_has_one(card: Any) -> None:
    quiet = card("Windrose.qml", _windrose_view())
    noted = card("Windrose.qml", _windrose_view(False, "No wind history"))
    _drain()
    assert bool(quiet.find("noteText").property("visible")) is False
    note = noted.find("noteText")
    assert bool(note.property("visible")) is True
    assert note.property("text") == "No wind history"
    assert noted.find_all("roseArc") == []
    assert noted.proxy.apply([("note", "")]) == ["noteText"]
    assert bool(note.property("visible")) is False


def test_a_hostile_windrose_title_shows_literally(card: Any) -> None:
    rose = card("Windrose.qml", _windrose_view())
    _drain()
    title = rose.find("roseTitle")
    assert title.property("text") == "Wind <b>t</b>"
    assert _qml_true(title, "textFormat === Text.PlainText")


def test_a_windrose_segments_delta_fires_only_rose_segments_and_leaves_the_other_card(
    card: Any,
) -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.proxy import FIELDS

    first = card("Windrose.qml", _windrose_view())
    other = card("Windrose.qml", _windrose_view())
    spies = {names[0]: QSignalSpy(getattr(first.proxy, names[1])) for names in FIELDS.values()}
    one = (RoseSegment(150.0, 110.0, 40.0, 20.0, 10.0, 18.0, "#8da0cb"),)
    assert first.proxy.apply([("segments", one)]) == ["roseSegments"]
    assert {name: spy.count() for name, spy in spies.items() if spy.count()} == {
        "roseSegments": 1
    }
    _drain()
    assert len(first.find_all("roseArc")) == 1
    assert len(other.find_all("roseArc")) == 3
    assert first.proxy.apply([("segments", one)]) == []
    assert first.messages == [] and other.messages == []


def _radar_view(strip: bool = True, title: str = "Radar <b>x</b>") -> RadarView:
    slots = (
        ForecastSlot("5:00 PM", chr(0xF0599), "21 C", "", "30%"),
        ForecastSlot("6:00 PM", chr(0xF0590), "<b>19</b> C", "12 C", ""),
        ForecastSlot("7:00 PM", "", "18 C", "", ""),
    ) if strip else ()
    return RadarView(
        path="rd0", type="radar", rect=Rect(0.0, 0.0, 300.0, 220.0), visible=True,
        interactive=False, style=ViewStyle("#242424", "#44739e", "#f0f0f0", "#b0b0b0"),
        title=title, message="Radar not available on this display",
        strip_label="Hourly forecast" if strip else "", slots=slots,
        note="" if strip else "",
    )  # fmt: skip


# --- Horizon (M3.10, horizon-ui) ------------------------------------------------------------------


def _polyline_points_of(lines: Any) -> list[list[tuple[float, float]]]:
    return [
        [(line.points[i], line.points[i + 1]) for i in range(0, len(line.points) - 1, 2)]
        for line in lines
        if line.points
    ]


def test_a_horizon_card_loads_with_no_warning_and_draws_the_view_texts(card: Any) -> None:
    view = _horizon_view()
    horizon = card("Horizon.qml", view)
    _drain()
    assert horizon.messages == []
    assert horizon.find("sunriseText").property("text") == "6:31 AM"
    assert horizon.find("sunsetText").property("text") == "5:32 PM"
    assert horizon.find("nextText").property("text") == "Sunset 5:32 PM"
    assert len(horizon.find_all("horizonLine")) == 1
    assert len(horizon.find_all("dayArc")) == len(view.day)
    assert len(horizon.find_all("nightArc")) == len(view.night)
    assert not any("Handler" in i.metaObject().className() for i in horizon.items())


def test_the_horizon_polylines_and_marker_equal_the_views_points_when_shown(card: Any) -> None:
    view = _horizon_view()
    horizon = card("Horizon.qml", view)
    _drain()
    with _Shown(horizon):
        expected = {
            "horizonLine": _polyline_points_of((view.horizon,)),
            "dayArc": _polyline_points_of(view.day),
            "nightArc": _polyline_points_of(view.night),
        }
        for name, want in expected.items():
            items = horizon.find_all(name)
            assert len(items) == len(want)
            for item, points in zip(items, want, strict=True):
                count = _gauge_path_property(item, "data[0].pathElements[0].path.length")
                assert int(count) == len(points)
                for i, (x, y) in enumerate(points):
                    path = f"data[0].pathElements[0].path[{i}]"
                    assert _gauge_path_property(item, path + ".x") == pytest.approx(x)
                    assert _gauge_path_property(item, path + ".y") == pytest.approx(y)
        marker = horizon.find("sunMarker")
        assert bool(marker.property("visible")) is True
        centre = marker.mapToItem(horizon.item, marker.boundingRect().center())
        assert abs(centre.x() - view.marker_x) <= QUARTER_PX
        assert abs(centre.y() - view.marker_y) <= QUARTER_PX


def test_the_horizon_marker_hides_when_there_is_no_position(card: Any) -> None:
    horizon = card("Horizon.qml", _horizon_view())
    _drain()
    marker = horizon.find("sunMarker")
    assert bool(marker.property("visible")) is True
    assert horizon.proxy.apply([("has_marker", False)]) == ["hasMarker"]
    assert bool(marker.property("visible")) is False


def test_a_horizon_note_replaces_the_arc(card: Any) -> None:
    quiet = card("Horizon.qml", _horizon_view())
    noted = card("Horizon.qml", _horizon_view(False, "Sun data not available"))
    _drain()
    assert bool(quiet.find("noteText").property("visible")) is False
    note = noted.find("noteText")
    assert bool(note.property("visible")) is True
    assert note.property("text") == "Sun data not available"
    assert noted.find_all("dayArc") == [] and noted.find_all("nightArc") == []
    assert noted.find_all("horizonLine") == []
    assert bool(noted.find("sunMarker").property("visible")) is False
    # A note on a card that still has points hides them too.
    both = card("Horizon.qml", _horizon_view(True, "No sunrise or sunset today"))
    _drain()
    assert both.find_all("dayArc") == []
    assert bool(both.find("sunMarker").property("visible")) is False


def test_a_hostile_horizon_title_shows_literally(card: Any) -> None:
    horizon = card("Horizon.qml", _horizon_view())
    _drain()
    title = horizon.find("horizonTitle")
    assert title.property("text") == "Sun <b>t</b>"
    assert _qml_true(title, "textFormat === Text.PlainText")


def test_a_horizon_day_delta_fires_only_arc_day_and_leaves_the_other_card(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.proxy import FIELDS

    first = card("Horizon.qml", _horizon_view())
    other = card("Horizon.qml", _horizon_view())
    spies = {names[0]: QSignalSpy(getattr(first.proxy, names[1])) for names in FIELDS.values()}
    one = (Polyline((20.0, 100.0, 100.0, 50.0, 180.0, 100.0)),
           Polyline((200.0, 100.0, 220.0, 90.0)))
    assert first.proxy.apply([("day", one)]) == ["arcDay"]
    assert {name: spy.count() for name, spy in spies.items() if spy.count()} == {"arcDay": 1}
    _drain()
    assert len(first.find_all("dayArc")) == 2
    assert len(other.find_all("dayArc")) == 1
    assert first.proxy.apply([("day", one)]) == []
    assert first.messages == [] and other.messages == []


# --- Power flow (M3.10, flow-ui) ------------------------------------------------------------------


def test_a_flow_card_loads_with_no_warning_and_draws_the_view_texts(card: Any) -> None:
    view = _flow_view()
    flow = card("PowerFlow.qml", view)
    _drain()
    assert flow.messages == []
    assert len(flow.find_all("flowNode")) == len(view.nodes) == 3
    assert len(flow.find_all("flowEdge")) == len(view.edges) == 2
    assert [i.property("text") for i in flow.find_all("flowName")] == [n.name for n in view.nodes]
    assert [i.property("text") for i in flow.find_all("flowValue")] == [
        "300 W", "Unavailable", "1100 W"
    ]
    assert [i.property("text") for i in flow.find_all("flowExtra")] == ["", "", "5 W"]
    assert [i.property("text") for i in flow.find_all("flowGlyph")] == ["\U000F0001"] * 3
    assert flow.find("noteText").property("text") == ""
    assert not any("Handler" in i.metaObject().className() for i in flow.items())


def test_the_flow_node_positions_equal_the_views_when_shown(card: Any) -> None:
    view = _flow_view()
    flow = card("PowerFlow.qml", view)
    _drain()
    with _Shown(flow):
        for item, node in zip(flow.find_all("flowNode"), view.nodes, strict=True):
            origin = item.mapToItem(flow.item, item.boundingRect().topLeft())
            assert abs(origin.x() - node.x) <= QUARTER_PX, node.key
            assert abs(origin.y() - node.y) <= QUARTER_PX, node.key
            assert abs(item.width() - node.width) <= QUARTER_PX, node.key
            assert abs(item.height() - node.height) <= QUARTER_PX, node.key
        edges = flow.find_all("flowEdge")
        assert len(edges) == len(view.edges)
        for item, line in zip(edges, view.edges, strict=True):
            path = "children[0].data[0]."
            names = ("startX", "startY", "pathElements[0].x", "pathElements[0].y")
            got = [_gauge_path_property(item, path + name) for name in names]
            assert got == pytest.approx(list(line.points))


def test_a_dot_runs_along_an_active_flow_and_an_idle_one_has_none(card: Any) -> None:
    from PySide6.QtTest import QTest

    flow = card("PowerFlow.qml", _flow_view())
    _drain()
    with _Shown(flow):
        dot, idle = flow.find_all("flowDot")
        assert bool(dot.property("visible")) is True and bool(idle.property("visible")) is False
        before = float(dot.property("x"))
        for _ in range(50):
            QTest.qWait(20)
            if float(dot.property("x")) != before:
                break
        assert float(dot.property("x")) != before
        assert 57.0 <= float(dot.property("x")) <= 147.0
        flow.item.setProperty("visible", False)
        assert bool(dot.property("visible")) is False


def test_the_flow_texts_have_room_and_are_not_cut_when_shown(card: Any) -> None:
    nodes = (
        _flow_node("grid", "Grid", "In 300 W", 16.0, 76.0),
        _flow_node("home", "Home", "Out 16.2 kWh", 126.0, 76.0, True, "In 13.5 kWh"),
    )
    flow = card("PowerFlow.qml", _flow_view(nodes))
    _drain()
    with _Shown(flow):
        for name in ("flowName", "flowValue"):
            for item in flow.find_all(name):
                assert item.property("width") > 0
                assert bool(item.property("truncated")) is False
                assert bool(item.property("visible")) is True
        assert flow.find("noteText").property("text") == ""


@pytest.mark.parametrize("name", ["live", "today"])
def test_a_real_sized_flow_card_cuts_no_value(card: Any, name: str) -> None:
    """The whole path from states to pixels. HAPANEL_SHOTS names a folder for the picture."""
    from PySide6.QtTest import QTest

    from hapanel.engine.ha.registries import Registries
    from hapanel.engine.ha.store import EntityState, EntityStore
    from hapanel.engine.importer.cards import CardClass
    from hapanel.engine.importer.model import CardNode, GridOptions
    from hapanel.engine.present.views import flow_view
    from hapanel.engine.theme import ThemeTokens
    from hapanel.ui.app import load_icon_codepoints, use_text_font

    states = {
        "live": {"grid": ("-9876.5", "W"), "solar": ("12345", "W"), "car": ("1234", "W")},
        "today": {"in": ("23.456", "kWh"), "out": ("45.678", "kWh"), "solar": ("67.89", "kWh"),
                  "car": ("3.4", "kWh"), "oven": ("0.5", "kWh")},
    }[name]
    store = EntityStore()
    for key, (value, unit) in states.items():
        store._set(EntityState(f"sensor.{key}", value, {"unit_of_measurement": unit}))
    grid: Any = "sensor.grid" if name == "live" else {
        "consumption": "sensor.in", "production": "sensor.out",
    }
    devices = [{"entity": f"sensor.{key}", "name": key} for key in ("car", "oven")]
    node = CardNode(
        path="c", type="custom:power-flow-card-plus", grid_options=GridOptions(),
        fields={"entities": {
            "grid": {"entity": grid}, "solar": {"entity": "sensor.solar"},
            "individual": devices[:1] if name == "live" else devices,
        }},
        children=(), entity_refs=(), candidate_sets=(), actions=(), visibility=(), disabled=False,
        card_class=CardClass.DEGRADED, reason="",
    )
    codepoints = load_icon_codepoints()
    use_text_font()
    view = flow_view(
        node, Rect(0.0, 0.0, 374.0, 370.0), True, store, Registries(), ThemeTokens(), codepoints
    )
    flow = card("PowerFlow.qml", view)
    _drain()
    shown = _Shown(flow)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            QTest.qWait(700)  # the dots are on their way
            assert shown.window.grabWindow().save(f"{folder}/flow-{name}.png")
        for label in ("flowName", "flowValue", "flowExtra"):
            for item in flow.find_all(label):
                assert not (item.property("visible") and item.property("truncated")), (
                    item.property("text")
                )


def test_narrow_flow_nodes_show_circles_only_and_the_card_says_so(card: Any) -> None:
    def narrow(key: str, x: float) -> FlowNode:
        n = _flow_node(key, "Lamp", "5 W", x, 120.0)
        return FlowNode(
            n.key, n.name, n.value_text, n.extra_text, n.available, n.x, n.y, 30.0, n.height,
            n.name_color, n.value_color, n.icon_color, n.icon_glyph, n.color,
        )

    pair = (narrow("individual0", 16.0), narrow("individual1", 60.0))
    flow = card("PowerFlow.qml", _flow_view(pair))
    _drain()
    with _Shown(flow):
        assert [bool(i.property("visible")) for i in flow.find_all("flowValue")] == [False, False]
        assert len(flow.find_all("flowCircle")) == 2
        assert flow.find("noteText").property("text") == "Some values do not fit"


def test_a_narrow_flow_card_puts_the_fixed_words_before_the_engine_note(card: Any) -> None:
    n = _flow_node("individual0", "Lamp", "5 W", 16.0, 120.0)
    tiny = FlowNode(
        n.key, n.name, n.value_text, n.extra_text, False, n.x, n.y, 30.0, n.height,
        "#6f6f6f", "#6f6f6f", "#6f6f6f", n.icon_glyph, "#6f6f6f",
    )  # fmt: skip
    flow = card("PowerFlow.qml", _flow_view((tiny,), "Only 8 devices"))
    _drain()
    assert flow.find("noteText").property("text") == "Some values do not fit; Only 8 devices"
    # A compact unavailable node has no text to say so: its circle takes the disabled colour.
    assert flow.find("flowGlyph").property("color").name() == "#6f6f6f"


def test_an_unavailable_flow_node_uses_the_disabled_colours(card: Any) -> None:
    flow = card("PowerFlow.qml", _flow_view())
    _drain()
    colours = [
        (i.property("color").name(), j.property("color").name())
        for i, j in zip(flow.find_all("flowName"), flow.find_all("flowValue"), strict=True)
    ]
    assert colours == [("#b0b0b0", "#f0f0f0"), ("#6f6f6f", "#6f6f6f"), ("#b0b0b0", "#f0f0f0")]
    assert "#ff" not in {c[0][:3] for c in colours}  # never red
    # The unavailable node's circle and glyph are disabled too, never red.
    circle = flow.find_all("flowCircle")[1]
    glyph = flow.find_all("flowGlyph")[1]
    assert _gauge_path_property(circle, "border.color.toString()") == "#6f6f6f"
    assert glyph.property("color").name() == "#6f6f6f"
    assert flow.find_all("flowExtra")[1].property("color").name() == "#6f6f6f"


def test_a_hostile_flow_name_and_title_show_literally(card: Any) -> None:
    flow = card("PowerFlow.qml", _flow_view())
    _drain()
    assert flow.find("flowTitle").property("text") == "Flow <b>t</b>"
    assert flow.find_all("flowName")[1].property("text") == "Solar <b>x</b>"
    for name in ("flowTitle", "flowName", "flowValue", "flowExtra", "flowGlyph", "noteText"):
        assert _qml_true(flow.find(name), "textFormat === Text.PlainText"), name


def test_a_flow_note_shows_and_an_empty_card_has_no_nodes(card: Any) -> None:
    flow = card("PowerFlow.qml", _flow_view((), "No power flow entities"))
    _drain()
    assert flow.messages == []
    assert flow.find_all("flowNode") == [] and flow.find_all("flowEdge") == []
    note = flow.find("noteText")
    assert bool(note.property("visible")) is True
    assert note.property("text") == "No power flow entities"


def test_a_flow_value_delta_fires_only_flow_nodes_and_leaves_the_other_card(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.proxy import FIELDS

    first = card("PowerFlow.qml", _flow_view())
    other = card("PowerFlow.qml", _flow_view())
    spies = {names[0]: QSignalSpy(getattr(first.proxy, names[1])) for names in FIELDS.values()}
    one = (
        _flow_node("grid", "Grid", "999 W", 16.0, 76.0),
        _flow_node("home", "Home", "1 W", 94.0, 76.0),
    )
    assert first.proxy.apply([("nodes", one)]) == ["flowNodes"]
    assert {name: spy.count() for name, spy in spies.items() if spy.count()} == {"flowNodes": 1}
    _drain()
    assert [i.property("text") for i in first.find_all("flowValue")] == ["999 W", "1 W"]
    assert len(other.find_all("flowValue")) == 3
    assert first.proxy.apply([("nodes", one)]) == []
    assert first.messages == [] and other.messages == []


# --- Radar (M3.11, radar-ui) -----------------------------------------------------------------


def test_a_radar_card_loads_with_no_warning_and_shows_its_texts_when_shown(card: Any) -> None:
    view = _radar_view()
    radar = card("Radar.qml", view)
    _drain()
    assert radar.messages == []
    with _Shown(radar):
        assert radar.find("radarTitle").property("text") == "Radar <b>x</b>"
        assert radar.find("radarMessage").property("text") == view.message
        assert radar.find("stripLabel").property("text") == "Hourly forecast"
        slots = radar.find_all("forecastSlot")
        assert len(slots) == len(view.slots)
        for name, want in (
            ("slotTime", [s.time_text for s in view.slots]),
            ("slotGlyph", [s.icon_glyph for s in view.slots]),
            ("slotTemperature", [s.temperature_text for s in view.slots]),
            ("slotLow", [s.low_text for s in view.slots]),
            ("slotPrecipitation", [s.precipitation_text for s in view.slots]),
        ):
            assert [i.property("text") for i in radar.find_all(name)] == want
        xs = [i.mapToItem(radar.item, i.boundingRect().topLeft()).x() for i in slots]
        assert xs == sorted(xs) and len(set(xs)) == len(xs)
        assert not any("Handler" in i.metaObject().className() for i in radar.items())


def test_a_radar_card_without_a_strip_has_no_strip_and_no_note(card: Any) -> None:
    radar = card("Radar.qml", _radar_view(strip=False))
    _drain()
    assert radar.messages == []
    assert radar.find_all("forecastSlot") == []
    assert bool(radar.find("forecastStrip").property("visible")) is False
    assert bool(radar.find("stripLabel").property("visible")) is False
    assert bool(radar.find("noteText").property("visible")) is False
    assert bool(radar.find("radarMessage").property("visible")) is True


def test_a_radar_note_is_shown_and_markup_stays_literal(card: Any) -> None:
    radar = card("Radar.qml", _radar_view(strip=False))
    _drain()
    assert radar.proxy.apply([("note", "Forecast not <b>available</b>")]) == ["noteText"]
    note = radar.find("noteText")
    assert note.property("text") == "Forecast not <b>available</b>"
    assert bool(note.property("visible")) is True
    for name in ("radarTitle", "radarMessage", "stripLabel", "noteText"):
        assert _qml_true(radar.find(name), "textFormat === Text.PlainText"), name
    hostile = card("Radar.qml", _radar_view())
    _drain()
    with _Shown(hostile):
        assert [i.property("text") for i in hostile.find_all("slotTemperature")][1] == "<b>19</b> C"
        for item in hostile.find_all("slotTemperature"):
            assert _qml_true(item, "textFormat === Text.PlainText")


def test_a_radar_slots_delta_fires_only_forecast_slots_changed(card: Any) -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.proxy import FIELDS

    first = card("Radar.qml", _radar_view())
    other = card("Radar.qml", _radar_view())
    spies = {names[0]: QSignalSpy(getattr(first.proxy, names[1])) for names in FIELDS.values()}
    one = (ForecastSlot("8:00 PM", "", "17 C", "", ""),)
    assert first.proxy.apply([("slots", one)]) == ["forecastSlots"]
    assert {name: spy.count() for name, spy in spies.items() if spy.count()} == {
        "forecastSlots": 1
    }
    _drain()
    assert len(first.find_all("forecastSlot")) == 1
    assert len(other.find_all("forecastSlot")) == 3
    assert first.proxy.apply([("slots", one)]) == []
    assert first.messages == [] and other.messages == []


def test_a_radar_card_shows_the_stale_mark_only_while_stale(card: Any) -> None:
    radar = card("Radar.qml", _radar_view())
    _drain()
    assert bool(radar.find("staleMark").property("visible")) is False
    radar.item.setProperty("stale", True)
    assert bool(radar.find("staleMark").property("visible")) is True
    radar.item.setProperty("stale", False)
    assert bool(radar.find("staleMark").property("visible")) is False
    assert radar.find_all("pressOverlay") == []


def test_a_radar_picture_fills_what_the_texts_leave(card: Any) -> None:
    import dataclasses

    from PySide6.QtGui import QColor, QImage

    from hapanel.ui.stills import StillsProvider

    view = dataclasses.replace(
        _radar_view(), rect=Rect(0.0, 0.0, 374.0, 520.0), message="", slot=4, generation=2
    )
    radar = card("Radar.qml", view)
    _drain()
    assert radar.messages == [] and radar.find("radarImage") is None
    provider = StillsProvider()
    still = QImage(48, 40, QImage.Format.Format_RGB32)
    still.fill(QColor("#336699"))
    provider.put(4, 2, still)
    radar.engine.addImageProvider("stills", provider)
    assert radar.proxy.set_still_generation(2)
    _drain()
    image = radar.find("radarImage")
    assert image.property("source").toString() == "image://stills/4/2"
    assert _qml_true(image, "status === Image.Ready")
    assert image.property("height") > 300
    bottom = radar.find("forecastStrip")
    assert bottom.y() + bottom.height() <= radar.item.property("height")
    assert radar.messages == []
    folder = os.environ.get("HAPANEL_SHOTS")
    shown = _Shown(radar)
    with shown:
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/radar.png")


@pytest.mark.parametrize(("name", "hour"), [("day", 16.5), ("evening", 25.0)])
def test_the_full_horizon_card_draws_the_sky_and_cuts_no_text(
    card: Any, name: str, hour: float
) -> None:
    import datetime as dt

    from hapanel.engine.layout import HORIZON_PADDING
    from hapanel.engine.present.astro import Place
    from hapanel.engine.present.charts import ChartBox
    from hapanel.engine.present.sky import sky, sky_height

    zone = dt.timezone(dt.timedelta(hours=-6))
    now = dt.datetime(2026, 12, 15, tzinfo=dt.UTC) + dt.timedelta(hours=hour)
    fields = dict.fromkeys(
        ("azimuth", "elevation", "moonrise", "moonset", "moon_phase"), True
    )
    box = ChartBox(HORIZON_PADDING, HORIZON_PADDING, 374.0 - 2 * HORIZON_PADDING, 400.0)
    drawn = sky(now, Place(40.0, -100.0), zone, box, fields)
    cells = tuple(
        dataclasses.replace(c, icon=chr(0xF0F67)) if c.icon else c for c in drawn.cells
    )
    view = dataclasses.replace(
        _horizon_view(title=""), rect=Rect(0.0, 0.0, 374.0, 16.0 + sky_height(fields, box.width)),
        sunrise_text="", sunset_text="", next_text="", horizon=Polyline(()), day=(), night=(),
        has_marker=False, sky_shapes=drawn.shapes, sky_discs=drawn.discs, sky_lit=drawn.lit,
        sky_cells=cells,
    )
    horizon = card("Horizon.qml", view)
    _drain()
    assert horizon.messages == []
    shown = _Shown(horizon)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/horizon-{name}.png")
        assert len(horizon.find_all("skyShape")) == len(drawn.shapes)
        assert len(horizon.find_all("skyDisc")) == 2 and len(horizon.find_all("skyLit")) == 1
        assert len(horizon.find_all("skyCell")) == len(cells) == 10
        for label in ("skyLabel", "skyValue", "skySecond"):
            for item in horizon.find_all(label):
                assert not (item.property("visible") and item.property("truncated")), (
                    item.property("text")
                )
        for item, cell in zip(horizon.find_all("skyCell"), cells, strict=True):
            assert item.property("height") <= cell.height


_CLIMATE = {
    "min_temp": 50, "max_temp": 90, "current_temperature": 71.5, "hvac_action": "heating",
    "hvac_modes": ["off", "heat", "cool", "heat_cool", "fan_only"], "fan_mode": "auto",
    "fan_modes": ["auto", "on", "low", "medium", "high"],
}
_FACES: dict[str, tuple[dict[str, Any], str, dict[str, Any], int]] = {
    "climate-heat": ({"type": "thermostat", "entity": "climate.hall", "features": [
        {"type": "climate-fan-modes"}, {"type": "climate-hvac-modes"},
    ]}, "heat", {**_CLIMATE, "temperature": 74}, 1),
    "climate-range": ({"type": "thermostat", "entity": "climate.hall",
                       "show_current_as_primary": False},
                      "heat_cool", {**_CLIMATE, "target_temp_low": 66, "target_temp_high": 76,
                                    "hvac_action": "idle"}, 2),
    "climate-off": ({"type": "thermostat", "entity": "climate.hall"}, "off",
                    {**_CLIMATE, "hvac_action": "off"}, 0),
    "climate-gone": ({"type": "thermostat", "entity": "climate.hall"}, "unavailable", {}, 0),
    "humidifier": ({"type": "humidifier", "entity": "humidifier.den"}, "on", {
        "min_humidity": 20, "max_humidity": 80, "humidity": 45, "current_humidity": 52,
        "device_class": "dehumidifier", "action": "drying"}, 1),
    "media-playing": ({"type": "custom:mini-media-player", "entity": "media_player.den"},
                      "playing", {"volume_level": 0.35, "media_title": "A song <b>title</b>",
                                  "media_artist": "The band", "source": "Radio",
                                  "sound_mode": "<b>A</b>",
                                  "source_list": ["TV", "Radio", "Phono", "HDMI 1", "HDMI 2"]}, 0),
    "media-off": ({"type": "custom:mini-media-player", "entity": "media_player.den"},
                  "off", {}, 0),
}


@pytest.mark.parametrize("name", sorted(_FACES))
def test_a_climate_or_media_card_draws_its_face_and_its_controls(card: Any, name: str) -> None:
    from PySide6.QtCore import QPointF

    from hapanel.engine.ha.registries import Registries
    from hapanel.engine.ha.store import EntityState
    from hapanel.engine.layout import (
        DIAL_FACE_HEIGHT,
        MEDIA_FACE_HEIGHT,
        control_card_height,
    )
    from hapanel.engine.present.controls import control_rows
    from hapanel.engine.present.faces import climate_view, media_view
    from hapanel.engine.theme import ThemeTokens
    from hapanel.ui.app import load_icon_codepoints, use_text_font
    from test_card_controls import any_card

    config, state_word, attributes, coloured = _FACES[name]
    node = any_card({**config, "name": "Den <b>x</b>"})
    state = EntityState(config["entity"], state_word, attributes)
    media = name.startswith("media")
    height = control_card_height(
        control_rows(node, state), MEDIA_FACE_HEIGHT if media else DIAL_FACE_HEIGHT
    )
    codepoints = load_icon_codepoints()
    use_text_font()
    view = (media_view if media else climate_view)(
        node, Rect(0.0, 0.0, 400.0, height), True, state, Registries(), ThemeTokens(), None,
        codepoints,
    )
    face = card("Media.qml" if media else "Climate.qml", view)
    _drain()
    assert face.messages == []
    shown = _Shown(face)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/{name}.png")
        texts = ["nameText", "stateText", "noteText", "titleText" if media else "valueText"]
        if media:
            texts.append("sourceText")
            assert face.find("sourceText").property("text") == view.source_text
        for item in [face.find(text) for text in texts]:
            assert not item.property("truncated"), item.property("text")
            assert _qml_true(item, "textFormat === Text.PlainText")
        assert face.find("nameText").property("text") == "Den <b>x</b>"
        if not media:
            assert len(face.find_all("dialArc")) == 1 + coloured
            assert len(face.find_all("dialDisc")) == len(view.sky_discs)
        # A press on the face is a gesture, and its area ends above the controls.
        area, strip = face.find("feedbackLoader"), face.find("controlStrip")
        assert (area.property("item") is not None) is view.interactive
        assert view.interactive is (name != "climate-gone")
        if view.controls:
            assert area.y() + area.height() <= strip.y()
        # Every control has its glyph or its word, and lies inside the card below the face.
        cells = [face.find(f"control{i}") for i in range(len(view.controls))]
        for cell, control in zip(cells, view.controls, strict=True):
            glyph, word = cell.childItems()[1], cell.childItems()[2]
            assert glyph.property("text") == control.glyph
            assert glyph.isVisible() or word.isVisible()
            top = cell.mapToItem(face.item, QPointF(0.0, 0.0)).y()
            assert top >= (MEDIA_FACE_HEIGHT if media else DIAL_FACE_HEIGHT) - 12
            assert top + cell.height() <= height


def test_a_remote_draws_every_key_inside_the_card_with_a_glyph_or_a_word(card: Any) -> None:
    from hapanel.engine.ha.registries import Registries
    from hapanel.engine.ha.store import EntityState, EntityStore
    from hapanel.engine.present.remote import remote_height, remote_layout, remote_view
    from hapanel.engine.theme import ThemeTokens
    from hapanel.ui.app import load_icon_codepoints, use_text_font
    from test_card_controls import any_card

    node = any_card({
        "type": "custom:universal-remote-card", "media_player_id": "media_player.tv",
        "rows": [["power", "back", "home", "menu"], ["circlepad", ["volume_buttons"]],
                 ["rewind", "play_pause", "fast_forward"], ["netflix", "Movie", "youtube"],
                 ["slider"]],
        "custom_actions": [{"type": "button", "name": "netflix", "icon": "mdi:netflix"},
                           {"type": "button", "name": "youtube", "icon": "mdi:youtube"}],
    })
    layout = remote_layout(node)
    assert layout is not None
    store = EntityStore()
    store._set(EntityState("media_player.tv", "on", {"friendly_name": "TV <b>x</b>"}))
    codepoints = load_icon_codepoints()
    use_text_font()
    view = remote_view(
        node, layout, Rect(0.0, 0.0, 400.0, remote_height(layout, 400.0)), True, store,
        Registries(), ThemeTokens(), None, codepoints,
    )
    remote = card("Remote.qml", view)
    _drain()
    assert remote.messages == []
    shown = _Shown(remote)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/remote.png")
        assert remote.find("nameText").property("text").startswith("TV <b>x</b> - ")
        assert remote.find("noteText").property("text") == "View only"
        keys = remote.find_all("remoteKey")
        assert len(keys) == len(view.keys)
        words = [w.property("text") for w in remote.find_all("keyText") if w.isVisible()]
        assert sorted(w for w in words if w) == ["Movie"]
        for word in remote.find_all("keyText"):
            assert not (word.isVisible() and word.property("truncated"))
            assert _qml_true(word, "textFormat === Text.PlainText")
        for key in keys:
            assert key.x() >= 0 and key.x() + key.width() <= 400
            assert key.y() + key.height() <= view.rect.height


def test_a_vertical_tile_centres_its_icon_above_its_name(card: Any) -> None:
    view = replace(_tile_view(), rect=Rect(0.0, 0.0, 124.0, 114.0), vertical=True)
    tile = card("Tile.qml", view)
    _drain()
    assert tile.messages == []
    shown = _Shown(tile)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/tile-vertical.png")
        icon, name, state = (tile.find(n) for n in ("iconArea", "nameText", "stateText"))
        assert icon.x() + icon.width() / 2 == 62
        assert name.mapToItem(tile.item, 0, 0).y() >= icon.y() + icon.height()
        assert state.mapToItem(tile.item, 0, 0).y() + state.height() <= 114
        assert _qml_true(name, "horizontalAlignment === Text.AlignHCenter")


def test_a_long_tile_state_takes_a_second_line_inside_the_tile(card: Any) -> None:
    long = "1.4 kW from ERCOT \u00b7 Solar 0.0 kW"
    tile = card("Tile.qml", replace(_tile_view(glyph="A"), state_text=long))
    shown = _Shown(tile)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/tile-long.png")
        name, state = tile.find("nameText"), tile.find("stateText")
        assert state.property("lineCount") == 2 and not state.property("truncated")
        assert name.mapToItem(tile.item, 0, 0).y() >= 0
        assert state.mapToItem(tile.item, 0, 0).y() + state.height() <= 56
        tile.proxy.apply((("state_text", "On"),))
        assert state.property("lineCount") == 1
    assert tile.messages == []


def test_a_radar_outlook_shows_its_condition_in_words(card: Any) -> None:
    outlook = ForecastSlot("Next 12 hours", chr(0xF0595), "Partly cloudy", "", "")
    radar = card("Radar.qml", replace(_radar_view(), strip_label="", slots=(outlook,)))
    shown = _Shown(radar)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/radar-outlook.png")
        for name in ("slotTime", "slotTemperature"):
            assert radar.find(name).isVisible() and not radar.find(name).property("truncated")
    assert radar.messages == []


def test_a_person_tile_shows_its_photo_round_in_place_of_the_icon(card: Any) -> None:
    from PySide6.QtGui import QColor, QImage

    from hapanel.ui.stills import StillsProvider

    view = replace(
        _tile_view(glyph="A"), rect=Rect(0.0, 0.0, 124.0, 114.0), vertical=True, slot=4,
        has_still=True,
    )
    tile = card("Tile.qml", view)
    assert tile.find("stillImage") is None  # the provider is not asked before a decode
    provider = StillsProvider()
    photo = QImage(64, 64, QImage.Format.Format_RGB32)
    photo.fill(QColor("#336699"))
    provider.put(4, 2, photo)
    tile.engine.addImageProvider("stills", provider)
    assert tile.proxy.set_still_generation(2)
    _drain()
    assert tile.messages == []
    shown = _Shown(tile)
    with shown:
        image = shown.window.grabWindow()
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert image.save(f"{folder}/tile-photo.png")
        assert not tile.find("iconGlyph").property("visible")
        assert image.pixelColor(62, 32).name() == "#336699"  # the middle of the photo
        assert image.pixelColor(39, 9).name() == "#242424"  # its corner is the card's colour
        state = tile.find("stateText")
        assert state.mapToItem(tile.item, 0, 0).y() + state.height() <= 114
        tile.proxy.apply((("slot", 5),))  # another photo: never this one until it is decoded
        assert tile.proxy.stillGeneration == 0
        _drain()
        assert tile.find("stillImage") is None and tile.find("iconGlyph").property("visible")


def test_a_player_shows_the_art_the_engine_means_and_else_its_icon(card: Any) -> None:
    from PySide6.QtGui import QColor, QImage

    from hapanel.engine.present.views import NO_SLOT
    from hapanel.ui.stills import StillsProvider

    view = MediaView(
        "md0", "media", Rect(0.0, 0.0, 400.0, 110.0), True, False, _FACE_STYLE,
        "", "A", "Den", "Playing", "Song", "", "#44739e", slot=4, generation=2, has_still=True,
    )
    face = card("Media.qml", view)
    assert face.find("stillImage") is None  # the provider is not asked before a decode
    provider = StillsProvider()
    for generation, colour in ((2, "#336699"), (3, "#996633")):
        art = QImage(64, 64, QImage.Format.Format_RGB32)
        art.fill(QColor(colour))
        provider.put(4, generation, art)
    face.engine.addImageProvider("stills", provider)
    assert face.proxy.set_still_generation(2)
    _drain()
    shown = _Shown(face)
    with shown:
        image = shown.window.grabWindow()
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert image.save(f"{folder}/media-art.png")
        assert image.pixelColor(44, 44).name() == "#336699"
        assert not face.find("iconGlyph").property("visible")
        # A new song: its art has not come, then has come and is not decoded yet.
        face.proxy.apply((("has_still", False), ("generation", 0)))
        _drain()
        assert face.find("stillImage") is None and face.find("iconGlyph").property("visible")
        face.proxy.apply((("has_still", True), ("generation", 3)))
        _drain()
        assert face.find("stillImage") is None
        assert face.proxy.set_still_generation(3)
        _drain()
        assert face.find("stillImage").property("source").toString() == "image://stills/4/3"
        face.proxy.apply((("has_still", False), ("generation", 0), ("slot", NO_SLOT)))
        _drain()
        assert face.find("stillImage") is None
        face.proxy.apply((("icon_glyph", ""),))
        _drain()
        assert not face.find("mediaBadge").property("visible")
    assert face.messages == []


def test_an_alarm_card_shows_each_arm_mode_with_its_icon_and_word(card: Any) -> None:
    from hapanel.engine.ha.registries import Registries
    from hapanel.engine.ha.store import EntityState
    from hapanel.engine.present.views import tile_view
    from hapanel.engine.theme import ThemeTokens
    from hapanel.ui.app import load_icon_codepoints, use_text_font
    from test_card_controls import any_card

    use_text_font()
    node = any_card({
        "type": "alarm-panel", "entity": "alarm_control_panel.elk", "name": "House",
        "states": ["arm_home", "arm_away", "arm_night"],
    })
    view = tile_view(
        node, Rect(0.0, 0.0, 420.0, 110.0), True,
        EntityState("alarm_control_panel.elk", "disarmed", {}), Registries(), ThemeTokens(),
        codepoints=load_icon_codepoints(),
    )
    tile = card("Tile.qml", view)
    _drain()
    assert tile.messages == []
    shown = _Shown(tile)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/alarm.png")
        words = [t for t in tile.find_all("controlText") if t.property("visible")]
        assert [t.property("text") for t in words] == ["Arm home", "Arm away", "Arm night"]
        assert not any(t.property("truncated") for t in words)


@pytest.mark.parametrize(
    ("width", "mode"),
    [(536.0, "Surround Decoder"), (400.0, "Surround Decoder"), (300.0, "Straight")],
)
def test_a_receiver_shows_its_source_and_volume_and_goes_dark(
    card: Any, width: float, mode: str
) -> None:
    from hapanel.ui.app import use_text_font
    from test_present_receiver import drawn

    use_text_font()
    view = drawn(width=width, sound_mode=mode)
    panel = card("Receiver.qml", view)
    _drain()
    assert panel.messages == []
    shown = _Shown(panel)
    folder = os.environ.get("HAPANEL_SHOTS")
    with shown:
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/receiver-{width:g}.png")
        assert panel.find("sourceText").property("text") == "HDMI <b>1</b>"
        assert not panel.find("offText").isVisible()
        assert len(panel.find_all("digitBar")) == len(view.digits)
        for name in ("sourceText", "modeText", "readoutValue"):
            for text in panel.find_all(name):
                assert not text.property("truncated"), text.property("text")
    dark = card("Receiver.qml", drawn("off", width=width))
    _drain()
    with _Shown(dark) as _:
        if folder:
            assert dark.item.window().grabWindow().save(f"{folder}/receiver-off-{width:g}.png")
        assert dark.find("offText").property("text") == "MAIN OFF"
        assert dark.find_all("digitBar") == [] and not dark.find("sourceText").isVisible()


@pytest.mark.parametrize("height", [114.0, 56.0])
def test_a_tile_draws_its_bar_gauge_in_the_feature_row(card: Any, height: float) -> None:
    from hapanel.ui.app import load_icon_codepoints, use_text_font

    use_text_font()
    battery = chr(load_icon_codepoints()["battery-70"])
    view = dataclasses.replace(
        _tile_view(glyph=battery), rect=Rect(0.0, 0.0, 300.0, height), name="A long battery name",
        state_text="72 %", bar_level=0.72, bar_color="#43a047",
    )
    tile = card("Tile.qml", view)
    _drain()
    assert tile.messages == []
    shown = _Shown(tile)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/bar-{height:g}.png")
        track, fill = tile.find("barTrack"), tile.find("barFill")
        assert track.isVisible()
        assert fill.width() == pytest.approx(track.width() * 0.72)
        assert track.y() >= 0 and track.y() + track.height() <= height
        name = tile.find("nameText")
        if height < 100:
            assert name.mapToItem(tile.item, name.boundingRect().bottomRight()).x() <= track.x()
        else:
            assert track.y() >= 50
    plain = card("Tile.qml", _tile_view())
    with _Shown(plain):
        assert not plain.find("barTrack").isVisible()


def test_the_large_clock_fits_its_two_rows(card: Any) -> None:
    from hapanel.ui.app import use_text_font

    use_text_font()
    view = dataclasses.replace(
        _clock_view(), rect=Rect(0.0, 0.0, 400.0, 114.0), time_size=64.0, date_size=20.0
    )
    clock = card("Clock.qml", view)
    _drain()
    shown = _Shown(clock)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/clock.png")
        body = clock.find("clockBody")
        assert body.height() <= 114.0
        assert not clock.find("timeText").property("truncated")


def test_a_sub_button_is_drawn_in_its_own_colour(card: Any) -> None:
    view = _bubble_view()
    subs = tuple(dataclasses.replace(s, color="#ffffff") for s in view.sub_buttons)
    bubble = card("BubbleButton.qml", dataclasses.replace(view, sub_buttons=subs))
    assert bubble.find("subGlyph").property("color").name() == "#ffffff"
    assert bubble.find("subState").property("color").name() == "#ffffff"
    assert bubble.find("iconGlyph").property("color").name() == "#ffcc00"


def test_an_inline_bar_leaves_the_row_below_to_the_control(card: Any) -> None:
    from hapanel.engine.present.controls import ControlView

    view = dataclasses.replace(
        _tile_view(), rect=Rect(0.0, 0.0, 400.0, 114.0), bar_level=0.5, bar_color="#43a047",
        bar_inline=True, controls=(ControlView("button", "Toggle", index=1),),
    )
    tile = card("Tile.qml", view)
    _drain()
    with _Shown(tile):
        assert int(tile.find("controlStrip").property("rows")) == 1
        track = tile.find("barTrack")
        assert (track.x(), track.y(), track.width()) == (200.0, 7.0, 188.0)
    below = card("Tile.qml", dataclasses.replace(view, bar_inline=False))
    _drain()
    with _Shown(below):
        assert below.find("barTrack").y() == 60.0


def test_a_large_clock_on_half_a_section_keeps_its_whole_time(card: Any) -> None:
    from hapanel.ui.app import use_text_font

    use_text_font()
    view = dataclasses.replace(
        _clock_view(), rect=Rect(0.0, 0.0, 246.0, 114.0), time_text="10:05 PM",
        time_size=64.0, date_size=20.0,
    )
    clock = card("Clock.qml", view)
    _drain()
    shown = _Shown(clock)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/clock-half.png")
        text = clock.find("timeText")
        assert not text.property("truncated")
        assert text.property("contentWidth") <= 230
        assert not clock.find("dateText").property("truncated")


def test_the_flow_dots_stop_while_the_panel_is_dark_or_the_card_is_scrolled_away() -> None:
    from PySide6.QtCore import QMetaObject, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine
    from PySide6.QtQuick import QQuickItem

    from hapanel.engine.present.frame import ConnView, LayerView, UiFrame
    from hapanel.ui.view_root import ViewRoot

    app = QGuiApplication.instance() or QGuiApplication([])
    view_root = ViewRoot()
    layer = LayerView(Content.FULL, False, False, "normal", False, None, "connected", None)
    tall = dataclasses.replace(_tile_view(), path="t0", rect=Rect(0.0, 240.0, 300.0, 900.0))
    tree = CardTree(("fl0", "t0"), ("flow", "tile"), ("s", "s"))
    view_root.apply(UiFrame(
        1, 0.0, layer, ConnView("connected", False, None), "h1", tree, (), (), (_flow_view(), tall),
    ))
    engine = QQmlEngine()
    component = QQmlComponent(engine, QUrl.fromLocalFile(str(QML_DIR / "MainView.qml")))
    try:
        made = component.createWithInitialProperties(
            {"cards": view_root, "width": 300, "height": 400}
        )
        assert made is not None, component.errorString()
        QQmlEngine.setObjectOwnership(made, QQmlEngine.ObjectOwnership.CppOwnership)
        app.processEvents()
        flow = made.findChild(QQuickItem, "card:fl0")
        flick = made.findChild(QQuickItem, "mainFlick")
        assert flow is not None and flick is not None
        assert flow.property("moving") is True
        made.setProperty("lit", False)
        assert flow.property("moving") is False
        made.setProperty("lit", True)
        assert flow.property("moving") is True
        flick.setProperty("contentY", 300.0)
        QMetaObject.invokeMethod(flick, "movementEnded")
        assert flow.property("moving") is False
        flick.setProperty("contentY", 100.0)
        QMetaObject.invokeMethod(flick, "movementEnded")
        assert flow.property("moving") is True
        made.deleteLater()
        _drain()
    finally:
        engine.deleteLater()
        _drain()


def test_a_camera_card_takes_a_press_only_when_it_acts(card: Any) -> None:
    pic = card("PictureEntity.qml", _picture_view())
    assert pic.find("pressOverlay") is None
    live = card("PictureEntity.qml", dataclasses.replace(_picture_view(), interactive=True))
    assert live.find("pressOverlay") is not None
    heard: list[tuple[Any, ...]] = []
    live.item.gesture.connect(lambda *used: heard.append(used))
    live.find("pressOverlay").gesture.emit("tap", 0.1)
    assert heard == [("tap", 0.1)]
    assert pic.messages == [] and live.messages == []


def test_a_row_shows_its_second_line_below_the_name(card: Any) -> None:
    from PySide6.QtCore import QObject

    from hapanel.ui.app import use_text_font

    use_text_font()
    entities = card("Entities.qml", _entities_view((
        dataclasses.replace(_row("entity", "Door", "Closed"), secondary="2 hours <b>ago</b>"),
        _row("entity", "Temp", "20"),
    )))
    _drain()
    assert entities.messages == []
    shown = _Shown(entities)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/rows-secondary.png")
        first, plain = entities.find("entitiesRow0"), entities.find("entitiesRow1")
        name, second = (first.findChild(QObject, n) for n in ("rowName", "rowSecondary"))
        assert second.isVisible() and second.property("text") == "2 hours <b>ago</b>"
        assert second.y() == name.height() == first.height() / 2
        assert not plain.findChild(QObject, "rowSecondary").isVisible()
        assert plain.findChild(QObject, "rowName").height() == plain.height()


@pytest.mark.parametrize(("name", "title"), [("graph", "graphTitle"), ("energy", "energyTitle")])
def test_a_graph_shows_how_old_its_data_is(card: Any, name: str, title: str) -> None:
    from hapanel.ui.app import use_text_font

    use_text_font()
    made = _graph_view() if name == "graph" else _energy_view()
    file = "StatisticsGraph.qml" if name == "graph" else "EnergyUsageGraph.qml"
    graph = card(file, dataclasses.replace(made, note="Last update 3 hours ago"))
    _drain()
    assert graph.messages == []
    shown = _Shown(graph)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/note-{name}.png")
        note = graph.find("noteText")
        assert note.isVisible() and not note.property("truncated")
        assert note.y() + note.height() <= 48
        head = graph.find(title)
        assert head.x() + head.property("contentWidth") <= note.x()
    fresh = card(file, made)
    with _Shown(fresh):
        assert not fresh.find("noteText").isVisible()


def test_badges_that_do_not_fit_wrap_below_the_heading(card: Any) -> None:
    from hapanel.ui.app import use_text_font

    use_text_font()
    many = tuple(_badge(f"Sensor {i} open", chr(0xF050F)) for i in range(7))
    view = dataclasses.replace(_heading_view(many, "Room"), rect=Rect(0.0, 0.0, 400.0, 140.0))
    heading = card("Heading.qml", view)
    _drain()
    assert heading.messages == []
    shown = _Shown(heading)
    with shown:
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/heading.png")
        assert heading.item.property("wraps") is True
        badges = heading.find_all("lineBadge")
        assert len(badges) == 7
        assert all(b.x() >= 0 and b.x() + b.width() <= 384 for b in badges)
        assert len({b.y() for b in badges}) > 1
        last = heading.find("badgeLines")
        wanted = float(heading.item.property("wanted"))
        assert last.y() + last.height() <= wanted <= 140
        assert heading.find("headingText").property("truncated") is False
        # Fewer badges fit beside the text again.
        heading.proxy.apply([("items", many[:1])])
        _settle(heading.app)
        _drain()
        assert heading.item.property("wraps") is False
        assert heading.item.property("wanted") == 32.0
        assert heading.find_all("lineBadge") == []


def test_wrapped_badges_leave_no_empty_line_and_never_cover_the_icon(card: Any) -> None:
    from hapanel.ui.app import use_text_font

    use_text_font()
    many = tuple(_badge(f"Sensor {i} open") for i in range(5))
    bare = card("Heading.qml", _heading_view(many, ""))
    _drain()
    with _Shown(bare):
        assert bare.item.property("wraps") is True
        assert bare.find("badgeLines").y() == 0
        assert bare.item.property("wanted") == bare.find("badgeLines").height() + 8
    # With an icon alone the badges start right of it or below it.
    view = dataclasses.replace(_heading_view(many[:4], ""), icon_glyph=chr(0xF050F))
    icon = card("Heading.qml", view)
    _drain()
    with _Shown(icon):
        if icon.item.property("wraps"):
            assert icon.find("badgeLines").y() == 32
        else:
            assert icon.find("badges").x() >= 28
    # One long badge has the whole line below the text.
    long = card("Heading.qml", _heading_view(
        (_badge("A state text of about three hundred pixels wide"),),
        "A heading of some length too",
    ))
    _drain()
    with _Shown(long):
        assert long.item.property("wraps") is True
        assert long.find("lineBadge").width() > 200


# --- the map card ----------------------------------------------------------------------------


def test_a_map_card_shows_its_words_until_the_tile_the_engine_means_is_decoded(
    card: Any,
) -> None:
    from PySide6.QtGui import QColor, QImage

    from hapanel.ui.stills import StillsProvider

    made = card("LocationMap.qml", _map_view())
    provider = StillsProvider()
    for generation, colour in ((2, "#336699"), (3, "#996633")):
        tile = QImage(256, 256, QImage.Format.Format_RGB32)
        tile.fill(QColor(colour))
        provider.put(4, generation, tile)
    made.engine.addImageProvider("stills", provider)
    shown = _Shown(made)
    with shown:
        area, note, pin = made.find("mapArea"), made.find("mapNote"), made.find("pin")
        assert (area.width(), area.height()) == (300.0, 300.0)  # a square above the text rows
        assert note.property("text") == "Waiting for the map" and note.property("visible")
        assert made.find("tileImage") is None and not pin.property("visible")
        assert not made.find("attributionBox").property("visible")
        rows = [made.find(f"mapRow{index}") for index in range(3)]
        assert [r.childItems()[0].property("text") for r in rows] == [
            "State", "From home", "Last changed",
        ]
        assert [r.childItems()[1].property("text") for r in rows] == [
            "Work <b>x</b>", "1.2 km", "5 minutes ago",  # markup stays literal
        ]
        # The tile arrived at the engine and is not decoded yet: still no picture.
        made.proxy.apply((("has_still", True), ("generation", 2)))
        _drain()
        assert made.find("tileImage") is None and note.property("visible")
        assert made.proxy.set_still_generation(2)
        _drain()
        image = made.find("tileImage")
        assert image.property("source").toString() == "image://stills/4/2"
        assert not note.property("visible") and made.find("attributionBox").property("visible")
        assert made.find("attribution").property("text") == "(c) OpenStreetMap contributors"
        # The pin's middle is its share of the square tile; the circle is around it.
        assert (pin.x() + pin.width() / 2, pin.y() + pin.height() / 2) == (75.0, 150.0)
        circle = made.find("pinCircle")
        assert circle.property("visible") and circle.width() == 60.0
        assert (circle.x() + 30.0, circle.y() + 30.0) == (75.0, 150.0)
        folder = os.environ.get("HAPANEL_SHOTS")
        if folder:
            assert shown.window.grabWindow().save(f"{folder}/location-map.png")
        made.proxy.apply((("pin_x", 0.5), ("pin_radius", 0.0)))
        _drain()
        assert pin.x() + pin.width() / 2 == 150.0 and not circle.property("visible")
        # A move to another tile: the old picture goes until the new one is decoded.
        made.proxy.apply((("has_still", False), ("generation", 0)))
        _drain()
        assert made.find("tileImage") is None and not pin.property("visible")
        made.proxy.apply((("has_still", True), ("generation", 3)))
        _drain()
        assert made.find("tileImage") is None
        assert made.proxy.set_still_generation(3)
        _drain()
        assert made.find("tileImage").property("source").toString() == "image://stills/4/3"
        # A line with nothing to say takes no room.
        made.proxy.apply((("distance_text", ""),))
        _settle(made.app)
        _drain()
        rows = [made.find(f"mapRow{index}") for index in range(3)]  # the rows are made again
        assert not rows[1].property("visible") and rows[2].y() == rows[0].y() + rows[0].height()
        assert not any("Handler" in i.metaObject().className() for i in made.items())
    assert made.messages == []


def test_a_map_card_with_fixed_rows_keeps_its_tile_square(card: Any) -> None:
    made = card("LocationMap.qml", _map_view(rect=Rect(0.0, 0.0, 400.0, 296.0)))
    area = made.find("mapArea")
    assert (area.width(), area.height()) == (200.0, 200.0) and area.x() == 100.0
    made.proxy.apply((("rect", Rect(0.0, 0.0, 400.0, 40.0)),))
    _drain()
    assert area.width() == 0.0 and made.messages == []
