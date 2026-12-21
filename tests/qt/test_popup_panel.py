"""The surface above the main view (PopupPort, PopupPanel.qml)."""

from collections.abc import Iterator
from typing import Any

import pytest
from test_main_view import _tile_view
from test_touch import Screen
from test_view_root import _tree_frame

from hapanel.engine.actions.session import CardAction
from hapanel.engine.popup import ClosePopup, PopupView
from hapanel.engine.runtime import PopupInput, Viewport


class PopupScreen(Screen):
    def open(self, view: PopupView | None) -> None:
        port: Any = self.window.context["popupPort"]
        port.set_send(self.sent.append)
        port.on_popup(view)
        if view is not None:
            port.on_frame(_tree_frame(_tile_view()))
        self.settle()

    def inner(self, name: str) -> Any:
        """The item `name` inside the pop-up (the main view has cards of the same names)."""
        stack = [self.window.find("popupPanel")]
        while stack:
            item = stack.pop()
            if item.objectName() == name:
                return item
            stack.extend(item.childItems())
        raise AssertionError(name)


@pytest.fixture
def screen() -> Iterator[PopupScreen]:
    made = PopupScreen()
    yield made
    assert made.window.messages == []
    made.view_root.clear()
    made.window.close()


def test_a_popup_draws_its_cards_and_takes_the_touches(screen: PopupScreen) -> None:
    screen.open(PopupView(4, "Kitchen <b>x</b>"))
    assert screen.window.find("popupTitle").property("text") == "Kitchen <b>x</b>"
    sizes = [m for m in screen.sent if isinstance(m, PopupInput)]
    assert sizes and all(m.id == 4 for m in sizes)
    assert any(isinstance(m.message, Viewport) for m in sizes)
    screen.sent.clear()
    card = screen.inner("card:p0")
    screen.click(card, card.width() - 10, 10)
    taps = [m for m in screen.sent if isinstance(m, PopupInput)]
    assert [(m.id, m.message.path) for m in taps if isinstance(m.message, CardAction)] == [
        (4, "p0")
    ]
    assert not any(isinstance(m, CardAction) for m in screen.sent)


def test_the_close_key_and_a_tap_outside_close_it(screen: PopupScreen) -> None:
    screen.open(PopupView(4, "Kitchen"))
    screen.sent.clear()
    key = screen.window.find("popupClose")
    screen.click(key, key.width() / 2, key.height() / 2)
    assert screen.sent == [ClosePopup(4)]
    scrim = screen.window.find("popupScrim")
    screen.click(scrim, 3, 3)
    assert screen.sent == [ClosePopup(4), ClosePopup(4)]
    title = screen.window.find("popupTitle")
    screen.click(title, 5, 5)
    assert len(screen.sent) == 2
    screen.open(None)
    assert screen.window.find("popupPanel") is None


def test_one_that_may_not_be_dismissed_has_no_way_out(screen: PopupScreen) -> None:
    screen.open(PopupView(5, "Alert", dismissable=False))
    screen.sent.clear()
    assert not screen.window.find("popupClose").isVisible()
    screen.click(screen.window.find("popupScrim"), 3, 3)
    assert screen.sent == []


def test_a_view_fills_the_screen(screen: PopupScreen) -> None:
    screen.open(PopupView(6, "Garden", "view"))
    box = screen.window.find("popupBox")
    assert (box.width(), box.height()) == (
        screen.window.root.width(), screen.window.root.height()
    )
