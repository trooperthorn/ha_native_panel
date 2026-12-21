"""Regression tests for the defects the release 1 audit found, through the whole runtime."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from fakeha import FakeHA
from hapanel.engine.actions.session import CardAction, CardControl, Dialog, DialogControl
from hapanel.engine.bridge import Refused, parse
from hapanel.engine.layer import Content
from hapanel.engine.live_video import VideoStart, VideoStop
from hapanel.engine.popup import PopupView
from hapanel.engine.runtime import PopupInput
from test_runtime_live import CAMERA, CONSOLE_STATE_ENTITY, Live, creds, fake, rec, running

__all__ = ["creds", "fake"]

END = "input_boolean.console_end_override"
ELK = "alarm_control_panel.elk_m1_area_1"
BRIGHT = {"features": [{"type": "light-brightness"}]}
RAW: dict[str, Any] = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [
    {"type": "tile", "entity": "light.a", "tap_action": {"action": "more-info"}, **BRIGHT},
    {"type": "tile", "entity": "light.b", "tap_action": {"action": "toggle"}, **BRIGHT},
    {"type": "tile", "entity": "cover.all_garages", "tap_action": {"action": "toggle"}},
    {"type": "tile", "entity": END},
    {"type": "alarm-panel", "entity": ELK},
]}]}]}
CARD = "views[0].sections[0].cards"


def _light(name: str) -> dict[str, Any]:
    return rec("on", brightness=100, friendly_name=name, supported_color_modes=["brightness"])


class Bench:
    def __init__(self, live: Live, views: list[PopupView | None], dialogs: list[Any]) -> None:
        self.live, self.views, self.dialogs = live, views, dialogs

    @property
    def dialog(self) -> Dialog:
        assert self.dialogs and self.dialogs[-1] is not None
        shown: Dialog = self.dialogs[-1]
        return shown

    @property
    def calls(self) -> list[tuple[str, Any]]:
        return [
            (f"{c['domain']}.{c['service']}", c["target"]["entity_id"])
            for c in self.live.fake.of_type("call_service")
        ]

    async def send(self, message: Any) -> None:
        self.live.runtime.ui_input(message)
        await self.settle()

    async def settle(self) -> None:
        for _ in range(3):
            await self.live.time.settle()  # a change can wait on the batch sleep
            await self.live.heartbeat()
            await asyncio.sleep(0.02)

    async def push(self, command: str, **data: Any) -> None:
        sub_id = self.live.fake.of_type("browser_mod/connect")[-1]["id"]
        await self.live.fake.push(sub_id, {"command": command, **data})

    async def popup(self, card: dict[str, Any], **data: Any) -> PopupView:
        before = len(self.views)
        await self.push("popup", content=card, **data)
        await self.live.until(lambda: len(self.views) > before and self.views[-1] is not None)
        await self.settle()
        view = self.views[-1]
        assert view is not None
        return view

    async def console(self, state: str) -> None:
        sub_id = self.live.fake.of_type("subscribe_entities")[-1]["id"]
        await self.live.fake.push(sub_id, {"a": {CONSOLE_STATE_ENTITY: rec(state)}})


@pytest.fixture
async def bench(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> AsyncIterator[Bench]:
    fake.results["lovelace/config"] = lambda _d: RAW
    views: list[PopupView | None] = []
    dialogs: list[Any] = []
    async with running(
        fake, tmp_path, creds, browser_id="panel", on_popup=views.append,
        on_dialog=dialogs.append,
        over={"readonly": False, "actions_off": False, "bridge_off": False},
    ) as live:
        await fake.wait_command(lambda: bool(fake.of_type("subscribe_entities")))
        await fake.push(fake.of_type("subscribe_entities")[-1]["id"], {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"), "light.a": _light("A"), "light.b": _light("B"),
            "cover.all_garages": rec("closed", entity_id=["cover.g1"]),
            "cover.g1": rec("closed", device_class="garage"),
            END: rec("off"), ELK: rec("armed_home"),
        }})
        await live.until(lambda: Content.FULL in live.frames.contents())
        await fake.wait_command(lambda: bool(fake.of_type("browser_mod/connect")))
        yield Bench(live, views, dialogs)


B_CARD = {"type": "tile", "entity": "light.b", "tap_action": {"action": "more-info"}, **BRIGHT}


async def test_a_popup_ends_the_information_panel_of_the_card_below(bench: Bench) -> None:
    await bench.send(CardAction(f"{CARD}[0]", "tap", 0.1))
    dialog = bench.dialog
    assert dialog.title == "A"
    await bench.popup(B_CARD)
    assert bench.dialogs[-1] is None
    late = DialogControl(dialog.id, 0, dialog.controls[0].label, 80.0)
    await bench.send(late)
    await bench.send(CardControl(f"{CARD}[0]", 0, dialog.controls[0].label, 80.0))
    assert bench.calls == []


async def test_what_was_meant_for_a_popup_never_reaches_the_main_view(bench: Bench) -> None:
    view = await bench.popup(B_CARD, timeout=5000)
    await bench.send(PopupInput(view.id, CardAction(f"{CARD}[0]", "tap", 0.1)))
    dialog = bench.dialog
    assert dialog.title == "B"
    await bench.send(DialogControl(dialog.id, 0, dialog.controls[0].label, 80.0))
    await bench.live.until(lambda: bench.calls == [("light.turn_on", ["light.b"])])
    await bench.live.time.advance(5.0)
    await bench.live.until(lambda: bench.views[-1] is None)
    await bench.settle()
    assert bench.dialogs[-1] is None
    await bench.send(DialogControl(dialog.id, 0, dialog.controls[0].label, 40.0))
    await bench.send(PopupInput(view.id, CardAction(f"{CARD}[1]", "tap", 0.1)))
    await bench.send(PopupInput(view.id, CardControl(f"{CARD}[0]", 0, "Brightness", 9.0)))
    assert len(bench.calls) == 1


async def test_a_group_of_garage_doors_needs_the_pin(bench: Bench) -> None:
    await bench.send(CardAction(f"{CARD}[2]", "tap", 0.1))
    assert bench.calls == []
    assert "PIN" in bench.dialog.title


async def test_a_toast_does_not_follow_to_the_lock_screen(bench: Bench) -> None:
    await bench.push("notification", message="Type 1234", duration=30000)
    await bench.live.until(lambda: bool(bench.dialogs))
    await bench.console("threat_locked")
    await bench.live.until(lambda: bench.live.frames.contents()[-1] is Content.LOCKED)
    await bench.settle()
    assert bench.dialogs[-1] is None


async def test_a_disarm_without_a_code_is_refused(bench: Bench) -> None:
    from hapanel.engine.present.controls import build_controls

    runtime = bench.live.runtime
    node = runtime._node_at(f"{CARD}[4]")  # noqa: SLF001
    assert node is not None
    controls = build_controls(node, runtime._store.get(ELK))  # noqa: SLF001
    index = [c.view.label for c in controls].index("Disarm")
    await bench.send(CardControl(f"{CARD}[4]", index, "Disarm"))
    assert bench.calls == [] and "code" in bench.dialog.title


async def test_a_pushed_card_cannot_end_the_override_without_the_question(bench: Bench) -> None:
    await bench.console("owner_override")
    await bench.settle()
    view = await bench.popup({"type": "tile", "entity": "light.a", "name": "Lamp", "tap_action": {
        "action": "perform-action", "perform_action": "input_boolean.turn_on",
        "target": {"entity_id": END},
    }})
    await bench.send(PopupInput(view.id, CardAction(f"{CARD}[0]", "tap", 0.1)))
    assert bench.calls == [] and bench.dialog.kind == "confirm"


def test_a_pushed_popup_holds_a_bounded_number_of_cards() -> None:
    many = {"type": "vertical-stack", "cards": [{"type": "markdown", "content": "x"}] * 60}
    with pytest.raises(Refused, match="too many cards"):
        parse({"command": "popup", "content": many})


async def test_a_dropped_connection_ends_the_stream_and_the_next_one_starts_it_again(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    orders: list[Any] = []
    views: list[Any] = []
    async with running(
        fake, tmp_path, creds, stills=True, browser_id="panel", on_video=orders.append,
        on_popup=views.append,
        over={"readonly": False, "bridge_off": False, "media_stills": False},
    ) as live:

        async def snapshot(count: int) -> None:
            await live.advance_until(lambda: len(fake.of_type("subscribe_entities")) >= count)
            await fake.push(fake.of_type("subscribe_entities")[-1]["id"], {"a": {
                CONSOLE_STATE_ENTITY: rec("normal"), "light.kitchen": rec("on"),
                CAMERA: rec("idle"),
            }})

        await snapshot(1)
        await live.until(lambda: Content.FULL in live.frames.contents())
        await fake.wait_command(lambda: bool(fake.of_type("browser_mod/connect")))
        await fake.push(fake.of_type("browser_mod/connect")[-1]["id"], {
            "command": "popup", "content": {"type": "picture-entity", "entity": CAMERA},
        })
        await live.until(lambda: any(isinstance(o, VideoStart) for o in orders))
        first = orders[-1].id
        await fake.drop()
        await live.time.advance(1.0)  # the 1 s timer notices the lost connection
        await live.until(lambda: orders[-1] == VideoStop(first))
        await snapshot(2)
        await live.advance_until(lambda: isinstance(orders[-1], VideoStart))
        assert orders[-1].id != first and len(views) == 1
