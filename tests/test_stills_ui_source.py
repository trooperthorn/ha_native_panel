"""The stills UI module, checked as source without Qt (C57, GUI-DESIGN.md 3.4)."""

import ast
from pathlib import Path

from hapanel._qmllint import QML_ROOT

STILLS = Path(__file__).resolve().parents[1] / "src" / "hapanel" / "ui" / "stills.py"
BANNED_CALLS = {"loadFromData", "fromData", "loadFromData2"}


def _tree() -> ast.Module:
    return ast.parse(STILLS.read_text(encoding="utf-8"))


def _calls(tree: ast.AST) -> list[ast.Call]:
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call)]


def _name(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    return func.id if isinstance(func, ast.Name) else ""


def test_the_module_never_sniffs_a_format() -> None:
    tree = _tree()
    assert not {_name(call) for call in _calls(tree)} & BANNED_CALLS
    # No alias or reference either: the words appear nowhere as a name, attribute or import.
    words: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            words.add(node.attr)
        elif isinstance(node, ast.Name):
            words.add(node.id)
        elif isinstance(node, ast.alias):
            words.add(node.name)
    assert not words & BANNED_CALLS


def test_the_reader_is_told_the_format_and_never_guesses() -> None:
    tree = _tree()
    by_name = {_name(call): call for call in _calls(tree)}
    for setter in ("setAutoDetectImageFormat", "setDecideFormatFromContent"):
        call = by_name[setter]
        assert len(call.args) == 1
        assert isinstance(call.args[0], ast.Constant) and call.args[0].value is False
    assert "setAllocationLimit" in by_name
    assert "QImageReader" in by_name
    # The formats given to the reader are the two fixed constants.
    constants = {
        n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and type(n.value) is bytes
    }
    assert {b"jpeg", b"png"} <= constants


def test_the_provider_does_no_network_access() -> None:
    text = STILLS.read_text(encoding="utf-8")
    for word in ("urllib", "http.client", "aiohttp", "socket", "QNetwork", "requests"):
        assert word not in text


def test_the_main_view_reports_the_scroll_window_when_a_movement_ends() -> None:
    text = (QML_ROOT / "MainView.qml").read_text(encoding="ascii")
    assert "onMovementEnded: root.reportScroll()" in text
    assert "reporter.reportScroll(flick.contentY, flick.height)" in text


def test_the_picture_card_reads_its_image_only_from_the_stills_provider() -> None:
    text = (QML_ROOT / "cards" / "PictureEntity.qml").read_text(encoding="ascii")
    assert text.count("Image {") == 1
    assert "image://stills/' + root.card.stillSlot + root.slash + root.card.stillGeneration" in text
    assert "fillMode: Image.PreserveAspectCrop" in text and "cache: false" in text
    assert "Handler" not in text and "MouseArea" not in text
    assert text.count("Text {") == text.count("textFormat: Text.PlainText")


def test_the_picture_glance_card_reads_its_image_only_from_the_stills_provider() -> None:
    text = (QML_ROOT / "cards" / "PictureGlance.qml").read_text(encoding="ascii")
    assert text.count("Image {") == 1
    assert "image://stills/' + root.card.stillSlot + root.slash + root.card.stillGeneration" in text
    assert 'root.card.fitMode === "contain" ? Image.PreserveAspectFit' in text
    assert 'root.card.fitMode === "fill" ? Image.Stretch : Image.PreserveAspectCrop' in text
    assert text.count("fillMode:") == 1 and "cache: false" in text
    for word in ("Handler", "MouseArea", "Timer", "PathSvg", "TapHandler", "onClicked"):
        assert word not in text
    assert text.count("Text {") == text.count("textFormat: Text.PlainText")
    assert "http" not in text and "file:" not in text


def test_a_decoded_still_reaches_the_picture_glance_proxies_too() -> None:
    root = Path(__file__).resolve().parents[1] / "src" / "hapanel" / "ui" / "view_root.py"
    text = root.read_text(encoding="utf-8")
    assert 'STILL_TYPES = ("picture", "picture_glance", "radar", "tile", "media", "map")' in text


def test_the_media_card_shows_only_the_picture_the_engine_means() -> None:
    text = (QML_ROOT / "cards" / "Media.qml").read_text(encoding="ascii")
    assert text.count("Image {") == 1
    assert "image://stills/' + root.card.stillSlot + root.slash + root.card.stillGeneration" in text
    assert "card.hasStill && card.stillGeneration === card.engineGeneration" in text
    assert "cache: false" in text and "http" not in text and "file:" not in text


def test_the_map_card_shows_only_the_tile_the_engine_means_and_names_its_source() -> None:
    from hapanel.engine import layout

    text = (QML_ROOT / "cards" / "LocationMap.qml").read_text(encoding="ascii")
    assert text.count("Image {") == 1 and text.count("source:") == 1
    assert "image://stills/' + root.card.stillSlot + root.slash + root.card.stillGeneration" in text
    assert "card.hasStill && card.stillGeneration === card.engineGeneration" in text
    assert "fillMode: Image.Stretch" in text and "cache: false" in text
    assert 'text: "(c) OpenStreetMap contributors"' in text  # the tile licence asks for it
    for word in ("Handler", "MouseArea", "Timer", "PathSvg", "http", "file:", "latitude"):
        assert word not in text
    assert text.count("Text {") == text.count("textFormat: Text.PlainText")
    for name in ("mapArea", "tileLoader", "tileImage", "pinCircle", "pin", "mapNote",
                 "attribution", "mapRow", "staleMark"):
        assert f'objectName: "{name}' in text
    assert f"readonly property real textHeight: {layout.MAP_TEXT_HEIGHT:g}" in text
    assert "UNVERIFIED" in text
