"""Switching the display (engine/blank.py)."""

import asyncio
import sys

import pytest

from hapanel.engine import blank
from hapanel.engine.blank import Blanker, wlopm_command, wlopm_switch


def test_only_two_command_lines_exist() -> None:
    assert wlopm_command("HDMI-A-1", True) == ("/usr/bin/wlopm", "--on", "HDMI-A-1")
    assert wlopm_command("HDMI-A-1", False) == ("/usr/bin/wlopm", "--off", "HDMI-A-1")


class Rig:
    def __init__(self) -> None:
        self.asked: list[bool] = []
        self.works = True
        self.naps: list[asyncio.Event] = []
        self.lit = 0
        self.blanker = Blanker(self.switch, self.sleep, self.on_lit)

    def on_lit(self) -> None:
        self.lit += 1

    async def switch(self, on: bool) -> bool:
        self.asked.append(on)
        await asyncio.sleep(0)
        return self.works

    async def sleep(self, seconds: float) -> None:
        if seconds == blank.SETTLE_SECONDS:
            return
        assert seconds == 5.0
        event = asyncio.Event()
        self.naps.append(event)
        await event.wait()

    @staticmethod
    async def drain() -> None:
        for _ in range(20):
            await asyncio.sleep(0)


async def test_it_starts_with_on_and_follows_each_change_once() -> None:
    rig = Rig()
    task = asyncio.ensure_future(rig.blanker.run())
    await rig.drain()
    assert rig.asked == [True]
    rig.blanker.want(True)
    await rig.drain()
    assert rig.asked == [True]
    rig.blanker.want(False)
    await rig.drain()
    rig.blanker.want(True)
    await rig.drain()
    assert rig.asked == [True, False, True]
    task.cancel()


async def test_a_failed_wake_is_tried_again() -> None:
    rig = Rig()
    task = asyncio.ensure_future(rig.blanker.run())
    await rig.drain()
    rig.works = False
    rig.blanker.want(False)
    await rig.drain()
    rig.blanker.want(True)  # at once, not after the retry time: the off may have worked
    await rig.drain()
    assert rig.asked == [True, False, True]
    rig.works = True
    rig.naps[-1].set()
    await rig.drain()
    assert rig.asked == [True, False, True, True]
    task.cancel()


async def test_touches_count_only_once_a_dark_display_is_lit() -> None:
    rig = Rig()
    task = asyncio.ensure_future(rig.blanker.run())
    await rig.drain()
    assert (rig.blanker.dark, rig.lit) == (False, 0)
    rig.blanker.want(False)
    await rig.drain()
    assert rig.blanker.dark
    rig.works = False
    rig.blanker.want(True)
    await rig.drain()
    assert (rig.blanker.dark, rig.lit) == (True, 0)
    rig.works = True
    rig.naps[-1].set()
    await rig.drain()
    assert (rig.blanker.dark, rig.lit) == (False, 1)
    task.cancel()


async def test_a_display_that_cannot_be_switched_off_does_not_hold_the_wake() -> None:
    rig = Rig()
    rig.works = False
    task = asyncio.ensure_future(rig.blanker.run())
    rig.blanker.want(False)
    await rig.drain()
    assert not rig.blanker.dark
    task.cancel()


async def test_a_missing_program_is_a_failure_and_no_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(blank, "WLOPM", "/nonexistent/wlopm")
    assert await wlopm_switch("HDMI-A-1")(True) is False


@pytest.mark.skipif(sys.platform == "win32", reason="runs a POSIX program")
@pytest.mark.parametrize(("program", "result"), [("/bin/true", True), ("/bin/false", False)])
async def test_the_exit_code_decides(
    monkeypatch: pytest.MonkeyPatch, program: str, result: bool
) -> None:
    monkeypatch.setattr(blank, "WLOPM", program)
    assert await wlopm_switch("HDMI-A-1")(False) is result
