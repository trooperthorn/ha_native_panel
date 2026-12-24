"""Hash pop-ups and other views above the main view (engine/popup.py, runtime)."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from fakeha import FakeHA
from hapanel.engine.actions.session import CardAction, CardItem, DialogAnswer
from hapanel.engine.config import Config
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import Dashboard, PolicyInputs, build_model
from hapanel.engine.layer import Content
from hapanel.engine.layout import CONTROL_ROW_HEIGHT, DIAL_FACE_HEIGHT, MEDIA_FACE_HEIGHT
from hapanel.engine.popup import ClosePopup, PopupView, popup_model
from hapanel.engine.present.frame import UiFrame
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.taps import item_key
from hapanel.engine.runtime import MeasuredHeight, PopupInput, ScrollWindow, Touched, Viewport
from hapanel.engine.theme import ThemeTokens
from test_pin import HASH
from test_runtime_live import (
    CONSOLE_STATE_ENTITY,
    LIMIT,
    STILL,
    Live,
    creds,
    fake,
    rec,
    running,
)

__all__ = ["creds", "fake"]


def _go(path: str) -> dict[str, Any]:
    return {"type": "tile", "entity": "light.kitchen",
            "tap_action": {"action": "navigate", "navigation_path": path}}


RAW: dict[str, Any] = {"views": [
    {"path": "home", "type": "sections", "sections": [{"cards": [
        _go("#kitchen"), _go("/lovelace/garden-shed"),
        {"type": "tile", "entity": "light.kitchen", "tap_action": {"action": "toggle"}},
        {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#kitchen",
         "button_type": "state",
         "name": "Kitchen", "entity": "light.kitchen", "cards": [
             {"type": "tile", "entity": "light.kitchen", "tap_action": {"action": "toggle"},
              "grid_options": {"columns": 6}},
             _go("/lovelace/home"),
         ]},
    ]}]},
    {"path": "garden-shed", "type": "sections", "sections": [{"cards": [
        {"type": "tile", "entity": "light.kitchen"},
    ]}]},
]}
CARD = "views[0].sections[0].cards"


class Shown:
    def __init__(self) -> None:
        self.views: list[PopupView | None] = []
        self.frames: list[UiFrame] = []

    @property
    def now(self) -> PopupView | None:
        return self.views[-1] if self.views else None


@pytest.fixture
def shown() -> Shown:
    return Shown()


@pytest.fixture
async def live(
    fake: FakeHA, tmp_path: Path, creds: Path, shown: Shown  # noqa: F811
) -> AsyncIterator[Live]:
    fake.results["lovelace/config"] = lambda _d: RAW
    async with running(
        fake, tmp_path, creds, over={"readonly": False, "actions_off": False}, idle=600,
        on_popup=shown.views.append, on_popup_frame=shown.frames.append,
    ) as harness:
        await harness.push_snapshot()
        await harness.until(lambda: Content.FULL in harness.frames.contents())
        yield harness


async def _open(live: Live, shown: Shown, index: int = 0) -> PopupView:
    live.runtime.ui_input(CardAction(f"{CARD}[{index}]", "tap", 0.1))
    await live.until(lambda: shown.now is not None and bool(shown.frames))
    view = shown.now
    assert view is not None
    return view


def test_a_popups_header_is_a_button_and_its_cards_are_stacked() -> None:
    model = build_model(RAW, Registries(), {}, PolicyInputs(Config()))
    assert isinstance(model, Dashboard)
    made = popup_model(model.popups[0], model)
    cards = made.views[0].sections[0].cards
    assert [c.type for c in cards] == ["custom:bubble-card", "tile", "tile"]
    assert cards[0].fields["card_type"] == "button"
    assert {c.grid_options.columns for c in cards} == {"full"}


def test_a_thermostat_in_a_popup_is_as_tall_as_its_dial_and_controls() -> None:
    raw = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [
        {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#air", "cards": [
            {"type": "thermostat", "entity": "climate.hall"},
            {"type": "tile", "entity": "climate.hall"},
        ]},
    ]}]}]}
    model = build_model(raw, Registries(), {}, PolicyInputs(Config()))
    assert isinstance(model, Dashboard)
    cards = popup_model(model.popups[0], model).views[0].sections[0].cards
    assert [c.grid_options.rows for c in cards] == ["auto", None]
    store = EntityStore()
    store._set(EntityState("climate.hall", "heat", {
        "temperature": 70, "min_temp": 50, "max_temp": 90,
    }))
    shown: list[PresenterUpdate] = []
    presenter = Presenter(store, Registries(), ThemeTokens(), 500.0, shown.append)
    presenter.on_model(popup_model(model.popups[0], model), "hash")
    view = next(v for v in shown[-1].views if v.type == "climate")
    assert view.rect.height == DIAL_FACE_HEIGHT + CONTROL_ROW_HEIGHT


def test_a_player_in_a_popup_is_as_tall_as_its_face_and_controls_whatever_its_rows() -> None:
    raw = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [
        {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#den", "cards": [
            {"type": "custom:bubble-card", "card_type": "media-player", "rows": 1,
             "entity": "media_player.den"},
        ]},
    ]}]}]}
    model = build_model(raw, Registries(), {}, PolicyInputs(Config()))
    assert isinstance(model, Dashboard)
    store = EntityStore()
    store._set(EntityState("media_player.den", "on", {"volume_level": 0.4}))
    shown: list[PresenterUpdate] = []
    presenter = Presenter(store, Registries(), ThemeTokens(), 500.0, shown.append)
    presenter.on_model(popup_model(model.popups[0], model), "hash")
    view = next(v for v in shown[-1].views if v.type == "media")
    assert view.rect.height == MEDIA_FACE_HEIGHT + 2 * CONTROL_ROW_HEIGHT


@pytest.mark.parametrize("stills", [True, False])
async def test_the_art_of_a_player_is_fetched_only_while_its_popup_is_open(
    fake: FakeHA, tmp_path: Path, creds: Path, shown: Shown, stills: bool,  # noqa: F811
) -> None:
    fake.results["lovelace/config"] = lambda _d: {"views": [
        {"path": "home", "type": "sections", "sections": [{"cards": [
            _go("#den"),
            {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#den", "cards": [
                {"type": "custom:mini-media-player", "entity": "media_player.den"}]},
        ]}]},
    ]}
    fake.still_body = STILL
    path = "/api/media_player_proxy/media_player.den"
    window = ScrollWindow(0.0, 5000.0)
    async with running(
        fake, tmp_path, creds, stills=stills, over={"readonly": False, "actions_off": False},
        on_popup=shown.views.append, on_popup_frame=shown.frames.append,
    ) as live:
        await live.push_snapshot()
        sub_id = fake.of_type("subscribe_entities")[-1]["id"]
        await fake.push(sub_id, {"a": {"media_player.den": {
            **rec("playing"), "a": {"entity_picture": f"{path}?token=abc&cache=1"}}}})
        await live.until(lambda: Content.FULL in live.frames.contents())
        live.runtime.ui_input(window)
        for _ in range(3):
            await live.time.advance(1.0)
        assert fake.still_requests == []  # the pop-up is closed
        view = await _open(live, shown)
        live.runtime.ui_input(PopupInput(view.id, window))
        if not stills:
            for _ in range(3):
                await live.time.advance(1.0)
            assert fake.still_requests == []
            return
        await live.advance_until(lambda: any(f.stills for f in shown.frames))
        assert fake.still_requests == [{"path": path, "query": "", "has_auth": True}]
        (still,) = next(f for f in shown.frames if f.stills).stills
        assert still.data == STILL and still.upload
        assert any(
            dict(d.changes).get("generation") == still.generation
            for f in shown.frames for d in f.cards
        )
        fake.upgrade_status = 500  # every reconnect attempt fails
        await fake.drop()
        await live.time.advance(1.0)
        await live.until(lambda: live.frames.frames[-1].layer.reconnecting)
        assert shown.now is not None  # a short outage keeps the card
        await live.time.advance(LIMIT + 10)
        await live.until(lambda: shown.now is None)  # the connection is lost: the card goes
        assert len(fake.still_requests) == 1


async def test_a_tap_opens_the_popup_with_its_cards(live: Live, shown: Shown) -> None:
    view = await _open(live, shown)
    assert (view.title, view.kind, view.dismissable) == ("Kitchen", "popup", True)
    first = shown.frames[0]
    assert first.tree is not None and first.layer.content is Content.FULL
    assert first.tree.types == ("bubble", "tile", "tile")
    rects = [v.rect for v in first.views]
    assert len({r.x for r in rects}) == 1 and len({r.width for r in rects}) == 1


async def test_its_cards_act_and_the_covered_ones_do_not(live: Live, shown: Shown) -> None:
    view = await _open(live, shown)
    live.runtime.ui_input(CardAction(f"{CARD}[2]", "tap", 0.1))  # on the main view
    await live.heartbeat()
    assert live.fake.of_type("call_service") == []
    live.runtime.ui_input(PopupInput(view.id, CardAction(f"{CARD}[3].cards[0]", "tap", 0.1)))
    await live.fake.wait_command(lambda: bool(live.fake.of_type("call_service")))
    assert live.fake.of_type("call_service")[0]["service"] == "turn_off"


async def test_a_tap_on_an_item_uses_the_card_of_the_open_surface(
    fake: FakeHA, tmp_path: Path, creds: Path, shown: Shown  # noqa: F811
) -> None:
    under = {"entity": "light.kitchen", "name": "Under"}
    glance = {"type": "glance", "entities": [under]}
    over: dict[str, Any] = {"type": "glance", "entities": [
        {"entity": "light.kitchen", "name": "Over"},
        {"entity": "light.kitchen", "name": "Shed",
         "tap_action": {"action": "navigate", "navigation_path": "garden-shed"}},
    ]}
    raw = {"views": [
        {"path": "home", "type": "sections", "badges": ["light.kitchen"], "sections": [{"cards": [
            _go("#kitchen"), glance,
            {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#kitchen",
             "name": "Kitchen", "cards": [over]},
        ]}]},
        {"path": "garden-shed", "type": "sections", "sections": [{"cards": [glance]}]},
    ]}
    fake.results["lovelace/config"] = lambda _d: raw
    dialogs: list[Any] = []
    async with running(
        fake, tmp_path, creds, on_popup=shown.views.append, on_popup_frame=shown.frames.append,
        on_dialog=dialogs.append,
    ) as live:
        await live.push_snapshot()
        await live.until(lambda: Content.FULL in live.frames.contents())
        live.runtime.ui_input(CardItem(f"{CARD}[1]", 0, item_key(under)))
        await live.until(lambda: bool(dialogs))
        assert dialogs[-1].kind == "info"
        live.runtime.ui_input(DialogAnswer(dialogs[-1].id, False))
        view = await _open(live, shown)
        first = shown.frames[0].views
        (path,) = (v.path for v in first if v.type == "glance")
        count = len(dialogs)
        first_key = item_key(over["entities"][0])
        live.runtime.ui_input(CardItem(f"{CARD}[1]", 0, item_key(under)))  # the covered card
        live.runtime.ui_input(PopupInput(view.id + 1, CardItem(path, 0, first_key)))
        live.runtime.ui_input(PopupInput(view.id, CardItem(f"{CARD}[1]", 0, item_key(under))))
        await live.heartbeat()
        assert len(dialogs) == count
        live.runtime.ui_input(PopupInput(view.id, CardItem(path, 0, first_key)))
        await live.until(lambda: len(dialogs) > count)
        assert dialogs[-1].kind == "info"
        live.runtime.ui_input(DialogAnswer(dialogs[-1].id, False))
        await live.until(lambda: dialogs[-1] is None)
        live.runtime.ui_input(PopupInput(view.id, CardItem(path, 1, item_key(over["entities"][1]))))
        await live.until(lambda: shown.now is not None and shown.now.title == "Garden shed")
        assert fake.of_type("call_service") == []


async def test_a_state_change_reaches_it_and_a_size_moves_its_cards(
    live: Live, shown: Shown
) -> None:
    view = await _open(live, shown)
    sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
    await live.fake.push(sub_id, {"c": {"light.kitchen": {"+": {"s": "off", "lc": 2.0}}}})
    await live.until(lambda: any(
        dict(d.changes).get("state_text") == "Off" for f in shown.frames for d in f.cards
    ))
    live.runtime.ui_input(PopupInput(view.id, Viewport(400.0, 600.0)))
    await live.until(lambda: any("rect" in dict(d.changes) for f in shown.frames for d in f.cards))
    count = len(shown.frames)
    live.runtime.ui_input(PopupInput(view.id + 1, Viewport(300.0, 600.0)))
    live.runtime.ui_input(PopupInput(view.id, MeasuredHeight("nowhere", 10.0, 10.0)))
    await live.heartbeat()
    assert len(shown.frames) == count


async def test_the_close_key_closes_only_its_own_surface(live: Live, shown: Shown) -> None:
    view = await _open(live, shown)
    live.runtime.ui_input(ClosePopup(view.id + 1))
    await live.heartbeat()
    assert shown.now == view
    live.runtime.ui_input(ClosePopup(view.id))
    await live.until(lambda: shown.now is None)


async def test_another_view_fills_the_screen_and_home_closes(live: Live, shown: Shown) -> None:
    view = await _open(live, shown, 1)
    assert (view.title, view.kind) == ("Garden shed", "view")
    live.runtime.ui_input(ClosePopup(view.id))
    await live.until(lambda: shown.now is None)
    view = await _open(live, shown)
    live.runtime.ui_input(PopupInput(view.id, CardAction(f"{CARD}[3].cards[1]", "tap", 0.1)))
    await live.until(lambda: shown.now is None)


async def test_a_lock_and_a_dark_panel_close_it(live: Live, shown: Shown) -> None:
    await _open(live, shown)
    await live.time.advance(600)
    await live.until(lambda: shown.now is None)
    live.runtime.ui_input(Touched())
    await _open(live, shown)
    sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
    await live.fake.push(sub_id, {"a": {CONSOLE_STATE_ENTITY: rec("away_locked")}})
    await live.until(lambda: shown.now is None)
    live.runtime.ui_input(CardAction(f"{CARD}[0]", "tap", 0.1))
    await live.heartbeat()
    assert shown.now is None


async def test_a_reconnect_with_the_same_dashboard_keeps_it_open(
    live: Live, shown: Shown
) -> None:
    view = await _open(live, shown)
    await live.fake.drop()
    await live.advance_until(lambda: len(live.fake.of_type("subscribe_entities")) > 1)
    await live.push_snapshot()
    await live.until(lambda: live.frames.items[-1][0].layer.conn_state == "connected")
    assert shown.now == view


@pytest.mark.parametrize(("header", "kept"), [
    ({"entity": "light.a", "button_type": "state"}, True),
    ({"entity": "light.a", "sub_button": [{"icon": "mdi:home"}]}, True),
    ({"entity": "light.a", "button_type": "slider"}, True),
    ({"entity": "light.a", "sub_button": {"main": [], "bottom": []}}, False),
    ({"entity": "light.a"}, False),
    ({"name": "Kitchen"}, False),
])
def test_the_name_of_a_popup_stands_in_its_title_bar_only(
    header: dict[str, Any], kept: bool
) -> None:
    raw = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [
        {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#a", **header, "cards": [
            {"type": "tile", "entity": "light.a"},
        ]},
    ]}]}]}
    model = build_model(raw, Registries(), {}, PolicyInputs(Config()))
    assert isinstance(model, Dashboard)
    cards = popup_model(model.popups[0], model).views[0].sections[0].cards
    assert [c.type for c in cards] == ["custom:bubble-card"] * kept + ["tile"]
    assert not kept or cards[0].fields["show_name"] is False


@pytest.mark.parametrize("installed", [True, False])
async def test_a_lock_tile_asks_for_the_pin_only_when_one_is_installed(
    fake: FakeHA, tmp_path: Path, creds: Path, shown: Shown, installed: bool  # noqa: F811
) -> None:
    """The pair comes from the lock tile inside the pop-up; the tapped tile only navigates."""
    raw = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [
        {"type": "tile", "entity": "lock.front",
         "tap_action": {"action": "navigate", "navigation_path": "#security"}},
        {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#security",
         "name": "Security", "cards": [
             {"type": "tile", "entity": "lock.front", "features": [{"type": "lock-commands"}]},
         ]},
    ]}]}]}
    fake.results["lovelace/config"] = lambda _d: raw
    if installed:
        (creds / "hapanel-pin").write_text(HASH + "\n", encoding="ascii")
    dialogs: list[Any] = []
    async with running(
        fake, tmp_path, creds, over={"readonly": False, "actions_off": False},
        on_popup=shown.views.append, on_popup_frame=shown.frames.append,
        on_dialog=dialogs.append,
    ) as live:
        await fake.wait_command(lambda: bool(fake.of_type("subscribe_entities")))
        await fake.push(fake.of_type("subscribe_entities")[-1]["id"], {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"),
            "lock.front": rec("locked", friendly_name="Front Entry"),
        }})
        await live.until(lambda: Content.FULL in live.frames.contents())
        live.runtime.ui_input(CardAction(f"{CARD}[0]", "tap", 0.1))
        if installed:
            await live.until(lambda: bool(dialogs))
            assert (dialogs[-1].kind, dialogs[-1].title, dialogs[-1].state) == (
                "pin", "Unlock Front Entry?", "Panel PIN"
            )
            assert shown.views == []
        else:
            await live.until(lambda: shown.now is not None)
            assert shown.now is not None and shown.now.title == "Security"
            assert dialogs == []
        assert fake.of_type("call_service") == []
