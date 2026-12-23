"""The picture of a remote control: its keys as the card's `rows` place them."""

from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.cards import classify_card
from hapanel.engine.importer.model import CardNode
from hapanel.engine.present.remote import (
    GAP,
    HEAD_HEIGHT,
    MAX_KEYS,
    PITCH,
    REMOTE_REASON,
    RemoteView,
    remote_height,
    remote_layout,
    remote_view,
)
from hapanel.engine.present.views import Rect
from hapanel.engine.theme import ThemeTokens
from test_card_controls import any_card

GLYPHS = {"power": 1, "home": 2, "keyboard-backspace": 3, "netflix": 4, "gesture-swipe": 5,
          "chevron-up": 6}


def remote(rows: Any, **config: Any) -> CardNode:
    return any_card({"type": "custom:universal-remote-card", "rows": rows, **config})


def drawn(rows: Any, width: float = 536.0, state: str | None = "on", **config: Any) -> RemoteView:
    node = remote(rows, media_player_id="media_player.tv", **config)
    layout = remote_layout(node)
    assert layout is not None
    store = EntityStore()
    if state is not None:
        store._set(EntityState("media_player.tv", state, {"friendly_name": "TV"}))
    rect = Rect(0.0, 0.0, width, remote_height(layout, width))
    return remote_view(
        node, layout, rect, True, store, Registries(), ThemeTokens(), None, GLYPHS
    )


def test_the_reason_is_the_registrys_own() -> None:
    assert classify_card({"type": "custom:universal-remote-card"}).reason == REMOTE_REASON


def test_a_list_is_a_row_and_a_list_in_it_a_column() -> None:
    keys = drawn([["power", "home"], [["back", "menu"], "info"]]).keys
    at = {k.label: k for k in keys}
    assert at["Power"].y == at["Home"].y < at["Back"].y < at["Menu"].y
    assert at["Power"].x < at["Home"].x
    assert at["Back"].x == at["Menu"].x < at["Info"].x
    assert at["Back"].y < at["Info"].y < at["Menu"].y  # centred beside the column


def test_a_null_is_a_space_and_a_plain_top_entry_a_row_of_its_own() -> None:
    keys = drawn([["power", None, "home"], "back"]).keys
    assert [k.label for k in keys] == ["Power", "Home", "Back"]
    assert keys[1].x - keys[0].x == pytest.approx(2 * (536 - 24 + GAP) / 3, abs=0.02)
    assert keys[2].y == HEAD_HEIGHT + PITCH


@pytest.mark.parametrize(
    ("rows", "kinds"),
    [
        ([["volume_buttons"]], ["key"] * 3),
        ([["navigation_buttons"]], ["key"] * 5),
        ([["numpad"]], ["key"] * 9),
        ([["circlepad"]], ["pad"] + ["key"] * 5),
        ([["touchpad"]], ["pad"]),
        ([["slider"]], ["slider"]),
    ],
)
def test_the_named_groups(rows: Any, kinds: list[str]) -> None:
    view = drawn(rows)
    assert [k.kind for k in view.keys] == kinds
    assert view.keys[0].round is (rows == [["circlepad"]])


def test_volume_goes_along_a_row_and_down_a_column() -> None:
    row = drawn([["volume_buttons"]]).keys
    assert [k.label for k in row] == ["Volume down", "Volume mute", "Volume up"]
    column = drawn([[["volume_buttons"]]]).keys
    assert [k.label for k in column] == ["Volume up", "Volume mute", "Volume down"]


def test_an_own_action_gives_its_icon_or_its_label() -> None:
    view = drawn([["netflix", "movie", "power", "odd", "vol"]], custom_actions=[
        {"type": "button", "name": "netflix", "icon": "mdi:netflix"},
        {"type": "button", "name": "movie", "label": "Movie <b>night</b>"},
        {"type": "button", "name": "odd", "icon": "http://x/y.png", "label": "{{ states('a') }}"},
        {"type": "slider", "name": "vol"},
        "junk", {"icon": "mdi:netflix"},
    ])
    assert [(k.glyph, k.label) for k in view.keys[:4]] == [
        (chr(4), "Netflix"), ("", "Movie <b>night</b>"), (chr(1), "Power"), ("", "Odd"),
    ]
    assert view.keys[4].kind == "slider"


@pytest.mark.parametrize("width", [536.0, 374.0, 180.0])
def test_every_key_stays_inside_and_no_two_keys_overlap(width: float) -> None:
    view = drawn([
        ["power", "back", "home", "menu"], ["navigation_buttons", ["volume_buttons"]],
        ["a", "b", "x", "y", "n1", "n2", "n3"], ["slider"], ["touchpad"],
    ], width)
    for i, key in enumerate(view.keys):
        assert key.width > 0 and key.height > 0
        assert key.x >= 0 and key.x + key.width <= width
        assert key.y >= HEAD_HEIGHT and key.y + key.height <= view.rect.height
        for other in view.keys[i + 1 :]:
            assert (
                key.x + key.width <= other.x or other.x + other.width <= key.x
                or key.y + key.height <= other.y or other.y + other.height <= key.y
            ), (key.label, other.label)


@pytest.mark.parametrize("rows", [None, [], [[]], [[None]], "power", [[7, {"a": 1}]], {"a": 1}])
def test_without_keys_it_stays_a_plain_placeholder(rows: Any) -> None:
    assert remote_layout(remote(rows)) is None


def test_another_card_is_no_remote() -> None:
    assert remote_layout(any_card({"type": "tile", "entity": "light.a"})) is None


def test_a_huge_or_deep_config_is_cut() -> None:
    assert len(drawn([["power"] * 40] * 40).keys) == MAX_KEYS
    deep: Any = ["power"]
    for _ in range(50):
        deep = [deep]
    assert remote_layout(remote(deep)) is None


def test_the_head_says_what_it_controls_and_that_it_only_shows() -> None:
    view = drawn([["power"]])
    assert (view.name, view.note) == ("TV", "View only")
    assert view.state_text and not view.interactive
    assert drawn([["power"]], state=None).state_text == ""
