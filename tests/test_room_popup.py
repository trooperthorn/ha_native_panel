"""A tap on a room link opens a pop-up with the entities of that area (runtime).

Invented names only.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from fakeha import FakeHA
from hapanel.engine.actions.session import NO_SUCH_PAGE, CardAction
from hapanel.engine.importer.room import ROOM_EMPTY, ROOM_MAX_ENTITIES
from hapanel.engine.layer import Content
from hapanel.engine.popup import ClosePopup
from hapanel.engine.present.home import HOME_UNREAD
from hapanel.engine.present.views import HeadingView, TileView
from hapanel.engine.runtime import PUSHED, ROOM_KEY, ROOM_SECONDS, PopupInput
from test_runtime_live import CONSOLE_STATE_ENTITY, Live, creds, fake, rec, running

__all__ = ["creds", "fake"]

CARD = "views[0].sections[0].cards"
LINK = "/homescape?room="


def link(entity: str, area: str) -> dict[str, Any]:
    return {
        "type": "tile", "entity": entity,
        "tap_action": {"action": "navigate", "navigation_path": LINK + area},
    }


RAW: dict[str, Any] = {"views": [
    {"path": "home", "type": "sections", "sections": [{"cards": [
        link("light.hall", "kitchen"),
        link("light.hall", "attic"),
        link("light.hall", "cellar"),  # no such area: refused at import
        link("light.hall", "pantry"),
        {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#rooms", "cards": [
            link("light.hall", "kitchen"),
        ]},
        {"type": "tile", "entity": "light.hall", "tap_action": {
            "action": "navigate", "navigation_path": "#rooms",
        }},
        link("light.hall", "den"),
    ]}]},
]}
ENTITIES: list[dict[str, Any]] = [
    {"entity_id": "light.kitchen", "area_id": "kitchen"},
    {"entity_id": "switch.kettle", "device_id": "d1"},
    {"entity_id": "binary_sensor.kitchen_door", "area_id": "kitchen"},
    {"entity_id": "binary_sensor.kitchen_motion", "area_id": "kitchen"},
    {"entity_id": "light.kitchen_hidden", "area_id": "kitchen", "hidden_by": "user"},
    {"entity_id": "binary_sensor.den_motion", "area_id": "den"},
    *({"entity_id": f"light.p{i:02}", "area_id": "pantry"} for i in range(ROOM_MAX_ENTITIES + 3)),
]
AREAS: list[dict[str, Any]] = [
    {
        "area_id": "kitchen", "name": "Kitchen", "floor_id": "ground",
        "temperature_entity_id": "sensor.kitchen_temperature",
        "humidity_entity_id": "sensor.kitchen_humidity",
    },
    {"area_id": "attic", "name": "Attic"},
    {"area_id": "pantry", "name": "Pantry"},
    {"area_id": "den", "name": "Den"},
]
SHOWN = [
    "sensor.kitchen_temperature", "sensor.kitchen_humidity", "light.kitchen", "switch.kettle",
    "binary_sensor.kitchen_door", "binary_sensor.kitchen_motion",
]


class Seen:
    def __init__(self) -> None:
        self.surfaces: list[Any] = []
        self.frames: list[Any] = []
        self.dialogs: list[Any] = []

    def views(self) -> list[Any]:
        return next(f.views for f in reversed(self.frames) if f.views)


@asynccontextmanager
async def panel(
    fake: FakeHA, tmp_path: Path, creds: Path, seen: Seen, **knobs: Any  # noqa: F811
) -> AsyncIterator[Live]:
    fake.results["lovelace/config"] = lambda _d: RAW
    fake.results["config/entity_registry/list"] = lambda _d: ENTITIES
    fake.results["config/device_registry/list"] = lambda _d: [{"id": "d1", "area_id": "kitchen"}]
    fake.results["config/area_registry/list"] = lambda _d: AREAS
    fake.results["config/floor_registry/list"] = lambda _d: [
        {"floor_id": "ground", "name": "Ground floor"},
    ]
    async with running(
        fake, tmp_path, creds, on_popup=seen.surfaces.append,
        on_popup_frame=seen.frames.append, on_dialog=seen.dialogs.append, **knobs,
    ) as live:
        await fake.wait_command(lambda: bool(fake.of_type("subscribe_entities")))
        sub_id = fake.of_type("subscribe_entities")[-1]["id"]
        await fake.push(sub_id, {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"),
            "light.hall": rec("on", friendly_name="Hall"),
            "sensor.kitchen_temperature": rec(
                "21.5", friendly_name="Kitchen temperature", unit_of_measurement="C",
            ),
            "sensor.kitchen_humidity": rec("40", friendly_name="Kitchen humidity"),
            "light.kitchen": rec("on", friendly_name="Kitchen light"),
            "switch.kettle": rec("off", friendly_name="Kettle"),
            "binary_sensor.kitchen_door": rec("on", friendly_name="Kitchen door"),
            "binary_sensor.kitchen_motion": rec("off", friendly_name="Kitchen motion"),
            "binary_sensor.den_motion": rec("off", friendly_name="Den motion"),
        }})
        await live.until(lambda: Content.FULL in live.frames.contents())
        yield live


async def _tap(live: Live, seen: Seen, index: int) -> None:
    before = len(seen.surfaces) + len(seen.dialogs)
    live.runtime.ui_input(CardAction(f"{CARD}[{index}]", "tap", 0.1))
    await live.until(lambda: len(seen.surfaces) + len(seen.dialogs) > before)


async def test_a_tap_on_a_room_link_opens_the_room_on_a_read_only_panel(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    caplog.set_level(logging.DEBUG)
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        assert set(SHOWN) <= set(fake.of_type("subscribe_entities")[-1]["entity_ids"])
        assert "light.kitchen_hidden" not in fake.of_type("subscribe_entities")[-1]["entity_ids"]
        sent = len(fake.commands)
        await _tap(live, seen, 0)
        popup = live.runtime._popup
        view = seen.surfaces[-1]
        assert (view.title, view.kind, view.dismissable) == ("Kitchen", "popup", True)
        assert popup.key == ROOM_KEY and seen.dialogs == []
        assert popup.model is not None
        nodes = list(popup.model.live_nodes())
        assert [n.type for n in nodes] == ["heading", "heading", *["tile"] * 6]
        assert [n.fields.get("entity") for n in nodes[2:]] == SHOWN
        await live.until(lambda: any(f.views for f in seen.frames))
        cards = seen.views()
        headings = [c.heading for c in cards if isinstance(c, HeadingView)]
        assert headings == ["Ground floor", HOME_UNREAD]
        tiles = [c for c in cards if isinstance(c, TileView)]
        assert [(t.name, t.visible) for t in tiles] == [
            ("Kitchen temperature", True), ("Kitchen humidity", True), ("Kitchen light", True),
            ("Kettle", True), ("Kitchen door", True), ("Kitchen motion", False),
        ]
        assert "21.5" in tiles[0].state_text
        assert len(fake.commands) == sent and not fake.of_type("call_service")
        await live.time.advance(ROOM_SECONDS + 1)
        await live.until(lambda: seen.surfaces[-1] is None)
    # The panel's own lines: the fake Home Assistant writes an access log of its own.
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("hapanel"))
    for word in ("kitchen", "Kitchen", "homescape", "kettle", "21.5"):
        assert word not in text


async def test_a_card_of_the_room_asks_the_gate_which_sends_nothing_read_only(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        await _tap(live, seen, 0)
        popup = live.runtime._popup
        assert popup.model is not None and popup.view is not None
        light = next(n for n in popup.model.live_nodes() if n.fields.get("entity") == SHOWN[2])
        # The icon toggles; a tap would only open the light's information.
        live.runtime.ui_input(PopupInput(popup.view.id, CardAction(light.path, "icon_tap", 0.1)))
        await live.until(lambda: bool(seen.dialogs))
        assert [d.title for d in seen.dialogs] == ["This panel is read-only"]
        assert popup.key == ROOM_KEY and not fake.of_type("call_service")


async def test_a_late_tap_on_a_covered_card_does_not_reach_the_card_of_the_room(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    """The second half of a double tap: the main view's paths are the pop-up's paths too."""
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        await _tap(live, seen, 0)
        popup = live.runtime._popup
        assert popup.model is not None
        paths = {n.path: n.fields.get("entity") for n in popup.model.live_nodes()}
        assert paths[f"{CARD}[4]"] == "light.kitchen"
        for gesture in ("icon_tap", "tap"):
            live.runtime.ui_input(CardAction(f"{CARD}[4]", gesture, 0.1))
            await live.heartbeat()
        assert seen.dialogs == [] and not fake.of_type("call_service")
        assert popup.key == ROOM_KEY and len(seen.surfaces) == 1


async def test_an_area_with_nothing_to_show_opens_with_a_notice_line(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        await _tap(live, seen, 1)
        assert seen.surfaces[-1].title == "Attic" and seen.dialogs == []
        await live.until(lambda: any(f.views for f in seen.frames))
        assert [c.heading for c in seen.views()] == [HOME_UNREAD, ROOM_EMPTY]


async def test_an_area_whose_binary_sensors_are_all_off_shows_the_notice_line(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        await _tap(live, seen, 6)
        assert seen.surfaces[-1].title == "Den" and seen.dialogs == []
        await live.until(lambda: any(f.views for f in seen.frames))
        _why, tile, notice = seen.views()
        assert isinstance(tile, TileView) and not tile.visible
        assert isinstance(notice, HeadingView) and notice.visible
        assert notice.heading == ROOM_EMPTY


async def test_a_link_to_an_unknown_area_was_refused_and_opens_nothing(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        await _tap(live, seen, 2)
        assert seen.surfaces == [] and seen.dialogs[-1].kind == "notice"
        assert live.runtime._navigate(LINK + "cellar") is False  # the runtime checks it too
        assert live.runtime._navigate(LINK + "Kitchen") is False


async def test_a_long_list_is_cut_and_only_the_count_is_logged(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    caplog.set_level(logging.INFO)
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        ids = fake.of_type("subscribe_entities")[-1]["entity_ids"]
        assert len([i for i in ids if i.startswith("light.p")]) == ROOM_MAX_ENTITIES
        await _tap(live, seen, 3)
        popup = live.runtime._popup
        assert popup.model is not None
        tiles = [n for n in popup.model.live_nodes() if n.type == "tile"]
        assert len(tiles) == ROOM_MAX_ENTITIES
    lines = [r.getMessage() for r in caplog.records if r.name.startswith("hapanel")]
    assert "room: entities cut to the bound; 3 not drawn" in lines
    assert not any("pantry" in line or "light.p" in line for line in lines)


async def test_a_room_opened_from_a_pop_up_goes_back_to_that_pop_up(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        popup = live.runtime._popup
        for leave in ("close", "expire"):
            assert live.runtime._navigate("#rooms")
            await live.heartbeat()
            path = f"{CARD}[4].cards[0]"
            live.runtime.ui_input(PopupInput(seen.surfaces[-1].id, CardAction(path, "tap", 0.1)))
            await live.until(lambda: popup.key == ROOM_KEY)
            if leave == "close":
                live.runtime.ui_input(ClosePopup(seen.surfaces[-1].id))
            else:
                await live.time.advance(ROOM_SECONDS + 1)
            await live.until(lambda: popup.key == "#rooms")
            assert seen.surfaces[-1] is not None and seen.surfaces[-1].kind == "popup"


async def test_a_room_link_in_a_pushed_pop_up_is_refused(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    over = {"readonly": False, "bridge_off": False}
    async with panel(fake, tmp_path, creds, seen, browser_id="panel", over=over) as live:
        await fake.wait_command(lambda: bool(fake.of_type("browser_mod/connect")))
        sub_id = fake.of_type("browser_mod/connect")[-1]["id"]
        content = link("light.hall", "kitchen")
        await fake.push(sub_id, {"command": "popup", "content": content, "tag": "who"})
        await live.until(lambda: bool(seen.surfaces))
        popup = live.runtime._popup
        assert popup.view is not None and popup.model is not None
        (node,) = list(popup.model.live_nodes())
        assert node.actions[0].spec.kind == "navigate"
        shown = len(seen.dialogs)
        live.runtime.ui_input(PopupInput(popup.view.id, CardAction(node.path, "tap", 0.1)))
        await live.until(lambda: len(seen.dialogs) > shown and seen.dialogs[-1] is not None)
        assert (popup.key, popup.tag) == (PUSHED, "who")
        assert (seen.dialogs[-1].kind, seen.dialogs[-1].title) == ("notice", NO_SUCH_PAGE)
