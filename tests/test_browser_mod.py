"""Pushed commands through Browser Mod (engine/bridge.py) and what the runtime does with them."""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from fakeha import FakeHA
from hapanel.engine.bridge import (
    STORE_SECONDS,
    Bridge,
    ClosePushed,
    Delay,
    MoreInfo,
    Navigate,
    PushPopup,
    Refresh,
    Refused,
    Report,
    Screen,
    Sequence,
    Toast,
    card_config,
    parse,
)
from hapanel.engine.layer import Content
from hapanel.engine.popup import ClosePopup, PopupView
from hapanel.engine.runtime import PanelRuntimeError, Touched
from test_runtime_live import (
    CONSOLE_STATE_ENTITY,
    Live,
    creds,
    fake,
    rec,
    running,
)

__all__ = ["creds", "fake"]


def test_the_commands_the_automations_send() -> None:
    assert parse({
        "command": "popup", "title": " Person <b>x</b> ", "timeout": 30000,
        "content": {"type": "picture-entity", "entity": "camera.garage"},
    }) == PushPopup(
        "Person <b>x</b>", {"type": "picture-entity", "entity": "camera.garage"}, seconds=30.0
    )
    text = parse({"command": "popup", "content": "Gate open", "tag": "t", "size": "fullscreen"})
    assert text == PushPopup(
        "", {"type": "markdown", "content": "Gate open"}, tag="t", full_screen=True
    )
    assert parse({"command": "close_popup"}) == ClosePushed()
    assert parse({"command": "close_popup", "tag": "t"}) == ClosePushed("t")
    assert parse({"command": "close_popup", "tag": "t", "all": True}) == ClosePushed()
    assert parse({"command": "navigate", "path": "/lovelace/x"}) == Navigate("/lovelace/x")
    assert parse({"command": "more_info", "entity": "light.a"}) == MoreInfo("light.a")
    assert parse({"command": "notification", "message": "Hi", "duration": 4000}) == Toast("Hi", 4)
    long = parse({"command": "notification", "message": "x" * 900})
    assert isinstance(long, Toast) and len(long.text) <= 200
    assert parse({"command": "refresh"}) == Refresh()
    assert parse({"command": "screen_off"}) == Screen(False)


@pytest.mark.parametrize(
    ("timeout", "dismissable", "seconds"),
    [(5, True, 1.0), ("120000", True, 120.0), (9e9, True, 600.0), (None, True, None),
     (0, True, None), (None, False, 600.0)],
)
def test_a_popups_timeout_is_bounded(
    timeout: Any, dismissable: bool, seconds: float | None
) -> None:
    made = parse({
        "command": "popup", "content": "x", "timeout": timeout, "dismissable": dismissable
    })
    assert isinstance(made, PushPopup) and made.seconds == seconds


def _nested(levels: int) -> Any:
    return {"cards": [_nested(levels - 1)], "type": "vertical-stack"} if levels else "x"


@pytest.mark.parametrize(
    "message",
    [
        {"command": "javascript", "code": "x"}, {"command": "change_browser_id"},
        {"command": "console"}, {"command": "set_theme"}, {"command": "set_popup_style"},
        {"command": "player-play"}, {"command": "other"}, {"command": 7},
        {"command": "popup"}, {"command": "popup", "content": [{"name": "form"}]},
        {"command": "popup", "content": {"entity": "light.a"}},
        {"command": "popup", "content": "x", "tag": "console_lock"},
        {"command": "popup", "content": "x", "timeout": "soon"},
        {"command": "popup", "content": "x" * 70_000},
        {"command": "popup", "content": _nested(6)},
        {"command": "popup", "content": "now {{ states('sensor.a') }}"},
        {"command": "popup", "content": {"type": "custom:webrtc-camera", "url": "doorbell_talk"}},
        {"command": "navigate", "path": 3}, {"command": "more_info", "entity": "all"},
        {"command": "notification", "message": " "}, {"command": "delay", "time": 61_000},
        {"command": "sequence", "sequence": []},
        {"command": "sequence", "sequence": [{"service": "refresh"}] * 11},
        {"command": "sequence", "sequence": [{"service": "sequence", "data": {}}]},
        {"command": "sequence", "sequence": [{"service": "light.turn_on"}]},
        {"command": "sequence", "sequence": [{"service": "delay", "data": {"time": 40_000}}] * 2},
    ],
)
def test_what_is_refused(message: dict[str, Any]) -> None:
    with pytest.raises(Refused):
        parse(message)


def test_a_sequence_and_a_webrtc_card() -> None:
    assert parse({"command": "sequence", "sequence": [
        {"service": "browser_mod.screen_on", "data": {}},
        {"action": "delay", "data": {"time": 500}},
    ]}) == Sequence((Screen(True), Delay(0.5)))
    picture = {"type": "picture-entity", "entity": "camera.door", "camera_view": "auto"}
    assert card_config({"type": "vertical-stack", "cards": [
        {"type": "custom:webrtc-camera", "streams": [{"url": "talk"}, {"entity": "camera.door"}]},
    ]}) == {"type": "vertical-stack", "cards": [picture]}


# -- in the runtime --------------------------------------------------------------------------


@pytest.fixture
def views() -> list[PopupView | None]:
    return []


@pytest.fixture
def dialogs() -> list[Any]:
    return []


@pytest.fixture
async def live(
    fake: FakeHA, tmp_path: Path, creds: Path, views: list[PopupView | None],  # noqa: F811
    dialogs: list[Any],
) -> AsyncIterator[Live]:
    async with running(
        fake, tmp_path, creds, over={"readonly": False, "bridge_off": False}, idle=600,
        browser_id="panel", on_popup=views.append, on_dialog=dialogs.append,
    ) as harness:
        await harness.push_snapshot()
        await harness.until(lambda: Content.FULL in harness.frames.contents())
        await harness.fake.wait_command(lambda: bool(fake.of_type("browser_mod/connect")))
        yield harness


async def _push(live: Live, command: str, **data: Any) -> None:
    sub_id = live.fake.of_type("browser_mod/connect")[-1]["id"]
    await live.fake.push(sub_id, {"command": command, **data})


def _updates(live: Live) -> list[dict[str, Any]]:
    return [c["data"] for c in live.fake.of_type("browser_mod/update")]


def _reported(live: Live, key: str) -> list[Any]:
    return [u[key] for u in _updates(live) if key in u]


async def test_it_connects_under_its_id_and_reports_the_layer(live: Live) -> None:
    assert live.fake.of_type("browser_mod/connect")[0]["browserID"] == "panel"
    paths = [b["path"] for b in _reported(live, "browser")]
    # `until` runs the 16 ms batch sleep a change can wait on; `wait_command` would hang on it.
    await live.until(
        lambda: [b["path"] for b in _reported(live, "browser")][-1:] == ["/hapanel/full/normal"]
    )
    assert all(p.startswith("/hapanel/") for p in paths)
    sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
    await live.fake.push(sub_id, {"a": {CONSOLE_STATE_ENTITY: rec("away_locked")}})
    await live.until(
        lambda: _reported(live, "browser")[-1]["path"] == "/hapanel/locked/away_locked"
    )


async def test_a_pushed_popup_opens_times_out_and_is_closed_by_tag(
    live: Live, views: list[PopupView | None]
) -> None:
    await _push(live, "popup", title="Alert", content="Gate", timeout=5000, tag="a")
    await live.until(lambda: bool(views))
    shown = views[-1]
    assert shown is not None and (shown.title, shown.kind) == ("Alert", "popup")
    await live.time.advance(5.0)
    await live.until(lambda: views[-1] is None)
    await _push(live, "popup", title="Two", content="Gate", tag="b")
    await live.until(lambda: views[-1] is not None)
    await _push(live, "close_popup", tag="a")
    await live.heartbeat()
    assert views[-1] is not None
    await _push(live, "close_popup", tag="b")
    await live.until(lambda: views[-1] is None)


DOORBELL = "doorbell_intercom"


async def _show(live: Live, title: str, **data: Any) -> None:
    await _push(live, "popup", title=title, content="Gate", **data)


async def _done(live: Live, dialogs: list[Any]) -> None:
    """Every command pushed before this one has been carried out: they run in order."""
    text = f"done {len(dialogs)}"
    await _push(live, "notification", message=text)
    await live.until(lambda: any(d is not None and d.title == text for d in list(dialogs)))


def _open_title(views: list[PopupView | None]) -> str | None:
    return None if not views or views[-1] is None else views[-1].title


@pytest.mark.parametrize("how", ["key", "limit", "command"])
async def test_a_popup_waits_for_the_doorbell_and_opens_for_the_time_it_has_left(
    live: Live, views: list[PopupView | None], dialogs: list[Any], how: str
) -> None:
    await _show(live, "Door", tag=DOORBELL, timeout=20_000)
    await _show(live, "Old", tag="old", timeout=60_000)
    await _show(live, "Person", timeout=60_000)
    await _done(live, dialogs)
    assert [v.title for v in views if v is not None] == ["Door"]
    await live.time.advance(15.0)
    if how == "key":
        assert views[-1] is not None
        live.runtime.ui_input(ClosePopup(views[-1].id))
    elif how == "limit":
        await live.time.advance(5.0)
    else:
        await _push(live, "close_popup", tag=DOORBELL)
    await live.until(lambda: _open_title(views) == "Person")
    await live.time.advance(1055.0 - live.time.now)
    assert _open_title(views) == "Person"
    await live.time.advance(10.0)
    await live.until(lambda: views[-1] is None)
    assert [v.title for v in views if v is not None] == ["Door", "Person"]


async def test_a_waiting_popup_whose_time_has_passed_is_dropped(
    live: Live, views: list[PopupView | None], dialogs: list[Any]
) -> None:
    await _show(live, "Door", tag=DOORBELL)
    await _show(live, "Person", timeout=5000)
    await _done(live, dialogs)
    await live.time.advance(6.0)
    await _push(live, "close_popup", tag=DOORBELL)
    await _done(live, dialogs)
    assert views[-1] is None and len(views) == 2


async def test_a_second_ring_keeps_the_waiting_popup_and_a_broadcast_drops_it(
    live: Live, views: list[PopupView | None], dialogs: list[Any]
) -> None:
    await _show(live, "Door", tag=DOORBELL)
    await _show(live, "Person")
    await _show(live, "Again", tag=DOORBELL)
    await _push(live, "close_popup", tag=DOORBELL)
    await live.until(lambda: _open_title(views) == "Person")
    await _show(live, "Door", tag=DOORBELL)  # replaces a pop-up without a tag
    await _show(live, "Person")
    await _show(live, "Alert", tag="security_broadcast")
    await _push(live, "close_popup", tag="security_broadcast")
    await _done(live, dialogs)
    titles = [v.title for v in views if v is not None]
    assert titles == ["Door", "Again", "Person", "Door", "Alert"] and views[-1] is None


async def test_close_popup_drops_the_waiting_popup(
    live: Live, views: list[PopupView | None], dialogs: list[Any]
) -> None:
    await _show(live, "Door", tag=DOORBELL)
    await _show(live, "Person", tag="person")
    await _push(live, "close_popup", tag="other")
    await _push(live, "close_popup", tag="person")
    await _done(live, dialogs)
    assert _open_title(views) == "Door"
    await _push(live, "close_popup", tag=DOORBELL)
    await _show(live, "Door", tag=DOORBELL)
    await _show(live, "Person", tag="person")
    await _push(live, "close_popup")
    await _done(live, dialogs)
    assert [v.title for v in views if v is not None] == ["Door", "Door"] and views[-1] is None


@pytest.mark.parametrize("how", ["lock", "dark", "model"])
async def test_a_lock_a_dark_panel_and_a_new_model_drop_the_waiting_popup(
    live: Live, views: list[PopupView | None], dialogs: list[Any], how: str
) -> None:
    await _show(live, "Door", tag=DOORBELL)
    await _show(live, "Person")
    await _done(live, dialogs)
    if how == "lock":
        sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
        await live.fake.push(sub_id, {"a": {CONSOLE_STATE_ENTITY: rec("away_locked")}})
        await live.until(lambda: live.frames.contents()[-1] is Content.LOCKED)
        await live.fake.push(sub_id, {"a": {CONSOLE_STATE_ENTITY: rec("normal")}})
        await live.until(lambda: live.frames.contents()[-1] is Content.FULL)
    elif how == "dark":
        await _push(live, "screen_off")
    else:
        live.fake.results["lovelace/config"] = lambda _d: {"views": [
            {"path": "new", "type": "sections", "sections": []},
        ]}
        (sub,) = [
            c for c in live.fake.of_type("subscribe_events")
            if c["event_type"] == "lovelace_updated"
        ]
        event = {"event_type": "lovelace_updated", "data": {"url_path": None}}
        await live.fake.push(sub["id"], event)
        await live.advance_until(lambda: views[-1] is None)
        await live.until(lambda: len(live.fake.of_type("subscribe_entities")) > 1)
        await live.push_snapshot()
        await live.until(live.runtime._actions_ready)
    await live.until(lambda: views[-1] is None)
    await _show(live, "Door", tag=DOORBELL)
    await _push(live, "close_popup", tag=DOORBELL)
    await _done(live, dialogs)
    assert [v.title for v in views if v is not None] == ["Door", "Door"] and views[-1] is None


async def test_a_waiting_popup_does_not_open_over_stale_values(
    live: Live, views: list[PopupView | None], dialogs: list[Any]
) -> None:
    await _show(live, "Door", tag=DOORBELL, timeout=20_000)
    await _show(live, "Person")
    await _done(live, dialogs)
    await live.fake.drop()
    await live.until(lambda: not live.runtime._actions_ready())
    assert _open_title(views) == "Door"
    await live.time.advance(20.0)
    await live.until(lambda: views[-1] is None)
    assert len(views) == 2


async def test_a_waiting_popup_with_an_unknown_entity_is_refused_at_once(
    live: Live, views: list[PopupView | None], dialogs: list[Any]
) -> None:
    await _show(live, "Door", tag=DOORBELL)
    await _show(live, "Person")
    await _push(live, "popup", content={"type": "tile", "entity": "lock.unknown_door"})
    await live.until(lambda: any(d is not None and "refused" in d.title for d in list(dialogs)))
    await _push(live, "close_popup", tag=DOORBELL)
    await live.until(lambda: _open_title(views) == "Person")


async def test_an_unknown_entity_is_refused_on_the_screen(
    live: Live, views: list[PopupView | None], dialogs: list[Any]
) -> None:
    await _push(live, "popup", content={"type": "tile", "entity": "lock.unknown_door"})
    await live.until(lambda: bool(dialogs))
    assert views == [] and "refused" in dialogs[0].title


async def test_an_unknown_entity_that_only_an_items_tap_names_is_refused(
    live: Live, views: list[PopupView | None], dialogs: list[Any]
) -> None:
    def glance(entity: str) -> dict[str, Any]:
        tap = {"action": "more-info", "entity": entity}
        return {"type": "glance", "entities": [{"entity": "light.kitchen", "tap_action": tap}]}

    await _push(live, "popup", content=glance("lock.unknown_door"))
    await live.until(lambda: bool(dialogs))
    assert views == [] and "refused" in dialogs[0].title
    await _push(live, "popup", title="Known", content=glance("light.kitchen"))
    await live.until(lambda: _open_title(views) == "Known")


async def test_nothing_is_shown_while_locked(
    live: Live, views: list[PopupView | None], dialogs: list[Any]
) -> None:
    sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
    await live.fake.push(sub_id, {"a": {CONSOLE_STATE_ENTITY: rec("threat_locked")}})
    await live.until(lambda: live.frames.contents()[-1] is Content.LOCKED)
    dialogs.clear()
    await _push(live, "popup", content="Gate")
    await _push(live, "notification", message="Hello")
    await live.heartbeat()
    assert views == [] and dialogs == []


async def test_the_screen_and_the_activity_are_reported(
    live: Live, views: list[PopupView | None]
) -> None:
    await _push(live, "screen_off")
    await live.fake.wait_command(lambda: _reported(live, "screen_on")[-1:] == [False])
    await _push(live, "popup", content="Gate")  # lights the panel
    await live.fake.wait_command(lambda: _reported(live, "screen_on")[-1:] == [True])
    await live.until(lambda: bool(views) and views[-1] is not None)
    live.runtime.ui_input(Touched())
    await live.fake.wait_command(lambda: _reported(live, "activity")[-1:] == [True])
    await live.time.advance(15.0)
    await live.fake.wait_command(lambda: _reported(live, "activity")[-1:] == [False])


async def test_a_toast_a_refresh_and_a_refused_command(
    live: Live, dialogs: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    await _push(live, "javascript", code="secret-value")
    await _push(live, "notification", message="Hello", duration=2000)
    await live.until(lambda: bool(dialogs))
    assert dialogs[-1].title == "Hello"
    await live.time.advance(2.0)
    await live.until(lambda: dialogs[-1] is None)
    await _push(live, "refresh")
    await live.fake.wait_command(
        lambda: any(c.get("force") is True for c in live.fake.of_type("lovelace/config"))
    )
    assert "command not allowed" in caplog.text and "secret-value" not in caplog.text


async def test_a_refused_connect_leaves_the_panel_running(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    fake.reject = lambda data: (
        ("unknown_command", "x") if data["type"] == "browser_mod/connect" else None
    )
    async with running(
        fake, tmp_path, creds, over={"bridge_off": False}, browser_id="panel"
    ) as harness:
        await harness.push_snapshot()
        await harness.until(lambda: Content.FULL in harness.frames.contents())
        await harness.until(lambda: "refused browser_mod/connect" in caplog.text)


async def test_the_bridge_needs_an_id(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    with pytest.raises(PanelRuntimeError, match="browser_id"):
        async with running(fake, tmp_path, creds, over={"bridge_off": False}):
            pass


# -- registering the id (`[bridge] register`) --------------------------------------------------

NOT_REGISTERED = "the browser id is not registered"


@contextlib.asynccontextmanager
async def _asked_to_register(
    fake: FakeHA, tmp_path: Path, creds: Path, *, readonly: bool = False,  # noqa: F811
    browser_id: str = "panel",
) -> AsyncIterator[Live]:
    """A panel with `register = true` that has sent its first browser_mod/connect. As the real
    Browser Mod, the fake answers neither browser_mod/register nor browser_mod/update."""
    fake.silent = lambda data: data["type"] in ("browser_mod/register", "browser_mod/update")
    async with running(
        fake, tmp_path, creds, over={"readonly": readonly, "bridge_off": False},
        browser_id=browser_id, register=True,
    ) as harness:
        await harness.push_snapshot()
        await harness.until(lambda: Content.FULL in harness.frames.contents())
        await _connects(harness, 1)
        yield harness


async def _connects(live: Live, count: int) -> None:
    await live.fake.wait_command(lambda: len(live.fake.of_type("browser_mod/connect")) >= count)


async def _store(live: Live, entry: Any = None, settings: Any = None) -> None:
    """Push Browser Mod's store to the newest connect: `entry` is this browser's, None is none."""
    browsers = {} if entry is None else {"panel": entry}
    sub_id = live.fake.of_type("browser_mod/connect")[-1]["id"]
    await live.fake.push(sub_id, {"result": {
        "browsers": browsers, "settings": {} if settings is None else settings,
    }})


async def _registers(live: Live) -> None:
    """The store without the id, the panel's register, then the store with it."""
    await _store(live)
    await live.fake.wait_command(lambda: bool(live.fake.of_type("browser_mod/register")))
    await _store(live, {"registered": True})
    await _connects(live, 2)
    await _store(live, {"registered": True})


async def test_an_unregistered_id_is_registered_and_the_panel_connects_again(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    async with _asked_to_register(fake, tmp_path, creds) as live:
        await _store(live)
        await live.fake.wait_command(lambda: bool(fake.of_type("browser_mod/register")))
        (register,) = fake.of_type("browser_mod/register")
        # Never a `data` map: Browser Mod reads a rename or a delete of a browser from it.
        assert set(register) == {"id", "type", "browserID"} and register["browserID"] == "panel"
        assert fake.of_type("browser_mod/update") == []  # Browser Mod would drop it
        await _store(live, {"registered": True})
        await _connects(live, 2)
        first, second = fake.of_type("browser_mod/connect")
        assert second["browserID"] == "panel"
        (ended,) = [
            c for c in fake.of_type("unsubscribe_events") if c["subscription"] == first["id"]
        ]
        assert register["id"] < ended["id"] < second["id"]
        await _store(live, {"registered": True})
        await live.fake.wait_command(lambda: _reported(live, "screen_on")[-1:] == [True])
        assert "browser" in _updates(live)[0]  # the whole report again, to the attached socket
        await _push(live, "screen_off")
        await live.fake.wait_command(lambda: _reported(live, "screen_on")[-1:] == [False])
        assert len(fake.of_type("browser_mod/register")) == 1
        sent = {c["type"] for c in fake.commands if c["type"].startswith("browser_mod/")}
        assert sent == {"browser_mod/connect", "browser_mod/register", "browser_mod/update"}


class _SameFrame:
    """A connection that delivers the store before `subscribe` returns, as Browser Mod does: it
    sends the store straight after the connect result."""

    def __init__(self, locked: bool) -> None:
        self.sent: list[str] = []
        self.locked = locked
        self.registered = False
        self.callback: Any = None

    def _push(self) -> None:
        browsers = {"panel": {"registered": True}} if self.registered else {}
        self.callback({"result": {
            "browsers": browsers, "settings": {"lockRegister": self.locked},
        }})

    async def subscribe(self, type_: str, callback: Any, **fields: Any) -> int:
        self.sent.append(type_)
        self.callback = callback
        self._push()
        return len(self.sent)

    async def send_only(self, type_: str, **fields: Any) -> None:
        self.sent.append(type_)
        if type_ == "browser_mod/register":
            self.registered = True
            asyncio.get_running_loop().call_soon(self._push)

    async def unsubscribe(self, sub_id: int) -> None:
        self.sent.append("unsubscribe")


@pytest.mark.parametrize("locked", [False, True])
async def test_a_store_that_comes_with_the_connect_result_is_not_reported_missing(
    locked: bool, caplog: pytest.LogCaptureFixture
) -> None:
    conn = _SameFrame(locked)
    bridge = Bridge("panel", lambda step: None, asyncio.sleep, may_register=True)
    bridge.report(Report("normal", "disarmed", True))
    task = asyncio.ensure_future(bridge.run(conn))
    try:
        async with asyncio.timeout(5):
            while "browser_mod/update" not in conn.sent:
                await asyncio.sleep(0)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    connect, register = "browser_mod/connect", "browser_mod/register"
    assert conn.sent[:-1] == ([connect] if locked else [connect, register, "unsubscribe", connect])
    assert caplog.text.count(NOT_REGISTERED) == (1 if locked else 0)  # the locked line names it


async def test_a_registered_id_is_not_registered_again(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    async with _asked_to_register(fake, tmp_path, creds) as live:
        await _store(live, {"registered": True})
        await live.fake.wait_command(lambda: bool(_updates(live)))
        assert fake.of_type("browser_mod/register") == []
        assert len(fake.of_type("browser_mod/connect")) == 1
        assert fake.of_type("unsubscribe_events") == []


async def test_without_register_the_id_is_only_reported_missing(
    live: Live, caplog: pytest.LogCaptureFixture
) -> None:
    await _store(live)
    await live.until(lambda: NOT_REGISTERED in caplog.text)
    await _push(live, "screen_off")
    await live.fake.wait_command(lambda: _reported(live, "screen_on")[-1:] == [False])
    assert live.fake.of_type("browser_mod/register") == []
    assert len(live.fake.of_type("browser_mod/connect")) == 1


async def test_a_read_only_panel_does_not_register(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    async with _asked_to_register(fake, tmp_path, creds, readonly=True) as live:
        assert caplog.text.count("not registering while read-only") == 1
        await _store(live)
        await live.until(lambda: NOT_REGISTERED in caplog.text)
        await live.fake.wait_command(lambda: bool(_updates(live)))
        assert fake.of_type("browser_mod/register") == []


async def test_an_id_that_is_not_a_slug_is_not_registered(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    async with _asked_to_register(fake, tmp_path, creds, browser_id="Wall-Panel") as live:
        assert "[bridge] browser_id" in caplog.text and "Wall-Panel" not in caplog.text
        assert fake.of_type("browser_mod/connect")[0]["browserID"] == "Wall-Panel"
        await _store(live)
        await live.until(lambda: NOT_REGISTERED in caplog.text)
        await live.fake.wait_command(lambda: bool(_updates(live)))
        assert fake.of_type("browser_mod/register") == []


async def test_a_locked_register_is_honoured(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    async with _asked_to_register(fake, tmp_path, creds) as live:
        await _store(live, settings={"lockRegister": True})
        await live.until(lambda: "register is locked" in caplog.text)
        await live.fake.wait_command(lambda: bool(_updates(live)))
        assert fake.of_type("browser_mod/register") == []
        assert len(fake.of_type("browser_mod/connect")) == 1


@pytest.mark.parametrize(
    "result",
    [
        {"browsers": [], "settings": {}}, {"browsers": {"panel": 5}, "settings": {}},
        {"browsers": {"panel": {"registered": "yes"}}, "settings": 7},
        {"browsers": {"panel": {"registered": False}}, "settings": {"lockRegister": "yes"}},
        {},
    ],
)
async def test_a_malformed_store_counts_as_not_registered_and_not_locked(
    fake: FakeHA, tmp_path: Path, creds: Path, result: dict[str, Any]  # noqa: F811
) -> None:
    async with _asked_to_register(fake, tmp_path, creds) as live:
        sub_id = fake.of_type("browser_mod/connect")[0]["id"]
        await fake.push(sub_id, {"result": result})
        await live.fake.wait_command(lambda: bool(fake.of_type("browser_mod/register")))


async def test_a_registration_that_is_not_confirmed_is_not_tried_again(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    async with _asked_to_register(fake, tmp_path, creds) as live:
        await _store(live)
        await live.fake.wait_command(lambda: bool(fake.of_type("browser_mod/register")))
        await live.time.advance(STORE_SECONDS)
        await live.until(lambda: "did not confirm the registration" in caplog.text)
        await live.fake.wait_command(lambda: bool(_updates(live)))  # as an unregistered id today
        assert len(fake.of_type("browser_mod/connect")) == 1
        await fake.drop()
        await live.advance_until(lambda: len(fake.of_type("browser_mod/connect")) == 2)
        await _store(live)
        await live.until(lambda: NOT_REGISTERED in caplog.text)
        assert len(fake.of_type("browser_mod/register")) == 1


async def test_a_new_connection_after_a_registration_does_not_register_again(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    async with _asked_to_register(fake, tmp_path, creds) as live:
        await _registers(live)
        await fake.drop()
        await live.advance_until(lambda: len(fake.of_type("browser_mod/connect")) == 3)
        await _store(live)  # deleted in Browser Mod meanwhile: that stands until a restart
        await live.until(lambda: NOT_REGISTERED in caplog.text)
        assert len(fake.of_type("browser_mod/register")) == 1


async def test_without_a_store_event_the_panel_goes_on_as_before(
    fake: FakeHA, tmp_path: Path, creds: Path, caplog: pytest.LogCaptureFixture  # noqa: F811
) -> None:
    async with _asked_to_register(fake, tmp_path, creds) as live:
        await live.heartbeat()
        assert _updates(live) == []
        await live.time.advance(STORE_SECONDS)
        await live.fake.wait_command(lambda: bool(_updates(live)))
        assert "sent no store" in caplog.text
        assert fake.of_type("browser_mod/register") == []
        assert len(fake.of_type("browser_mod/connect")) == 1
