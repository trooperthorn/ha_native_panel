"""PanelRuntime on the live source against tests/fakeha.py on 127.0.0.1 (GUI-DESIGN.md 3.3, M3.3).

The runtime runs in its own thread, as in the panel; the fake server runs on the test's loop.
Time is injected: `FakeTime` owns the runtime's clock and sleep, and moves only when a test says
so (`advance`) or, for the short throttle and batch waits, inside `until` (`settle`). The token is
made up and the tests never touch another host. Every test stops the runtime with a timeout.
"""

import asyncio
import contextlib
import json
import logging
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel import shadow
from hapanel.engine import clocktext
from hapanel.engine import runtime as runtime_module
from hapanel.engine.actions.session import AlarmCode, CardAction, CardItem, DialogAnswer
from hapanel.engine.config import Config
from hapanel.engine.ha.auth import AuthLatch
from hapanel.engine.ha.calendar import week_window
from hapanel.engine.ha.history import energy_day_window
from hapanel.engine.ha.registries import Registries
from hapanel.engine.layer import Content, LayerStore
from hapanel.engine.present.frame import CONSOLE_STATE_ENTITY, UiFrame
from hapanel.engine.present.taps import item_key
from hapanel.engine.present.views import (
    ROW_EVENT,
    CalendarView,
    EnergyView,
    FlowView,
    HorizonView,
    RadarView,
    WindroseView,
)
from hapanel.engine.runtime import PanelRuntime, PanelRuntimeError, ScrollWindow, Touched
from hapanel.engine.switches import Switches
from tzfile import chicago

DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "tile", "entity": "light.kitchen"}]}],
    }]
}
CAMERA = "camera.porch"
PICTURE_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "picture-entity", "entity": CAMERA}]}],
    }]
}
IMAGE_PATH = "/api/image/serve/" + "ab" * 16 + "/512x512"
IMAGE_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [
            {"type": "picture-glance", "entities": ["light.kitchen"], "image": IMAGE_PATH}
        ]}],
    }]
}
CONFIG_RESULT = {"state": "RUNNING", "time_zone": "America/Chicago", "version": "2026.12.0"}
# WATCHDOG_USEC of 8 s: a ping every 4 s; the GUI heartbeat and the loop tick are fresh for 10 s.
WATCHDOG_USEC = "8000000"
PERIOD = 4.0
LIMIT = 30  # [offline] limited_after_seconds for the tests


def rec(state: str, **attrs: Any) -> dict[str, Any]:
    return {"s": state, "a": attrs, "c": "ctx", "lc": 1.0}


class Notifier:
    """Records every sd_notify field the runtime sends."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def ready(self) -> bool:
        self.events.append("READY=1")
        return True

    def status(self, text: str) -> bool:
        self.events.append(f"STATUS={text}")
        return True

    def watchdog(self) -> bool:
        self.events.append("WATCHDOG=1")
        return True

    def stopping(self) -> bool:
        self.events.append("STOPPING=1")
        return True

    def pings(self) -> int:
        return self.events.count("WATCHDOG=1")


class FakeTime:
    """The runtime's clock and sleep. A sleeper wakes only when time reaches its target.

    `advance` and `settle` run on the runtime's loop (the sleepers' futures belong to it), so
    a test calls them from its own loop through `asyncio.run_coroutine_threadsafe`.
    """

    def __init__(self) -> None:
        self.now = 1000.0
        self.loop: asyncio.AbstractEventLoop | None = None
        self._sleepers: list[tuple[float, asyncio.Future[None]]] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        if seconds <= 0:
            await asyncio.sleep(0)
            return
        future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._sleepers.append((self.now + seconds, future))
        await future

    async def _run(self, horizon: float) -> None:
        target = self.now + horizon
        while True:
            due = [s for s in self._sleepers if s[0] <= target]
            if not due:
                break
            chosen = min(due, key=lambda s: s[0])
            self._sleepers.remove(chosen)
            self.now = max(self.now, chosen[0])
            if not chosen[1].done():
                chosen[1].set_result(None)
            for _ in range(5):
                await asyncio.sleep(0)
        self.now = max(self.now, target)

    async def _settle(self, horizon: float) -> None:
        """Wake sleepers due within `horizon`, moving the clock only to their own wake times."""
        target = self.now + horizon
        while True:
            due = [s for s in self._sleepers if s[0] <= target]
            if not due:
                return
            chosen = min(due, key=lambda s: s[0])
            self._sleepers.remove(chosen)
            self.now = max(self.now, chosen[0])
            if not chosen[1].done():
                chosen[1].set_result(None)
            await asyncio.sleep(0)

    async def _on_loop(self, coro: Any) -> None:
        assert self.loop is not None
        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, self.loop))

    async def advance(self, seconds: float) -> None:
        await self._on_loop(self._run(seconds))

    async def settle(self, horizon: float = 0.05) -> None:
        await self._on_loop(self._settle(horizon))


class Frames:
    """A UiSink; each frame is stored with the fake server's connection count at that moment."""

    def __init__(self, fake: FakeHA) -> None:
        self._fake = fake
        self.items: list[tuple[UiFrame, int]] = []

    def on_frame(self, frame: UiFrame) -> None:
        self.items.append((frame, self._fake.connections))

    @property
    def frames(self) -> list[UiFrame]:
        return [frame for frame, _ in list(self.items)]

    def has(self, predicate: Callable[[UiFrame], bool]) -> bool:
        return any(predicate(frame) for frame in self.frames)

    def contents(self) -> list[Content]:
        return [frame.layer.content for frame in self.frames]


class Live:
    """One started live runtime with everything a test reads."""

    def __init__(
        self, runtime: PanelRuntime, fake: FakeHA, frames: Frames, time_: FakeTime,
        notifier: Notifier, state_dir: Path,
    ) -> None:
        self.runtime = runtime
        self.fake = fake
        self.frames = frames
        self.time = time_
        self.notifier = notifier
        self.state_dir = state_dir

    async def until(self, predicate: Callable[[], bool]) -> None:
        """Wait for the predicate, letting the short throttle and batch sleeps run."""
        async with asyncio.timeout(TIMEOUT):
            while not predicate():
                await self.time.settle()
                await asyncio.sleep(0)

    async def advance_until(self, predicate: Callable[[], bool]) -> None:
        """Move time 1 s at a time until the predicate holds (retries use the injected sleep)."""
        async with asyncio.timeout(TIMEOUT):
            while not predicate():
                await self.time.advance(1.0)
                await asyncio.sleep(0)

    async def push_snapshot(self, console: str = "normal") -> None:
        await self.fake.wait_command(lambda: bool(self.fake.of_type("subscribe_entities")))
        sub_id = self.fake.of_type("subscribe_entities")[-1]["id"]
        await self.fake.push(sub_id, {"a": {
            CONSOLE_STATE_ENTITY: rec(console), "light.kitchen": rec("on"),
        }})

    async def heartbeat(self) -> None:
        # `until` may move the clock past the beat's own time, so compare with the time before it.
        asked = self.time.now
        assert self.runtime.gui_heartbeat()
        await self.until(
            lambda: self.runtime.last_heartbeat is not None
            and self.runtime.last_heartbeat >= asked
        )


@pytest.fixture
def creds(tmp_path: Path) -> Path:
    directory = tmp_path / "creds"
    directory.mkdir()
    (directory / "hapanel-ha-token").write_text(TOKEN + "\n", encoding="ascii")
    return directory


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA()
    await ha.start()
    ha.results["get_config"] = lambda _d: dict(CONFIG_RESULT)
    ha.results["lovelace/config"] = lambda _d: DASHBOARD
    ha.results["get_states"] = lambda _d: []
    yield ha
    await ha.stop()


def switches(url: str | None, **over: Any) -> Switches:
    fields: dict[str, Any] = {
        "readonly": True, "actions_off": True, "bridge_off": True, "media_off": True,
        "ha_url": url, "fake": None,
    }
    fields.update(over)
    return Switches(**fields)


def build(
    fake: FakeHA, tmp_path: Path, creds: Path, time_: FakeTime, notifier: Notifier,
    frames: Frames, *, limit: int | None = LIMIT, stills: bool = False,
    now: Callable[[], datetime] | None = None, over: dict[str, Any] | None = None,
    on_dialog: Callable[[Any], None] | None = None, idle: int | None = None,
    browser_id: str | None = None, sound: bool = False, forecast_entity: str | None = None,
    register: bool = False, map_tiles: bool = False, **hooks: Any,
) -> PanelRuntime:
    config = Config(
        limited_after_seconds=limit, idle_off_seconds=idle, browser_id=browser_id,
        camera_allowlist=(CAMERA,) if stills else (),
        sound_cameras=(CAMERA,) if sound else (),
        forecast_entity=forecast_entity, bridge_register=register, map_tiles=map_tiles,
    )
    media = {"media_off": False, "media_stills": True} if stills else {}
    media.update(over or {})
    extra: dict[str, Any] = {} if now is None else {"now": now}
    return PanelRuntime(
        config, switches(fake.url, **media), tmp_path / "state", frames,
        time_.clock, sleep=time_.sleep,
        env={"CREDENTIALS_DIRECTORY": str(creds), "WATCHDOG_USEC": WATCHDOG_USEC},
        notifier=notifier, on_dialog=on_dialog, **hooks, **extra,
    )


@contextlib.asynccontextmanager
async def running(
    fake: FakeHA, tmp_path: Path, creds: Path, *, limit: int | None = LIMIT, stills: bool = False,
    now_at: datetime | None = None, over: dict[str, Any] | None = None,
    on_dialog: Callable[[Any], None] | None = None, idle: int | None = None, **hooks: Any,
) -> AsyncIterator[Live]:
    """A started runtime; stopped and joined with a timeout on the way out. With `now_at` the
    runtime's wall clock starts there and moves with the injected clock."""
    time_, notifier, frames = FakeTime(), Notifier(), Frames(fake)
    now = None if now_at is None else (lambda: now_at + timedelta(seconds=time_.now - 1000.0))
    runtime = build(
        fake, tmp_path, creds, time_, notifier, frames, limit=limit, stills=stills, now=now,
        over=over, on_dialog=on_dialog, idle=idle, **hooks,
    )
    await asyncio.to_thread(runtime.start)
    time_.loop = runtime._loop  # noqa: SLF001  (the tests drive the runtime's own loop)
    try:
        yield Live(runtime, fake, frames, time_, notifier, tmp_path / "state")
    finally:
        await asyncio.to_thread(runtime.stop, 5.0)
        assert not any(t.name == runtime_module.THREAD_NAME for t in threading.enumerate())
        # A task of an open pop-up that outlives the loop is logged in some later test.
        assert runtime._popup._expiry is None and runtime._popup._pump is None  # noqa: SLF001


@pytest.fixture
async def live(fake: FakeHA, tmp_path: Path, creds: Path) -> AsyncIterator[Live]:
    async with running(fake, tmp_path, creds) as harness:
        yield harness


def layer_json(state_dir: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((state_dir / "layer.json").read_text(encoding="ascii"))
    return data


# -- boot ---------------------------------------------------------------------------------


async def test_boot_is_limited_before_any_connection(live: Live) -> None:
    first, connections = live.frames.items[0]
    assert first.layer.content is Content.LIMITED
    assert first.layer.conn_state == "connecting"
    assert connections == 0  # the frame was drawn before the socket opened
    assert first.tree is None
    assert live.notifier.events[0] == "READY=1"


async def test_boot_is_locked_from_a_persisted_locked_state(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    LayerStore(tmp_path / "state" / "layer.json").save("away", datetime.now(UTC))
    async with running(fake, tmp_path, creds) as harness:
        first, connections = harness.frames.items[0]
        assert first.layer.content is Content.LOCKED
        assert connections == 0


async def test_boot_is_locked_when_model_json_is_unreadable(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "model.json").write_bytes(b"{not json")  # read before the network
    async with running(fake, tmp_path, creds) as harness:
        first, connections = harness.frames.items[0]
        assert first.layer.content is Content.LOCKED
        assert connections == 0


# -- fresh data ---------------------------------------------------------------------------


async def test_full_only_after_a_fresh_console_state_and_layer_json_is_written(
    live: Live,
) -> None:
    await live.until(lambda: live.frames.has(lambda f: f.layer.conn_state == "connected"))
    # Connected and the model imported, but no console_state yet: never FULL.
    assert Content.FULL not in live.frames.contents()
    assert not (live.state_dir / "layer.json").exists()
    await live.push_snapshot("normal")
    await live.until(lambda: live.frames.has(lambda f: f.layer.content is Content.FULL))
    full = next(f for f in live.frames.frames if f.layer.content is Content.FULL)
    assert full.tree is not None  # the first FULL frame carries the cards
    assert full.layer.reconnecting is False
    data = layer_json(live.state_dir)
    assert data["console_state"] == "normal"
    assert data["version"] == 1
    # The model imported from the dashboard was saved for the next boot.
    assert (live.state_dir / "model.json").is_file()


async def test_a_locked_console_state_is_written_and_shown_locked(live: Live) -> None:
    await live.push_snapshot("away")
    await live.until(lambda: live.frames.has(lambda f: f.layer.content is Content.LOCKED))
    assert layer_json(live.state_dir)["console_state"] == "away"
    assert Content.FULL not in live.frames.contents()


# -- reconnect and the offline limit ------------------------------------------------------


async def test_reconnect_marker_then_fresh_data_clears_it(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    async with running(fake, tmp_path, creds, limit=None) as live:
        await live.push_snapshot("normal")
        await live.until(lambda: live.frames.has(lambda f: f.layer.content is Content.FULL))
        fake.upgrade_status = 500  # the retries fail until the test lets one through
        await fake.drop()
        await live.time.advance(1.0)  # the 1 s timer re-resolves the layer; stale is now known
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.reconnecting and f.conn.stale)
        )
        marked = next(f for f in live.frames.frames if f.layer.reconnecting)
        assert marked.layer.content is Content.FULL  # the values stay
        assert marked.layer.last_fresh is not None  # "reconnecting since" has its time
        assert marked.conn.stale is True
        assert marked.conn.last_fresh == marked.layer.last_fresh
        fake.upgrade_status = None
        await live.advance_until(lambda: len(fake.of_type("subscribe_entities")) >= 2)
        await live.push_snapshot("normal")
        # The snapshot equals the stored values, so no change event follows: the 1 s timer
        # is what clears the marker.
        await live.advance_until(lambda: live.frames.frames[-1].layer.reconnecting is False)
        assert live.frames.frames[-1].layer.content is Content.FULL


async def test_limited_after_the_offline_limit(live: Live) -> None:
    await live.push_snapshot("normal")
    await live.until(lambda: live.frames.has(lambda f: f.layer.content is Content.FULL))
    live.fake.upgrade_status = 500  # every reconnect attempt fails
    await live.fake.drop()
    await live.time.advance(1.0)
    await live.until(
        lambda: live.frames.has(lambda f: f.layer.content is Content.FULL and f.layer.reconnecting)
    )
    await live.time.advance(LIMIT - 10)
    await live.until(lambda: live.frames.frames[-1].layer.content is Content.FULL)
    assert live.frames.frames[-1].layer.reconnecting is True  # still inside the limit
    await live.time.advance(20)
    await live.until(lambda: live.frames.frames[-1].layer.content is Content.LIMITED)
    assert live.frames.frames[-1].tree is None


async def test_no_limit_when_the_limit_is_never(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    async with running(fake, tmp_path, creds, limit=None) as live:
        await live.push_snapshot("normal")
        await live.until(lambda: live.frames.has(lambda f: f.layer.content is Content.FULL))
        fake.upgrade_status = 500
        await fake.drop()
        await live.time.advance(1.0)
        await live.until(lambda: live.frames.frames[-1].layer.reconnecting)
        await live.time.advance(5000)
        await live.until(lambda: live.frames.frames[-1].layer.reconnecting)
        assert live.frames.frames[-1].layer.content is Content.FULL


# -- latched and refused ------------------------------------------------------------------


async def test_a_latched_panel_shows_its_screen_stays_up_and_keeps_pinging(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.reject_auth = True  # auth_invalid: the supervisor latches and stops reconnecting
    async with running(fake, tmp_path, creds) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
        assert AuthLatch(live.state_dir / "auth-latch.json").is_latched_for(TOKEN)
        # The runtime is still up: it takes input and keeps feeding the watchdog.
        assert live.runtime.ui_input(runtime_module.UiInput("probe"))
        before = live.notifier.pings()
        for _ in range(5):
            await live.heartbeat()
            await live.time.advance(PERIOD)
        assert live.notifier.pings() >= before + 4
        assert "STOPPING=1" not in live.notifier.events
        assert live.frames.frames[-1].layer.content is Content.TOKEN_REJECTED


async def test_a_dead_gui_stops_the_pings_even_while_latched(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.reject_auth = True
    async with running(fake, tmp_path, creds) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
        await live.heartbeat()
        await live.time.advance(PERIOD)
        assert live.notifier.pings() >= 1
        # No further beats: past 10 s the GUI gate closes while the engine loop ticks on.
        await live.time.advance(12.0)
        settled = live.notifier.pings()
        await live.time.advance(3 * PERIOD)
        assert live.notifier.pings() == settled


async def test_a_prelatched_token_never_connects_and_the_panel_stays_up(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    AuthLatch(tmp_path / "state" / "auth-latch.json").latch(TOKEN, datetime.now(UTC))
    async with running(fake, tmp_path, creds) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
        assert fake.connections == 0
        assert live.runtime.ui_input(runtime_module.UiInput("probe"))  # the loop is alive


async def test_an_admin_token_shows_its_screen_without_exit(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.is_admin = True
    async with running(fake, tmp_path, creds) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.ADMIN_REFUSED)
        )
        assert live.runtime.ui_input(runtime_module.UiInput("probe"))
        assert "STOPPING=1" not in live.notifier.events


# -- notify, constructor rules, logging ---------------------------------------------------


async def test_status_follows_the_connection_and_stopping_is_last(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    async with running(fake, tmp_path, creds) as live:
        await live.until(lambda: "STATUS=connected" in live.notifier.events)
        events = live.notifier.events
    assert events[0] == "READY=1"
    assert "STATUS=connecting" in events
    assert events[-1] == "STOPPING=1"


async def test_the_token_is_never_logged(live: Live, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        await live.push_snapshot("normal")
        await live.until(lambda: live.frames.has(lambda f: f.layer.content is Content.FULL))
        live.fake.reject_auth = True
        await live.fake.drop()
        await live.advance_until(  # the retry waits on the injected sleep
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
    assert TOKEN not in caplog.text
    assert live.fake.url not in caplog.text


async def test_the_panel_subscribes_to_an_entity_named_only_by_a_section_visibility(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: {
        "views": [{
            "path": "home", "type": "sections",
            "sections": [{
                "visibility": [
                    {"condition": "state", "entity": "input_boolean.guest", "state": "on"}
                ],
                "cards": [{"type": "tile", "entity": "light.kitchen"}],
            }],
        }]
    }
    async with running(fake, tmp_path, creds) as harness:
        await harness.fake.wait_command(lambda: bool(harness.fake.of_type("subscribe_entities")))
        ids = harness.fake.of_type("subscribe_entities")[0]["entity_ids"]
    assert "input_boolean.guest" in ids
    assert "light.kitchen" in ids


async def test_the_panel_subscribes_to_the_sun_for_a_horizon_card(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: {
        "views": [{
            "path": "home", "type": "sections",
            "sections": [{"cards": [{"type": "custom:horizon-card"}]}],
        }]
    }
    async with running(fake, tmp_path, creds) as harness:
        await harness.fake.wait_command(lambda: bool(harness.fake.of_type("subscribe_entities")))
        assert "sun.sun" in harness.fake.of_type("subscribe_entities")[0]["entity_ids"]


def test_state_file_names_match_the_shadow() -> None:
    assert runtime_module.MODEL_FILE == shadow.MODEL_FILE
    assert runtime_module.LATCH_FILE == shadow.LATCH_FILE


def test_media_on_and_stills_are_accepted(tmp_path: Path, creds: Path) -> None:
    url = "ws://127.0.0.1:1/api/websocket"
    env = {"CREDENTIALS_DIRECTORY": str(creds)}
    PanelRuntime(Config(), switches(url, media_off=False), tmp_path, Frames(FakeHA()), env=env)
    PanelRuntime(
        Config(), switches(url, media_off=False, media_stills=True), tmp_path,
        Frames(FakeHA()), env=env,
    )


@pytest.mark.parametrize(
    ("url", "env_ok", "state_dir_ok", "text"),
    [
        (None, True, True, "no HA address"),
        ("ws://127.0.0.1:1/api/websocket", False, True, "needs the process environment"),
        ("ws://127.0.0.1:1/api/websocket", True, False, "needs a state directory"),
    ],
)
def test_live_inputs_are_checked_before_anything_runs(
    url: str | None, env_ok: bool, state_dir_ok: bool, text: str, tmp_path: Path, creds: Path
) -> None:
    with pytest.raises(PanelRuntimeError, match=text):
        PanelRuntime(
            Config(), switches(url), tmp_path if state_dir_ok else None, Frames(FakeHA()),
            env={"CREDENTIALS_DIRECTORY": str(creds)} if env_ok else None,
        )


def test_a_missing_token_is_refused_without_naming_a_value(tmp_path: Path) -> None:
    with pytest.raises(PanelRuntimeError) as info:
        PanelRuntime(
            Config(), switches("ws://127.0.0.1:1/api/websocket"), tmp_path, Frames(FakeHA()),
            env={},
        )
    assert "CREDENTIALS_DIRECTORY" in str(info.value)
    assert "127.0.0.1" not in str(info.value)


async def test_the_first_full_frame_after_the_translation_fetch_holds_translated_text(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: {
        "views": [{
            "path": "home", "type": "sections",
            "sections": [{"cards": [{"type": "tile", "entity": "binary_sensor.front_door"}]}],
        }]
    }
    fake.results["frontend/get_translations"] = lambda d: {"resources": (
        {"component.binary_sensor.entity_component.door.state.on": "Open"}
        if d["category"] == "entity_component" else {}
    )}
    async with running(fake, tmp_path, creds) as live:
        await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
        sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
        await live.fake.push(sub_id, {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"),
            "binary_sensor.front_door": rec("on", device_class="door"),
        }})
        await live.until(lambda: live.frames.has(lambda f: f.layer.content is Content.FULL))
        full = next(f for f in live.frames.frames if f.layer.content is Content.FULL)
        assert full.tree is not None
        assert [view.state_text for view in full.views] == ["Open"]
        assert [c["category"] for c in live.fake.of_type("frontend/get_translations")] == [
            "entity_component", "entity",
        ]


async def test_a_live_theme_gives_cards_its_page_colour_and_off_rooms_its_card_off(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    room = {"type": "custom:bubble-card", "card_type": "button", "button_type": "state"}
    fake.results["lovelace/config"] = lambda _d: {
        "views": [{
            "path": "home", "type": "sections",
            "sections": [{"cards": [
                {"type": "tile", "entity": "light.kitchen"},
                {"type": "tile", "entity": "light.den"},
                {"type": "markdown", "content": "x"},
                {**room, "entity": "light.kitchen"},
                {**room, "entity": "light.den"},
            ]}],
        }]
    }
    fake.results["frontend/get_themes"] = lambda _d: {
        "themes": {"night": {
            "primary-background-color": "#102030", "card-background-color": "#405060",
            "card-on": "#708090", "card-off": "#0a0b0c",
        }},
        "default_theme": "night", "default_dark_theme": None, "theme": "night",
    }
    async with running(fake, tmp_path, creds) as live:
        await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
        sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
        await live.fake.push(sub_id, {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"),
            "light.kitchen": rec("on"), "light.den": rec("off"),
        }})

        def themed() -> list[UiFrame]:
            return [f for f in live.frames.frames
                    if f.tree is not None and f.theme is not None
                    and f.theme.page_background == "#102030"
                    and f.layer.content is Content.FULL]

        await live.until(lambda: bool(themed()))
        full = themed()[-1]
        assert (full.theme.card_background, full.theme.card_on) == ("#102030", "#102030")
        assert [view.style.background for view in full.views] == [
            "#102030", "#102030", "#102030", "#102030", "#0a0b0c",
        ]


# -- stills (M3.7 stills-poll) --------------------------------------------------------------

STILL = (
    b"\xff\xd8\xff\xe0\x00\x04JF\xff\xc0\x00\x0b\x08\x00\x08\x00\x08\x01\x01\x11\x00"
    b"\xff\xda\x00\x03\x00\xff\xd9"
)


@contextlib.asynccontextmanager
async def stills_panel(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> AsyncIterator[Live]:
    """A live panel with stills allowed, showing one camera, FULL and with a window over it."""
    fake.results["lovelace/config"] = lambda _d: PICTURE_DASHBOARD
    fake.still_body = STILL
    async with running(fake, tmp_path, creds, stills=True) as live:
        await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
        sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
        await live.fake.push(sub_id, {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"), CAMERA: rec("idle", friendly_name="Porch"),
        }})
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        assert live.runtime.ui_input(ScrollWindow(0.0, 100000.0))
        yield live


async def test_a_live_still_is_fetched_with_the_bearer_header_and_sent_as_a_still_delta(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    async with stills_panel(fake, tmp_path, creds) as live:
        await live.advance_until(lambda: live.frames.has(lambda f: bool(f.stills)))
        frame = next(f for f in live.frames.frames if f.stills)
        assert frame.layer.content is Content.FULL
        assert frame.stills[0].data == STILL and frame.stills[0].generation == 1
        assert fake.still_requests == [
            {"path": f"/api/camera_proxy/{CAMERA}", "query": "", "has_auth": True}
        ]
        await live.time.advance(5.0)  # inside the refresh interval: no second request
        assert len(fake.still_requests) == 1
        await live.advance_until(lambda: len(fake.still_requests) == 2)
        await live.advance_until(lambda: sum(bool(f.stills) for f in live.frames.frames) == 2)
        assert [f.stills[0].generation for f in live.frames.frames if f.stills] == [1, 2]
        fetcher = live.runtime._fetcher  # noqa: SLF001
    assert fetcher is not None and fetcher._session is None  # noqa: SLF001  (closed on stop)


async def test_a_wrong_content_type_is_refused_and_sends_no_still(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.still_headers = {"Content-Type": "text/html"}
    async with stills_panel(fake, tmp_path, creds) as live:
        await live.advance_until(lambda: bool(fake.still_requests))
        await live.time.advance(3.0)
        assert not live.frames.has(lambda f: bool(f.stills))
        assert live.frames.frames[-1].layer.content is Content.FULL


async def test_a_401_on_a_still_latches_shows_the_token_screen_and_stops_all_traffic(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.still_status = 401
    async with stills_panel(fake, tmp_path, creds) as live:
        await live.advance_until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
        assert AuthLatch(live.state_dir / "auth-latch.json").is_latched_for(TOKEN)
        assert len(fake.still_requests) == 1
        await live.time.advance(60.0)
        assert len(fake.still_requests) == 1
        assert live.runtime.ui_input(runtime_module.UiInput("probe"))  # no exit
        assert "STOPPING=1" not in live.notifier.events
        assert live.frames.frames[-1].layer.content is Content.TOKEN_REJECTED
        assert not live.frames.has(lambda f: bool(f.stills))


async def test_a_still_is_never_requested_while_stills_are_off(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: PICTURE_DASHBOARD
    fake.still_body = STILL
    async with running(fake, tmp_path, creds) as live:
        await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
        sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
        await live.fake.push(sub_id, {"a": {CONSOLE_STATE_ENTITY: rec("normal")}})
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        assert live.runtime.ui_input(ScrollWindow(0.0, 100000.0))
        await live.time.advance(30.0)
        assert fake.still_requests == []
        assert live.runtime._fetcher is None  # noqa: SLF001

# -- statistics (M3.8 stats-wire) -------------------------------------------------------------

STAT_ID = "sensor.power"
STAT_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{
            "type": "statistics-graph", "entities": [STAT_ID], "stat_types": "mean",
            "days_to_show": 2,
        }]}],
    }]
}
STAT_NOW = datetime(2026, 12, 20, 13, 19, 30, tzinfo=UTC)  # 30 s before the next HH:20


def _stat_result(values: list[float]) -> dict[str, Any]:
    """A statistics_during_period result: hourly entries ending an hour before STAT_NOW."""
    end = int((STAT_NOW - timedelta(hours=1)).timestamp() * 1000)
    rows = [
        {"start": end - 3_600_000 * (len(values) - 1 - i), "mean": v} for i, v in enumerate(values)
    ]
    return {STAT_ID: rows, "sensor.not_in_the_model": [{"start": end, "mean": 9.0}]}


def _series_deltas(frames: Frames) -> list[Any]:
    out = []
    for frame in frames.frames:
        for card in frame.cards:
            series = dict(card.changes).get("series")
            if series and any(s.polylines for s in series):
                out.append(series)
    return out


async def test_a_statistics_result_reaches_the_frame_as_graph_deltas(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    answers = [{}, _stat_result([1.0, 3.0, 2.0, 5.0])]  # empty at the hand-off, data at 13:20
    fake.results["lovelace/config"] = lambda _d: STAT_DASHBOARD
    fake.results["recorder/statistics_during_period"] = lambda _d: (
        answers.pop(0) if len(answers) > 1 else answers[0]
    )
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.push_snapshot()
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        await live.fake.wait_command(
            lambda: bool(live.fake.of_type("recorder/statistics_during_period"))
        )
        assert _series_deltas(live.frames) == []  # nothing yet: the first answer was empty
        await live.advance_until(
            lambda: len(live.fake.of_type("recorder/statistics_during_period")) >= 2
        )
        await live.until(lambda: bool(_series_deltas(live.frames)))
        (series, *_rest) = _series_deltas(live.frames)
        assert len(series) == 1 and len(series[0].polylines) == 1
        asked = live.fake.of_type("recorder/statistics_during_period")
        assert all(c["statistic_ids"] == [STAT_ID] for c in asked)
        assert all(c["types"] == ["mean"] and c["period"] == "hour" for c in asked)
        assert all("end_time" not in c and "units" not in c for c in asked)
        assert live.frames.frames[-1].layer.content is Content.FULL


async def test_nothing_is_fetched_while_the_token_is_latched(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: STAT_DASHBOARD
    (tmp_path / "state").mkdir()
    AuthLatch(tmp_path / "state" / "auth-latch.json").latch(TOKEN, datetime.now(UTC))
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
        await live.time.advance(7200.0)
        assert fake.connections == 0
        assert fake.of_type("recorder/statistics_during_period") == []



# -- energy (M3.9 energy-wire) ----------------------------------------------------------------

ENERGY_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "energy-usage-graph"}]}],
    }]
}
ENERGY_PREFS = {"energy_sources": [
    {"type": "grid", "flow_from": [{"stat_energy_from": "sensor.grid_in"}], "flow_to": []},
    {"type": "solar", "stat_energy_from": "sensor.solar_in"},
]}


def _energy_result() -> dict[str, Any]:
    """Hourly `change` entries for 08:00 to 12:00 of STAT_NOW's day."""
    first = int(datetime(2026, 12, 20, 8, tzinfo=UTC).timestamp() * 1000)
    return {
        "sensor.grid_in": [{"start": first + 3_600_000 * i, "change": 1.0 + i} for i in range(5)],
        "sensor.solar_in": [{"start": first + 3_600_000 * i, "change": 0.5 * i} for i in range(5)],
    }


def _frame_bars(frame: UiFrame) -> Any:
    """The bars a frame carries: in an energy view of a tree frame or as a card delta."""
    bars = [v.bars for v in frame.views if isinstance(v, EnergyView) and v.bars]
    bars += [dict(c.changes)["bars"] for c in frame.cards if dict(c.changes).get("bars")]
    return bars


def _energy_deltas(frames: Frames) -> list[Any]:
    return [b for frame in frames.frames for b in _frame_bars(frame)]


async def test_an_energy_result_reaches_the_frame_as_energy_deltas(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: ENERGY_DASHBOARD
    fake.results["energy/get_prefs"] = lambda _d: ENERGY_PREFS
    fake.results["recorder/statistics_during_period"] = lambda _d: _energy_result()
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.push_snapshot()
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        await live.until(lambda: bool(_energy_deltas(live.frames)))
        asked = live.fake.of_type("recorder/statistics_during_period")
        assert asked and asked[0]["statistic_ids"] == ["sensor.grid_in", "sensor.solar_in"]
        assert asked[0]["types"] == ["change"] and asked[0]["period"] == "hour"
        assert len(live.fake.of_type("energy/get_prefs")) >= 1
        assert live.frames.frames[-1].layer.content is Content.FULL


async def test_a_refetch_with_the_same_energy_result_sends_no_frame(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: ENERGY_DASHBOARD
    fake.results["energy/get_prefs"] = lambda _d: ENERGY_PREFS
    fake.results["recorder/statistics_during_period"] = lambda _d: _energy_result()
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.push_snapshot()
        await live.until(lambda: bool(_energy_deltas(live.frames)))
        await live.advance_until(lambda: len(live.fake.of_type("energy/get_prefs")) >= 2)
        await live.until(lambda: len(live.fake.of_type("recorder/statistics_during_period")) >= 2)
        first = next(i for i, f in enumerate(live.frames.frames) if _frame_bars(f))
        before = len(live.frames.frames)
        await live.time.advance(1.0)
        # The same result again changed nothing: no new frame carries energy data or a card delta
        # (the 1 s layer timer may still offer a frame of its own).
        assert not any(_frame_bars(f) for f in live.frames.frames[before:])
        assert len(_energy_deltas(live.frames)) == 1
        assert not any(f.cards for f in live.frames.frames[first + 1:])


async def test_no_energy_is_fetched_while_the_token_is_latched(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: ENERGY_DASHBOARD
    (tmp_path / "state").mkdir()
    AuthLatch(tmp_path / "state" / "auth-latch.json").latch(TOKEN, datetime.now(UTC))
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
        await live.time.advance(7200.0)
        assert fake.connections == 0
        assert fake.of_type("energy/get_prefs") == []
        assert fake.of_type("recorder/statistics_during_period") == []


# -- wind history (M3.10 wind-runtime) --------------------------------------------------------

WIND_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{
            "type": "custom:windrose-card", "title": "Wind",
            "wind_direction_entity": {"entity": "sensor.wind_dir"},
            "windspeed_entities": [{"entity": "sensor.wind_spd"}],
        }]}],
    }]
}


def _wind_result(data: dict[str, Any]) -> dict[str, Any]:
    """HA-shaped compressed rows: a northerly then easterly wind, every 10 minutes."""
    first = STAT_NOW.timestamp() - 3600
    rows = [(first + 600 * i, "0" if i < 3 else "90", "4.0") for i in range(6)]
    return {
        "sensor.wind_dir": [{"s": d, "lu": t} for t, d, _ in rows],
        "sensor.wind_spd": [{"s": s, "lu": t} for t, _, s in rows],
    }


async def _push_wind_snapshot(live: Live) -> None:
    await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
    sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
    await live.fake.push(sub_id, {"a": {
        CONSOLE_STATE_ENTITY: rec("normal"),
        "sensor.wind_dir": rec("90", unit_of_measurement="deg"),
        "sensor.wind_spd": rec("4.0", unit_of_measurement="m/s"),
    }})


def _frame_rose_data(frame: UiFrame) -> list[bool]:
    out = [v.has_data for v in frame.views if isinstance(v, WindroseView)]
    out += [
        bool(changes["has_data"])
        for c in frame.cards if "has_data" in (changes := dict(c.changes))
    ]
    return out


def _rose_data(frames: Frames) -> list[bool]:
    """`has_data` of every windrose view in the tree frames and of every windrose card delta."""
    return [d for f in frames.frames for d in _frame_rose_data(f)]


async def test_a_history_result_reaches_the_frame_as_windrose_deltas(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: WIND_DASHBOARD
    fake.results["history/history_during_period"] = _wind_result
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await _push_wind_snapshot(live)
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        await live.until(lambda: True in _rose_data(live.frames))
        asked = live.fake.of_type("history/history_during_period")
        assert sorted(a["entity_ids"][0] for a in asked) == ["sensor.wind_dir", "sensor.wind_spd"]
        assert all(a["minimal_response"] and a["no_attributes"] for a in asked)
        assert live.frames.frames[-1].layer.content is Content.FULL


async def test_a_refetch_with_the_same_history_result_sends_no_frame(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: WIND_DASHBOARD
    fake.results["history/history_during_period"] = _wind_result
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await _push_wind_snapshot(live)
        await live.until(lambda: True in _rose_data(live.frames))
        first = next(i for i, f in enumerate(live.frames.frames) if True in _frame_rose_data(f))
        count = len(live.fake.of_type("history/history_during_period"))
        await live.advance_until(
            lambda: len(live.fake.of_type("history/history_during_period")) >= 2 * count
        )
        # Let every second answer arrive and be handled, with time moving on after it.
        for _ in range(5):
            await live.time.advance(1.0)
            await live.time.settle()
            await asyncio.sleep(0)
        # The same answer changed nothing: after the first data frame no frame has a card delta.
        assert sum(1 for f in live.frames.frames if True in _frame_rose_data(f)) == 1
        assert not any(f.cards for f in live.frames.frames[first + 1:])


async def test_no_history_is_fetched_while_the_token_is_latched(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: WIND_DASHBOARD
    (tmp_path / "state").mkdir()
    AuthLatch(tmp_path / "state" / "auth-latch.json").latch(TOKEN, datetime.now(UTC))
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
        await live.time.advance(7200.0)
        assert fake.connections == 0
        assert fake.of_type("history/history_during_period") == []


async def test_a_rebuilt_presenter_is_given_the_stored_history_snapshot(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: WIND_DASHBOARD
    fake.results["history/history_during_period"] = _wind_result
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await _push_wind_snapshot(live)
        runtime = live.runtime
        await live.until(lambda: runtime._history is not None)  # noqa: SLF001
        stored = runtime._history  # noqa: SLF001
        presenter = runtime._new_presenter(Registries())  # noqa: SLF001
        assert presenter._history is stored  # noqa: SLF001


def test_every_presenter_of_the_runtime_shares_the_radar_pairs_already_warned_about(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    # A pop-up or view surface gets a new presenter at each opening (`PopupSurface.open`).
    time_ = FakeTime()
    runtime = build(fake, tmp_path, creds, time_, Notifier(), Frames(fake))
    main = runtime._new_presenter(Registries())  # noqa: SLF001
    surface = runtime._new_presenter(Registries(), None, lambda _update: None, 1)  # noqa: SLF001
    assert main._radar_warned is surface._radar_warned  # noqa: SLF001


# -- sun (M3.10 horizon-view) -----------------------------------------------------------------

HORIZON_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "custom:horizon-card", "title": "Sun"}]}],
    }]
}
SUN_UPDATED = datetime(2026, 12, 20, 18, 0, tzinfo=UTC).timestamp()  # noon in the fake's zone


def _sun_record(updated: float, rising: str, setting: str) -> dict[str, Any]:
    record = rec("above_horizon", next_rising=rising, next_setting=setting)
    record["lu"] = updated
    return record


def _horizons(frames: Frames) -> list[HorizonView]:
    return [v for f in frames.frames for v in f.views if isinstance(v, HorizonView)]


def _horizon_deltas(frames: Frames) -> list[dict[str, Any]]:
    deltas = [dict(c.changes) for f in frames.frames for c in f.cards]
    return [d for d in deltas if "next_text" in d]


@pytest.fixture
def chicago_zone(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The fake's zone built in memory, as the host may have no tz database (Windows). The
    yielded list holds every zone key asked for."""
    keys: list[str] = []

    def open_zone(key: str) -> Any:
        keys.append(key)
        return chicago()

    monkeypatch.setattr(clocktext, "_open_zone", open_zone)
    clocktext._zone.cache_clear()  # noqa: SLF001
    yield keys
    clocktext._zone.cache_clear()  # noqa: SLF001


@pytest.mark.usefixtures("chicago_zone")
async def test_a_pushed_sun_event_reaches_the_frame_in_the_ha_zone(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: HORIZON_DASHBOARD
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
        command = live.fake.of_type("subscribe_entities")[-1]
        assert "sun.sun" in command["entity_ids"]  # E11: a live horizon card needs it
        await live.fake.push(command["id"], {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"),
            "sun.sun": _sun_record(
                SUN_UPDATED, "2026-12-21T13:25:00+00:00", "2026-12-20T22:23:00+00:00"
            ),
        }})
        await live.until(lambda: any(v.has_data for v in _horizons(live.frames)))
        view = next(v for v in _horizons(live.frames) if v.has_data)
        assert (view.sunrise_text, view.sunset_text) == ("7:25 AM", "4:23 PM")  # America/Chicago
        assert view.next_text == "Sunset 4:23 PM" and view.has_marker
        # A later sun.sun event moves only the horizon card's fields.
        await live.fake.push(command["id"], {"c": {"sun.sun": {"+": {
            "lu": SUN_UPDATED + 3 * 3600,
            "a": {"next_setting": "2026-12-21T22:24:00+00:00"},
            "s": "below_horizon",
        }}}})
        await live.until(lambda: bool(_horizon_deltas(live.frames)))
        changes = _horizon_deltas(live.frames)[-1]
        assert changes["sunset_text"] == "4:24 PM" and changes["next_text"] == "Sunrise 7:25 AM"
        assert live.frames.frames[-1].layer.content is Content.FULL


# -- power flow (M3.10 flow-view) --------------------------------------------------------------

FLOW_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{
            "type": "custom:power-flow-card-plus", "title": "Flow",
            "entities": {
                "grid": {"entity": "sensor.grid"}, "solar": {"entity": "sensor.solar"},
                "home": {"subtract_individual": True},
                "individual": [{"entity": "sensor.dev"}],
            },
        }]}],
    }]
}


def _flows(frames: Frames) -> list[FlowView]:
    return [v for f in frames.frames for v in f.views if isinstance(v, FlowView)]


async def test_flow_node_values_follow_pushed_events_without_a_new_command(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: FLOW_DASHBOARD
    async with running(fake, tmp_path, creds) as live:
        await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
        command = live.fake.of_type("subscribe_entities")[-1]
        assert {"sensor.grid", "sensor.solar", "sensor.dev"} <= set(command["entity_ids"])
        await live.fake.push(command["id"], {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"),
            "sensor.grid": rec("300", unit_of_measurement="W"),
            "sensor.solar": rec("1.2", unit_of_measurement="kW"),
            "sensor.dev": rec("100", unit_of_measurement="W"),
        }})
        await live.until(lambda: any(v.has_data for v in _flows(live.frames)))
        view = next(v for v in _flows(live.frames) if v.has_data)
        assert {n.key: n.value_text for n in view.nodes} == {
            "grid": "In 300 W", "solar": "1.2 kW", "home": "1.4 kW",
            "individual0": "100 W",
        }
        sent = len(live.fake.commands)
        await live.fake.push(command["id"], {"c": {"sensor.grid": {"+": {"s": "unavailable"}}}})
        await live.until(lambda: any(
            "nodes" in dict(c.changes) for f in live.frames.frames for c in f.cards
        ))
        changes = [dict(c.changes) for f in live.frames.frames for c in f.cards
                   if "nodes" in dict(c.changes)][-1]
        assert set(changes) == {"nodes", "edges"}
        assert not any(e.seconds for e in changes["edges"][:2])  # the dots stop
        nodes = {n.key: n for n in changes["nodes"]}
        assert nodes["grid"].value_text == "Unavailable" and not nodes["grid"].available
        assert nodes["home"].value_text == "Unknown"  # never a partial sum
        new = [c["type"] for c in live.fake.commands[sent:]]
        assert new == []  # a pushed event sends no command at all
        assert not live.fake.of_type("history/history_during_period")
        assert live.frames.frames[-1].layer.content is Content.FULL


# -- calendar (M3.9 calendar-wire) ------------------------------------------------------------

CALENDAR_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [
            {"type": "calendar", "entities": ["calendar.home", "calendar.work"]},
            {"type": "tile", "entity": "calendar.not_a_calendar_card"},
        ]}],
    }]
}


def _calendar_texts(frames: Frames) -> list[str]:
    """The summaries of every event row any frame carried, as a tree view or as a card delta."""
    rows: list[Any] = []
    for frame in frames.frames:
        for view in frame.views:
            if isinstance(view, CalendarView):
                rows += view.rows
        for card in frame.cards:
            rows += dict(card.changes).get("rows", ())
    return [r.text for r in rows if r.kind == ROW_EVENT]


async def test_a_pushed_calendar_event_reaches_the_frame_as_calendar_deltas(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: CALENDAR_DASHBOARD
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.push_snapshot()
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        await live.fake.wait_command(
            lambda: len(live.fake.of_type("calendar/event/subscribe")) >= 2
        )
        assert _calendar_texts(live.frames) == []
        sub_id = live.fake.of_type("calendar/event/subscribe")[0]["id"]
        await live.fake.push(sub_id, {"events": [{
            "start": "2026-12-21T15:00:00+00:00", "end": "2026-12-21T16:00:00+00:00",
            "summary": "<b>Dentist</b>",
        }]})
        await live.until(lambda: bool(_calendar_texts(live.frames)))
        assert _calendar_texts(live.frames) == ["<b>Dentist</b>"]  # plain text, markup literal
        deltas = [dict(c.changes) for f in live.frames.frames for c in f.cards]
        assert any("rows" in d for d in deltas)
        assert live.frames.frames[-1].layer.content is Content.FULL


async def test_nothing_is_subscribed_to_a_calendar_while_the_token_is_latched(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: CALENDAR_DASHBOARD
    (tmp_path / "state").mkdir()
    AuthLatch(tmp_path / "state" / "auth-latch.json").latch(TOKEN, datetime.now(UTC))
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
        await live.time.advance(7200.0)
        assert fake.connections == 0
        assert fake.of_type("calendar/event/subscribe") == []


async def test_only_the_models_calendar_ids_are_subscribed(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: CALENDAR_DASHBOARD
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.push_snapshot()
        await live.fake.wait_command(
            lambda: len(live.fake.of_type("calendar/event/subscribe")) >= 2
        )
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        asked = live.fake.of_type("calendar/event/subscribe")
        assert [c["entity_id"] for c in asked] == ["calendar.home", "calendar.work"]
        # The week of the zone Home Assistant reported (the host's tz data decides its offset).
        window = week_window(STAT_NOW, CONFIG_RESULT["time_zone"])
        assert asked[0]["start"] == window[0].isoformat()
        assert asked[0]["end"] == window[1].isoformat()


# -- forecast (M3.11 forecast-wire) -----------------------------------------------------------

HOME = "weather.home"
OTHER = "weather.other"
FORECAST_DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [
            {"type": "weather-forecast", "entity": HOME},
            {"type": "weather-forecast", "entity": OTHER},
            {"type": "custom:weatherwise-card", "title": "Radar"},
        ]}],
    }]
}
HOURLY, TWICE_DAILY = 2, 4
FORECAST_START = datetime(2026, 12, 20, 14, 0, tzinfo=UTC)  # 8:00 AM in Chicago


def _hourly_event(kind: str = "hourly") -> dict[str, Any]:
    return {"type": kind, "forecast": [
        {"datetime": (FORECAST_START + timedelta(hours=i)).isoformat(), "condition": "sunny",
         "temperature": 20.0 + i}
        for i in range(3)
    ]}


def _weather_records(*, home: int | None = HOURLY) -> dict[str, Any]:
    records = {CONSOLE_STATE_ENTITY: rec("normal"), OTHER: rec("rainy", supported_features=HOURLY)}
    if home is not None:
        records[HOME] = rec("sunny", supported_features=home)
    return records


async def _push_weather(live: Live, *, home: int | None = HOURLY) -> None:
    await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
    sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
    await live.fake.push(sub_id, {"a": _weather_records(home=home)})


def _forecast_asks(fake: FakeHA) -> list[dict[str, Any]]:
    return fake.of_type("weather/subscribe_forecast")


def _radar_times(frames: Frames) -> list[str]:
    """The time texts of every radar strip any frame carried, as a tree view or as a delta."""
    slots: list[Any] = []
    for frame in frames.frames:
        for view in frame.views:
            if isinstance(view, RadarView):
                slots += view.slots
        for card in frame.cards:
            slots += dict(card.changes).get("slots", ())
    return [slot.time_text for slot in slots]


async def test_a_pushed_forecast_reaches_the_frame_as_radar_slot_deltas(
    fake: FakeHA, tmp_path: Path, creds: Path, chicago_zone: list[str]
) -> None:
    fake.results["lovelace/config"] = lambda _d: FORECAST_DASHBOARD
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await _push_weather(live)
        await live.fake.wait_command(lambda: bool(_forecast_asks(live.fake)))
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        assert _radar_times(live.frames) == []
        sub_id = _forecast_asks(live.fake)[0]["id"]
        await live.fake.push(sub_id, _hourly_event())
        # Strip times are in the zone get_config reported (Chicago), not UTC.
        await live.until(lambda: bool(_radar_times(live.frames)))
        assert _radar_times(live.frames)[-3:] == ["8:00 AM", "9:00 AM", "10:00 AM"]
        assert chicago_zone[-1] == CONFIG_RESULT["time_zone"]  # the key from get_config
        deltas = [dict(c.changes) for f in live.frames.frames for c in f.cards]
        assert any("slots" in d for d in deltas)
        assert live.frames.frames[-1].layer.content is Content.FULL


async def test_only_the_first_weather_cards_entity_is_asked_after_its_features_are_known(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: FORECAST_DASHBOARD
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await _push_weather(live, home=None)  # the first card's entity is not known yet
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        await live.time.advance(5.0)
        assert _forecast_asks(live.fake) == []  # the other entity is not the strip's
        sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
        await live.fake.push(sub_id, {"a": {HOME: rec("sunny", supported_features=HOURLY)}})
        await live.fake.wait_command(lambda: bool(_forecast_asks(live.fake)))
        await live.time.advance(5.0)
        asked = _forecast_asks(live.fake)
        assert [(c["entity_id"], c["forecast_type"]) for c in asked] == [(HOME, "hourly")]


async def test_a_configured_forecast_entity_is_subscribed_and_the_only_one_asked(
    fake: FakeHA, tmp_path: Path, creds: Path, chicago_zone: list[str]
) -> None:
    fake.results["lovelace/config"] = lambda _d: FORECAST_DASHBOARD
    configured = "weather.hourly"
    async with running(
        fake, tmp_path, creds, now_at=STAT_NOW, forecast_entity=configured
    ) as live:
        await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
        command = live.fake.of_type("subscribe_entities")[-1]
        assert {configured, HOME, OTHER} <= set(command["entity_ids"])  # the cards' states too
        records = _weather_records(home=TWICE_DAILY)
        records[configured] = rec("sunny", supported_features=HOURLY)
        await live.fake.push(command["id"], {"a": records})
        await live.fake.wait_command(lambda: bool(_forecast_asks(live.fake)))
        await live.fake.push(_forecast_asks(live.fake)[0]["id"], _hourly_event())
        await live.until(lambda: bool(_radar_times(live.frames)))
        assert _radar_times(live.frames)[-3:] == ["8:00 AM", "9:00 AM", "10:00 AM"]
        await live.fake.push(command["id"], {"c": {configured: {"+": {
            "lu": 2.0, "a": {"supported_features": TWICE_DAILY},
        }}}})
        await live.until(lambda: len(_forecast_asks(live.fake)) >= 2)
        await live.time.advance(5.0)
        # No weather card's own entity is asked: a weather card draws no forecast.
        assert [(c["entity_id"], c["forecast_type"]) for c in _forecast_asks(live.fake)] == [
            (configured, "hourly"), (configured, "twice_daily"),
        ]


async def test_a_feature_change_switches_the_forecast_type(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: FORECAST_DASHBOARD
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await _push_weather(live)
        await live.fake.wait_command(lambda: len(_forecast_asks(live.fake)) >= 1)
        first = _forecast_asks(live.fake)[0]["id"]
        sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
        await live.fake.push(sub_id, {"c": {HOME: {"+": {
            "lu": 2.0, "a": {"supported_features": TWICE_DAILY},
        }}}})
        await live.until(lambda: len(_forecast_asks(live.fake)) >= 2)  # the batch needs time
        asked = _forecast_asks(live.fake)
        assert [c["forecast_type"] for c in asked] == ["hourly", "twice_daily"]
        assert [c["subscription"] for c in live.fake.of_type("unsubscribe_events")] == [first]


async def test_nothing_is_asked_for_a_forecast_while_the_token_is_latched(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: FORECAST_DASHBOARD
    (tmp_path / "state").mkdir()
    AuthLatch(tmp_path / "state" / "auth-latch.json").latch(TOKEN, datetime.now(UTC))
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        )
        await live.time.advance(7200.0)
        assert fake.connections == 0
        assert _forecast_asks(fake) == []


async def test_a_refused_forecast_subscribe_is_tried_again_on_the_injected_clock(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: FORECAST_DASHBOARD
    refused: list[int] = []

    def refuse_first(data: dict[str, Any]) -> tuple[str, str] | None:
        if data["type"] == "weather/subscribe_forecast" and not refused:
            refused.append(data["id"])
            return ("not_found", "still loading")
        return None

    fake.reject = refuse_first
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await _push_weather(live)
        await live.fake.wait_command(lambda: len(_forecast_asks(live.fake)) >= 1)
        await live.time.advance(60.0)
        assert len(_forecast_asks(live.fake)) == 1  # not before the delay
        await live.time.advance(300.0)
        await live.fake.wait_command(lambda: len(_forecast_asks(live.fake)) >= 2)
        assert len(_forecast_asks(live.fake)) == 2


async def test_a_presenter_that_raises_on_a_forecast_is_logged_once_and_resynced(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake.results["lovelace/config"] = lambda _d: FORECAST_DASHBOARD
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await _push_weather(live)
        await live.fake.wait_command(lambda: bool(_forecast_asks(live.fake)))
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        presenter = live.runtime._presenter  # noqa: SLF001
        assert presenter is not None

        def boom(_snapshot: object) -> bool:
            raise RuntimeError("secret detail")

        monkeypatch.setattr(presenter, "set_forecast", boom)
        def trees() -> int:
            return sum(1 for f in live.frames.frames if f.tree is not None)

        before = trees()
        sub_id = _forecast_asks(live.fake)[0]["id"]
        with caplog.at_level(logging.ERROR):
            await live.fake.push(sub_id, _hourly_event())
            await live.until(lambda: trees() > before)  # the raise made a full frame
            warmer = _hourly_event()
            warmer["forecast"][0]["temperature"] = 30.0
            await live.fake.push(sub_id, warmer)
            await live.until(lambda: trees() > before + 1)  # a second raise, a second resync
        assert caplog.text.count("the presenter raised RuntimeError") == 1
        assert "secret detail" not in caplog.text


@pytest.mark.parametrize("kind", ["energy", "calendar", "forecast"])
async def test_a_rebuilt_presenter_is_given_the_stored_snapshot(
    fake: FakeHA, tmp_path: Path, creds: Path, kind: str
) -> None:
    dashboards = {
        "energy": ENERGY_DASHBOARD, "calendar": CALENDAR_DASHBOARD,
        "forecast": FORECAST_DASHBOARD,
    }
    fake.results["lovelace/config"] = lambda _d: dashboards[kind]
    fake.results["energy/get_prefs"] = lambda _d: ENERGY_PREFS
    fake.results["recorder/statistics_during_period"] = lambda _d: _energy_result()
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        if kind == "forecast":
            await _push_weather(live)
            await live.fake.wait_command(lambda: bool(_forecast_asks(live.fake)))
            await live.fake.push(_forecast_asks(live.fake)[0]["id"], _hourly_event())
        else:
            await live.push_snapshot()
        runtime = live.runtime
        await live.until(lambda: getattr(runtime, f"_{kind}") is not None)
        stored = getattr(runtime, f"_{kind}")
        presenter = runtime._new_presenter(Registries())  # noqa: SLF001
        assert getattr(presenter, f"_{kind}") is stored


async def test_the_energy_day_is_home_assistants_local_day(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: ENERGY_DASHBOARD
    fake.results["energy/get_prefs"] = lambda _d: ENERGY_PREFS
    async with running(fake, tmp_path, creds, now_at=STAT_NOW) as live:
        await live.push_snapshot()
        await live.fake.wait_command(
            lambda: bool(live.fake.of_type("recorder/statistics_during_period"))
        )
        asked = live.fake.of_type("recorder/statistics_during_period")[0]
        start, end = energy_day_window(STAT_NOW, CONFIG_RESULT["time_zone"])
        assert datetime.fromisoformat(asked["start_time"]) == start
        assert datetime.fromisoformat(asked["end_time"]) == end


# -- picture-glance images (M3.11 picture-glance-view) --------------------------------------


@contextlib.asynccontextmanager
async def image_panel(fake: FakeHA, tmp_path: Path, creds: Path) -> AsyncIterator[Live]:
    """A live panel with stills allowed, showing one picture-glance card with an uploaded image."""
    fake.results["lovelace/config"] = lambda _d: IMAGE_DASHBOARD
    fake.still_body = STILL
    async with running(fake, tmp_path, creds, stills=True) as live:
        await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
        sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
        await live.fake.push(sub_id, {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"), "light.kitchen": rec("on"),
        }})
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        assert live.runtime.ui_input(ScrollWindow(0.0, 100000.0))
        yield live


async def test_a_picture_glance_image_is_requested_once_without_a_token(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    async with image_panel(fake, tmp_path, creds) as live:
        await live.advance_until(lambda: live.frames.has(lambda f: bool(f.stills)))
        frame = next(f for f in live.frames.frames if f.stills)
        assert frame.layer.content is Content.FULL
        assert frame.stills[0].data == STILL and frame.stills[0].generation == 1
        assert fake.still_requests == [{"path": IMAGE_PATH, "query": "", "has_auth": False}]
        await live.time.advance(30.0)  # a held image is not fetched again for 900 s
        assert len(fake.still_requests) == 1
        fetcher = live.runtime._fetcher  # noqa: SLF001
    assert fetcher is not None and fetcher._session is None  # noqa: SLF001  (closed on stop)


async def test_a_401_on_a_picture_glance_image_leaves_the_layer_full_and_the_token_unlatched(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.still_status = 401
    async with image_panel(fake, tmp_path, creds) as live:
        await live.advance_until(lambda: bool(fake.still_requests))
        await live.time.advance(3.0)
        assert not live.frames.has(lambda f: bool(f.stills))
        assert not live.frames.has(lambda f: f.layer.content is Content.TOKEN_REJECTED)
        assert live.frames.frames[-1].layer.content is Content.FULL
        assert not AuthLatch(live.state_dir / "auth-latch.json").is_latched_for(TOKEN)
        assert all(not r["has_auth"] for r in fake.still_requests)


# -- actions (M4) -------------------------------------------------------------------------

TILE_DASHBOARD = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [
    {"type": "tile", "entity": "light.kitchen", "tap_action": {"action": "toggle"}},
    {"type": "tile", "entity": "light.kitchen", "tap_action": {"action": "more-info"}},
]}]}]}
TOGGLE = CardAction("views[0].sections[0].cards[0]", "tap", 0.1)
INFORM = CardAction("views[0].sections[0].cards[1]", "tap", 0.1)


async def test_a_tap_reaches_home_assistant_only_with_both_switches_on(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: TILE_DASHBOARD
    dialogs: list[Any] = []
    async with running(
        fake, tmp_path, creds, over={"readonly": False, "actions_off": False},
        on_dialog=dialogs.append,
    ) as live:
        await live.push_snapshot()
        await live.until(lambda: Content.FULL in live.frames.contents())
        assert live.runtime.ui_input(TOGGLE)
        await fake.wait_command(lambda: bool(fake.of_type("call_service")))
        [sent] = fake.of_type("call_service")
        assert {k: v for k, v in sent.items() if k != "id"} == {
            "type": "call_service", "domain": "light", "service": "turn_off",
            "target": {"entity_id": ["light.kitchen"]}, "service_data": {},
        }
        assert dialogs == []


async def test_a_tap_on_the_default_switches_is_a_notice_and_no_call(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: TILE_DASHBOARD
    dialogs: list[Any] = []
    async with running(fake, tmp_path, creds, on_dialog=dialogs.append) as live:
        await live.push_snapshot()
        await live.until(lambda: Content.FULL in live.frames.contents())
        live.runtime.ui_input(TOGGLE)
        await live.until(lambda: bool(dialogs))
        assert dialogs[0].title == "This panel is read-only"
        assert fake.of_type("call_service") == []


async def test_a_lost_connection_closes_the_dialog_and_takes_no_taps(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    fake.results["lovelace/config"] = lambda _d: TILE_DASHBOARD
    dialogs: list[Any] = []
    async with running(
        fake, tmp_path, creds, over={"readonly": False, "actions_off": False},
        on_dialog=dialogs.append,
    ) as live:
        await live.push_snapshot()
        await live.until(lambda: Content.FULL in live.frames.contents())
        live.runtime.ui_input(INFORM)
        await live.until(lambda: bool(dialogs))
        assert dialogs[0].kind == "info"
        fake.upgrade_status = 500
        await fake.drop()
        await live.time.advance(1.0)  # the 1 s timer re-resolves the layer
        await live.until(lambda: dialogs[-1] is None)
        live.runtime.ui_input(TOGGLE)
        await live.time.settle()
        assert fake.of_type("call_service") == []


async def test_a_locked_panel_takes_no_taps(fake: FakeHA, tmp_path: Path, creds: Path) -> None:
    fake.results["lovelace/config"] = lambda _d: TILE_DASHBOARD
    async with running(
        fake, tmp_path, creds, over={"readonly": False, "actions_off": False}
    ) as live:
        await live.push_snapshot("locked")
        await live.until(lambda: Content.LOCKED in live.frames.contents())
        live.runtime.ui_input(TOGGLE)
        await live.heartbeat()  # the loop has handled the tap by now
        assert fake.of_type("call_service") == []


@pytest.mark.parametrize(
    ("console", "content", "kinds"),
    [("normal", Content.FULL, ["info"]), ("locked", Content.LOCKED, [])],
)
async def test_a_view_badge_opens_its_information_but_not_on_a_locked_panel(
    fake: FakeHA, tmp_path: Path, creds: Path, console: str, content: Content, kinds: list[str]
) -> None:
    badge = {"type": "entity", "entity": "light.kitchen", "name": "Sink"}
    home = {**TILE_DASHBOARD["views"][0], "badges": [badge]}
    fake.results["lovelace/config"] = lambda _d: {"views": [home]}
    dialogs: list[Any] = []
    async with running(fake, tmp_path, creds, on_dialog=dialogs.append) as live:
        await live.push_snapshot(console)
        await live.until(lambda: content in live.frames.contents())
        live.runtime.ui_input(CardItem("views[0].badges", 0, item_key(badge)))
        await live.heartbeat()
        assert [d.kind for d in dialogs] == kinds


async def test_the_input_history_keeps_no_pin_and_no_alarm_code(live: Live) -> None:
    live.runtime.ui_input(DialogAnswer(1, True, "2468"))
    live.runtime.ui_input(AlarmCode("1357"))
    await live.until(lambda: len(live.runtime.inputs) == 2)
    kept = [record.message for record in live.runtime.inputs]
    assert kept == [DialogAnswer(1, True), AlarmCode("")]


async def test_the_idle_timer_darkens_and_a_touch_wakes(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    power: list[bool] = []
    display: list[bool] = []

    async def switch(on: bool) -> bool:
        display.append(on)
        return True

    async with running(
        fake, tmp_path, creds, idle=60, on_power=power.append, display=switch
    ) as live:
        await live.push_snapshot()
        await live.until(lambda: Content.FULL in live.frames.contents())
        await live.until(lambda: display == [True])  # a crash while dark left it off
        await live.time.advance(40)
        live.runtime.ui_input(Touched())
        await live.heartbeat()
        await live.time.advance(40)
        assert power == []
        await live.time.advance(30)
        await live.until(lambda: display == [True, False])
        assert power == [False]
        live.runtime.ui_input(Touched())
        await live.until(lambda: display == [True, False, True])
        assert power == [False]  # touches do not count before there is a picture
        await live.time.advance(1.0)
        await live.until(lambda: power == [False, True])


async def test_the_default_never_goes_dark(fake: FakeHA, tmp_path: Path, creds: Path) -> None:
    power: list[bool] = []
    async with running(fake, tmp_path, creds, on_power=power.append) as live:
        await live.push_snapshot()
        await live.until(lambda: Content.FULL in live.frames.contents())
        await live.time.advance(3600)
        assert power == []


# -- long unattended running --------------------------------------------------------------


async def test_a_refused_admin_token_is_journaled_once(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fake.is_admin = True
    async with running(fake, tmp_path, creds) as live:
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.content is Content.ADMIN_REFUSED)
        )
        for _ in range(30):
            await live.time.advance(1.0)
    assert sum("journal admin_refused" in r.getMessage() for r in caplog.records) == 1


async def test_a_changed_display_precision_reaches_the_screen_without_a_new_tree(
    fake: FakeHA, tmp_path: Path, creds: Path
) -> None:
    sensor = "sensor.example_power"
    precision = [0]
    fake.results["lovelace/config"] = lambda _d: {
        "views": [{"path": "home", "type": "sections",
                   "sections": [{"cards": [{"type": "tile", "entity": sensor}]}]}]
    }
    fake.results["config/entity_registry/list"] = lambda _d: [
        {"entity_id": sensor, "options": {"sensor": {"display_precision": precision[0]}}}
    ]
    async with running(fake, tmp_path, creds) as live:
        await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
        sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
        await live.fake.push(sub_id, {"a": {
            CONSOLE_STATE_ENTITY: rec("normal"),
            sensor: rec("12.345", unit_of_measurement="W"),
        }})
        await live.until(lambda: live.frames.has(lambda f: f.tree is not None))
        full = next(f for f in live.frames.frames if f.tree is not None)
        assert [v.state_text for v in full.views] == ["12 W"]
        trees = sum(f.tree is not None for f in live.frames.frames)
        precision[0] = 2
        (command,) = [c for c in live.fake.of_type("subscribe_events")
                      if c["event_type"] == "entity_registry_updated"]
        await live.fake.push(command["id"], {"event_type": "entity_registry_updated", "data": {}})
        await live.advance_until(lambda: any(
            dict(d.changes).get("state_text") == "12.35 W"
            for f in live.frames.frames for d in f.cards
        ))
        assert sum(f.tree is not None for f in live.frames.frames) == trees


@pytest.mark.parametrize(("days", "shown"), [(21, 21), (30, 30), (31, None), (None, None)])
async def test_the_end_of_the_token_is_sent_when_near_and_logged_once_a_day(
    fake: FakeHA, tmp_path: Path, creds: Path, days: int | None, shown: int | None,
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    start = datetime(2026, 12, 20, 23, 58).astimezone()  # the day is the panel's own
    end = None if days is None else start + timedelta(days=days)
    monkeypatch.setattr(runtime_module, "token_expiry", lambda _token: end)
    lines = f"the Home Assistant token expires in {days} days"

    def logged() -> int:
        return [r.getMessage() for r in caplog.records].count(lines)

    async with running(fake, tmp_path, creds, now_at=start) as live:
        await live.push_snapshot()
        await live.until(lambda: live.frames.has(lambda f: f.layer.content is Content.FULL))
        assert {f.layer.token_days for f in live.frames.frames} == {shown}
        assert logged() == (1 if shown else 0)
        lines = lines.replace(f" {days} ", f" {(days or 0) - 1} ")
        await live.push_snapshot()
        await live.time.advance(180.0)  # past midnight
        await live.push_snapshot("owner_override")
        await live.until(
            lambda: live.frames.has(lambda f: f.layer.console_text == "owner_override")
        )
        assert logged() == (1 if days is not None and days <= 31 else 0)
    assert TOKEN not in caplog.text


@pytest.mark.parametrize(("hours", "shown"), [(4, 0), (14, 1), (-1, -1), (-120, -1)])
async def test_the_end_of_the_token_counts_calendar_days_until_it_has_passed(
    fake: FakeHA, tmp_path: Path, creds: Path, hours: int, shown: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    start = datetime(2026, 12, 20, 18, 0).astimezone()
    monkeypatch.setattr(
        runtime_module, "token_expiry", lambda _token: start + timedelta(hours=hours)
    )
    async with running(fake, tmp_path, creds, now_at=start) as live:
        await live.push_snapshot()
        await live.until(lambda: live.frames.has(lambda f: f.layer.content is Content.FULL))
        assert {f.layer.token_days for f in live.frames.frames} == {shown}
