"""The Browser Mod bridge: pushed commands in, the panel's state out (M5.3, PLAN.md 9.2, 9.3).

The panel speaks the WebSocket protocol of Browser Mod 3.4.1 under the browser id in
`[bridge] browser_id`, and only with `HAPANEL_BRIDGE=on`. The id must be a registered browser, or
Browser Mod sends nothing, which is logged. With `[bridge] register` the panel registers the id
itself, once per process: `browser_mod/register` with the id alone (Browser Mod reads a rename or
a delete of a browser from a `data` map, so none is sent), and only when Browser Mod's store shows
the id as not registered and its `lockRegister` setting is not on. Browser Mod never answers a
register and attaches a socket only on connect, so the panel waits for the store to show the id,
ends its subscription and connects again. The panel never unregisters and changes no setting.
UNVERIFIED against a running Browser Mod: this is read from the source of 3.4.1.

`parse` turns one pushed message into a command or raises `Refused` with a fixed reason. Any holder
of a Home Assistant token can push a message, so nothing in it is trusted: size, depth and types
are bounded here, and no value of it is logged. A pop-up's cards are only translated here
(`card_config`); the runtime builds them with the importer, checks their entities, and their taps
pass the same gate and allowlist as every other card's.

`browser_mod/update` has no answer in that protocol, so reports are sent without waiting for one.
"""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from hapanel.engine.format import clean_text
from hapanel.engine.ha.conn import CommandError, ConnectionClosed
from hapanel.engine.ha.digest import is_entity_id
from hapanel.engine.ha.templates import has_template

log = logging.getLogger(__name__)

MAX_BYTES = 64 * 1024
MAX_DEPTH = 8
MAX_TITLE = 120
MAX_TOAST = 200
MIN_TIMEOUT_MS, MAX_TIMEOUT_MS = 1_000, 600_000
MAX_TOAST_MS, TOAST_MS = 30_000, 3_000
MAX_STEPS = 10
MAX_CARDS = 60
MAX_DELAY_SECONDS = 60.0
ACTIVITY_SECONDS = 15.0  # as Browser Mod's own activity sensor
LOCK_TAG = "console_lock"
STORE_SECONDS = 10.0  # the longest wait for Browser Mod's store; UNVERIFIED how long it takes
# An id that Home Assistant keeps as it is in the entity ids of the browser's device.
REGISTER_ID = re.compile(r"[a-z0-9_]+")
_REFUSED_COMMANDS = frozenset({
    "javascript", "change_browser_id", "console", "set_theme", "set_popup_style",
})


class Refused(Exception):
    """A pushed message that is not carried out; the text is a fixed reason."""


@dataclass(frozen=True, slots=True)
class PushPopup:
    title: str
    card: Mapping[str, Any]
    tag: str = ""
    dismissable: bool = True
    seconds: float | None = None
    full_screen: bool = False


@dataclass(frozen=True, slots=True)
class ClosePushed:
    """Close the pushed pop-up: any, or only the one with `tag`."""

    tag: str = ""


@dataclass(frozen=True, slots=True)
class Navigate:
    path: str


@dataclass(frozen=True, slots=True)
class MoreInfo:
    entity_id: str


@dataclass(frozen=True, slots=True)
class Toast:
    text: str
    seconds: float


@dataclass(frozen=True, slots=True)
class Refresh:
    pass


@dataclass(frozen=True, slots=True)
class Screen:
    on: bool


@dataclass(frozen=True, slots=True)
class Delay:
    seconds: float


Step = PushPopup | ClosePushed | Navigate | MoreInfo | Toast | Refresh | Screen | Delay


@dataclass(frozen=True, slots=True)
class Sequence:
    steps: tuple[Step, ...]


@dataclass(frozen=True, slots=True)
class Report:
    """What Browser Mod's entities for this panel show. `layer` is what the engine told the GUI
    to draw, not a reading of the glass."""

    layer: str
    console_state: str
    screen_on: bool
    width: int = 0
    height: int = 0


def _too_deep(value: object, depth: int = 1) -> bool:
    if isinstance(value, Mapping):
        return depth > MAX_DEPTH or any(_too_deep(v, depth + 1) for v in value.values())
    if isinstance(value, list):
        return depth > MAX_DEPTH or any(_too_deep(v, depth + 1) for v in value)
    return False


def _milliseconds(value: object) -> float | None:
    """A number or None. Home Assistant may pass a template's result on as text."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if 0 <= number < float("inf") else None


def _text(value: object, limit: int) -> str:
    return clean_text(value.strip(), limit) if isinstance(value, str) else ""


def _webrtc_entity(card: Mapping[str, Any]) -> str | None:
    streams = card.get("streams")
    for source in (card, *(streams if isinstance(streams, list) else ())):
        entity = source.get("entity") if isinstance(source, Mapping) else None
        if isinstance(entity, str) and entity.startswith("camera."):
            return entity
    return None


def card_config(content: object) -> dict[str, Any]:
    """The pop-up's content as a card config the importer reads. Text becomes a markdown card; a
    `custom:webrtc-camera` becomes the camera's picture (a stream named by `url`, the doorbell's
    talk stream, is not played). Raises `Refused`."""
    if isinstance(content, str) and content.strip():
        content = {"type": "markdown", "content": content}
    if not isinstance(content, Mapping) or not isinstance(content.get("type"), str):
        raise Refused("unsupported content")
    card = dict(content)
    if card["type"] == "custom:webrtc-camera":
        entity = _webrtc_entity(card)
        if entity is None:
            raise Refused("camera card without a camera entity")
        return {"type": "picture-entity", "entity": entity, "camera_view": "auto"}
    if card["type"] == "markdown" and isinstance(card.get("content"), str) and has_template(
        card["content"]
    ):
        raise Refused("unrendered template")
    if isinstance(card.get("cards"), list):
        card["cards"] = [card_config(child) for child in card["cards"]]
    return card


def _cards(value: object) -> int:
    """How many cards (maps with a `type`) the content holds; its depth is already bounded."""
    if isinstance(value, Mapping):
        return ("type" in value) + sum(_cards(child) for child in value.values())
    return sum(_cards(child) for child in value) if isinstance(value, list) else 0


def _popup(data: Mapping[str, Any]) -> PushPopup:
    if _cards(data.get("content")) > MAX_CARDS:
        raise Refused("too many cards")
    tag = _text(data.get("tag"), MAX_TITLE)
    if tag == LOCK_TAG:
        raise Refused("the lock layer follows console_state")
    dismissable = data.get("dismissable") is not False
    milliseconds = _milliseconds(data.get("timeout"))
    if data.get("timeout") is not None and milliseconds is None:
        raise Refused("bad timeout")
    seconds = None
    if milliseconds:
        seconds = min(max(milliseconds, MIN_TIMEOUT_MS), MAX_TIMEOUT_MS) / 1000
    elif not dismissable:
        seconds = MAX_TIMEOUT_MS / 1000  # one that cannot be closed must end by itself
    return PushPopup(
        _text(data.get("title"), MAX_TITLE), card_config(data.get("content")), tag, dismissable,
        seconds, "fullscreen" in (data.get("initial_style"), data.get("size")),
    )


def _step(name: str, data: Mapping[str, Any]) -> Step:
    if name == "popup":
        return _popup(data)
    if name == "close_popup":
        return ClosePushed("" if data.get("all") is True else _text(data.get("tag"), MAX_TITLE))
    if name == "navigate":
        path = data.get("path")
        if not isinstance(path, str) or not 0 < len(path) <= 255:
            raise Refused("bad path")
        return Navigate(path)
    if name == "more_info":
        entity = data.get("entity")
        if not isinstance(entity, str) or not is_entity_id(entity):
            raise Refused("bad entity")
        return MoreInfo(entity)
    if name == "notification":
        text = _text(data.get("message"), MAX_TOAST)
        if not text:
            raise Refused("empty notification")
        shown = _milliseconds(data.get("duration")) or TOAST_MS
        return Toast(text, min(max(shown, MIN_TIMEOUT_MS), MAX_TOAST_MS) / 1000)
    if name == "refresh":
        return Refresh()
    if name in ("screen_on", "screen_off"):
        return Screen(name == "screen_on")
    if name == "delay":
        wait = _milliseconds(data.get("time"))
        if wait is None or wait / 1000 > MAX_DELAY_SECONDS:
            raise Refused("bad delay")
        return Delay(wait / 1000)
    if name in _REFUSED_COMMANDS or name.startswith("player-"):
        raise Refused("command not allowed")
    raise Refused("unknown command")


def _sequence(data: Mapping[str, Any]) -> Sequence:
    raw = data.get("sequence")
    if not isinstance(raw, list) or not 0 < len(raw) <= MAX_STEPS:
        raise Refused("bad sequence")
    steps: list[Step] = []
    for item in raw:
        service = item.get("service", item.get("action")) if isinstance(item, Mapping) else None
        fields = item.get("data", {}) if isinstance(item, Mapping) else None
        if not isinstance(service, str) or not isinstance(fields, Mapping):
            raise Refused("bad sequence")
        steps.append(_step(service.removeprefix("browser_mod."), fields))
    if sum(s.seconds for s in steps if isinstance(s, Delay)) > MAX_DELAY_SECONDS:
        raise Refused("bad delay")
    return Sequence(tuple(steps))


def parse(message: Mapping[str, Any]) -> Step | Sequence:
    """The command in one pushed message. Raises `Refused`."""
    name = message.get("command")
    if not isinstance(name, str):
        raise Refused("unknown command")
    if _too_deep(message):
        raise Refused("nested too deep")
    if len(json.dumps(message)) > MAX_BYTES:
        raise Refused("too large")
    data = {k: v for k, v in message.items() if k != "command"}
    return _sequence(data) if name == "sequence" else _step(name, data)


class Conn(Protocol):
    async def subscribe(self, type_: str, callback: Callable[[Any], None], **fields: Any) -> int:
        ...

    async def send_only(self, type_: str, **fields: Any) -> None: ...

    async def unsubscribe(self, sub_id: int) -> None: ...


class Bridge:
    """Loop-thread only. `run(conn)` serves one connection until it is cancelled or closed."""

    def __init__(
        self, browser_id: str, on_command: Callable[[Step], object],
        sleep: Callable[[float], Awaitable[None]], may_register: bool = False,
    ) -> None:
        self._id = browser_id
        self._may_register = may_register
        self._tried = False  # one browser_mod/register per process
        self._deciding = False  # `_register` is at work and logs for itself
        self._stored = False  # Browser Mod's store has arrived on this connection
        self._registered = False
        self._locked = False
        self._store = asyncio.Event()
        self._on_command = on_command
        self._sleep = sleep
        self._report: Report | None = None
        self._activity = False
        self._calm: asyncio.Future[None] | None = None
        self._steps: asyncio.Future[None] | None = None
        self._changed = asyncio.Event()
        self._warned = False

    async def run(self, conn: Conn) -> None:
        try:
            self._stored = self._registered = False
            # Set before subscribing: Browser Mod sends the store straight after the result.
            self._deciding = self._may_register and not self._tried
            sub = await conn.subscribe("browser_mod/connect", self._on_event, browserID=self._id)
            if self._deciding and await self._register(conn):
                await conn.unsubscribe(sub)
                await conn.subscribe("browser_mod/connect", self._on_event, browserID=self._id)
            log.info("bridge: connected to Browser Mod")
            sent: dict[str, Any] = {}
            while True:
                self._changed.clear()
                data = self._data()
                fresh = {key: value for key, value in data.items() if sent.get(key) != value}
                if fresh:
                    await conn.send_only("browser_mod/update", browserID=self._id, data=fresh)
                    sent = data
                await self._changed.wait()
        except CommandError:
            log.warning("bridge: Home Assistant refused browser_mod/connect; no pushed pop-ups")
        except ConnectionClosed:
            pass  # the supervisor connects again and calls run again

    async def _register(self, conn: Conn) -> bool:
        """Register the id if the store shows that it is not. True when it was registered just
        now: the caller connects again. A browser deleted in Browser Mod later stays deleted
        until the panel starts again. `run` has set `_deciding`."""
        try:
            if not await self._wait_store(lambda: self._stored):
                log.warning("bridge: Browser Mod sent no store; not registering")
                return False
            if self._registered:
                return False
            if self._locked:
                log.warning("bridge: the browser id is not registered and Browser Mod's "
                            "register is locked; not registering")
                return False
            self._tried = True
            await conn.send_only("browser_mod/register", browserID=self._id)
            if not await self._wait_store(lambda: self._registered):
                log.warning("bridge: Browser Mod did not confirm the registration")
                return False
            log.info("bridge: registered the browser id in Browser Mod")
            return True
        finally:
            self._deciding = False

    async def _wait_store(self, done: Callable[[], bool]) -> bool:
        """Wait for store events until `done()` holds, at most STORE_SECONDS."""
        limit = asyncio.ensure_future(self._sleep(STORE_SECONDS))
        try:
            while not done() and not limit.done():
                self._store.clear()
                seen = asyncio.ensure_future(self._store.wait())
                try:
                    await asyncio.wait({seen, limit}, return_when=asyncio.FIRST_COMPLETED)
                finally:
                    seen.cancel()
            return done()
        finally:
            limit.cancel()

    def report(self, report: Report) -> None:
        if report != self._report:
            self._report = report
            self._changed.set()

    def touched(self) -> None:
        self._activity = True
        self._changed.set()
        if self._calm is not None:
            self._calm.cancel()
        self._calm = asyncio.ensure_future(self._end_activity())

    async def aclose(self) -> None:
        tasks = [task for task in (self._calm, self._steps) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _end_activity(self) -> None:
        await self._sleep(ACTIVITY_SECONDS)
        self._activity = False
        self._changed.set()

    def _data(self) -> dict[str, Any]:
        report = self._report
        if report is None:
            return {}
        return {
            # Browser Mod replaces the whole "browser" map, so it is always sent whole.
            "browser": {
                "path": f"/hapanel/{report.layer}/{report.console_state}",
                "visibility": "visible" if report.screen_on else "hidden",
                "userAgent": "hapanel", "fullyKiosk": False, "darkMode": True,
                "width": report.width, "height": report.height,
            },
            "screen_on": report.screen_on,
            "screen_brightness": 255,
            "activity": self._activity,
        }

    def _on_event(self, event: Any) -> None:
        if not isinstance(event, Mapping):
            return
        result = event.get("result")
        if isinstance(result, Mapping):
            browsers = result.get("browsers")
            known = isinstance(browsers, Mapping) and self._id in browsers
            entry = browsers.get(self._id) if isinstance(browsers, Mapping) else None
            settings = result.get("settings")
            self._registered = isinstance(entry, Mapping) and entry.get("registered") is True
            self._locked = isinstance(settings, Mapping) and settings.get("lockRegister") is True
            self._stored = True
            self._store.set()
            if not self._deciding:
                if not known and not self._warned:
                    log.warning("bridge: the browser id is not registered in Browser Mod")
                self._warned = not known
        if event.get("command") is None:
            return  # the settings, or the list of this browser's entities
        try:
            command = parse(event)
        except Refused as refused:
            log.warning("bridge: refused a command: %s", refused)
            return
        if self._steps is not None:
            self._steps.cancel()  # a newer command takes over from a running sequence
            self._steps = None
        if isinstance(command, Sequence):
            self._steps = asyncio.ensure_future(self._run_steps(command))
        elif not isinstance(command, Delay):
            self._on_command(command)

    async def _run_steps(self, sequence: Sequence) -> None:
        for step in sequence.steps:
            if isinstance(step, Delay):
                await self._sleep(step.seconds)
            else:
                self._on_command(step)
