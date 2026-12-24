"""Signalling of the live stream (engine/live_video.py) and when the runtime starts one."""

import contextlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from fakeha import FakeHA
from hapanel.engine.actions.session import CardAction
from hapanel.engine.ha.stills import POPUP_REFRESH_SECONDS, STILL_REFRESH_SECONDS
from hapanel.engine.layer import Content
from hapanel.engine.live_video import (
    VideoAnswer,
    VideoCandidate,
    VideoOffer,
    VideoStart,
    VideoState,
    VideoStop,
    is_host_candidate,
    usable_answer,
)
from hapanel.engine.popup import VIEW, ClosePopup
from hapanel.engine.runtime import (
    CAMERA_KEY,
    CAMERA_SECONDS,
    PUSHED,
    PopupInput,
    ScrollWindow,
)
from test_runtime_live import (
    CAMERA,
    CONSOLE_STATE_ENTITY,
    STILL,
    Live,
    creds,
    fake,
    rec,
    running,
)

__all__ = ["creds", "fake"]

HOST = "candidate:1 1 UDP 2130706431 192.0.2.4 8555 typ host"
OUTSIDE = "candidate:2 1 UDP 1694498815 198.51.100.9 8555 typ srflx raddr 0.0.0.0 rport 0"
ANSWER = "\r\n".join([
    "v=0", "m=video 9 UDP/TLS/RTP/SAVPF 96", "a=fingerprint:sha-256 AB:CD:01",
    "a=rtpmap:96 H264/90000", f"a={HOST}", f"a={OUTSIDE}",
]) + "\r\n"


def test_only_a_safe_answer_is_used() -> None:
    kept = usable_answer(ANSWER)
    assert kept is not None and HOST in kept and OUTSIDE not in kept
    assert usable_answer(ANSWER.replace("a=fingerprint:sha-256 AB:CD:01", "a=x")) is None
    assert usable_answer(ANSWER.replace("a=fingerprint:sha-256 AB:CD:01", "a=fingerprint:")) is None
    assert usable_answer(ANSWER.replace("H264", "H265")) is None
    assert usable_answer(ANSWER + "a=x\r\n" * 20_000) is None
    assert usable_answer(None) is None


def test_only_host_candidates_count() -> None:
    assert is_host_candidate(HOST) and not is_host_candidate(OUTSIDE)
    assert not is_host_candidate(HOST + " x" * 400) and not is_host_candidate("")


# -- in the runtime --------------------------------------------------------------------------


async def _snapshot(live: Live) -> None:
    await live.fake.wait_command(lambda: bool(live.fake.of_type("subscribe_entities")))
    sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
    await live.fake.push(sub_id, {"a": {
        CONSOLE_STATE_ENTITY: rec("normal"), "light.kitchen": rec("on"), CAMERA: rec("idle"),
    }})


@pytest.fixture
def orders() -> list[Any]:
    return []


@pytest.fixture
async def live(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any]  # noqa: F811
) -> AsyncIterator[Live]:
    async with running(
        fake, tmp_path, creds, stills=True, browser_id="panel", on_video=orders.append,
        over={"readonly": False, "bridge_off": False, "media_stills": False},
    ) as harness:
        await _snapshot(harness)
        await harness.until(lambda: Content.FULL in harness.frames.contents())
        await harness.fake.wait_command(lambda: bool(fake.of_type("browser_mod/connect")))
        yield harness


async def _open(live: Live, orders: list[Any], **data: Any) -> VideoStart:
    sub_id = live.fake.of_type("browser_mod/connect")[-1]["id"]
    content = {"type": "picture-entity", "entity": CAMERA}
    before = len(orders)
    await live.fake.push(sub_id, {"command": "popup", "content": content, **data})
    await live.until(lambda: any(isinstance(o, VideoStart) for o in orders[before:]))
    started = orders[-1]
    assert isinstance(started, VideoStart)
    return started


async def _offer(live: Live, stream: int) -> int:
    live.runtime.ui_input(VideoOffer(stream, "v=0 offer"))
    await live.fake.wait_command(lambda: bool(live.fake.of_type("camera/webrtc/offer")))
    sent = live.fake.of_type("camera/webrtc/offer")[-1]
    assert (sent["entity_id"], sent["offer"]) == (CAMERA, "v=0 offer")
    return int(sent["id"])


@pytest.mark.parametrize("sound", [False, True])
async def test_only_a_camera_listed_for_sound_is_asked_for_it(
    fake: FakeHA, tmp_path: Path, creds: Path, sound: bool  # noqa: F811
) -> None:
    orders: list[Any] = []
    async with running(
        fake, tmp_path, creds, stills=True, browser_id="panel", sound=sound,
        on_video=orders.append,
        over={"readonly": False, "bridge_off": False, "media_stills": False},
    ) as live:
        await _snapshot(live)
        await live.until(lambda: Content.FULL in live.frames.contents())
        await fake.wait_command(lambda: bool(fake.of_type("browser_mod/connect")))
        assert (await _open(live, orders)).sound is sound


async def test_a_camera_popup_negotiates_and_closes_its_stream(
    live: Live, orders: list[Any]
) -> None:
    stream = (await _open(live, orders)).id
    # Candidates found before Home Assistant named the session wait for it.
    live.runtime.ui_input(VideoCandidate(stream, 0, HOST))
    live.runtime.ui_input(VideoCandidate(stream, 0, OUTSIDE))
    sub_id = await _offer(live, stream)
    assert not live.fake.of_type("camera/webrtc/candidate")
    await live.fake.push(sub_id, {"type": "session", "session_id": "s1"})
    await live.fake.wait_command(lambda: bool(live.fake.of_type("camera/webrtc/candidate")))
    (sent,) = live.fake.of_type("camera/webrtc/candidate")
    assert sent["session_id"] == "s1"
    assert sent["candidate"] == {"candidate": HOST, "sdpMLineIndex": 0}
    await live.fake.push(sub_id, {"type": "answer", "answer": ANSWER})
    for text in (OUTSIDE, HOST):
        await live.fake.push(sub_id, {"type": "candidate", "candidate": {"candidate": text}})
    await live.until(lambda: orders[-1] == VideoCandidate(stream, 0, HOST))
    assert isinstance(orders[-2], VideoAnswer) and OUTSIDE not in orders[-2].sdp
    live.runtime.ui_input(VideoState(stream, True))
    await live.heartbeat()
    await live.time.advance(20.0)  # a stream that plays has no time limit
    assert not any(isinstance(o, VideoStop) for o in orders)
    close = live.fake.of_type("browser_mod/connect")[-1]["id"]
    await live.fake.push(close, {"command": "close_popup"})
    await live.until(lambda: orders[-1] == VideoStop(stream))
    await live.fake.wait_command(lambda: any(
        c["subscription"] == sub_id for c in live.fake.of_type("unsubscribe_events")
    ))


async def test_an_answer_without_a_fingerprint_never_reaches_the_receiver(
    live: Live, orders: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    stream = (await _open(live, orders)).id
    sub_id = await _offer(live, stream)
    bad = ANSWER.replace("a=fingerprint", "a=other")
    await live.fake.push(sub_id, {"type": "answer", "answer": bad})
    await live.until(lambda: orders[-1] == VideoStop(stream, failed=True))
    assert not any(isinstance(o, VideoAnswer) for o in orders)
    assert "the answer was refused" in caplog.text and "AB:CD" not in caplog.text


async def test_no_picture_in_time_a_fault_and_an_error_give_up(
    live: Live, orders: list[Any]
) -> None:
    first = (await _open(live, orders)).id
    await live.time.advance(15.0)
    await live.until(lambda: orders[-1] == VideoStop(first, failed=True))
    second = (await _open(live, orders)).id
    live.runtime.ui_input(VideoState(first, False))  # late, from the stream before
    live.runtime.ui_input(VideoState(second, False))
    await live.until(lambda: orders[-1] == VideoStop(second, failed=True))
    third = (await _open(live, orders)).id
    sub_id = await _offer(live, third)
    await live.fake.push(sub_id, {"type": "error", "code": "x", "message": "y"})
    await live.until(lambda: orders[-1] == VideoStop(third, failed=True))


async def test_another_popup_a_lock_and_a_view_leave_one_stream_or_none(
    live: Live, orders: list[Any]
) -> None:
    first = (await _open(live, orders)).id
    second = (await _open(live, orders)).id
    assert orders[-2:-1] == [VideoStop(first)] and second != first
    sub_id = live.fake.of_type("subscribe_entities")[-1]["id"]
    await live.fake.push(sub_id, {"a": {CONSOLE_STATE_ENTITY: rec("away_locked")}})
    await live.until(lambda: orders[-1] == VideoStop(second))


async def test_stills_alone_start_no_stream(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any]  # noqa: F811
) -> None:
    views: list[Any] = []
    async with running(
        fake, tmp_path, creds, stills=True, browser_id="panel", on_video=orders.append,
        over={"bridge_off": False}, on_popup=views.append,
    ) as harness:
        await _snapshot(harness)
        await harness.until(lambda: Content.FULL in harness.frames.contents())
        await harness.fake.wait_command(lambda: bool(fake.of_type("browser_mod/connect")))
        sub_id = fake.of_type("browser_mod/connect")[-1]["id"]
        content = {"type": "picture-entity", "entity": CAMERA}
        await fake.push(sub_id, {"command": "popup", "content": content})
        await harness.until(lambda: bool(views))
        await harness.heartbeat()
        assert orders == []


async def _tap_a_camera(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any], *, video: bool,  # noqa: F811
    entity: str = CAMERA, **card: Any,
) -> tuple[list[Any], list[Any], list[dict[str, Any]]]:
    """(surfaces, dialogs, messages sent for the taps) of two taps on a camera of the main view."""
    surfaces: list[Any] = []
    dialogs: list[Any] = []
    fake.results["lovelace/config"] = lambda _d: {"views": [{"type": "sections", "sections": [
        {"type": "grid", "cards": [
            {"type": "picture-entity", "entity": entity, "name": "Gate", **card},
        ]},
    ]}]}
    async with running(
        fake, tmp_path, creds, stills=True, on_video=orders.append, on_popup=surfaces.append,
        on_dialog=dialogs.append, over={"media_stills": not video},
    ) as live:
        await _snapshot(live)
        await live.until(lambda: any(f.views for f in live.frames.frames))
        view = next(v for f in live.frames.frames for v in f.views if v.type == "picture")
        assert view.interactive
        for _ in range(2):
            live.runtime.ui_input(CardAction(view.path, "tap", 0.1))
            await live.until(lambda: bool(surfaces or dialogs))
        await live.time.advance(CAMERA_SECONDS + 1)
        return surfaces, dialogs, fake.of_type("call_service")


@pytest.mark.parametrize("video", [False, True])
async def test_a_tap_on_a_camera_shows_it_alone_until_it_times_out(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any], video: bool  # noqa: F811
) -> None:
    surfaces, dialogs, calls = await _tap_a_camera(fake, tmp_path, creds, orders, video=video)
    assert surfaces[0].title == "Gate" and surfaces[0].dismissable
    assert surfaces[-1] is None and not any(dialogs) and calls == []
    assert any(isinstance(o, VideoStart) for o in orders) is video


async def test_a_camera_outside_the_allowlist_shows_its_information(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any]  # noqa: F811
) -> None:
    surfaces, dialogs, calls = await _tap_a_camera(
        fake, tmp_path, creds, orders, video=True, entity="camera.other"
    )
    assert surfaces == [] and orders == [] and calls == []
    assert dialogs[0].kind == "info"


async def test_a_camera_tapped_in_a_view_goes_back_to_that_view(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any]  # noqa: F811
) -> None:
    surfaces: list[Any] = []
    picture = {
        "type": "picture-entity", "entity": CAMERA, "grid_options": {"rows": 2, "columns": 6},
        "visibility": [{"condition": "state", "entity": "light.kitchen", "state": "on"}],
    }
    fake.results["lovelace/config"] = lambda _d: {"views": [
        {"type": "sections", "sections": []},
        {"type": "sections", "path": "cams", "sections": [{"type": "grid", "cards": [picture]}]},
    ]}
    async with running(
        fake, tmp_path, creds, stills=True, on_video=orders.append, on_popup=surfaces.append,
        over={"media_stills": False},
    ) as live:
        await _snapshot(live)
        await live.until(lambda: Content.FULL in live.frames.contents())
        popup = live.runtime._popup
        for leave in ("close", "expire"):
            assert live.runtime._navigate("cams")
            await live.heartbeat()
            (path,) = [n.path for n in live.runtime._model.live_nodes()  # type: ignore[union-attr]
                       if n.type == "picture-entity"]
            live.runtime.ui_input(PopupInput(surfaces[-1].id, CardAction(path, "tap", 0.1)))
            await live.until(lambda: popup.key == CAMERA_KEY)
            card = popup.presenter.node(path)  # type: ignore[union-attr]
            assert card is not None and card.visibility == () and card.grid_options.rows == "auto"
            if leave == "close":
                live.runtime.ui_input(ClosePopup(surfaces[-1].id))
            else:
                await live.time.advance(CAMERA_SECONDS + 1)
            await live.until(lambda: popup.key == "cams")
            assert surfaces[-1].title == "Cams"


async def test_a_tap_in_a_pushed_popup_leaves_it_to_home_assistant(
    live: Live, orders: list[Any]
) -> None:
    started = await _open(live, orders, tag="bell", dismissable=False)
    popup = live.runtime._popup
    assert popup.view is not None and popup.model is not None
    (path,) = [n.path for n in popup.model.live_nodes() if n.type == "picture-entity"]
    live.runtime.ui_input(PopupInput(popup.view.id, CardAction(path, "tap", 0.1)))
    await live.heartbeat()
    assert (popup.key, popup.tag) == (PUSHED, "bell") and orders[-1] == started
    sub_id = live.fake.of_type("browser_mod/connect")[-1]["id"]
    await live.fake.push(sub_id, {"command": "close_popup", "tag": "bell"})
    await live.until(lambda: orders[-1] == VideoStop(started.id))
    assert popup.view is None


async def test_a_tap_that_names_another_entity_shows_that_one(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any]  # noqa: F811
) -> None:
    surfaces, dialogs, _calls = await _tap_a_camera(
        fake, tmp_path, creds, orders, video=True,
        tap_action={"action": "more-info", "entity": "light.kitchen"},
    )
    assert surfaces == [] and orders == [] and dialogs[0].kind == "info"


# -- the still of a camera pop-up that has no live picture --------------------------------------


@contextlib.asynccontextmanager
async def _camera_popup(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any], *, video: bool,  # noqa: F811
) -> AsyncIterator[tuple[Live, list[float]]]:
    """A tapped camera in its pop-up, both in their scroll windows, and the clock time of every
    fetch of a still from then on. The fetch itself is replaced: it answers at once."""
    surfaces: list[Any] = []
    times: list[float] = []
    fake.results["lovelace/config"] = lambda _d: {"views": [{"type": "sections", "sections": [
        {"type": "grid", "cards": [{"type": "picture-entity", "entity": CAMERA, "name": "Gate"}]},
    ]}]}
    async with running(
        fake, tmp_path, creds, stills=True, on_video=orders.append, on_popup=surfaces.append,
        over={"media_stills": not video},
    ) as live:
        await _snapshot(live)
        await live.until(lambda: any(f.views for f in live.frames.frames))
        view = next(v for f in live.frames.frames for v in f.views if v.type == "picture")
        window = ScrollWindow(0.0, 5000.0)
        live.runtime.ui_input(window)
        live.runtime.ui_input(CardAction(view.path, "tap", 0.1))
        await live.until(lambda: bool(surfaces))
        live.runtime.ui_input(PopupInput(surfaces[-1].id, window))
        await live.heartbeat()
        poller = live.runtime._poller
        assert poller is not None and live.runtime._popup.key == CAMERA_KEY

        async def fetch(entity: str) -> bytes | None:
            assert entity == CAMERA
            times.append(live.time.now)
            return STILL

        poller._fetch = fetch
        yield live, times


async def _gaps(live: Live, times: list[float], seconds: int) -> list[float]:
    """The times between the fetches of the next `seconds` seconds, one tick at a time."""
    del times[:]
    for _ in range(seconds):
        await live.time.advance(1.0)
    return [b - a for a, b in zip(times, times[1:], strict=False)]


async def test_a_camera_popup_without_live_video_refreshes_its_still_every_two_seconds(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any]  # noqa: F811
) -> None:
    async with _camera_popup(fake, tmp_path, creds, orders, video=False) as (live, times):
        gaps = await _gaps(live, times, 12)
        assert len(gaps) >= 4 and set(gaps) == {POPUP_REFRESH_SECONDS}
        await live.time.advance(CAMERA_SECONDS)
        await live.until(lambda: live.runtime._popup.view is None)
        gaps = await _gaps(live, times, 25)  # closed: the card of the main view, as before
        assert gaps and min(gaps) >= STILL_REFRESH_SECONDS
        assert orders == []


async def test_a_camera_popup_keeps_the_slow_still_under_live_video_until_it_fails(
    fake: FakeHA, tmp_path: Path, creds: Path, orders: list[Any]  # noqa: F811
) -> None:
    async with _camera_popup(fake, tmp_path, creds, orders, video=True) as (live, times):
        await live.until(lambda: any(isinstance(o, VideoStart) for o in orders))
        stream = orders[-1].id
        gaps = await _gaps(live, times, 12)  # starting
        assert min(gaps, default=STILL_REFRESH_SECONDS) >= STILL_REFRESH_SECONDS
        live.runtime.ui_input(VideoState(stream, True))
        await live.heartbeat()
        gaps = await _gaps(live, times, 25)  # playing
        assert gaps and min(gaps) >= STILL_REFRESH_SECONDS
        live.runtime.ui_input(VideoState(stream, False))
        await live.until(lambda: orders[-1] == VideoStop(stream, failed=True))
        gaps = await _gaps(live, times, 12)
        assert len(gaps) >= 4 and set(gaps) == {POPUP_REFRESH_SECONDS}


async def test_a_view_whose_path_is_the_camera_key_keeps_the_slow_still(
    fake: FakeHA, tmp_path: Path, creds: Path  # noqa: F811
) -> None:
    surfaces: list[Any] = []
    times: list[float] = []
    fake.results["lovelace/config"] = lambda _d: {"views": [
        {"type": "sections", "path": "home", "sections": [{"type": "grid", "cards": [
            {"type": "tile", "entity": "light.kitchen",
             "tap_action": {"action": "navigate", "navigation_path": CAMERA_KEY}},
        ]}]},
        {"type": "sections", "path": CAMERA_KEY, "sections": [{"type": "grid", "cards": [
            {"type": "picture-entity", "entity": CAMERA, "name": "Gate"},
        ]}]},
    ]}
    async with running(fake, tmp_path, creds, stills=True, on_popup=surfaces.append) as live:
        await _snapshot(live)
        await live.until(lambda: any(f.views for f in live.frames.frames))
        view = next(v for f in live.frames.frames for v in f.views if v.type == "tile")
        window = ScrollWindow(0.0, 5000.0)
        live.runtime.ui_input(window)
        live.runtime.ui_input(CardAction(view.path, "tap", 0.1))
        await live.until(lambda: bool(surfaces))
        assert surfaces[-1].kind == VIEW and live.runtime._popup.key == CAMERA_KEY
        live.runtime.ui_input(PopupInput(surfaces[-1].id, window))
        await live.heartbeat()
        poller = live.runtime._poller
        assert poller is not None

        async def fetch(entity: str) -> bytes | None:
            times.append(live.time.now)
            return STILL

        poller._fetch = fetch
        gaps = await _gaps(live, times, 25)
        assert gaps and min(gaps) >= STILL_REFRESH_SECONDS
