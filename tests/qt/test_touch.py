"""Touch to gesture, and the action dialog (ActionPort, PressArea.qml, ActionDialog.qml)."""

import dataclasses
import threading
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from test_layer_screens import Loaded, _frame
from test_main_view import (
    _badge,
    _badges_view,
    _entities_view,
    _glance_view,
    _heading_view,
    _picture_glance_view,
    _row,
    _tile_view,
)
from test_view_root import _tree_frame

from hapanel.engine.actions.session import (
    AlarmCode,
    CardAction,
    CardControl,
    CardItem,
    Dialog,
    DialogAnswer,
    DialogControl,
    EndOverride,
)
from hapanel.engine.layer import Content

HOLD_MS = 1100  # over the style hints' 800 ms


class Screen:
    """Main.qml in FULL with two tiles, driven by synthetic mouse events."""

    def __init__(self, keypad: bool = False) -> None:
        from hapanel.ui.actions import ActionPort
        from hapanel.ui.layer_model import LayerModel
        from hapanel.ui.power import TouchGate
        from hapanel.ui.view_root import ViewRoot
        from hapanel.ui.viewport import ViewportReporter

        self.sent: list[Any] = []
        self.port = ActionPort(keypad)
        self.port.set_send(self.sent.append)
        self.now = 0.0
        self.gate = TouchGate(lambda: self.now)
        self.view_root = ViewRoot()
        self.model = LayerModel()
        self.reporter = ViewportReporter(lambda _m: None)
        self.window = Loaded("Main.qml", self.model, {
            "viewRoot": self.view_root, "viewportReporter": self.reporter,
            "actionPort": self.port, "power": self.gate,
        })
        self.window.root.installEventFilter(self.gate)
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
    screen.port.cardItem("p0", -1, "Lamp")
    screen.port.cardItem("p" * 600, 0, "Lamp")
    assert screen.sent == []


def _keys(screen: Screen, *labels: str) -> None:
    for label in labels:
        # A Repeater delegate has a visual parent only, so findChild does not reach it.
        stack = [screen.window.find("keypad")]
        while stack[-1].objectName() != "key" + label:
            stack.extend(stack.pop().childItems())
        key = stack[-1]
        screen.click(key, key.width() / 2, key.height() / 2)


def test_the_pin_keypad_shows_dots_and_hands_the_digits_on_once(screen: Screen) -> None:
    screen.show(Dialog(3, "pin", "Close Garage?", "Panel PIN"))
    assert screen.window.find("dialogState").property("text") == "Panel PIN"
    keypad = screen.window.find("keypad")
    _keys(screen, "1", "2", "3", "OK")
    assert screen.sent == [] and keypad.property("digits") == "123"  # too short to send
    _keys(screen, "Clear", "2", "4", "6", "8", "OK")
    assert screen.sent == [DialogAnswer(3, True, "2468")]
    assert keypad.property("digits") == ""


def test_the_locked_screen_has_a_keypad_only_when_configured() -> None:
    for wanted in (False, True):
        made = Screen(keypad=wanted)
        made.model.apply(_frame(Content.LOCKED))
        made.settle()
        assert (made.window.find("keypad") is not None) is wanted
        if wanted:
            _keys(made, "1", "3", "5", "7", "OK")
            assert made.sent == [AlarmCode("1357")]
            made.show(Dialog(1, "notice", "Code sent"))
            assert made.window.find("noticeLine").property("text") == "Code sent"
        assert made.window.messages == []
        made.view_root.clear()
        made.window.close()


def test_the_override_bar_is_there_only_in_owner_override(screen: Screen) -> None:
    assert screen.window.find("overrideBar") is None
    screen.model.apply(_frame(Content.FULL, console="owner_override"))
    screen.settle()
    key = screen.window.find("endOverrideKey")
    screen.click(key, key.width() / 2, key.height() / 2)
    assert screen.sent == [EndOverride()]
    assert screen.window.find("mainView").mapToScene(screen.point(key, 0, 0)).y() >= 72


def test_a_dark_panel_draws_nothing_and_swallows_the_waking_touch(screen: Screen) -> None:
    from hapanel.engine.runtime import Touched

    told: list[Any] = []
    gate = screen.gate
    gate.set_send(told.append)
    tile = screen.window.find("card:p0")
    shown = screen.window.find("screen")
    screen.click(tile, tile.width() - 10, 10)
    screen.click(tile, tile.width() - 10, 10)
    assert told == [Touched()] and len(_gestures(screen)) == 2  # told once a second at most
    gate.on_power(False)
    screen.settle()
    assert shown.property("opacity") == 0
    screen.click(tile, tile.width() - 10, 10)
    assert len(told) == 2 and len(_gestures(screen)) == 2
    gate.on_power(True)
    screen.settle()
    assert shown.property("opacity") == 1
    screen.click(tile, tile.width() - 10, 10)
    assert len(_gestures(screen)) == 3


def test_a_wake_during_the_contact_still_swallows_all_of_it(screen: Screen) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    gate = screen.gate
    gate.on_power(False)
    screen.settle()
    tile = screen.window.find("card:p0")
    where = screen.point(tile, tile.width() - 10, 10)
    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    QTest.mousePress(screen.window.root, left, none, where)
    gate.on_power(True)
    screen.settle()
    QTest.mouseRelease(screen.window.root, left, none, where)
    screen.settle()
    assert _gestures(screen) == []
    screen.click(tile, tile.width() - 10, 10)
    assert _gestures(screen) == [("p0", "tap")]


def _with_controls(screen: Screen, height: float) -> Any:
    from hapanel.engine.present.controls import ControlView
    from hapanel.engine.present.views import Rect

    view = _tile_view()
    controls = (
        ControlView("button", "Open", 0, 0, 2), ControlView("button", "Close", 0, 1, 2),
        ControlView("slider", "Position", 1, value=40, low=0, high=100, step=1, text="40%"),
    )
    rect = Rect(view.rect.x, view.rect.y, 400.0, height)
    screen.view_root.apply(_tree_frame(dataclasses.replace(view, rect=rect, controls=controls)))
    screen.settle()
    return screen.window.find("card:p0")


def _control(tile: Any, index: int) -> Any:
    stack = [tile]
    while stack:
        item = stack.pop()
        if item.objectName() == f"control{index}":
            return item
        stack.extend(item.childItems())
    raise AssertionError(index)


def test_a_tiles_controls_report_themselves_and_not_a_tap(screen: Screen) -> None:
    tile = _with_controls(screen, 184.0)
    key = _control(tile, 1)
    screen.click(key, key.width() / 2, key.height() / 2)
    assert screen.sent == [CardControl("p0", 1, "Close", 0.0)]
    slider = _control(tile, 2)
    screen.click(slider, slider.width() * 0.75, slider.height() / 2)
    (moved,) = screen.sent[1:]
    assert (moved.path, moved.index, moved.label) == ("p0", 2, "Position")
    assert 65 <= moved.value <= 85
    assert _gestures(screen) == []


def test_rows_that_do_not_fit_are_not_drawn(screen: Screen) -> None:
    tile = _with_controls(screen, 120.0)
    assert _control(tile, 0).isVisible()
    assert not _control(tile, 2).isVisible()


def test_the_information_panel_drives_the_same_controls(screen: Screen) -> None:
    from hapanel.engine.present.controls import ControlView

    details = tuple((f"Name {n}", "v") for n in range(12))
    screen.show(Dialog(
        9, "info", "Shade", "Open", details, (ControlView("button", "Close"),), "p0"
    ))
    key = _control(screen.window.find("controlsLoader"), 0)
    screen.click(key, key.width() / 2, key.height() / 2)
    close = screen.window.find("refuseKey")
    screen.click(close, close.width() / 2, close.height() / 2)
    assert screen.sent == [DialogControl(9, 0, "Close", 0.0), DialogAnswer(9, False)]


def _named(root: Any, name: str) -> list[Any]:
    """Every shown item called `name`; a Repeater delegate has a visual parent only."""
    stack, found = [root], []
    while stack:
        item = stack.pop()
        if item.objectName() == name and item.isVisible():
            found.append(item)
        stack.extend(reversed(item.childItems()))
    return found


def _touched(items: tuple[Any, ...], *indices: int) -> tuple[Any, ...]:
    return tuple(
        dataclasses.replace(item, index=index, key=f"Item {index}")
        for item, index in zip(items, indices, strict=True)
    )


def _draw(screen: Screen, view: Any) -> Any:
    screen.view_root.apply(_tree_frame(view))
    screen.settle()
    return screen.window.find(f"card:{view.path}")


@pytest.mark.parametrize("name", ["badges", "heading", "glance", "picture_glance", "entities"])
def test_a_tap_on_an_item_reports_that_item_and_nothing_else(screen: Screen, name: str) -> None:
    glyph = chr(0xF050F)
    three = tuple(_badge(f"S{n}", glyph) for n in range(3))
    view, drawn = {
        "badges": (_badges_view(three), "itemBadge"),
        "heading": (_heading_view(three, "Now"), "itemBadge"),
        "glance": (_glance_view(count=3), ""),
        "picture_glance": (_picture_glance_view(), ""),
        "entities": (_entities_view(tuple(_row("entity", f"R{n}", "1") for n in range(3))), ""),
    }[name]
    prefix = {"glance": "glanceCell", "picture_glance": "entityItem", "entities": "entitiesRow"}
    # The first item is hidden in the config, the second drawn one takes no touch.
    made = _draw(screen, dataclasses.replace(view, items=_touched(view.items, 1, -1, 5)))
    places = _named(made, drawn) if drawn else [
        _named(made, f"{prefix[name]}{n}")[0] for n in range(3)
    ]
    assert len(places) == 3 and len(_named(made, "pressOverlay")) == 2
    for place in places:
        screen.click(place, place.width() / 2, place.height() / 2)
    assert screen.sent == [
        CardItem(view.path, 1, "Item 1"), CardItem(view.path, 5, "Item 5"),
    ]


def test_a_press_shows_on_its_item_only_and_a_flick_picks_nothing(screen: Screen) -> None:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    view = _glance_view(count=2)
    made = _draw(screen, dataclasses.replace(
        view, rect=dataclasses.replace(view.rect, height=2000.0),
        items=_touched(view.items, 0, 1),
    ))
    first, second = _named(made, "pressOverlay")
    start = screen.point(first, 20, 60)
    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    QTest.mousePress(screen.window.root, left, none, start)
    screen.settle()
    assert first.property("opacity") > 0 and second.property("opacity") == 0
    for step in range(1, 11):
        QTest.mouseMove(screen.window.root, start - QPoint(0, step * 5))
        QTest.qWait(10)
    assert screen.window.find("mainFlick").property("contentY") > 0
    QTest.mouseRelease(screen.window.root, left, none, start - QPoint(0, 50))
    screen.settle()
    assert screen.sent == [] and first.property("opacity") == 0


@pytest.mark.parametrize("name", ["badges", "heading", "glance", "picture_glance", "entities"])
def test_a_new_value_keeps_a_press_and_another_item_ends_it(screen: Screen, name: str) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    two = tuple(_badge(f"S{n}", chr(0xF050F)) for n in range(2))
    view = {
        "badges": _badges_view(two),
        "heading": _heading_view(two, "Now"),
        "glance": _glance_view(count=2),
        "picture_glance": _picture_glance_view(count=2),
        "entities": _entities_view(tuple(_row("entity", f"R{n}", "1") for n in range(2))),
    }[name]
    first, second = _touched(view.items, 0, 1)
    made = _draw(screen, dataclasses.replace(view, items=(first, second)))
    proxy = screen.view_root.proxies[view.path]
    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier

    def press_and_change(items: tuple[Any, ...]) -> None:
        place = _named(made, "pressOverlay")[1]
        where = screen.point(place, place.width() / 2, place.height() / 2)
        QTest.mousePress(screen.window.root, left, none, where)
        proxy.apply([("items", items)])
        screen.settle()
        QTest.mouseRelease(screen.window.root, left, none, where)
        screen.settle()

    # A value of the same width, so no item moves away from the finger.
    press_and_change((dataclasses.replace(first, state_color="#123456"), second))
    assert screen.sent == [CardItem(view.path, 1, "Item 1")]
    screen.sent.clear()
    press_and_change((first, dataclasses.replace(second, key="Another")))
    assert screen.sent == []


def test_a_rows_control_that_became_another_one_is_not_used(screen: Screen) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    from hapanel.engine.present.controls import ControlView

    def rows(label: str, index: int, state: str) -> tuple[Any, ...]:
        control = ControlView("button", label, index=index)
        return _touched(
            (dataclasses.replace(_row("entity", "Door", state), controls=(control,)),), 0
        )

    made = _draw(screen, _entities_view(rows("Lock", 0, "unlocked")))
    proxy = screen.view_root.proxies["e0"]
    left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    for change, sent in (
        (rows("Lock", 0, "unlocking"), [CardControl("e0", 0, "Lock", 0.0)]),
        (rows("Unlock", 1, "locked"), []),
    ):
        key = _control(_named(made, "entitiesRow0")[0], 0)
        where = screen.point(key, key.width() / 2, key.height() / 2)
        QTest.mousePress(screen.window.root, left, none, where)
        proxy.apply([("items", change)])
        screen.settle()
        QTest.mouseRelease(screen.window.root, left, none, where)
        screen.settle()
        assert screen.sent == sent
        screen.sent.clear()


def test_a_rows_controls_keep_their_own_touch(screen: Screen) -> None:
    from hapanel.engine.present.controls import ControlView

    switch = ControlView("button", "Toggle", index=2)
    rows = _touched((
        dataclasses.replace(_row("toggle", "Plug", active=True), controls=(switch,)),
        dataclasses.replace(
            _row("entity", "Shade", "Open"), controls=(ControlView("button", "Open", index=3),)
        ),
    ), 0, 1)
    made = _draw(screen, _entities_view(rows))
    toggle, shade = (_named(made, f"entitiesRow{n}")[0] for n in (0, 1))
    screen.click(toggle, toggle.width() - 20, toggle.height() / 2)
    key = _control(shade, 0)
    screen.click(key, key.width() / 2, key.height() / 2)
    assert screen.sent == [
        CardControl("e0", 2, "Toggle", 0.0), CardControl("e0", 3, "Open", 0.0),
    ]
    screen.sent.clear()
    screen.click(toggle, 60, 5)
    screen.click(shade, 60, 5)
    assert screen.sent == [CardItem("e0", 0, "Item 0"), CardItem("e0", 1, "Item 1")]


def test_wrapped_heading_badges_are_touched_where_they_are_shown(screen: Screen) -> None:
    from hapanel.engine.present.views import Rect

    many = tuple(_badge(f"Sensor {n} open", chr(0xF050F)) for n in range(7))
    view = _heading_view(_touched(many, *range(7)), "Room")
    made = _draw(screen, dataclasses.replace(view, rect=Rect(0.0, 0.0, 400.0, 160.0)))
    assert made.property("wraps") is True
    lines = _named(made, "lineBadge")
    assert len(lines) == 7 and len(_named(made, "pressOverlay")) == 7
    for badge in lines:
        screen.click(badge, badge.width() / 2, badge.height() / 2)
    assert screen.sent == [CardItem("h0", n, f"Item {n}") for n in range(7)]
    screen.sent.clear()
    screen.click(made, 390, 10)  # on the transparent row, right of the text
    assert screen.sent == []
