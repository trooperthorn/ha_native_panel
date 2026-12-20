"""StillsFetcher (E17, C36) against tests/fakeha.py on 127.0.0.1 with a temp state directory.

No test waits on the wall clock: the request timeout is an injected context the test moves, and
the supervisor sleep yields to the loop.
"""

import asyncio
import json
import logging
import shutil
import struct
from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import aiohttp
import pytest

from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.engine.ha.auth import AuthLatch, token_fingerprint
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.stills import (
    MAX_STILL_BYTES,
    STILL_TIMEOUT_SECONDS,
    StillsFetcher,
    StillUrlRefused,
    make_still_session,
    still_url,
)
from hapanel.engine.ha.supervisor import ConnectionSupervisor, ConnState

CAMERA = "camera.front_door"
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)


def jpeg(width: int = 8, height: int = 8) -> bytes:
    sof = b"\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\x00"
    seg = b"\xff\xc0" + struct.pack(">H", len(sof) + 2) + sof
    return b"\xff\xd8" + b"\xff\xe0\x00\x04JF" + seg + b"\xff\xda\x00\x03\x00\xff\xd9"


GOOD = jpeg()
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@dataclass
class Rig:
    fake: FakeHA
    fetcher: StillsFetcher
    supervisor: ConnectionSupervisor
    latch_path: Path
    states: list[ConnState] = field(default_factory=list)
    auth_failures: int = 0
    timeouts: list[AbstractAsyncContextManager[object]] = field(default_factory=list)
    run_task: asyncio.Task[None] | None = None

    async def connect(self) -> None:
        self.run_task = asyncio.create_task(self.supervisor.run())
        async with asyncio.timeout(TIMEOUT):
            await self.fake.connected.wait()
            while ConnState.CONNECTED not in self.states:
                await asyncio.sleep(0)

    async def reach(self, state: ConnState) -> None:
        async with asyncio.timeout(TIMEOUT):
            while self.supervisor.state is not state:
                await asyncio.sleep(0)


@pytest.fixture(autouse=True)
def debug_logging(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)


@pytest.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    fake = FakeHA()
    await fake.start()
    fake.still_body = GOOD
    latch_path = tmp_path / "state" / "auth-latch.json"
    holder: list[Rig] = []

    async def on_auth_failure() -> None:
        holder[0].auth_failures += 1
        await holder[0].supervisor.latch_and_stop()

    def timeout_factory(_seconds: float) -> AbstractAsyncContextManager[object]:
        cm = asyncio.timeout(None)  # the test moves the deadline; no wall clock
        holder[0].timeouts.append(cm)
        return cm

    fetcher = StillsFetcher(
        fake.url, TOKEN, (CAMERA,), on_auth_failure, timeout_factory=timeout_factory
    )

    async def on_connected(_conn: HAConnection) -> None:
        fetcher.authenticated()

    def on_closed(_reason: str) -> None:
        fetcher.disconnected()

    async def sleep(_delay: float) -> None:
        await asyncio.sleep(0)

    states: list[ConnState] = []
    supervisor = ConnectionSupervisor(
        fake.url, TOKEN, AuthLatch(latch_path), aiohttp.ClientSession, lambda: NOW,
        states.append, on_connected=on_connected, on_closed=on_closed, sleep=sleep,
    )
    r = Rig(fake, fetcher, supervisor, latch_path, states)
    holder.append(r)
    yield r
    await fetcher.close()
    await supervisor.stop()
    if r.run_task is not None:
        async with asyncio.timeout(TIMEOUT):
            await r.run_task
    await fake.stop()


def test_defaults() -> None:
    assert STILL_TIMEOUT_SECONDS == 5


async def test_good_still(rig: Rig) -> None:
    await rig.connect()
    assert await rig.fetcher.fetch(CAMERA) == GOOD
    assert rig.fake.still_requests == [
        {"path": f"/api/camera_proxy/{CAMERA}", "query": "", "has_auth": True}
    ]


async def test_nothing_sent_before_authenticated(rig: Rig) -> None:
    assert await rig.fetcher.fetch(CAMERA) is None
    assert rig.fake.still_requests == []
    await rig.connect()
    assert await rig.fetcher.fetch(CAMERA) == GOOD
    await rig.fake.drop()
    async with asyncio.timeout(TIMEOUT):
        while rig.fetcher.active:
            await asyncio.sleep(0)
    count = len(rig.fake.still_requests)
    assert await rig.fetcher.fetch(CAMERA) is None
    assert len(rig.fake.still_requests) == count


NOT_ALLOWED = ["camera.other", "Camera.front_door", "light.kitchen", "camera.", ""]


@pytest.mark.parametrize("entity", NOT_ALLOWED)
async def test_not_allowlisted_sends_nothing(rig: Rig, entity: str) -> None:
    await rig.connect()
    assert await rig.fetcher.fetch(entity) is None
    assert rig.fake.still_requests == []


def test_still_url() -> None:
    allow = (CAMERA,)
    assert still_url("ws://10.0.0.5:8123/api/websocket", CAMERA, allow) == (
        f"http://10.0.0.5:8123/api/camera_proxy/{CAMERA}"
    )
    assert still_url("wss://[2001:db8::1]:443/api/websocket", CAMERA, allow) == (
        f"https://[2001:db8::1]:443/api/camera_proxy/{CAMERA}"
    )
    for bad in ("camera.x/../y", "camera.x?a=b", "camera.x y"):
        with pytest.raises(StillUrlRefused):
            still_url("ws://10.0.0.5:8123/api/websocket", bad, (bad,))
    with pytest.raises(StillUrlRefused):
        still_url("ws://example.com/api/websocket", CAMERA, allow)


def test_bad_url_refused_at_construction() -> None:
    async def noop() -> None:
        return None

    with pytest.raises(ValueError, match="bad Home Assistant url"):
        StillsFetcher("http://10.0.0.5/api/websocket", TOKEN, (CAMERA,), noop)


async def test_session_is_hardened() -> None:
    session = make_still_session()
    try:
        assert session.auto_decompress is False
        assert isinstance(session.cookie_jar, aiohttp.DummyCookieJar)
        assert session.trust_env is False
        assert session.connector is not None
        assert session.connector.limit == 1
    finally:
        await session.close()


async def test_wrong_type(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    await rig.connect()
    rig.fake.still_headers = {"Content-Type": "image/png"}
    assert await rig.fetcher.fetch(CAMERA) is None
    assert await rig.fetcher.fetch(CAMERA) is None
    assert [r.getMessage() for r in caplog.records].count("stills: content_type") == 1


async def test_png_labelled_jpeg(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_body = PNG
    assert await rig.fetcher.fetch(CAMERA) is None


async def test_chunked_over_cap(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_chunked = True
    rig.fake.still_body = GOOD + b"\x00" * (MAX_STILL_BYTES + 100_000)
    assert await rig.fetcher.fetch(CAMERA) is None
    rig.fake.still_body = GOOD
    assert await rig.fetcher.fetch(CAMERA) == GOOD  # the one socket was freed


class _Content:
    def __init__(self, counter: list[int]) -> None:
        self.counter = counter

    async def iter_chunked(self, size: int) -> AsyncIterator[bytes]:
        while True:  # an endless body: only the cap can end the read
            self.counter[0] += 1
            yield b"\x00" * size


class _Resp:
    def __init__(self, counter: list[int]) -> None:
        self.content = _Content(counter)


async def test_read_stops_at_the_cap() -> None:
    counter = [0]
    data = await StillsFetcher._read(_Resp(counter))  # type: ignore[arg-type]
    assert len(data) == MAX_STILL_BYTES + 1
    assert counter[0] == MAX_STILL_BYTES // (64 * 1024) + 1


async def test_lying_content_length(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_declared_length = MAX_STILL_BYTES + 1
    assert await rig.fetcher.fetch(CAMERA) is None


async def test_gzip_refused(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_headers = {"Content-Type": "image/jpeg", "Content-Encoding": "gzip"}
    assert await rig.fetcher.fetch(CAMERA) is None


async def test_redirect_not_followed(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_status = 302
    rig.fake.still_headers = {"Location": f"/api/camera_proxy/{CAMERA}"}
    # The target is a recorded route: a followed redirect would show as a second request.
    assert await rig.fetcher.fetch(CAMERA) is None
    assert len(rig.fake.still_requests) == 1


async def test_hang_ends_through_injected_timeout(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_hang = True
    task = asyncio.create_task(rig.fetcher.fetch(CAMERA))
    async with asyncio.timeout(TIMEOUT):
        await rig.fake.still_hung.wait()
    cm = rig.timeouts[-1]
    assert isinstance(cm, asyncio.Timeout)
    cm.reschedule(asyncio.get_running_loop().time())
    async with asyncio.timeout(TIMEOUT):
        assert await task is None
    assert rig.fetcher.active  # a timeout is not terminal


async def test_queued_fetch_sends_nothing_after_a_401(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_status = 401
    first, second = await asyncio.gather(rig.fetcher.fetch(CAMERA), rig.fetcher.fetch(CAMERA))
    assert first is None and second is None
    assert len(rig.fake.still_requests) == 1


async def test_latch_during_connect_closes_the_new_connection(tmp_path: Path) -> None:
    fake = FakeHA()
    await fake.start()
    states: list[ConnState] = []
    closed: list[str] = []
    tasks: list[asyncio.Task[None]] = []

    async def sleep(_delay: float) -> None:
        await asyncio.sleep(0)

    def on_state(state: ConnState) -> None:
        states.append(state)
        if state is ConnState.CONNECTING:
            tasks.append(asyncio.create_task(sup.latch_and_stop()))

    sup = ConnectionSupervisor(
        fake.url, TOKEN, AuthLatch(tmp_path / "state" / "auth-latch.json"),
        aiohttp.ClientSession, lambda: NOW, on_state, on_closed=closed.append, sleep=sleep,
    )
    try:
        async with asyncio.timeout(TIMEOUT):
            await sup.run()
            await asyncio.gather(*tasks)
    finally:
        await sup.stop()
        await fake.stop()
    assert states == [ConnState.CONNECTING, ConnState.LATCHED]  # nothing after LATCHED
    assert sup.state is ConnState.LATCHED
    assert closed == ["closed"]


async def test_latch_and_stop_closes_even_when_on_state_raises(rig: Rig) -> None:
    await rig.connect()

    def boom(_state: ConnState) -> None:
        raise RuntimeError("callback")

    rig.supervisor._on_state = boom  # noqa: SLF001
    with pytest.raises(RuntimeError):
        await rig.supervisor.latch_and_stop()
    assert rig.run_task is not None
    async with asyncio.timeout(TIMEOUT):
        await rig.run_task


async def test_403_stops_until_next_connection(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_status = 403
    assert await rig.fetcher.fetch(CAMERA) is None
    assert not rig.fetcher.active
    count = len(rig.fake.still_requests)
    assert await rig.fetcher.fetch(CAMERA) is None
    assert len(rig.fake.still_requests) == count
    rig.fake.still_status = 200
    rig.fetcher.authenticated()
    assert await rig.fetcher.fetch(CAMERA) == GOOD


async def test_401_latches_and_stops_everything(rig: Rig, caplog: pytest.LogCaptureFixture) -> None:
    await rig.connect()
    assert rig.fake.connections == 1
    rig.fake.still_status = 401
    assert await rig.fetcher.fetch(CAMERA) is None
    await rig.reach(ConnState.LATCHED)
    assert rig.auth_failures == 1
    data = json.loads(rig.latch_path.read_text())
    assert data["fingerprint"] == token_fingerprint(TOKEN)
    assert TOKEN not in rig.latch_path.read_text()
    assert rig.run_task is not None
    async with asyncio.timeout(TIMEOUT):
        await rig.run_task
    rig.fake.still_status = 200
    assert await rig.fetcher.fetch(CAMERA) is None
    rig.fetcher.authenticated()
    assert await rig.fetcher.fetch(CAMERA) is None
    assert len(rig.fake.still_requests) == 1
    assert rig.fake.connections == 1
    assert rig.supervisor.state is ConnState.LATCHED
    assert rig.auth_failures == 1


async def test_401_with_unwritable_latch_still_stops(rig: Rig) -> None:
    await rig.connect()
    # Break the state directory only now: before connecting, an unreadable latch (Linux
    # reads NotADirectoryError) counts as latched and the supervisor would never connect.
    state = rig.latch_path.parent
    if state.is_dir():
        shutil.rmtree(state)
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text("a file where the state directory should be")
    rig.fake.still_status = 401
    assert await rig.fetcher.fetch(CAMERA) is None
    await rig.reach(ConnState.LATCHED)
    assert rig.run_task is not None
    async with asyncio.timeout(TIMEOUT):
        await rig.run_task
    assert rig.fake.connections == 1


async def test_no_token_in_url_query_log_or_repr(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.connect()
    for status, headers in ((200, {"Content-Type": "image/png"}), (403, {}), (401, {})):
        rig.fake.still_status = status
        rig.fake.still_headers = headers
        rig.fetcher.authenticated()  # lifts the 403 stop of the previous round
        await rig.fetcher.fetch(CAMERA)
    assert rig.fake.still_requests
    for req in rig.fake.still_requests:
        assert req["query"] == ""
        assert TOKEN not in req["path"]
        assert req["has_auth"]
    assert TOKEN not in repr(rig.fetcher)
    assert TOKEN not in caplog.text


async def test_latch_and_stop_stops_even_when_the_latch_write_raises_something_else(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    await rig.connect()

    def boom(*_args: object) -> None:
        raise ValueError("not an OSError")

    monkeypatch.setattr(rig.supervisor._latch, "latch", boom)  # noqa: SLF001
    await rig.supervisor.latch_and_stop()
    assert rig.supervisor.state is ConnState.LATCHED
    assert rig.run_task is not None
    async with asyncio.timeout(TIMEOUT):
        await rig.run_task
