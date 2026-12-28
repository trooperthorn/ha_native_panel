"""The main view's QML source, checked without Qt (GUI-DESIGN.md 2.3, 2.7, 8.1)."""

import re

import pytest

from hapanel._qmllint import QML_ROOT, lint_tree

CARDS = QML_ROOT / "cards"
NEW_CARD_FILES = (
    "cards/Heading.qml",
    "cards/Glance.qml",
    "cards/Entities.qml",
    "cards/ItemBadge.qml",
    "cards/ItemPress.qml",
    "cards/BadgesRow.qml",
    "cards/Clock.qml",
)
FILES = (
    "MainView.qml",
    "cards/Tile.qml",
    "cards/BubbleButton.qml",
    "cards/Placeholder.qml",
    "cards/Container.qml",
    "cards/CardRegistry.qml",
    *NEW_CARD_FILES,
)


def _text(name: str) -> str:
    return (QML_ROOT / name).read_text(encoding="ascii")


def test_the_files_exist_and_pass_the_static_lint() -> None:
    for name in FILES:
        assert (QML_ROOT / name).is_file()
    assert [str(f) for f in lint_tree()] == []


def test_the_flickable_flicks_vertically_and_stops_at_its_bounds() -> None:
    text = _text("MainView.qml")
    assert text.count("Flickable {") == 1
    assert "flickableDirection: Flickable.VerticalFlick" in text
    assert "boundsBehavior: Flickable.StopAtBounds" in text


@pytest.mark.parametrize("word", ["PinchHandler", "PinchArea", "MultiPointTouchArea", "MouseArea"])
def test_nothing_in_the_main_view_pinches_or_takes_raw_touch(word: str) -> None:
    for path in QML_ROOT.rglob("*.qml"):
        assert word not in path.read_text(encoding="ascii"), path.name


def test_the_registry_has_fixed_literal_keys_and_everything_else_is_the_placeholder() -> None:
    text = _text("cards/CardRegistry.qml")
    assert re.findall(r"Component \{\s+(\w+) \{\}", text) == [
        "Tile",
        "BubbleButton",
        "Heading",
        "Glance",
        "Entities",
        "BadgesRow",
        "Clock",
        "Weather",
        "Markdown",
        "Container",
        "PictureEntity",
        "PictureGlance",
        "Gauge",
        "StatisticsGraph",
        "EnergyUsageGraph",
        "CalendarList",
        "Windrose",
        "Horizon",
        "Radar",
        "PowerFlow",
        "Climate",
        "Media",
        "Remote",
        "Receiver",
        "LocationMap",
        "Home3D",
        "Placeholder",
    ]
    assert re.findall(r'if \(type === "(\w+)"\) \{\s+return (\w+)\s+\}', text) == [
        ("tile", "tile"),
        ("bubble", "bubble"),
        ("heading", "heading"),
        ("glance", "glance"),
        ("entities", "entities"),
        ("badges", "badges"),
        ("clock", "clock"),
        ("weather", "weather"),
        ("markdown", "markdown"),
        ("container", "container"),
        ("picture", "picture"),
        ("picture_glance", "picture_glance"),
        ("gauge", "gauge"),
        ("graph", "graph"),
        ("energy", "energy"),
        ("calendar", "calendar"),
        ("windrose", "windrose"),
        ("horizon", "horizon"),
        ("radar", "radar"),
        ("flow", "flow"),
        ("climate", "climate"),
        ("media", "media"),
        ("remote", "remote"),
        ("receiver", "receiver"),
        ("map", "map"),
        ("home", "home"),
    ]
    assert text.rstrip().endswith("return placeholder\n    }\n}")
    view = _text("MainView.qml")
    assert "createObject(" in view
    assert "createQmlObject" not in view


@pytest.mark.parametrize("card", [
    "Tile", "BubbleButton", "Weather", "PictureEntity", "Gauge", "Media", "Climate",
])
def test_a_card_only_names_its_gesture_and_has_no_touch_when_not_interactive(card: str) -> None:
    text = _text(f"cards/{card}.qml")
    assert "active: root.card ? root.card.interactive : false" in text
    assert text.count("PressArea {") == 1
    assert "onGesture: (name, seconds) => root.gesture(name, seconds)" in text
    assert "Handler" not in text and "MouseArea" not in text and "Placeholder" not in text
    assert "TapHandler" not in _text("cards/Placeholder.qml")


def test_an_item_that_takes_no_touch_has_no_press_area() -> None:
    text = _text("cards/ItemPress.qml")
    assert "active: touch && entry ? entry.index >= 0 : false" in text
    assert text.count("PressArea {") == 1 and "Handler" not in text
    assert 'if (name === "tap")' in text
    assert "root.picked(root.entry.index, root.entry.key)" in text


@pytest.mark.parametrize(("card", "through", "count"), [
    ("Glance", "ItemPress", 1), ("PictureGlance", "ItemPress", 1), ("Entities", "ItemPress", 1),
    ("BadgesRow", "ItemBadge", 1), ("Heading", "ItemBadge", 2),
])
def test_a_card_with_items_passes_a_tap_on_as_one_signal(
    card: str, through: str, count: int
) -> None:
    text = _text(f"cards/{card}.qml")
    assert text.count("signal itemPicked(int index, string key)") == 1
    assert text.count(f"{through} {{") == count
    assert text.count("onPicked: (index, key) => root.itemPicked(index, key)") == count
    # Not the list itself: a new value would then replace the item under the finger.
    assert len(re.findall(r"model: .*root\.card\.itemKeys : \[\]", text)) == count
    assert text.count(".slice(index, index + 1).pop()") >= count and "modelData" not in text
    assert "ItemPress {" in _text("cards/ItemBadge.qml")
    view = _text("MainView.qml")
    assert "item.itemPicked.connect(function(index, key) {" in view
    assert "root.actions.cardItem(path, index, key)" in view


def test_the_transparent_copy_of_a_headings_badges_takes_no_touch() -> None:
    text = _text("cards/Heading.qml")
    row = text[text.index("id: badges") : text.index("id: lines")]
    assert "opacity: root.wraps ? 0 : 1" in row and "touch: !root.wraps" in row


def test_the_press_area_has_one_handler_and_only_emits_signals() -> None:
    text = re.sub(r"//[^\n]*", "", _text("cards/PressArea.qml"))
    assert text.count("TapHandler {") == 1
    assert re.findall(r"\b(\w+\.\w+)\(", text) == [
        "Date.now", "root.finish", "Date.now", "root.began", "Qt.callLater",
    ]


def test_no_card_file_calls_a_bridge_method() -> None:
    """A card file calls nothing but Math, array and string helpers (`slice` strips a word's
    trailing space; a regex literal test such as `/ $/.test` is not matched by this pattern): no
    reporter, bridge, runtime or model method (the one report to the engine, the viewport and
    measured height, is MainView's)."""
    for path in sorted(p for p in CARDS.glob("*.qml") if p.name != "PressArea.qml"):
        text = re.sub(r"//[^\n]*", "", path.read_text(encoding="ascii"))
        for owner, method in re.findall(r"\b(\w+)\.(\w+)\(", text):
            if owner == "root" and method in {
                "pressBegan", "gesture", "pressEnded", "control", "picked", "itemPicked",
            }:
                continue  # its own signals, which the main view listens to
            if (owner, method) == ("cell", "valueAt"):
                continue  # ControlStrip's own arithmetic: a finger position to a value
            assert owner == "Math" or method in {"some", "every", "indexOf", "slice"}, (
                path.name, owner, method
            )
        assert not re.search(r"\b(reporter|bridge|runtime|layerModel|Qt)\b", text), path.name
        assert "report" not in text, path.name


def test_every_text_item_of_the_cards_is_plain_text() -> None:
    names = sorted(f"cards/{p.name}" for p in CARDS.glob("*.qml") if p.name != "CardRegistry.qml")
    assert set(NEW_CARD_FILES) <= set(names)
    for name in names:
        text = _text(name)
        assert text.count("Text {") == text.count("textFormat: Text.PlainText")


def _text_blocks(text: str) -> list[str]:
    """The source of each `Text { ... }` block, found by counting braces."""
    blocks: list[str] = []
    for found in re.finditer(r"\bText \{", text):
        depth, end = 0, found.end() - 1
        for end in range(found.end() - 1, len(text)):
            depth += {"{": 1, "}": -1}.get(text[end], 0)
            if depth == 0:
                break
        blocks.append(text[found.start() : end + 1])
    return blocks


@pytest.mark.parametrize("name", NEW_CARD_FILES)
def test_the_heading_glance_and_badge_files_hold_no_handler_and_one_line_text(name: str) -> None:
    text = _text(name)
    assert "Handler" not in text or name == "cards/Entities.qml"  # its rows have controls
    assert "MouseArea" not in text
    blocks = _text_blocks(text)
    assert blocks or name in ("cards/BadgesRow.qml", "cards/ItemPress.qml")  # draw no text
    for block in blocks:
        # A glyph is one character and never wraps; every other text is one elided line.
        glyph = 'font.family: "Material Design Icons"' in block
        assert glyph or ("maximumLineCount: 1" in block and "elide: Text.ElideRight" in block)
    assert "wrapMode" not in text


def test_the_entities_card_draws_the_toggle_as_plain_shapes() -> None:
    text = _text("cards/Entities.qml")
    assert text.count("Handler {") == 1 and "MouseArea" not in text  # the toggle
    assert "Switch" not in text and "CheckBox" not in text and "import QtQuick." not in text
    assert 'objectName: "toggleTrack"' in text and 'objectName: "toggleKnob"' in text
    # Fixed row heights: the card measures nothing and reports nothing.
    assert "implicitHeight" not in text


def test_the_new_cards_keep_the_card_object_name_and_the_stale_property() -> None:
    for name in (
        "cards/Heading.qml",
        "cards/Glance.qml",
        "cards/Entities.qml",
        "cards/BadgesRow.qml",
        "cards/Markdown.qml",
    ):
        text = _text(name)
        assert 'objectName: card ? "card:" + card.path : "card"' in text
        assert "property bool stale: false" in text
        assert 'objectName: "staleMark"' in text


def test_the_qml_heights_equal_the_layout_constants() -> None:
    from hapanel.engine import layout

    def value(text: str, name: str) -> float:
        match = re.search(rf"readonly property real {name}: ([0-9.]+)", text)
        assert match, name
        return float(match.group(1))

    heading = _text("cards/Heading.qml")
    assert value(heading, "headingHeight") == layout.HEADING_HEIGHT
    assert value(_text("cards/BadgesRow.qml"), "badgesHeight") == layout.BADGES_HEIGHT
    glance = _text("cards/Glance.qml")
    for qml, const in (
        ("titleHeight", layout.GLANCE_TITLE_HEIGHT),
        ("padTop", layout.GLANCE_PAD_TOP),
        ("padBottom", layout.GLANCE_PAD_BOTTOM),
        ("rowGap", layout.GLANCE_ROW_GAP),
        ("nameHeight", layout.GLANCE_NAME_HEIGHT),
        ("iconHeight", layout.GLANCE_ICON_HEIGHT),
        ("stateHeight", layout.GLANCE_STATE_HEIGHT),
    ):
        assert value(glance, qml) == const, qml
    entities = _text("cards/Entities.qml")
    for qml, const in (
        ("titleHeight", layout.ENTITIES_TITLE_HEIGHT),
        ("padTop", layout.ENTITIES_PAD_TOP),
        ("padBottom", layout.ENTITIES_PAD_BOTTOM),
        ("rowHeight", layout.ENTITIES_ROW_HEIGHT),
        ("dividerHeight", layout.ENTITIES_DIVIDER_HEIGHT),
        ("sectionHeight", layout.ENTITIES_SECTION_HEIGHT),
    ):
        assert value(entities, qml) == const, qml


def test_the_main_loader_is_active_only_in_full_and_builds_the_main_view() -> None:
    text = _text("Main.qml")
    assert 'active: layerModel.screen === "main"' in text
    assert "MainView {" in text


def test_registry_loader_has_onloaded() -> None:
    text = _text("MainView.qml")
    block = text[text.index("id: registry") :]
    block = block[: block.index("\n    }\n")]
    assert "onLoaded: if (root.completed) root.rebuild()" in block


def test_the_cards_are_built_once_at_startup() -> None:
    # onLoaded builds only after completion and onCompleted builds once, so a registry that
    # loads during construction gives one build, not two (each build resets the height gate).
    text = _text("MainView.qml")
    done = text[text.index("Component.onCompleted: {") :]
    assert done.index("root.completed = true") < done.index("root.rebuild()")
    assert text.count("root.rebuild()") == 3  # onLoaded, onRebuilt, onCompleted


def test_the_card_layer_is_scaled_by_the_display_scale() -> None:
    text = _text("MainView.qml")
    assert "contentItem.transform: Scale {" in text
    assert text.count("xScale: root.displayScale") == 1
    assert text.count("yScale: root.displayScale") == 1
    assert "reporter.displayScale" in text


def test_the_reconnect_line_and_the_stale_mark_are_plain_text_and_data_free() -> None:
    view = _text("MainView.qml")
    assert 'objectName: "reconnectLine"' in view
    assert "text: root.reconnectText" in view
    assert view.count("Text {") == view.count("textFormat: Text.PlainText")
    assert 'objectName: "staleMark"' in _text("cards/Tile.qml")
    main = _text("Main.qml")
    assert "reconnectText: layerModel.reconnectText" in main
    assert "dataStale: layerModel.stale" in main


def test_the_gauge_base_arc_is_not_drawn_in_the_page_colour() -> None:
    # Cards are drawn on the page colour, so a base arc of that colour could not be seen.
    text = _text("cards/Gauge.qml")
    assert "pageBackground" not in text
    assert 'typeof theme !== "undefined" ? theme.stateInactive : "#333333"' in text
    assert text.count("strokeColor: root.trackColor") == 1


def test_the_tile_icon_glyph_is_plain_text_in_the_icon_colour_and_the_font_family() -> None:
    from hapanel.engine.icons import MDI_FONT_FAMILY

    text = _text("cards/Tile.qml")
    block = text[text.index('objectName: "iconGlyph"') :]
    block = block[: block.index("\n    }\n")]
    assert "textFormat: Text.PlainText" in block
    assert "color: root.card ? root.card.iconColor" in block
    assert f'font.family: "{MDI_FONT_FAMILY}"' in block
    assert "root.card.iconGlyph" in block


def test_the_badges_row_reuses_the_item_badge_and_is_centred() -> None:
    text = _text("cards/BadgesRow.qml")
    assert "ItemBadge {" in text
    assert "anchors.horizontalCenter: parent.horizontalCenter" in text
    assert "model: root.card ? root.card.itemKeys : []" in text
    assert 'objectName: card ? "card:" + card.path : "card"' in text


def test_the_container_draws_only_its_title_and_takes_no_touch() -> None:
    text = _text("cards/Container.qml")
    assert "Rectangle {" not in text and "Image" not in text
    (title,) = _text_blocks(text)
    assert "text: root.card ? root.card.title : \"\"" in title
    assert "textFormat: Text.PlainText" in title and "wrapMode" not in title
    assert "maximumLineCount: 1" in title and "elide: Text.ElideRight" in title
    assert "Handler" not in text and "MouseArea" not in text
    assert "property alias body: bodyItem" in text
    # The body is shifted back by the container's own position, so a nested card keeps the
    # absolute rectangle the engine sent.
    assert "x: -root.x" in text and "y: -root.y" in text


def test_the_main_view_creates_nested_cards_in_their_container_and_swaps_a_subtree() -> None:
    text = _text("MainView.qml")
    assert "cards.parentOf(path)" in text
    assert "entry.item.body" in text
    assert "function replaceSubtree(removed, added)" in text
    assert "function onSubtreeChanged(rootPath, removed, added)" in text
    assert text.count("createObject(") == 1


def test_the_weather_card_is_one_line_plain_text() -> None:
    text = _text("cards/Weather.qml")
    assert "MouseArea" not in text and "Timer" not in text and "wrapMode" not in text
    for block in _text_blocks(text):
        glyph = 'font.family: "Material Design Icons"' in block
        assert glyph or ("maximumLineCount: 1" in block and "elide: Text.ElideRight" in block)


def test_the_markdown_card_is_plain_text_words_with_no_touch_and_named_marks() -> None:
    text = _text("cards/Markdown.qml")
    assert "Handler" not in text and "MouseArea" not in text
    for name in ("markdownBody", "mdWord", "errorLine", "staleMark"):
        assert f'objectName: "{name}"' in text
    assert "root.stale || root.templateStale" in text
    assert "textFormat: Text.PlainText" in text
    assert text.count("Text {") == text.count("textFormat: Text.PlainText")


def test_the_calendar_card_is_plain_one_line_text_with_no_touch() -> None:
    text = _text("cards/CalendarList.qml")
    assert "Handler" not in text and "MouseArea" not in text
    for name in (
        "calendarBody", "dayText", "dayDate", "eventText", "eventTime", "errorLine", "emptyLine",
        "staleMark",
    ):
        assert f'objectName: "{name}"' in text
    assert text.count("Text {") == text.count("textFormat: Text.PlainText")
    assert text.count("Text {") == text.count("maximumLineCount: 1")


def test_the_radar_card_is_plain_one_line_text_with_no_touch() -> None:
    text = _text("cards/Radar.qml")
    assert "Handler" not in text and "MouseArea" not in text and "Timer" not in text
    assert "PathSvg" not in text
    assert text.count("source:") == 1 and "source: 'image://stills/'" in text
    for name in (
        "radarLoader", "radarImage",
        "radarBody", "radarTitle", "radarMessage", "stripLabel", "forecastStrip", "forecastSlot",
        "slotTime", "slotGlyph", "slotTemperature", "slotLow", "slotPrecipitation", "noteText",
        "staleMark",
    ):
        assert f'objectName: "{name}"' in text
    assert "property bool stale" in text and "visible: root.stale" in text
    assert text.count("Text {") == text.count("textFormat: Text.PlainText")
    assert text.count("Text {") == text.count("maximumLineCount: 1")
    for name in ("radarMessage", "stripLabel", "forecastSlots", "noteText", "title"):
        assert f"card.{name}" in text
    assert "UNVERIFIED" in text


def test_the_windrose_card_draws_engine_arcs_as_plain_text_with_no_touch() -> None:
    text = _text("cards/Windrose.qml")
    assert "Handler" not in text and "MouseArea" not in text and "Timer" not in text
    assert "PathSvg" not in text
    for name in (
        "roseBody", "roseTitle", "roseRing", "roseArc", "roseLabel", "calmText", "noteText",
        "ringLabel", "calmDisc", "crossLine", "speedBar", "barName", "barUnit", "barFill",
        "barPercent", "barNumber", "staleMark",
    ):
        assert f'objectName: "{name}"' in text
    assert "property bool stale" in text and "visible: root.stale" in text
    assert text.count("Text {") == text.count("textFormat: Text.PlainText")
    assert text.count("Text {") == text.count("maximumLineCount: 1")
    # One stroked arc per segment: flat cap, no fill, the engine's numbers only.
    assert text.count("PathAngleArc {") == 1 and "capStyle: ShapePath.FlatCap" in text
    assert 'fillColor: "transparent"' in text
    for field in ("cx", "cy", "radius", "width", "start", "sweep", "color"):
        assert f"modelData.{field}" in text
    for binding in (
        "centerX: modelData.cx", "centerY: modelData.cy", "radiusX: modelData.radius",
        "radiusY: modelData.radius", "startAngle: modelData.start",
        "sweepAngle: modelData.sweep", "strokeWidth: modelData.width",
        "strokeColor: modelData.color",
    ):
        assert binding in text
    assert "elide: Text.ElideRight" in text  # titles and bar names


def test_the_horizon_card_draws_engine_points_as_plain_text_with_no_touch() -> None:
    text = _text("cards/Horizon.qml")
    assert "Handler" not in text and "MouseArea" not in text and "Timer" not in text
    assert "PathSvg" not in text
    for name in (
        "horizonBody", "horizonTitle", "horizonLine", "dayArc", "nightArc", "sunMarker",
        "noteText", "sunriseText", "sunsetText", "nextText", "staleMark",
        "skyShape", "skyDisc", "skyLit", "skyCell", "skyGlyph", "skyLabel", "skyValue", "skySecond",
    ):
        assert f'objectName: "{name}"' in text
    assert "property bool stale" in text and "visible: root.stale" in text
    assert text.count("Text {") == text.count("textFormat: Text.PlainText")
    assert text.count("Text {") == text.count("maximumLineCount: 1")
    # The simple card: stroked polylines with no fill; the marker is a circle made of a Rectangle.
    # The full card adds two shapes whose fill the engine gives.
    assert text.count("PathPolyline {") == 5 and text.count("path: modelData.points") == 2
    assert text.count("ShapePath {") == 5 and text.count("fillColor: modelData.fill") == 2
    assert text.count("ShapePath {") == 5 and text.count('fillColor: "transparent"') == 3
    assert "radius: root.markerSize / 2" in text
    for name in ("arcHorizon", "arcDay", "arcNight", "sunX", "sunY", "hasMarker", "noteText"):
        assert f"card.{name}" in text


def test_the_power_flow_card_draws_plain_text_with_no_touch_and_one_moving_dot() -> None:
    text = _text("cards/PowerFlow.qml")
    assert "Handler" not in text and "MouseArea" not in text and "Timer" not in text
    assert "PathSvg" not in text
    # The dot is the only thing that moves, and only while it is visible.
    assert not re.search(r"Animator|Behavior|Transition|ParticleSystem|Emitter", text)
    assert text.count("ParallelAnimation {") == 1 and text.count("NumberAnimation {") == 2
    assert text.count("target: dot") == 2 and "running: dot.visible" in text
    for name in (
        "flowBody", "flowTitle", "flowEdge", "flowDot", "flowNode", "flowCircle", "flowGlyph",
        "flowName", "flowValue", "flowExtra", "flowNodeFill", "noteText", "staleMark",
    ):
        assert f'objectName: "{name}"' in text
    assert "property bool stale" in text and "visible: root.stale" in text
    assert text.count("Text {") == text.count("textFormat: Text.PlainText")
    assert text.count("Text {") == text.count("maximumLineCount: 1")
    # No separator joins two values; a production-only node moves its text to the value line.
    assert '" | "' not in text and "modelData.extra" in text
    # Straight stroked edges with no fill; each node is a Rectangle circle.
    assert text.count("PathLine {") == 1
    assert text.count('fillColor: "transparent"') == 1
    assert "radius: node.diameter / 2" in text
    for name in ("flowNodes", "flowEdges", "hasData", "noteText"):
        assert f"card.{name}" in text


def test_the_home_scene_has_no_shadows_and_no_antialiasing() -> None:
    """The scene of the home card: shadows and anti-aliasing are off and written out, nothing
    in it moves or picks, its one picture is the panel's own, and it is the only file that
    imports QtQuick3D,
    loaded by the 2D card only when the window draws with OpenGL."""
    scene = _text("cards/HomeScene.qml")
    for line in (
        "antialiasingMode: SceneEnvironment.NoAA", "temporalAAEnabled: false",
        "specularAAEnabled: false", "aoEnabled: false",
    ):
        assert scene.count(line) == 1, line
    assert scene.count("SceneEnvironment {") == 1
    assert re.findall(r"\b(?:antialiasing\w*|\w*AAEnabled|aoEnabled): *(\S+)", scene) == [
        "SceneEnvironment.NoAA", "false", "false", "false",
    ]
    # One light, which casts no shadow, however many lamps the house has: a lamp is a shape
    # that glows and a picture of light on the floor. No model casts or receives a shadow.
    models = scene.count("Model {")
    assert scene.count("Light {") == 1 and models == 6
    assert re.findall(r"\b(castsShadows?|receivesShadows): *(\w+)", scene) == [
        ("castsShadow", "false"),
        *[("castsShadows", "false"), ("receivesShadows", "false")] * models,
    ]
    # The lists of the states are followed by their length, so a new state changes the objects
    # that are there; only the house itself is a list.
    assert re.findall(r"model: (.*)", scene) == [
        "root.card ? root.card.homeBoxes : []", "root.lamps.length", "root.screens.length",
        "root.glows.length",
    ]
    for word in (
        "MSAA", "SSAA", "ProgressiveAA", "Animation", "Animator", "Behavior", "Timer", "pick",
        "Effect", "samples",
    ):
        assert word not in scene, word
    assert set(re.findall(r"source: (.*)", scene)) == {
        '"#Cube"', '"#Cube"  // 100 units a side', '"#Sphere"', '"#Rectangle"', '"glow.png"',
    }
    assert scene.count("Texture {") == 1
    for path in QML_ROOT.rglob("*.qml"):
        text = path.read_text(encoding="ascii")
        assert ("import QtQuick3D" in text) == (path.name == "HomeScene.qml"), path.name
        assert "layer.samples" not in text, path.name
    card = _text("cards/Home3D.qml")
    # The scene exists only while the card is shown, the window draws with OpenGL and there
    # is a house to draw.
    assert (
        "active: root.visible && GraphicsInfo.api === GraphicsInfo.OpenGL && root.scale3d > 0"
        in card
    )
    # A display scale other than 1 stretches the scene's picture: nearest pixel, not a blend
    # that would look like anti-aliasing.
    assert scene.count("smooth: false") == 1 and "smooth: true" not in scene
    assert card.count("Loader {") == 1 and 'source: "HomeScene.qml"' in card
    assert 'objectName: card ? "card:" + card.path : "card"' in card
    assert "property bool stale: false" in card and 'objectName: "staleMark"' in card
    assert "Handler" not in card and card.count("ItemPress {") == 2
    assert "onPicked: (index, key) => root.itemPicked(index, key)" in card
    # No surface format anywhere in the GUI, so the window has no multisampling either.
    for path in (QML_ROOT.parent).rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert "QSurfaceFormat" not in text and "setSamples" not in text, path.name


def test_the_main_view_connects_height_reports_only_to_the_reporter() -> None:
    view = _text("MainView.qml")
    assert view.count("heightMeasured") == 2  # the guard and the one connection
    assert "item.heightMeasured.connect(root.reportHeight)" in view
    body = view[view.index("function reportHeight(") :]
    body = body[: body.index("\n    }\n")]
    assert "reporter.reportHeight(path, width, height)" in body
    assert body.count("reporter.") == 1
    rebuild = view[view.index("function rebuild()") :]
    assert "reporter.resetHeights()" in rebuild[: rebuild.index("\n    }\n")]
    # Only these measure themselves (a heading for its wrapped badges); the entities card's
    # height is the engine's table.
    assert "heightMeasured" in _text("cards/Heading.qml")
    assert "heightMeasured" in _text("cards/Markdown.qml")
    assert "heightMeasured" in _text("cards/CalendarList.qml")
    for path in sorted(CARDS.glob("*.qml")):
        if path.name not in ("Heading.qml", "Markdown.qml", "CalendarList.qml"):
            assert "heightMeasured" not in path.read_text(encoding="ascii"), path.name
    assert "implicitHeight" not in _text("cards/Entities.qml")
