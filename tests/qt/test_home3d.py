"""The home card (Home3D.qml): the press areas over the rooms, and the 3D scene that is loaded
only under OpenGL. The software backend of the CI qt job draws no 3D, so what is checked here is
the 2D shell and that the scene file compiles; the picture itself is not."""

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import pytest
from test_layer_screens import QML_DIR
from test_main_view import _home_view
from test_touch import Screen, _draw, _named
from test_view_root import _delta_frame

from hapanel.engine.actions.session import CardItem
from hapanel.engine.present.home import project
from hapanel.engine.present.home_live import HomeLabel, HomeMark
from hapanel.engine.present.views import CardDelta


@pytest.fixture
def screen() -> Iterator[Screen]:
    made = Screen()
    yield made
    assert made.window.messages == []
    made.view_root.clear()
    made.window.close()


def _presses(made: Any) -> list[Any]:
    """The press area of every room, in the order of the view, with or without a touch."""
    (plan,) = _named(made, "homePlan")
    return [item for item in plan.childItems() if item.objectName() == "itemPress"]


def test_overlay_matches_project(screen: Screen) -> None:
    from PySide6.QtCore import QPointF

    view = _home_view()
    made = _draw(screen, view)
    presses = _presses(made)
    assert len(presses) == len(view.home_rooms) == 2
    for press, room in zip(presses, view.home_rooms, strict=True):
        # Every corner, so the turn, its direction and the squash are all pinned.
        for i, k in ((0, 0), (1, 0), (0, 1), (1, 1), (0.5, 0.5)):
            at = press.mapToItem(made, QPointF(i * press.width(), k * press.height()))
            across, down = project(
                room.x + i * room.w, 0.0, room.z + k * room.d,
                view.home_scale, view.home_x, view.home_z,
            )
            assert abs(at.x() - (made.width() / 2 + across)) < 1
            assert abs(at.y() - (made.height() / 2 + down)) < 1


def test_tap_picks_the_room(screen: Screen) -> None:
    view = _home_view()
    made = _draw(screen, view)
    press = _presses(made)[0]
    screen.click(press, press.width() / 2, press.height() / 2)
    assert screen.sent == [CardItem(view.path, 0, "Room 0")]


def test_unlinked_room_has_no_press_area(screen: Screen) -> None:
    made = _draw(screen, _home_view())
    linked, unlinked = _presses(made)
    assert linked.property("active") is True and unlinked.property("active") is False
    assert len(_named(made, "pressOverlay")) == 1
    screen.click(unlinked, unlinked.width() / 2, unlinked.height() / 2)
    assert screen.sent == []


def test_the_note_is_plain_text_and_shown_only_with_words(screen: Screen) -> None:
    made = _draw(screen, _home_view(note="No plan <b>x</b>", home_boxes=(), home_scale=0.0))
    (note,) = _named(made, "homeNote")
    assert note.property("text") == "No plan <b>x</b>"
    made = _draw(screen, _home_view())
    assert _named(made, "homeNote") == []


LABELS = (
    HomeLabel(-100.0, -40.0, "Den", "21\u00b0  45%", True),
    HomeLabel(120.0, 30.0, "Loft <b>x</b>", "", False),
)
MARKS = (
    HomeMark(40.0, 60.0, 44.0, chr(0xF050F), "#ffc107", True, 256, "switch.fan"),
    HomeMark(-60.0, 50.0, 22.0, chr(0xF050F), "#1e88e5", False, -1, "binary_sensor.door"),
)


def test_labels_and_marks_are_drawn_where_the_engine_puts_them(screen: Screen) -> None:
    from PySide6.QtCore import QPointF

    made = _draw(screen, _home_view(home_labels=LABELS, home_marks=MARKS))
    for name, spots in (("homeLabel", LABELS), ("homeMark", MARKS)):
        drawn = _named(made, name)
        assert len(drawn) == 2
        for item, spot in zip(drawn, spots, strict=True):
            at = item.mapToItem(made, QPointF(item.width() / 2, item.height() / 2))
            assert abs(at.x() - (made.width() / 2 + spot.x)) < 1
            assert abs(at.y() - (made.height() / 2 + spot.y)) < 1
    assert [t.property("text") for t in _named(made, "homeLabelName")] == ["Den", "Loft <b>x</b>"]
    assert [t.property("text") for t in _named(made, "homeLabelDetail")] == ["21\u00b0  45%"]
    assert len(_named(made, "homeLit")) == 1


def test_a_tap_on_a_mark_of_the_focused_room_reports_the_device(screen: Screen) -> None:
    from PySide6.QtCore import QPointF

    view = _home_view()
    x, y = project(2.0, 0.0, 1.5, view.home_scale, view.home_x, view.home_z)
    view = replace(view, home_marks=(replace(MARKS[0], x=x, y=y), MARKS[1]))
    made = _draw(screen, view)
    touched, shown = _named(made, "homeMark")
    # It lies over a room that takes a tap too, and only the mark hears it.
    at = touched.mapToItem(_presses(made)[0], QPointF(22, 22))
    assert _presses(made)[0].contains(at) and _presses(made)[0].property("active") is True
    screen.click(touched, touched.width() / 2, touched.height() / 2)
    assert screen.sent == [CardItem(view.path, 256, "switch.fan")]
    assert touched.property("active") is True and shown.property("active") is False


def test_a_new_state_changes_the_items_that_are_there(screen: Screen) -> None:
    view = _home_view(home_labels=LABELS, home_marks=MARKS)
    made = _draw(screen, view)
    names, glyphs = _named(made, "homeLabelName"), _named(made, "homeMarkGlyph")
    screen.view_root.apply(_delta_frame(CardDelta(view.path, (
        ("home_labels", (HomeLabel(-100.0, -40.0, "Den", "19\u00b0", False), LABELS[1])),
        ("home_marks", (replace(MARKS[0], color="#888888", active=False), MARKS[1])),
    ))))
    screen.settle()
    assert _named(made, "homeLabelName") == names
    assert _named(made, "homeMarkGlyph") == glyphs
    assert glyphs[0].property("color").name() == "#888888"
    assert [t.property("text") for t in _named(made, "homeLabelDetail")] == ["19\u00b0"]
    assert _named(made, "homeLit") == []


def test_scene_is_not_loaded_under_software(screen: Screen) -> None:
    from PySide6.QtQuick import QQuickWindow

    if QQuickWindow.sceneGraphBackend() != "software":
        pytest.skip("this run draws with a GPU, where the scene is loaded")
    made = _draw(screen, _home_view())
    (loader,) = [item for item in made.childItems() if item.objectName() == "sceneLoader"]
    assert loader.property("active") is False and loader.property("item") is None


def test_scene_file_compiles() -> None:
    """HomeScene.qml and its QtQuick3D import load without a message. Nothing is created: a
    View3D in a window of the software backend would say that it cannot draw."""
    from PySide6.QtCore import QUrl, qInstallMessageHandler
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlComponent, QQmlEngine

    messages: list[str] = []
    qInstallMessageHandler(lambda _mode, _ctx, message: messages.append(message))
    try:
        app = QGuiApplication.instance() or QGuiApplication([])
        engine = QQmlEngine()
        engine.warnings.connect(lambda ws: messages.extend(w.toString() for w in ws))
        component = QQmlComponent(
            engine, QUrl.fromLocalFile(str(QML_DIR / "cards" / "HomeScene.qml"))
        )
        assert component.status() == QQmlComponent.Status.Ready, component.errorString()
        del component
        engine.deleteLater()
        app.processEvents()
    finally:
        qInstallMessageHandler(None)
    assert messages == []
