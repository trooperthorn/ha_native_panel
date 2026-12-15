"""The main view's QML source, checked without Qt (GUI-DESIGN.md 2.3, 2.7, 8.1)."""

import re

import pytest

from hapanel._qmllint import QML_ROOT, lint_tree

CARDS = QML_ROOT / "cards"
FILES = ("MainView.qml", "cards/Tile.qml", "cards/Placeholder.qml", "cards/CardRegistry.qml")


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


def test_the_registry_maps_tile_to_tile_and_everything_else_to_the_placeholder() -> None:
    text = _text("cards/CardRegistry.qml")
    assert 'return type === "tile" ? tile : placeholder' in text
    assert re.findall(r"Component \{\s+(\w+) \{\}", text) == ["Tile", "Placeholder"]
    view = _text("MainView.qml")
    assert "createObject(" in view
    assert "createQmlObject" not in view


def test_the_tile_feedback_is_an_overlay_only_and_absent_when_not_interactive() -> None:
    text = _text("cards/Tile.qml")
    assert "active: root.card ? root.card.interactive : false" in text
    assert text.count("TapHandler {") == 1
    assert re.search(r"onTapped:\s*\{\}", text)
    assert re.search(r"onLongPressed:\s*\{\}", text)
    assert "Placeholder" not in text
    assert "TapHandler" not in _text("cards/Placeholder.qml")


def test_every_text_item_of_the_cards_is_plain_text() -> None:
    for name in ("cards/Tile.qml", "cards/Placeholder.qml"):
        text = _text(name)
        assert text.count("Text {") == text.count("textFormat: Text.PlainText")


def test_the_main_loader_is_active_only_in_full_and_builds_the_main_view() -> None:
    text = _text("Main.qml")
    assert 'active: layerModel.screen === "main"' in text
    assert "MainView {" in text


def test_registry_loader_has_onloaded() -> None:
    text = _text("MainView.qml")
    block = text[text.index("id: registry") :]
    block = block[: block.index("\n    }\n")]
    assert "onLoaded: root.rebuild()" in block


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


def test_the_tile_icon_glyph_is_plain_text_in_the_icon_colour_and_the_font_family() -> None:
    from hapanel.engine.icons import MDI_FONT_FAMILY

    text = _text("cards/Tile.qml")
    block = text[text.index('objectName: "iconGlyph"') :]
    block = block[: block.index("\n    }\n")]
    assert "textFormat: Text.PlainText" in block
    assert "color: root.card ? root.card.iconColor" in block
    assert f'font.family: "{MDI_FONT_FAMILY}"' in block
    assert "root.card.iconGlyph" in block
