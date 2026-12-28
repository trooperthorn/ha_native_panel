"""A navigate to the home view opens the house, and a tap on a room there opens the room
(runtime).

Invented names only.
"""

import asyncio
import copy
import json
import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from fakeha import FakeHA
from hapanel.engine.actions.session import NO_SUCH_PAGE, CardAction, CardItem
from hapanel.engine.config import Config
from hapanel.engine.fake import PLAN_FILE, PLAN_MAX_BYTES, ScenarioError, read_scenario
from hapanel.engine.ha.plan import (
    MAX_RECTS,
    PLAN_COMMAND,
    PLAN_KEY,
    SHARED_COMMAND,
    parse_plan,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.ha.subscriptions import subscription_ids
from hapanel.engine.importer.cards import HOME_CARD
from hapanel.engine.layer import Content
from hapanel.engine.layout import HOME_ASPECT
from hapanel.engine.popup import ClosePopup
from hapanel.engine.present.home import (
    HOME_FOCUS_METRES,
    HOME_NO_PLAN,
    HOME_NO_ROOM,
    HOME_PITCH,
    HOME_UNREAD,
    HOME_YAW,
    MAX_BOXES,
    project,
)
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.taps import item_taps
from hapanel.engine.present.views import HOME_MAX_SCALE, HOME_TYPE, HeadingView, HomeView
from hapanel.engine.runtime import (
    HOME_FOCUS,
    HOME_KEY,
    HOME_SECONDS,
    HOME_TITLE,
    PUSHED,
    ROOM_KEY,
    PanelRuntime,
    PopupInput,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import
from test_runtime_fake import WAIT, ManualClock, Recorder, _runtime, clock, made
from test_runtime_live import CONSOLE_STATE_ENTITY, Live, creds, fake, rec, running

__all__ = ["clock", "creds", "fake", "made"]

SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "home-synthetic"
PLAN: dict[str, Any] = json.loads((SCENARIO / PLAN_FILE).read_text(encoding="utf-8"))
TILE = "views[0].sections[0].cards[0]"  # the dashboard's tile, and the home card of the surface
HOME_TAP = {"action": "navigate", "navigation_path": "/homescape"}
RAW: dict[str, Any] = {"views": [{"path": "overview", "type": "sections", "sections": [
    {"cards": [{"type": "tile", "entity": "light.hall", "tap_action": HOME_TAP}]},
]}]}
ROOM_PATH = "/bca141a7_homescape_fork?room=fx_alpha"
ROOM_TAP = {"action": "navigate", "navigation_path": ROOM_PATH}


def room_raw(path: str = ROOM_PATH) -> dict[str, Any]:
    """A dashboard whose only link is a room link."""
    tap = {"action": "navigate", "navigation_path": path}
    return {"views": [{"path": "overview", "type": "sections", "sections": [
        {"cards": [{"type": "tile", "entity": "light.hall", "tap_action": tap}]},
    ]}]}


PLAIN: dict[str, Any] = {"views": [{"path": "overview", "type": "sections", "sections": [
    {"cards": [{"type": "tile", "entity": "light.hall"}]},
]}]}
ENTITIES: list[dict[str, Any]] = [
    {"entity_id": "light.fx_alpha", "area_id": "fx_alpha"},
    {"entity_id": "light.fx_beta", "area_id": "fx_beta"},
]
AREAS: list[dict[str, Any]] = [
    {"area_id": "fx_alpha", "name": "Alpha", "temperature_entity_id": "sensor.fx_alpha_heat"},
    {"area_id": "fx_beta", "name": "Beta"},
    {"area_id": "fx_gamma", "name": "Gamma"},  # no room of the plan
]
ROOM_IDS = ("light.fx_alpha", "light.fx_beta", "sensor.fx_alpha_heat")
STATES = {
    CONSOLE_STATE_ENTITY: rec("normal"),
    "light.hall": rec("on", friendly_name="Hall"),
    "light.fx_alpha": rec("on", friendly_name="Light alpha"),
    "media_player.fx_tv": rec("off", friendly_name="Screen beta"),
}


class Seen:
    def __init__(self) -> None:
        self.surfaces: list[Any] = []
        self.frames: list[Any] = []
        self.dialogs: list[Any] = []

    def card(self) -> HomeView:
        (card,) = next(f.views for f in reversed(self.frames) if f.views)
        assert isinstance(card, HomeView)
        return card


def subscribed(fake: FakeHA) -> list[str]:  # noqa: F811
    ids: list[str] = fake.of_type("subscribe_entities")[-1]["entity_ids"]
    return ids


@asynccontextmanager
async def panel(
    fake: FakeHA, tmp_path: Path, creds: Path, seen: Seen, *,  # noqa: F811
    raw: dict[str, Any] = RAW, plan: Any = PLAN, shared: Any = None,
    reads: bool | None = None, areas: bool = True, **knobs: Any,
) -> AsyncIterator[Live]:
    """A full panel. With a plan and the link it has read the plan and subscribed to the
    entities of the plan's areas; `reads` says that `raw` has such a link."""
    fake.results["lovelace/config"] = lambda _d: raw
    fake.results["config/entity_registry/list"] = lambda _d: ENTITIES
    fake.results["config/area_registry/list"] = lambda _d: AREAS
    fake.results[PLAN_COMMAND] = lambda _d: {"value": plan}
    fake.results[SHARED_COMMAND] = lambda _d: {"value": shared}
    async with running(
        fake, tmp_path, creds, on_popup=seen.surfaces.append,
        on_popup_frame=seen.frames.append, on_dialog=seen.dialogs.append, **knobs,
    ) as live:
        await fake.wait_command(lambda: bool(fake.of_type("subscribe_entities")))
        if raw is RAW if reads is None else reads:
            await fake.wait_command(lambda: bool(fake.of_type(PLAN_COMMAND)))
            if areas and (plan is not None or shared is not None):
                await live.advance_until(lambda: "light.fx_beta" in subscribed(fake))
        await fake.push(fake.of_type("subscribe_entities")[-1]["id"], {"a": STATES})
        await live.until(lambda: Content.FULL in live.frames.contents())
        yield live


async def _open(live: Live, seen: Seen) -> HomeView:
    """Tap the dashboard's tile and wait for the home card."""
    shown, drawn = len(seen.surfaces), len(seen.frames)
    live.runtime.ui_input(CardAction(TILE, "tap", 0.1))
    await live.until(lambda: len(seen.surfaces) > shown and seen.surfaces[-1] is not None)
    await live.until(lambda: any(f.views for f in seen.frames[drawn:]))
    return seen.card()


def _item(live: Live, index: int, key: str) -> None:
    popup = live.runtime._popup
    assert popup.view is not None
    live.runtime.ui_input(PopupInput(popup.view.id, CardItem(TILE, index, key)))


async def test_navigate_opens_the_home_surface(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        sent = fake.of_type(PLAN_COMMAND)
        assert [(c["type"], c["key"]) for c in sent] == [(PLAN_COMMAND, PLAN_KEY)]
        card = await _open(live, seen)
        popup, view = live.runtime._popup, seen.surfaces[-1]
        assert (view.title, view.kind, view.dismissable) == (HOME_TITLE, "view", True)
        assert (popup.key, popup.then, seen.dialogs) == (HOME_KEY, None, [])
        assert popup.model is not None
        (node,) = list(popup.model.live_nodes())
        assert (node.type, node.fields["note"]) == (HOME_CARD, "")
        assert card.type == HOME_TYPE and not card.interactive and card.note == ""
        assert (card.home_yaw, card.home_pitch) == (HOME_YAW, HOME_PITCH)
        assert len(card.home_boxes) == len(node.fields["boxes"]) > 3
        assert card.rect.height == round(card.rect.width * HOME_ASPECT)
        assert 0 < card.home_scale <= HOME_MAX_SCALE
        for box in card.home_boxes:  # every corner of every box is on the card
            for i in (-1, 1):
                for j in (-1, 1):
                    for k in (-1, 1):
                        x, y = project(
                            box.x + i * box.sx / 2, box.y + j * box.sy / 2,
                            box.z + k * box.sz / 2, card.home_scale, card.home_x, card.home_z,
                        )
                        assert abs(x) <= card.rect.width / 2
                        assert abs(y) <= card.rect.height / 2
        assert [(r.x, r.z, r.w, r.d) for r in card.home_rooms] == [
            (0, 0, 4, 3), (4, 0, 3, 3), (0, 3, 7, 2),
        ]
        await live.time.advance(HOME_SECONDS + 1)
        await live.until(lambda: seen.surfaces[-1] is None)
        assert popup.key == ""
        assert not fake.of_type("frontend/set_user_data") and not fake.of_type("call_service")
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("hapanel"))
    for word in ("Alpha", "fx_alpha", "fx-room", "Fixture", "homescape"):
        assert word not in text


async def test_no_plan_shows_the_note(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen, plan=None) as live:
        await live.until(lambda: live.runtime._plan_read)
        card = await _open(live, seen)
        assert (card.note, card.home_boxes, card.home_rooms) == (HOME_NO_PLAN, (), ())
        assert (card.home_scale, live.runtime._popup.key) == (0.0, HOME_KEY)
        assert len(fake.of_type("subscribe_entities")) == 1


async def test_room_tap_opens_the_room(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        card = await _open(live, seen)
        room = card.home_rooms[0]
        assert room.index == 0 and room.key
        sent = len(fake.commands)
        _item(live, room.index, room.key)
        popup = live.runtime._popup
        await live.until(lambda: popup.key == ROOM_KEY)
        assert (seen.surfaces[-1].title, seen.surfaces[-1].kind) == ("Alpha", "popup")
        assert popup.model is not None
        shown = [n.fields.get("entity") for n in popup.model.live_nodes()]
        assert shown == ["sensor.fx_alpha_heat", "light.fx_alpha"]
        assert seen.dialogs == [] and len(fake.commands) == sent


async def test_stale_key_or_unlinked_room_opens_nothing(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        card = await _open(live, seen)
        first, second, yard = card.home_rooms
        assert (first.index, second.index, yard.index) == (0, 1, -1)
        assert len({first.key, second.key, yard.key}) == 3
        surfaces = len(seen.surfaces)
        for index, key in ((0, second.key), (0, ""), (2, yard.key), (7, first.key)):
            _item(live, index, key)
            await live.heartbeat()
        assert live.runtime._popup.key == HOME_KEY
        assert len(seen.surfaces) == surfaces and seen.dialogs == []


async def test_closing_the_room_returns_home(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        popup = live.runtime._popup
        card = await _open(live, seen)
        _item(live, 1, card.home_rooms[1].key)
        await live.until(lambda: popup.key == ROOM_KEY)
        assert seen.surfaces[-1].title == "Beta"
        live.runtime.ui_input(ClosePopup(seen.surfaces[-1].id))
        await live.until(lambda: popup.key == HOME_KEY)
        assert seen.surfaces[-1].kind == "view" and popup.then is None


async def test_a_room_link_opens_the_home_view_focused_on_the_room(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    """The dashboard keeps a room link only: the plan is read, the areas of its rooms are
    subscribed, and the tap opens the house centred on the room, its floor tinted."""
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen, raw=room_raw(), reads=True) as live:
        assert [(c["type"], c["key"]) for c in fake.of_type(PLAN_COMMAND)] == [
            (PLAN_COMMAND, PLAN_KEY)
        ]
        assert set(ROOM_IDS) <= set(subscribed(fake))
        card = await _open(live, seen)
        popup, view = live.runtime._popup, seen.surfaces[-1]
        assert (view.title, view.kind, view.dismissable) == ("Alpha", "view", True)
        assert (popup.key, popup.then, seen.dialogs) == (HOME_FOCUS + "fx_alpha", None, [])
        assert popup.model is not None
        (node,) = list(popup.model.live_nodes())
        assert (node.type, node.fields["focus"]) == (HOME_CARD, "fx_alpha")
        colours = [box.color for box in card.home_boxes[:3]]
        assert colours == ["#a8c8dd", "#f4f5fb", "#c9c4ba"]  # wood tinted, tile, paving
        # The room (0, 0, 4, 3) is at the centre, and it and the metres around it are on the card.
        assert (card.home_x, card.home_z) == (2.0, 1.5)
        assert (card.home_yaw, card.home_pitch) == (HOME_YAW, HOME_PITCH)
        assert 0 < card.home_scale <= HOME_MAX_SCALE
        m = HOME_FOCUS_METRES
        corners = [
            project(x, 0.0, z, card.home_scale, card.home_x, card.home_z)
            for x in (-m, 4 + m) for z in (-m, 3 + m)
        ]
        across = max(abs(x) for x, _ in corners) / (card.rect.width / 2)
        down = max(abs(y) for _, y in corners) / (card.rect.height / 2)
        assert max(across, down) == pytest.approx(0.96) and min(across, down) <= 0.96
        assert len(card.home_rooms) == 3 and card.home_rooms[0].index == 0
        await live.time.advance(HOME_SECONDS + 1)
        await live.until(lambda: seen.surfaces[-1] is None)
        assert popup.key == ""


@pytest.mark.parametrize(
    ("actions", "key"),
    [
        ({"button_action": {"tap_action": ROOM_TAP}}, HOME_FOCUS + "fx_alpha"),
        ({"tap_action": ROOM_TAP}, "#alpha"),  # the icon's action only: the tap does nothing
    ],
)
async def test_a_bubble_button_in_a_pop_up_opens_the_shared_house_by_its_button_action(
    fake: FakeHA, tmp_path: Path, creds: Path, actions: dict[str, Any], key: str  # noqa: F811
) -> None:
    raw: dict[str, Any] = {"views": [{"path": "overview", "type": "sections", "sections": [
        {"cards": [
            {"type": "tile", "entity": "light.hall", "tap_action": {
                "action": "navigate", "navigation_path": "#alpha"}},
            {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#alpha", "cards": [
                {"type": "custom:bubble-card", "card_type": "button", "button_type": "name",
                 "name": "3D view", **actions},
            ]},
        ]},
    ]}]}
    seen = Seen()
    async with panel(
        fake, tmp_path, creds, seen, raw=raw, plan=None, shared=PLAN, reads=True,
    ) as live:
        popup = live.runtime._popup
        live.runtime.ui_input(CardAction(TILE, "tap", 0.1))
        await live.until(lambda: popup.key == "#alpha")
        assert popup.view is not None and popup.model is not None
        (button,) = list(popup.model.live_nodes())
        live.runtime.ui_input(PopupInput(popup.view.id, CardAction(button.path, "tap", 0.1)))
        await live.heartbeat()
        assert (popup.key, seen.dialogs) == (key, [])


async def test_a_room_tap_in_the_focused_view_opens_the_room_and_returns_to_the_focus(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen, raw=room_raw(), reads=True) as live:
        popup = live.runtime._popup
        card = await _open(live, seen)
        for index, title in ((0, "Alpha"), (1, "Beta")):  # the focused room's too
            _item(live, index, card.home_rooms[index].key)
            await live.until(lambda: popup.key == ROOM_KEY)
            assert (seen.surfaces[-1].title, seen.surfaces[-1].kind) == (title, "popup")
            live.runtime.ui_input(ClosePopup(seen.surfaces[-1].id))
            await live.until(lambda: popup.key == HOME_FOCUS + "fx_alpha")
            assert (seen.surfaces[-1].title, seen.surfaces[-1].kind) == ("Alpha", "view")
            assert popup.then is None
            await live.until(lambda: seen.card().home_x == 2.0)
            card = seen.card()
        assert seen.dialogs == []


@pytest.mark.parametrize(
    ("path", "plan", "refused", "title", "note"),
    [
        (ROOM_PATH, {**PLAN, "schema": 9}, False, "Alpha", HOME_NO_PLAN),  # a refused plan
        (ROOM_PATH, None, False, "Alpha", HOME_NO_PLAN),
        (ROOM_PATH, None, True, "Alpha", HOME_UNREAD),
        ("/homescape?room=fx_gamma", PLAN, False, "Gamma", HOME_NO_ROOM),
    ],
)
async def test_a_room_link_without_its_room_in_the_plan_opens_the_room_pop_up(
    fake: FakeHA, tmp_path: Path, creds: Path,  # noqa: F811
    path: str, plan: Any, refused: bool, title: str, note: str,
) -> None:
    seen = Seen()
    if refused:
        fake.reject = lambda d: ("unknown_error", "busy") if d["type"] == PLAN_COMMAND else None
    async with panel(
        fake, tmp_path, creds, seen, raw=room_raw(path), plan=plan, reads=True,
        areas=plan is PLAN,
    ) as live:
        popup = live.runtime._popup
        if not refused:
            await live.until(lambda: live.runtime._plan_read)
        assert live.runtime._plan_read is not refused
        live.runtime.ui_input(CardAction(TILE, "tap", 0.1))
        await live.until(lambda: popup.key == ROOM_KEY)
        assert (seen.surfaces[-1].title, seen.surfaces[-1].kind) == (title, "popup")
        assert popup.then is None and seen.dialogs == []
        await live.until(lambda: any(f.views for f in seen.frames))
        first = next(f.views for f in reversed(seen.frames) if f.views)[0]
        assert isinstance(first, HeadingView) and first.heading == note
        live.runtime.ui_input(ClosePopup(seen.surfaces[-1].id))
        await live.until(lambda: seen.surfaces[-1] is None)
        assert popup.key == ""


async def test_without_a_homescape_link_the_room_pop_up_gives_no_reason(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    """A pushed navigate can name a room on a dashboard without a link: no plan is read then."""
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen, raw=PLAIN) as live:
        assert live.runtime._navigate(ROOM_PATH)
        popup = live.runtime._popup
        assert popup.key == ROOM_KEY and popup.model is not None
        assert "heading" not in [n.type for n in popup.model.live_nodes()]
        assert not fake.of_type(PLAN_COMMAND)
        popup.close()


async def test_a_room_link_opens_the_shared_plan_when_the_user_has_none(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(
        fake, tmp_path, creds, seen, raw=room_raw(), plan=None, shared=PLAN, reads=True,
    ) as live:
        popup = live.runtime._popup
        live.runtime.ui_input(CardAction(TILE, "tap", 0.1))
        await live.until(lambda: popup.key == HOME_FOCUS + "fx_alpha")
        await live.until(lambda: any(f.views for f in seen.frames))
        assert seen.card().home_boxes and not seen.card().note
        # A room opened from inside the house is not a fallback: it has no note.
        assert live.runtime._navigate(ROOM_PATH) and popup.key == ROOM_KEY
        assert popup.model is not None
        assert "heading" not in [n.type for n in popup.model.live_nodes()]
        popup.close()


async def test_a_new_plan_keeps_the_focus_while_the_room_is_in_it(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    smaller, without = copy.deepcopy(PLAN), copy.deepcopy(PLAN)
    del smaller["homes"][0]["layout"]["levels"][0]["rooms"][2]
    del without["homes"][0]["layout"]["levels"][0]["rooms"][0]
    async with panel(fake, tmp_path, creds, seen, raw=room_raw(), reads=True) as live:
        runtime, popup = live.runtime, live.runtime._popup
        await _open(live, seen)

        async def arrive(value: Any) -> None:
            runtime._on_plan(parse_plan(value))

        await live.time._on_loop(arrive(smaller))
        await live.until(lambda: len(seen.card().home_rooms) == 2)
        assert (popup.key, seen.surfaces[-1].title) == (HOME_FOCUS + "fx_alpha", "Alpha")
        assert (seen.card().home_x, seen.card().home_boxes[0].color) == (2.0, "#a8c8dd")
        await live.time._on_loop(arrive(without))  # the room left the plan: the whole house
        await live.until(lambda: popup.key == HOME_KEY)
        assert (seen.surfaces[-1].title, popup.then) == (HOME_TITLE, None)
        await live.until(lambda: seen.card().home_boxes[0].color == "#f4f5fb")  # the tile
        assert seen.card().home_x > 3.0
        assert "focus" not in next(iter(popup.model.live_nodes())).fields  # type: ignore[union-attr]


@pytest.mark.parametrize("gone", [False, True])  # the focused room left the plan; no plan
async def test_closing_the_room_over_a_focus_the_plan_lost_returns_to_the_whole_house(
    fake: FakeHA, tmp_path: Path, creds: Path, gone: bool  # noqa: F811
) -> None:
    seen = Seen()
    without = copy.deepcopy(PLAN)
    del without["homes"][0]["layout"]["levels"][0]["rooms"][0]
    async with panel(fake, tmp_path, creds, seen, raw=room_raw(), reads=True) as live:
        runtime, popup = live.runtime, live.runtime._popup
        card = await _open(live, seen)
        _item(live, 1, card.home_rooms[1].key)
        await live.until(lambda: popup.key == ROOM_KEY)

        async def arrive() -> None:
            runtime._on_plan(None if gone else parse_plan(without))

        await live.time._on_loop(arrive())
        assert seen.surfaces[-1].title == "Beta"
        live.runtime.ui_input(ClosePopup(seen.surfaces[-1].id))
        await live.until(lambda: popup.key == HOME_KEY)
        assert (popup.key, seen.surfaces[-1].title, popup.then) == (HOME_KEY, HOME_TITLE, None)


async def test_a_home_link_beside_a_room_link_opens_the_whole_house(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        card = await _open(live, seen)
        (node,) = list(live.runtime._popup.model.live_nodes())  # type: ignore[union-attr]
        assert "focus" not in node.fields and card.home_boxes[0].color == "#ecdcc4"
        live.runtime._popup.close()
        assert live.runtime._navigate("/homescape?room=fx_beta") is True  # a link with a home link
        assert live.runtime._popup.key == HOME_FOCUS + "fx_beta"
        assert live.runtime._navigate("/homescape?room=") is False


async def test_until_the_plan_is_read_the_note_says_so(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    """A read that failed is not "no plan": the note says the plan is not read yet, and the
    answer of the next try corrects the open surface."""
    seen = Seen()
    fake.reject = lambda d: ("unknown_error", "busy") if d["type"] == PLAN_COMMAND else None
    async with panel(fake, tmp_path, creds, seen, plan=None) as live:
        card = await _open(live, seen)
        assert (card.note, card.home_boxes) == (HOME_UNREAD, ())
        assert HOME_UNREAD != HOME_NO_PLAN
        fake.reject = None
        await live.advance_until(lambda: seen.card().note == HOME_NO_PLAN)


async def test_a_view_named_homescape_opens_as_a_view(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    tap = {"action": "navigate", "navigation_path": "/lovelace/homescape"}
    raw = {"views": [
        {"path": "overview", "type": "sections", "sections": [
            {"cards": [{"type": "tile", "entity": "light.hall", "tap_action": tap}]},
        ]},
        {"path": "homescape", "type": "sections", "sections": [
            {"cards": [{"type": "tile", "entity": "light.fx_alpha"}]},
        ]},
    ]}
    async with panel(fake, tmp_path, creds, seen, raw=raw) as live:
        live.runtime.ui_input(CardAction(TILE, "tap", 0.1))
        await live.until(lambda: bool(seen.surfaces) and seen.surfaces[-1] is not None)
        popup = live.runtime._popup
        assert popup.key == "/lovelace/homescape" and popup.model is not None
        assert [node.type for node in popup.model.live_nodes()] == ["tile"]
        assert not fake.of_type(PLAN_COMMAND)


async def test_pushed_surface_refuses(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    over = {"readonly": False, "bridge_off": False}
    async with panel(fake, tmp_path, creds, seen, browser_id="panel", over=over) as live:
        await fake.wait_command(lambda: bool(fake.of_type("browser_mod/connect")))
        sub_id = fake.of_type("browser_mod/connect")[-1]["id"]
        content = {"type": "tile", "entity": "light.hall", "tap_action": HOME_TAP}
        await fake.push(sub_id, {"command": "popup", "content": content, "tag": "who"})
        await live.until(lambda: bool(seen.surfaces))
        popup = live.runtime._popup
        assert popup.view is not None and popup.model is not None
        (node,) = list(popup.model.live_nodes())
        live.runtime.ui_input(PopupInput(popup.view.id, CardAction(node.path, "tap", 0.1)))
        await live.until(lambda: bool(seen.dialogs) and seen.dialogs[-1] is not None)
        assert (popup.key, popup.tag) == (PUSHED, "who")
        assert (seen.dialogs[-1].kind, seen.dialogs[-1].title) == ("notice", NO_SUCH_PAGE)


async def test_new_plan_reopens_without_a_loop(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    smaller = copy.deepcopy(PLAN)
    del smaller["homes"][0]["layout"]["levels"][0]["rooms"][2]
    async with panel(fake, tmp_path, creds, seen) as live:
        runtime, popup = live.runtime, live.runtime._popup
        await _open(live, seen)
        opened = [s for s in seen.surfaces if s is not None]

        async def arrive(value: Any) -> None:
            runtime._on_plan(parse_plan(value))

        await live.time._on_loop(arrive(smaller))
        await live.until(lambda: len(seen.card().home_rooms) == 2)
        assert len([s for s in seen.surfaces if s is not None]) == len(opened) + 1
        assert (popup.key, popup.then) == (HOME_KEY, None)
        await live.time._on_loop(arrive(None))  # the plan went away while the house is shown
        await live.until(lambda: seen.card().note == HOME_NO_PLAN)
        live.runtime.ui_input(ClosePopup(seen.surfaces[-1].id))
        await live.until(lambda: seen.surfaces[-1] is None)
        assert popup.key == ""


async def test_a_plan_that_arrives_while_a_room_is_open_leaves_the_room(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        runtime, popup = live.runtime, live.runtime._popup
        card = await _open(live, seen)
        _item(live, 0, card.home_rooms[0].key)
        await live.until(lambda: popup.key == ROOM_KEY)
        surfaces = len(seen.surfaces)

        async def arrive() -> None:
            runtime._on_plan(None)

        await live.time._on_loop(arrive())
        assert popup.key == ROOM_KEY and len(seen.surfaces) == surfaces


async def test_plan_areas_are_subscribed(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen):
        first, last = (c["entity_ids"] for c in fake.of_type("subscribe_entities"))
        assert not set(ROOM_IDS) & set(first)
        assert set(ROOM_IDS) <= set(last) and set(first) <= set(last)


async def test_the_open_house_follows_the_states_and_a_device_opens_its_dialog(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    """The devices of the plan are subscribed, a new state reaches the lamp and leaves the
    house alone, and in a focused room a tap on the lamp's mark opens its information."""
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen, raw=room_raw(), reads=True) as live:
        assert "media_player.fx_tv" in subscribed(fake)
        card = await _open(live, seen)
        assert [(lamp.level, lamp.color) for lamp in card.home_lamps] == [(1.0, "#ffe8cc")]
        assert [screen.on for screen in card.home_screens] == [False]
        (mark,) = card.home_marks
        frames = len(seen.frames)
        await fake.push(fake.of_type("subscribe_entities")[-1]["id"], {"c": {
            "light.fx_alpha": {"+": {"s": "off", "lc": 2.0}},
            "media_player.fx_tv": {"+": {"s": "playing", "lc": 2.0}},
        }})

        def changes() -> dict[str, Any]:
            return dict(
                change for f in seen.frames[frames:] for d in f.cards for change in d.changes
            )

        await live.until(lambda: {"home_lamps", "home_screens"} <= changes().keys())
        assert [lamp.level for lamp in changes()["home_lamps"]] == [0.0]
        assert [screen.on for screen in changes()["home_screens"]] == [True]
        assert not {"home_boxes", "home_rooms", "home_scale"} & changes().keys()
        _item(live, mark.index, mark.key)
        await live.until(lambda: bool(seen.dialogs) and seen.dialogs[-1] is not None)
        assert seen.dialogs[-1].kind == "info"
        assert not fake.of_type("call_service")
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("hapanel"))
    assert "fx_alpha" not in text and "fx_tv" not in text


async def test_without_the_link_nothing_is_asked_and_nothing_is_added(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen, raw=PLAIN) as live:
        await live.time.advance(5.0)
        assert live.runtime._navigate("/homescape?room=fx_alpha") is True  # not gated by the plan
        live.runtime._popup.close()
        # No link, no plan asked for: the path is no page, as it was before the home view.
        assert live.runtime._navigate("/homescape") is False
        assert live.runtime._popup.key == ""
        assert not fake.of_type(PLAN_COMMAND)
        assert len(fake.of_type("subscribe_entities")) == 1
        assert not set(ROOM_IDS) & set(subscribed(fake))


async def test_gate_keeps_the_home_link(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        model = live.runtime._model
        assert model is not None
        (node,) = list(model.live_nodes())
        spec = {entry.path: entry.spec for entry in node.actions}["tap_action"]
        assert (spec.kind, spec.navigation_path, spec.reason) == ("navigate", "/homescape", "")


def test_home_areas_need_the_registries() -> None:
    registries = Registries.from_payloads(entities=ENTITIES, areas=AREAS)
    with_areas = subscription_ids(
        None, Config(), registries=registries, home_areas=("fx_alpha", "fx_gone", "fx_beta"),
    ).ids
    assert set(ROOM_IDS) <= set(with_areas)
    without = subscription_ids(None, Config(), home_areas=("fx_alpha",)).ids
    assert not set(ROOM_IDS) & set(without)


def test_the_devices_of_the_house_are_subscribed_and_a_bad_id_is_dropped() -> None:
    found = subscription_ids(None, Config(), home_entities=("light.fx_alpha", "no id"))
    assert "light.fx_alpha" in found.ids and found.notes == (
        "dropped an invalid entity id at home.entities[1]",
    )


def test_a_home_card_from_a_dashboard_is_cleaned() -> None:
    """The card type is in the schema table, so a dashboard can name it: entries without their
    numbers, colours that are none and areas that are no slug do not reach the view."""
    box = {"x": 1.0, "y": 0.0, "z": 1.0, "sx": 2.0, "sy": 0.1, "sz": 2.0, "color": "#102030"}
    room = {"id": "a", "x": 0.0, "z": 0.0, "w": 2.0, "d": 2.0}
    card = {
        "type": HOME_CARD, "note": "Some words",
        "boxes": [
            box, {"x": 1.0, "color": "#102030"}, {**box, "color": "url(x)"}, {**box, "x": 1e9},
            *[box] * MAX_BOXES,
        ],
        "rooms": [
            {**room, "area": "kitchen"}, {**room, "area": "Not A Slug"},
            {"id": "b", "x": 0.0, "area": "kitchen"}, room,
        ],
    }
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [card]}]}]}
    model, digest = _import(raw, Registries(), {})
    updates: list[PresenterUpdate] = []
    Presenter(EntityStore(), Registries(), ThemeTokens(), 500.0, updates.append).on_model(
        model, digest
    )
    (view,) = updates[-1].views
    assert isinstance(view, HomeView) and view.note == "Some words"
    assert len(view.home_boxes) == MAX_BOXES - 1
    assert [b.color for b in view.home_boxes[:3]] == ["#102030", "#f7f7fd", "#102030"]
    assert view.home_boxes[2].x == 500.0
    assert [r.index for r in view.home_rooms] == [0, -1, -1]
    whole = (view.home_scale, view.home_x, view.home_z)
    for focus, centre in (("kitchen", (1.0, 1.0)), ("cellar", whole[1:])):
        raw = {"views": [{"type": "sections", "sections": [
            {"type": "grid", "cards": [{**card, "focus": focus}]},
        ]}]}
        model, digest = _import(raw, Registries(), {})
        Presenter(EntityStore(), Registries(), ThemeTokens(), 500.0, updates.append).on_model(
            model, digest
        )
        (view,) = updates[-1].views
        assert isinstance(view, HomeView) and (view.home_x, view.home_z) == centre
        assert (view.home_scale != whole[0]) == (focus == "kitchen")
    # No more rooms are read for the taps than the view shows.
    many = {**card, "rooms": [room] * (MAX_RECTS + 5)}
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [many]}]}]}
    (node,) = list(_import(raw, Registries(), {})[0].live_nodes())
    assert len(item_taps(node, EntityStore())) == MAX_RECTS


def test_the_fake_scenario_reads_its_plan(
    clock: ManualClock, made: list[PanelRuntime]  # noqa: F811
) -> None:
    sink = Recorder()
    runtime = _runtime(made, clock, SCENARIO, None, sink)
    runtime.start()
    assert sink.wait_for(Content.FULL)
    assert runtime._scene is not None and len(runtime._scene.rooms) == 3

    async def navigate() -> bool:
        return runtime._navigate("/homescape")

    assert runtime._loop is not None
    assert asyncio.run_coroutine_threadsafe(navigate(), runtime._loop).result(WAIT) is True
    popup = runtime._popup
    assert popup.key == HOME_KEY and popup.model is not None
    (node,) = list(popup.model.live_nodes())
    assert [room.get("area") for room in node.fields["rooms"]] == ["fx_alpha", "fx_beta", None]


def test_a_scenario_without_a_plan_file_has_none_and_a_large_one_is_refused(
    tmp_path: Path,
) -> None:
    target = tmp_path / "scenario"
    shutil.copytree(SCENARIO, target)
    assert read_scenario(target).plan == PLAN
    (target / PLAN_FILE).write_text("{}" + " " * PLAN_MAX_BYTES, encoding="ascii")
    with pytest.raises(ScenarioError, match=r"^plan\.json: too large$"):
        read_scenario(target)
    (target / PLAN_FILE).unlink()
    assert read_scenario(target).plan is None
