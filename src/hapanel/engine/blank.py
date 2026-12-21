"""Switching the display off and on (PLAN.md 11.3, C32): `wlopm`, and nothing else.

`Blanker` holds the wanted state and drives the display to it. The GUI draws black before the
output goes off, so a display that cannot be switched is still dark. A wake that fails is tried
again every `RETRY_SECONDS`; so is a switch-off. The first command after a start is always "on",
because a panel that stopped while dark leaves the output off.

`wlopm_switch(output)` runs one of two fixed command lines with no shell; the output name was
validated by the config (it cannot start with a dash). Dark is cosmetic: a touch wakes the panel.
That `wlopm` really puts this panel to sleep is UNVERIFIED until the power-meter test.
"""

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable

log = logging.getLogger(__name__)

WLOPM = "/usr/bin/wlopm"
COMMAND_SECONDS = 5.0
RETRY_SECONDS = 5.0
_ENV_KEYS = ("WAYLAND_DISPLAY", "XDG_RUNTIME_DIR")

Switch = Callable[[bool], Awaitable[bool]]


def wlopm_command(output: str, on: bool) -> tuple[str, str, str]:
    return (WLOPM, "--on" if on else "--off", output)


def wlopm_switch(output: str) -> Switch:
    async def switch(on: bool) -> bool:
        env = {key: os.environ[key] for key in _ENV_KEYS if key in os.environ}
        try:
            process = await asyncio.create_subprocess_exec(
                *wlopm_command(output, on), env=env,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
        except (OSError, NotImplementedError) as error:
            log.warning("wlopm did not start (%s)", type(error).__name__)
            return False
        try:
            async with asyncio.timeout(COMMAND_SECONDS):
                return await process.wait() == 0
        except TimeoutError:
            log.warning("wlopm did not finish")
            return False
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

    return switch


class Blanker:
    def __init__(self, switch: Switch, sleep: Callable[[float], Awaitable[None]]) -> None:
        self._switch = switch
        self._sleep = sleep
        self._wanted = True
        self._changed = asyncio.Event()

    def want(self, on: bool) -> None:
        self._wanted = on
        self._changed.set()

    async def run(self) -> None:
        shown: bool | None = None
        warned = False
        while True:
            self._changed.clear()
            on = self._wanted
            if on == shown:
                await self._changed.wait()
                continue
            if await self._switch(on):
                shown, warned = on, False
                log.info("display %s", "on" if on else "off")
                continue
            shown = None  # unknown: the next command is needed whichever way it goes
            if not warned:
                log.warning("the display was not switched %s; trying again", "on" if on else "off")
                warned = True
            await self._wait_for_change()

    async def _wait_for_change(self) -> None:
        """Until the wanted state changes or the retry time has passed."""
        waits = {
            asyncio.ensure_future(self._changed.wait()),
            asyncio.ensure_future(self._sleep(RETRY_SECONDS)),
        }
        try:
            await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in waits:
                task.cancel()
