"""Touch to gesture, and the action dialog (ActionPort, PressArea.qml, ActionDialog.qml)."""

import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from test_layer_screens import Loaded, _frame
from test_main_view import _tile_view
from test_view_root import _tree_frame

from hapanel.engine.actions.session import CardAction, Dialog, DialogAnswer
from hapanel.engine.layer import Content

HOLD_MS = 1100  # over the style hints' 800 ms


class Screen:
    """Main.qml in FULL with two tiles, driven by synthetic mouse events."""

    def __init__(self) -> None:
        from hapanel.ui.actions import ActionPort
        from hapanel.ui.layer_model import LayerModel
        from hapanel.ui.view_root import ViewRoot
        from hapanel.ui.viewport import ViewportReporter

        self.sent: list[Any] = []
        self.port = ActionPort()
        self.port.set_send(self.sent.append)
        self.view_root = ViewRoot()
        self.model = LayerModel()
        self.reporter = ViewportReporter(lambda _m: None)
        self.window = Loaded("Main.qml", self.model, {
            "viewRoot": self.view_root, "viewportReporter": self.reporter,
            "actionPort": self.port,
        })
        self.model.apply(_frame(Content.FULL))
        self.view_root.apply(_tree_frame(_tile_view()))
        self.settle()

    def settle(self, ms: int = 50) -> None:
        from PySide6.QtTest import QTest

        QTest.qWait(ms)

    def show(self, dialog: Dialog | None) -> None:
        self.port.on_dialog(dialog)
        self.settle()

    def point(self, item: Any, dx: float, dy: float) -> Any:
        from PySide6.QtCore import QPointF

        return item.mapToScene(QPointF(dx, dy)).toPoint()

    def click(self, item: Any, dx: float, dy: float, hold_ms: int = 0) -> None:
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        where = self.point(item, dx, dy)
        left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        QTest.mousePress(self.window.root, left, none, where)
        if hold_ms:
            QTest.qWait(hold_ms)
        QTest.mouseRelease(self.window.root, left, none, where)
        self.settle()


@pytest.fixture
def screen() -> Iterator[Screen]:
    made = Screen()
    yield made
    assert made.window.messages == []
    made.view_root.clear()
    made.window.close()


def _gestures(screen: Screen) -> list[tuple[str, str]]:
    return [(m.path, m.gesture) for m in screen.sent if isinstance(m, CardAction)]


def test_a_tap_a_hold_and_the_icon_are_named(screen: Screen) -> None:
    tile = screen.window.find("card:p0")
    screen.click(tile, tile.width() - 10, 10)
    assert _gestures(screen) == [("p0", "tap")]
    screen.click(tile, 20, 20)
    assert _gestures(screen)[1:] == [("p0", "icon_tap")]
    screen.click(tile, tile.width() - 10, 10, hold_ms=HOLD_MS)
    assert _gestures(screen)[2:] == [("p0", "hold")]
    assert 0.8 <= screen.sent[-1].seconds < 10


def test_a_drag_is_no_gesture(screen: Screen) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    tile = screen.window.find("card:p0")
    start = screen.point(tile, tile.width() - 10, 10)
    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    for hold in (0, HOLD_MS):
        QTest.mousePress(screen.window.root, left, none, start)
        QTest.qWait(hold)
        for step in range(1, 8):
            QTest.mouseMove(screen.window.root, start + QPoint(0, step * 10))
            QTest.qWait(10)
        QTest.mouseRelease(screen.window.root, left, none, start + QPoint(0, 70))
        screen.settle()
    assert _gestures(screen) == []
    screen.click(tile, tile.width() - 10, 10)  # the next press still counts
    assert _gestures(screen) == [("p0", "tap")]


def test_a_question_takes_every_touch_and_its_keys_answer(screen: Screen) -> None:
    tile = screen.window.find("card:p0")
    screen.show(Dialog(7, "confirm", "Turn off Lamp?"))
    assert screen.window.find("dialogTitle").property("text") == "Turn off Lamp?"
    screen.click(tile, tile.width() - 10, 10)
    assert screen.sent == []
    for name in ("acceptKey", "refuseKey"):
        key = screen.window.find(name)
        screen.click(key, key.width() / 2, key.height() / 2)
    assert screen.sent == [DialogAnswer(7, True), DialogAnswer(7, False)]
    screen.show(None)
    assert screen.window.find("actionDialog") is None
    screen.click(tile, tile.width() - 10, 10)
    assert _gestures(screen) == [("p0", "tap")]


def test_an_information_panel_has_rows_and_one_key(screen: Screen) -> None:
    screen.show(Dialog(1, "info", "<b>Temp</b>", "21 C", (("Battery", "90"),)))
    assert screen.window.find("dialogTitle").property("text") == "<b>Temp</b>"
    assert screen.window.find("dialogState").property("text") == "21 C"
    assert screen.window.find("acceptKey").property("visible") is False
    assert screen.window.find("refuseKey").property("label") == "Close"


def test_a_notice_blocks_nothing(screen: Screen) -> None:
    tile = screen.window.find("card:p0")
    screen.show(Dialog(1, "notice", "Too many taps"))
    assert screen.window.find("noticeText").property("text") == "Too many taps"
    screen.click(tile, tile.width() - 10, 10)
    assert _gestures(screen) == [("p0", "tap")]


def test_the_dialog_goes_with_the_main_view(screen: Screen) -> None:
    screen.show(Dialog(1, "confirm", "Turn off Lamp?"))
    screen.model.apply(_frame(Content.LOCKED))
    screen.settle()
    assert screen.window.find("actionDialog") is None


def test_a_dialog_from_another_thread_arrives_on_the_main_thread(screen: Screen) -> None:
    seen: list[int] = []
    screen.port.changed.connect(lambda: seen.append(threading.get_ident()))
    send: Callable[[], None] = lambda: screen.port.on_dialog(Dialog(1, "notice", "x"))  # noqa: E731
    worker = threading.Thread(target=send)
    worker.start()
    worker.join()
    assert seen == []
    screen.settle()
    assert seen == [threading.get_ident()]


def test_a_bad_gesture_is_not_sent(screen: Screen) -> None:
    screen.port.cardGesture("p0", "light.turn_on", 0.1)
    screen.port.cardGesture("p0", "tap", float("nan"))
    screen.port.cardGesture("p" * 600, "tap", 0.1)
    screen.port.answer(True)
    assert screen.sent == []
