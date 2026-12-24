"""A tap on a person opens a pop-up with a map of where they are (runtime).

Invented coordinates only.
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest

from fakeha import FakeHA
from hapanel.engine.actions.session import CardAction
from hapanel.engine.layer import Content
from hapanel.engine.popup import ClosePopup
from hapanel.engine.present.views import MAP_NOTE_OFF, MAP_NOTE_WAITING, MapView
from hapanel.engine.runtime import MAP_KEY, MAP_SECONDS, PUSHED, PopupInput, ScrollWindow
from test_present_map import HERE, TILE
from test_runtime_live import (
    CONFIG_RESULT,
    CONSOLE_STATE_ENTITY,
    Live,
    creds,
    fake,
    rec,
    running,
)
from test_stills_validate import png

__all__ = ["creds", "fake"]

CARD = "views[0].sections[0].cards"
PEOPLE = ["person.ann", "person.bob", "light.kitchen", "device_tracker.car", "zone.work"]
RAW: dict[str, Any] = {"views": [
    {"path": "home", "type": "sections", "sections": [{"cards": [
        {"type": "tile", "entity": entity} for entity in PEOPLE
    ]}]},
    {"path": "people", "type": "sections", "sections": [{"cards": [
        {"type": "tile", "entity": "person.ann"},
    ]}]},
]}
WINDOW = ScrollWindow(0.0, 5000.0)


class Seen:
    def __init__(self) -> None:
        self.surfaces: list[Any] = []
        self.frames: list[Any] = []
        self.dialogs: list[Any] = []

    def map_view(self) -> MapView:
        return next(
            v for f in reversed(self.frames) for v in f.views if isinstance(v, MapView)
        )


@asynccontextmanager
async def panel(
    fake: FakeHA, tmp_path: Path, creds: Path, seen: Seen, **knobs: Any  # noqa: F811
) -> AsyncIterator[Live]:
    fake.results["lovelace/config"] = lambda _d: RAW
    fake.still_headers = {"Content-Type": "image/png"}
    fake.still_body = png(256, 256)
    knobs = {"stills": True, "map_tiles": True, **knobs}
    async with running(
        fake, tmp_path, creds, on_popup=seen.surfaces.append,
        on_popup_frame=seen.frames.append, on_dialog=seen.dialogs.append, **knobs,
    ) as live:
        await fake.wait_command(lambda: bool(fake.of_type("subscribe_entities")))
        sub_id = fake.of_type("subscribe_entities")[-1]["id"]
        await fake.push(sub_id, {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"),
            "person.ann": rec("Work", friendly_name="Ann", gps_accuracy=20, **HERE),
            "person.bob": rec("not_home", friendly_name="Bob"),
            "light.kitchen": rec("on", friendly_name="Kitchen", **HERE),
            "device_tracker.car": rec("not_home", friendly_name="Car", **HERE),
            "zone.work": rec("0", friendly_name="Work", radius=100, **HERE),
        }})
        await live.until(lambda: Content.FULL in live.frames.contents())
        yield live


async def _tap(live: Live, seen: Seen, index: int) -> None:
    before = len(seen.surfaces) + len(seen.dialogs)
    live.runtime.ui_input(CardAction(f"{CARD}[{index}]", "tap", 0.1))
    await live.until(lambda: len(seen.surfaces) + len(seen.dialogs) > before)


async def test_a_tap_on_a_person_opens_the_map_and_fetches_its_tile(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    caplog.set_level(logging.DEBUG)
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        await _tap(live, seen, 0)
        popup = live.runtime._popup
        view = seen.surfaces[-1]
        assert (view.title, view.kind, view.dismissable) == ("Ann", "popup", True)
        assert popup.key == MAP_KEY and seen.dialogs == []
        assert popup.model is not None
        assert [n.type for n in popup.model.live_nodes()] == ["map"]
        await live.until(lambda: any(f.views for f in seen.frames))
        card = seen.map_view()
        assert (card.state_text, card.note, card.has_still) == ("Work", MAP_NOTE_WAITING, False)
        assert card.distance_text == ""  # this Home Assistant gave no location of its own
        assert card.rect.width > 0 and card.rect.height > card.rect.width
        live.runtime.ui_input(PopupInput(view.id, WINDOW))
        await live.advance_until(lambda: any(f.stills for f in seen.frames))
        assert fake.still_requests == [{"path": TILE, "query": "", "has_auth": True}]
        (still,) = next(f for f in seen.frames if f.stills).stills
        assert still.data == png(256, 256) and still.upload
        assert any(
            dict(d.changes).get("has_still") is True for f in seen.frames for d in f.cards
        )
        await live.time.advance(MAP_SECONDS + 1)
        await live.until(lambda: seen.surfaces[-1] is None)
    # The panel's own lines: the fake Home Assistant writes an access log of its own.
    text = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("hapanel"))
    assert "get_config" in text
    for word in ("map_tiles", "1000", str(HERE["latitude"])[:6], str(HERE["longitude"])[:6]):
        assert word not in text


@pytest.mark.parametrize("index", [3, 4])
async def test_a_tracker_and_a_zone_open_the_map_too(
    fake: FakeHA, tmp_path: Path, creds: Path, index: int  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        await _tap(live, seen, index)
        assert seen.surfaces[-1].title == ("Car", "Work")[index - 3] and seen.dialogs == []


@pytest.mark.parametrize("index", [1, 2])
async def test_no_location_or_another_domain_keeps_the_information_dialog(
    fake: FakeHA, tmp_path: Path, creds: Path, index: int  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        await _tap(live, seen, index)
        assert seen.surfaces == [] and seen.dialogs[-1].kind == "info"
        assert seen.dialogs[-1].title == ("Bob", "Kitchen")[index - 1]


@pytest.mark.parametrize("knobs", [{"map_tiles": False}, {"stills": False}])
async def test_without_tiles_the_pop_up_opens_with_its_text_and_asks_for_nothing(
    fake: FakeHA, tmp_path: Path, creds: Path, knobs: dict[str, Any]  # noqa: F811
) -> None:
    seen = Seen()
    fake.results["get_config"] = lambda _d: {
        **CONFIG_RESULT, "unit_system": {"length": "mi"},
        "latitude": HERE["latitude"], "longitude": HERE["longitude"] + 0.5,
    }
    async with panel(fake, tmp_path, creds, seen, **knobs) as live:
        await _tap(live, seen, 0)
        assert seen.surfaces[-1].title == "Ann" and seen.dialogs == []
        await live.until(lambda: any(f.views for f in seen.frames))
        live.runtime.ui_input(PopupInput(seen.surfaces[-1].id, WINDOW))
        for _ in range(5):
            await live.time.advance(1.0)
        card = seen.map_view()
        assert card.state_text == "Work" and card.distance_text.endswith(" mi")
        assert card.note == MAP_NOTE_OFF  # also with HAPANEL_MEDIA=off: nothing fetches
        assert fake.still_requests == [] and not any(f.stills for f in seen.frames)


async def test_a_tile_that_is_refused_leaves_the_text_and_the_panel_running(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        fake.still_status = 403
        await _tap(live, seen, 0)
        live.runtime.ui_input(PopupInput(seen.surfaces[-1].id, WINDOW))
        await live.advance_until(lambda: bool(fake.still_requests))
        await live.time.advance(5.0)
        assert seen.surfaces[-1] is not None and not any(f.stills for f in seen.frames)
        fetcher = live.runtime._fetcher
        assert fetcher is not None and fetcher.active
        assert live.frames.frames[-1].layer.content is Content.FULL


async def test_a_person_tapped_in_a_view_goes_back_to_that_view(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    async with panel(fake, tmp_path, creds, seen) as live:
        popup = live.runtime._popup
        for leave in ("close", "expire"):
            assert live.runtime._navigate("people")
            await live.heartbeat()
            path = "views[1].sections[0].cards[0]"
            live.runtime.ui_input(PopupInput(seen.surfaces[-1].id, CardAction(path, "tap", 0.1)))
            await live.until(lambda: popup.key == MAP_KEY)
            if leave == "close":
                live.runtime.ui_input(ClosePopup(seen.surfaces[-1].id))
            else:
                await live.time.advance(MAP_SECONDS + 1)
            await live.until(lambda: popup.key == "people")
            assert seen.surfaces[-1].title == "People"


async def test_a_tap_in_a_pushed_pop_up_and_a_pushed_more_info_keep_the_dialog(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    seen = Seen()
    over = {"readonly": False, "bridge_off": False}
    async with panel(fake, tmp_path, creds, seen, browser_id="panel", over=over) as live:
        await fake.wait_command(lambda: bool(fake.of_type("browser_mod/connect")))
        sub_id = fake.of_type("browser_mod/connect")[-1]["id"]
        await fake.push(sub_id, {"command": "more_info", "entity": "person.ann"})
        await live.until(lambda: bool(seen.dialogs))
        assert seen.dialogs[-1].kind == "info" and seen.surfaces == []
        content = {"type": "tile", "entity": "person.ann"}
        await fake.push(sub_id, {"command": "popup", "content": content, "tag": "who"})
        await live.until(lambda: bool(seen.surfaces))
        popup = live.runtime._popup
        assert popup.view is not None and popup.model is not None
        (path,) = [n.path for n in popup.model.live_nodes()]
        shown = len(seen.dialogs)
        live.runtime.ui_input(PopupInput(popup.view.id, CardAction(path, "tap", 0.1)))
        await live.until(lambda: len(seen.dialogs) > shown and seen.dialogs[-1] is not None)
        assert (popup.key, popup.tag) == (PUSHED, "who") and seen.dialogs[-1].kind == "info"
