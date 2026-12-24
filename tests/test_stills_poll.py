"""Visibility-driven still polling, StillDelta frames and fake stills (M3.7 stills-poll).

The poller runs on an injected clock and sleep; nothing here waits on real time.
"""

import asyncio
import dataclasses
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.ha import stills as stills_module
from hapanel.engine.ha.stills import (
    IMAGE_REFRESH_SECONDS,
    IMAGE_RETRY_SECONDS,
    MAX_STILL_BYTES,
    POPUP_REFRESH_SECONDS,
    RADAR_REFRESH_SECONDS,
    STILL_REFRESH_SECONDS,
    STILL_RETRY_SECONDS,
    STILL_REUSE_SECONDS,
    FakeStills,
    StillsPoller,
)
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.layer import Content, LayerResult
from hapanel.engine.present.frame import (
    ConnView,
    FrameThrottle,
    LayerView,
    StillDelta,
    UiFrame,
    layer_view,
)
from hapanel.engine.present.views import CardTree
from test_stills_fetcher import GOOD, PNG, jpeg

A, B, C = "camera.a", "camera.b", "camera.c"
RADAR = "camera.radar"


class Clock:
    def __init__(self) -> None:
        self.now = 500.0

    def __call__(self) -> float:
        return self.now


class Rig:
    """A poller with a scripted wanted set, gate and fetch; `tick(seconds)` moves the clock."""

    def __init__(self, **options: Any) -> None:
        self.clock = Clock()
        self.wanted: list[tuple[int, str]] = []
        self.open = True
        self.fetches: list[tuple[float, str]] = []
        self.results: dict[str, bytes | None] = {}
        self.events: list[tuple[int, int, bytes | None, float]] = []
        self.on_fetch = None  # an optional hook that runs inside a fetch
        self.poller = StillsPoller(
            self._fetch, lambda: tuple(self.wanted), lambda: self.open,
            lambda *event: self.events.append(event), self.clock, slow=(RADAR,), **options,
        )

    async def _fetch(self, entity: str) -> bytes | None:
        self.fetches.append((self.clock.now, entity))
        if self.on_fetch is not None:
            self.on_fetch()
        return self.results.get(entity, GOOD)

    async def tick(self, seconds: float = 1.0) -> None:
        self.clock.now += seconds
        await self.poller.tick()

    def images(self) -> list[tuple[int, int]]:
        return [(slot, gen) for slot, gen, data, _age in self.events if data is not None]


# --- the poller ---------------------------------------------------------------------------------


async def test_a_hidden_card_is_never_fetched() -> None:
    rig = Rig()
    for _ in range(30):
        await rig.tick()
    assert rig.fetches == [] and rig.events == []


async def test_a_visible_card_is_fetched_once_then_every_ten_seconds() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    for _ in range(25):
        await rig.tick()
    times = [t for t, _ in rig.fetches]
    assert len(times) == 3
    assert times[1] - times[0] >= STILL_REFRESH_SECONDS
    assert times[2] - times[1] >= STILL_REFRESH_SECONDS
    assert [gen for _slot, gen in rig.images()] == [1, 2, 3]  # never repeats


async def test_a_card_scrolled_out_stops_and_back_in_respects_the_rate() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await rig.tick()
    assert len(rig.fetches) == 1
    rig.wanted = []
    for _ in range(30):
        await rig.tick()
    assert len(rig.fetches) == 1
    assert rig.poller.resend() == ()
    rig.wanted = [(0, A)]
    await rig.tick()  # the last attempt is older than 10 s, so it resumes at once
    assert len(rig.fetches) == 2


async def test_scrolling_out_and_back_within_ten_seconds_does_not_refetch() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await rig.tick()
    rig.wanted = []
    await rig.tick()
    rig.wanted = [(0, A)]
    await rig.tick()
    assert len(rig.fetches) == 1


async def test_a_window_that_moves_during_a_fetch_drops_the_result() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    rig.on_fetch = lambda: rig.wanted.clear()
    await rig.tick()
    assert len(rig.fetches) == 1
    assert rig.events == []
    assert rig.poller.resend() == ()


async def test_a_closed_gate_stops_polling_and_an_open_one_resumes() -> None:
    # The runtime tests cover how LIMITED and LOCKED close this gate.
    rig = Rig()
    rig.wanted = [(0, A)]
    await rig.tick()
    assert rig.poller.resend() != ()
    rig.open = False
    for _ in range(30):
        await rig.tick()
    assert len(rig.fetches) == 1
    assert rig.poller.resend() == ()  # the bytes are gone with the cards (C30)
    rig.open = True
    await rig.tick()
    assert len(rig.fetches) == 2
    assert rig.poller.resend() != ()


async def test_a_gate_that_closes_during_a_fetch_drops_the_result() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    rig.on_fetch = lambda: setattr(rig, "open", False)
    await rig.tick()
    assert rig.events == []


async def test_at_most_one_fetch_per_tick_and_one_per_camera_per_ten_seconds() -> None:
    rig = Rig()
    rig.wanted = [(0, A), (1, B), (2, C)]
    per_tick: list[int] = []
    for _ in range(45):
        before = len(rig.fetches)
        await rig.tick()
        per_tick.append(len(rig.fetches) - before)
    assert max(per_tick) == 1
    assert per_tick[:3] == [1, 1, 1]  # the three cameras go on three ticks, in slot order
    assert [e for _t, e in rig.fetches[:3]] == [A, B, C]
    for entity in (A, B, C):
        times = [t for t, e in rig.fetches if e == entity]
        assert len(times) == 5
        assert all(b - a >= STILL_REFRESH_SECONDS for a, b in zip(times, times[1:], strict=False))


async def test_a_failed_fetch_is_not_retried_before_the_interval() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    rig.results[A] = None
    for _ in range(9):
        await rig.tick()
    assert len(rig.fetches) == 1
    await rig.tick(2.0)
    assert len(rig.fetches) == 2
    assert rig.events == []


async def test_a_still_under_two_seconds_old_is_reused_for_a_new_slot() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await rig.tick()
    rig.wanted = [(0, A), (1, A)]
    await rig.tick(STILL_REUSE_SECONDS / 2)
    assert len(rig.fetches) == 1
    assert {slot for slot, _gen in rig.images()} == {0, 1}
    first, second = rig.images()
    assert first[1] != second[1]


async def test_an_older_still_is_not_reused_and_the_new_slot_waits_for_the_next_fetch() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await rig.tick()
    rig.wanted = [(0, A), (1, A)]
    await rig.tick(5.0)
    assert len(rig.fetches) == 1
    assert {slot for slot, _gen in rig.images()} == {0}
    await rig.tick(5.0)
    assert len(rig.fetches) == 2
    assert {slot for slot, _gen in rig.images()} == {0, 1}  # one request fed both slots


async def test_a_slot_that_changes_camera_forgets_its_still() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await rig.tick()
    rig.wanted = [(0, B)]
    assert rig.poller.resend() == ()
    await rig.tick()
    assert [e for _t, e in rig.fetches] == [A, B]


async def test_resend_gives_the_latest_good_still_with_its_age() -> None:
    rig = Rig()
    rig.wanted = [(0, A), (1, B)]
    rig.results[B] = jpeg(16, 16)
    await rig.tick()
    await rig.tick()
    await rig.tick(3.0)
    again = rig.poller.resend()
    assert [(slot, data) for slot, _gen, data, _age in again] == [(0, GOOD), (1, jpeg(16, 16))]
    assert [round(age) for _s, _g, _d, age in again] == [4, 3]
    assert [gen for _s, gen, _d, _a in again] == [1, 2]


async def test_age_updates_carry_no_data() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await rig.tick()
    rig.events.clear()
    await rig.tick(4.0)
    assert rig.events == [(0, 1, None, 4.0)]


async def test_run_ticks_once_per_sleep_and_survives_a_failing_tick(
    caplog: pytest.LogCaptureFixture,
) -> None:
    clock = Clock()
    sleeps: list[float] = []
    calls: list[str] = []
    events: list[object] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock.now += seconds
        if len(sleeps) > 12:
            raise asyncio.CancelledError

    def wanted() -> tuple[tuple[int, str], ...]:
        if len(sleeps) == 1:
            raise RuntimeError("boom")
        return ((0, A),)

    async def fetch(entity: str) -> bytes | None:
        calls.append(entity)
        return GOOD

    poller = StillsPoller(fetch, wanted, lambda: True, lambda *e: events.append(e), clock, sleep)
    with pytest.raises(asyncio.CancelledError):
        await poller.run()
    assert set(sleeps) == {1.0}
    assert len(calls) == 2  # the failing tick cost one second, then 10 s apart
    assert sum("tick failed" in r.getMessage() for r in caplog.records) == 1


async def test_repr_never_shows_bytes() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await rig.tick()
    assert repr(rig.poller) == "StillsPoller(held=1)"
    held = next(iter(rig.poller._held.values()))  # noqa: SLF001
    assert repr(GOOD) not in repr(held)


# --- uploaded images ----------------------------------------------------------------------------

IMG = "/api/image/serve/" + "a" * 32 + "/512x512"
IMG2 = "/api/image/serve/" + "b" * 32 + "/original"


def _by(rig: Rig, source: str) -> list[float]:
    return [t for t, s in rig.fetches if s == source]


async def test_the_camera_requests_are_the_same_with_and_without_an_image_wanted() -> None:
    plain, mixed = Rig(), Rig()
    plain.wanted = [(0, A), (1, B)]
    mixed.wanted = [(0, A), (1, B), (2, IMG)]
    for _ in range(95):
        await plain.tick()
        await mixed.tick()
    for camera in (A, B):
        assert _by(plain, camera) == _by(mixed, camera)
    assert len(_by(mixed, IMG)) == 1


async def test_never_two_requests_in_one_tick_and_the_camera_goes_first() -> None:
    rig = Rig()
    rig.wanted = [(0, IMG), (1, A)]
    await rig.tick()
    assert rig.fetches == [(501.0, A)]
    await rig.tick()
    assert [s for _t, s in rig.fetches] == [A, IMG]
    for _ in range(40):
        before = len(rig.fetches)
        await rig.tick()
        assert len(rig.fetches) - before <= 1


async def test_a_held_image_is_fetched_once_then_again_after_900_seconds() -> None:
    rig = Rig()
    rig.wanted = [(0, IMG)]
    await rig.tick()
    for _ in range(int(IMAGE_REFRESH_SECONDS) - 1):
        await rig.tick()
    assert len(rig.fetches) == 1
    await rig.tick()
    assert len(rig.fetches) == 2
    assert _by(rig, IMG)[1] - _by(rig, IMG)[0] == IMAGE_REFRESH_SECONDS
    assert [gen for _slot, gen in rig.images()] == [1, 2]


async def test_a_failed_image_is_retried_at_300_seconds_and_not_before() -> None:
    rig = Rig()
    rig.wanted = [(0, IMG)]
    rig.results[IMG] = None
    await rig.tick()
    for _ in range(int(IMAGE_RETRY_SECONDS) - 1):
        await rig.tick()
    assert len(rig.fetches) == 1
    await rig.tick()
    assert len(rig.fetches) == 2
    assert rig.events == []
    rig.results[IMG] = GOOD
    for _ in range(int(IMAGE_RETRY_SECONDS)):
        await rig.tick()
    assert len(rig.fetches) == 3
    assert len(rig.images()) == 1
    # The success cleared the failure: the next one is the 900 s refresh, not a 300 s retry.
    for _ in range(int(IMAGE_REFRESH_SECONDS) - 1):
        await rig.tick()
    assert len(rig.fetches) == 3
    await rig.tick()
    assert len(rig.fetches) == 4


async def test_an_image_fetch_that_raises_counts_as_failed() -> None:
    rig = Rig()
    rig.wanted = [(0, IMG)]

    def boom() -> None:
        raise RuntimeError("x")

    rig.on_fetch = boom
    with pytest.raises(RuntimeError):
        await rig.tick()
    rig.on_fetch = None
    for _ in range(int(IMAGE_RETRY_SECONDS) - 1):
        await rig.tick()
    assert len(rig.fetches) == 1
    await rig.tick()
    assert len(rig.fetches) == 2


async def test_an_image_scrolled_out_and_back_is_fetched_again_after_ten_seconds() -> None:
    rig = Rig()
    rig.wanted = [(0, IMG)]
    await rig.tick()
    rig.wanted = []
    await rig.tick()
    rig.wanted = [(0, IMG)]
    await rig.tick()
    assert len(rig.fetches) == 1  # inside the 10 s bound
    for _ in range(int(STILL_REFRESH_SECONDS)):
        await rig.tick()
    assert len(rig.fetches) == 2


async def test_a_closed_gate_drops_the_image_bytes_and_resend_is_empty() -> None:
    rig = Rig()
    rig.wanted = [(0, IMG)]
    await rig.tick()
    assert rig.poller.resend() != ()
    rig.open = False
    await rig.tick()
    assert rig.poller.resend() == ()
    assert len(rig.fetches) == 1
    rig.open = True
    for _ in range(int(STILL_REFRESH_SECONDS)):
        await rig.tick()
    assert len(rig.fetches) == 2
    assert rig.poller.resend() != ()


async def test_a_second_slot_with_the_same_path_takes_the_held_bytes_at_any_age() -> None:
    rig = Rig()
    rig.wanted = [(0, IMG)]
    await rig.tick()
    rig.wanted = [(0, IMG), (1, IMG)]
    await rig.tick(100.0)
    assert len(rig.fetches) == 1
    assert {slot for slot, _gen in rig.images()} == {0, 1}
    assert len({gen for _slot, gen in rig.images()}) == 2


async def test_a_slot_leaving_during_an_image_fetch_gets_nothing() -> None:
    rig = Rig()
    rig.wanted = [(0, IMG), (1, IMG2)]
    rig.on_fetch = lambda: rig.wanted.__setitem__(slice(0, 1), [])
    await rig.tick()
    assert [s for _t, s in rig.fetches] == [IMG]
    assert rig.events == []
    assert rig.poller.resend() == ()


# --- the frames ---------------------------------------------------------------------------------


class Sink:
    def __init__(self) -> None:
        self.frames: list[UiFrame] = []

    def on_frame(self, frame: UiFrame) -> None:
        self.frames.append(frame)


def _layer(content: Content) -> LayerView:
    return layer_view(LayerResult(content), ConnState.CONNECTED, EntityStore(), 1.0)


CONN = ConnView("connected", False, 1.0)


def _still(slot: int, generation: int, data: bytes | None = b"\xff\xd8secret") -> StillDelta:
    return StillDelta(slot, generation, data, 0.0)


def test_a_still_delta_never_shows_its_bytes_and_is_frozen() -> None:
    still = _still(3, 7)
    assert "secret" not in repr(still) and "xff" not in repr(still)
    assert "slot=3" in repr(still)
    with pytest.raises(dataclasses.FrozenInstanceError):
        still.slot = 4  # type: ignore[misc]


def test_stills_reach_the_sink_only_on_full_frames() -> None:
    clock = Clock()
    sink = Sink()
    throttle = FrameThrottle(sink, clock)
    assert throttle.offer(_layer(Content.LIMITED), CONN, stills=(_still(0, 1),))
    clock.now += 1
    assert throttle.offer(_layer(Content.LOCKED), CONN, stills=(_still(0, 2),))
    clock.now += 1
    assert throttle.offer(_layer(Content.FULL), CONN)
    clock.now += 1
    assert throttle.offer(_layer(Content.FULL), CONN, stills=(_still(0, 3),))
    assert [frame.stills for frame in sink.frames] == [(), (), (), (_still(0, 3),)]


def test_a_held_still_is_dropped_when_the_layer_leaves_full() -> None:
    clock = Clock()
    sink = Sink()
    throttle = FrameThrottle(sink, clock)
    assert throttle.offer(_layer(Content.FULL), CONN)
    assert not throttle.offer(_layer(Content.FULL), CONN, stills=(_still(0, 1),))  # within 16 ms
    assert throttle.has_pending
    clock.now += 1
    assert throttle.offer(_layer(Content.LIMITED), CONN)
    assert [frame.stills for frame in sink.frames] == [(), ()]


def test_a_newer_tree_drops_the_stills_held_for_the_old_one() -> None:
    clock = Clock()
    sink = Sink()
    throttle = FrameThrottle(sink, clock)
    tree = CardTree((), (), ())
    assert throttle.offer(_layer(Content.FULL), CONN, tree=tree)
    assert not throttle.offer(_layer(Content.FULL), CONN, stills=(_still(0, 1), _still(1, 1)))
    assert not throttle.offer(_layer(Content.FULL), CONN, tree=tree, stills=(_still(1, 2),))
    clock.now += 1
    assert throttle.poll()
    assert sink.frames[-1].stills == (_still(1, 2),)


async def test_forget_drops_the_held_bytes_at_once() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await rig.tick()
    assert rig.poller.resend() != ()
    rig.poller.forget()
    assert rig.poller.resend() == ()
    assert len(rig.fetches) == 1


def test_the_latest_value_per_slot_wins_and_slots_are_ordered() -> None:
    clock = Clock()
    sink = Sink()
    throttle = FrameThrottle(sink, clock)
    assert throttle.offer(_layer(Content.FULL), CONN)
    assert not throttle.offer(_layer(Content.FULL), CONN, stills=(_still(2, 1), _still(0, 1)))
    assert not throttle.offer(_layer(Content.FULL), CONN, stills=(_still(2, 2),))
    clock.now += 1
    assert throttle.poll()
    assert sink.frames[-1].stills == (_still(0, 1), _still(2, 2))
    clock.now += 1
    assert not throttle.poll()  # nothing is resent by the throttle itself


def test_a_still_alone_makes_a_frame_even_when_nothing_else_changed() -> None:
    clock = Clock()
    sink = Sink()
    throttle = FrameThrottle(sink, clock)
    assert throttle.offer(_layer(Content.FULL), CONN)
    clock.now += 1
    assert throttle.offer(_layer(Content.FULL), CONN, stills=(_still(0, 1, None),))
    assert sink.frames[-1].stills == (_still(0, 1, None),)


# --- the fake source ----------------------------------------------------------------------------


def _root(tmp_path: Path) -> Path:
    (tmp_path / "stills").mkdir()
    return tmp_path


async def test_a_fake_still_passes_the_same_checks_as_a_live_one(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "stills" / f"{A}.jpg").write_bytes(GOOD)
    (root / "stills" / f"{B}.jpg").write_bytes(PNG)
    big = bytearray(jpeg(8, 8))
    big += b"\x00" * (MAX_STILL_BYTES + 1 - len(big))
    (root / "stills" / f"{C}.jpg").write_bytes(bytes(big))
    (root / "stills" / "camera.d.jpg").write_bytes(jpeg(5000, 8))
    (root / "stills" / "camera.e.jpg").mkdir()
    fake = FakeStills(root, (A, B, C, "camera.d", "camera.e", "camera.missing"))
    assert await fake.fetch(A) == GOOD
    for refused in (B, C, "camera.d", "camera.e", "camera.missing"):
        assert await fake.fetch(refused) is None


async def test_a_fake_still_reads_only_allowlisted_cameras(tmp_path: Path) -> None:
    root = _root(tmp_path)
    for name in (A, B, "light.kitchen", "camera.UP"):
        (root / "stills" / f"{name}.jpg").write_bytes(GOOD)
    fake = FakeStills(root, (A, "light.kitchen", "camera.UP"))
    assert await fake.fetch(A) == GOOD
    for refused in (B, "light.kitchen", "camera.UP", "../stills/camera.a", "camera.a/../b", ""):
        assert await fake.fetch(refused) is None


async def test_a_fake_still_path_that_leaves_the_root_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "root"
    (root).mkdir()
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / f"{A}.jpg").write_bytes(GOOD)
    monkeypatch.setattr(stills_module, "FAKE_STILLS_DIR", "../outside")
    assert await FakeStills(root, (A,)).fetch(A) is None


async def test_a_fake_still_is_stat_capped_before_it_is_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _root(tmp_path)
    (root / "stills" / f"{A}.jpg").write_bytes(GOOD)
    opened: list[object] = []
    real_open = Path.open
    monkeypatch.setattr(
        Path, "open", lambda self, *a, **k: (opened.append(self), real_open(self, *a, **k))[1]
    )
    real_stat = Path.stat

    def huge(self: Path, *a: object, **k: object) -> object:
        result = real_stat(self, *a, **k)  # type: ignore[arg-type]
        if self.name == f"{A}.jpg":
            return type("S", (), {"st_size": MAX_STILL_BYTES + 1, "st_mode": result.st_mode})()
        return result

    monkeypatch.setattr(Path, "stat", huge)
    assert await FakeStills(root, (A,)).fetch(A) is None
    assert opened == []


async def test_a_fake_refusal_is_logged_once_per_kind(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    root = _root(tmp_path)
    (root / "stills" / f"{A}.jpg").write_bytes(PNG)
    fake = FakeStills(root, (A,))
    for _ in range(3):
        assert await fake.fetch(A) is None
        assert await fake.fetch(B) is None
    messages = [r.getMessage() for r in caplog.records]
    assert sorted(messages) == ["stills: fake not_allowed", "stills: fake not_jpeg"]


async def test_a_held_radar_picture_is_fetched_slowly_a_missing_one_is_not() -> None:
    rig = Rig()
    rig.wanted = [(0, RADAR)]
    rig.results[RADAR] = None
    for _ in range(11):
        await rig.tick()
    times = [at for at, _ in rig.fetches]
    assert [b - a for a, b in zip(times, times[1:], strict=False)] == [10.0]
    rig.results[RADAR] = GOOD
    for _ in range(int(RADAR_REFRESH_SECONDS) + 10):
        await rig.tick()
    times = [at for at, _ in rig.fetches]
    assert times[-1] - times[-2] == RADAR_REFRESH_SECONDS


# -- the camera pop-up without a live picture -------------------------------------------------


def _gaps(rig: Rig) -> list[float]:
    times = [at for at, _ in rig.fetches]
    return [b - a for a, b in zip(times, times[1:], strict=False)]


async def test_a_fast_camera_is_fetched_every_two_seconds_only_while_it_is_fast() -> None:
    fast = [True]
    rig = Rig(fast=lambda: fast[0])
    rig.wanted = [(1000, A)]
    for _ in range(11):
        await rig.tick()
    assert POPUP_REFRESH_SECONDS == 2.0 < STILL_REFRESH_SECONDS
    assert _gaps(rig) == [POPUP_REFRESH_SECONDS] * 5
    fast[0] = False
    rig.fetches.clear()
    for _ in range(25):
        await rig.tick()
    assert _gaps(rig) == [STILL_REFRESH_SECONDS]
    assert [gen for _slot, gen in rig.images()] == list(range(1, 9))  # never repeats


async def test_a_fast_camera_that_keeps_failing_is_still_tried_seldom() -> None:
    rig = Rig(fast=lambda: True)
    rig.wanted = [(1000, A)]
    rig.results[A] = None
    for _ in range(70):
        await rig.tick()
    assert _gaps(rig) == [POPUP_REFRESH_SECONDS, POPUP_REFRESH_SECONDS, STILL_RETRY_SECONDS]


async def test_a_held_radar_picture_stays_slow_when_fast() -> None:
    rig = Rig(fast=lambda: True)
    rig.wanted = [(1000, RADAR)]
    for _ in range(int(RADAR_REFRESH_SECONDS) + 5):
        await rig.tick()
    assert _gaps(rig) == [RADAR_REFRESH_SECONDS]


# -- long unattended running ------------------------------------------------------------------


async def _run(rig: Rig, ticks: int, hanging: tuple[str, ...] = ()) -> None:
    """Tick for a while; a hanging camera costs the whole five second timeout."""
    async def fetch(entity: str) -> bytes | None:
        rig.fetches.append((rig.clock.now, entity))
        rig.clock.now += 5.0 if entity in hanging else 0.2
        return None if entity in hanging else GOOD

    rig.poller._fetch = fetch  # noqa: SLF001
    for _ in range(ticks):
        rig.clock.now += 1.0
        await rig.poller.tick()


@pytest.mark.parametrize("hanging", [("camera.a", "camera.b"), ("camera.b", "camera.c")])
async def test_cameras_that_time_out_do_not_starve_the_others(hanging: tuple[str, ...]) -> None:
    rig = Rig()
    image = "/api/image/serve/" + "a" * 32 + "/original"
    rig.wanted = [(0, A), (1, B), (2, C), (3, "camera.d"), (4, image)]
    await _run(rig, 600, hanging)
    for camera in {A, B, C, "camera.d"} - set(hanging):
        times = _by(rig, camera)
        gaps = [b - a for a, b in zip(times, times[1:], strict=False)]
        assert len(times) > 30 and max(gaps) < 25, camera
    assert _by(rig, image)
    for camera in hanging:  # still tried, but rarely
        assert 5 <= len(_by(rig, camera)) <= 20


async def test_a_camera_that_answers_again_is_polled_at_the_normal_rate() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await _run(rig, 120, (A,))
    rig.fetches.clear()
    await _run(rig, 120)
    times = _by(rig, A)
    assert max(b - a for a, b in zip(times, times[1:], strict=False)) < 12


@pytest.mark.parametrize("away", ["dark", "scrolled"])
async def test_an_old_picture_shows_its_true_age_until_a_new_one_arrives(away: str) -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await _run(rig, 1)
    generation = rig.events[-1][1]
    taken = rig.clock.now
    if away == "dark":
        rig.open = False
        rig.poller.forget()
    else:
        rig.wanted = []
    await rig.poller.tick()
    rig.events.clear()
    rig.clock.now += 8 * 3600
    rig.open, rig.wanted = True, [(0, A)]
    await _run(rig, 3, (A,))
    slot, shown, data, age = rig.events[-1]
    assert (slot, shown, data) == (0, generation, None)
    assert age >= 8 * 3600 and age <= rig.clock.now - taken
    await _run(rig, 70)
    assert rig.events[-1][1] > generation and rig.events[-1][3] < 60


async def test_a_slot_given_to_another_camera_does_not_age_the_old_picture() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await _run(rig, 1)
    rig.wanted = [(0, B)]
    rig.events.clear()
    await _run(rig, 3, (B,))
    assert rig.events == []


async def test_a_rebuilt_main_view_forgets_the_pictures_it_no_longer_shows() -> None:
    rig = Rig()
    rig.wanted = [(0, A), (1000, B)]
    await _run(rig, 3)
    rig.poller.forget()
    rig.poller.tree_sent()
    rig.events.clear()
    await _run(rig, 3, (A, B))
    assert {event[0] for event in rig.events} == {1000}  # an open pop-up kept its own picture


async def test_many_popups_do_not_stop_the_age_of_a_main_view_picture() -> None:
    rig = Rig()
    rig.wanted = [(0, A)]
    await _run(rig, 1)
    for number in range(1, 80):
        rig.wanted = [(1000 + number * 100, B)]
        rig.poller._attempts.clear()  # noqa: SLF001  (each pop-up fetches its own picture)
        await _run(rig, 1)
    rig.wanted = [(0, A)]
    rig.events.clear()
    await _run(rig, 2, (A,))
    assert rig.events and rig.events[-1][0] == 0


# --- album art ----------------------------------------------------------------------------------

ART, ART2 = "media_player.den#" + "a" * 16, "media_player.den#" + "b" * 16


async def test_art_is_fetched_once_and_again_only_when_it_changes() -> None:
    rig = Rig()
    rig.wanted = [(0, ART)]
    for _ in range(int(IMAGE_REFRESH_SECONDS) * 2):
        await rig.tick()
    assert [s for _, s in rig.fetches] == [ART]
    assert rig.poller.uploaded(0)  # the GUI may take a PNG too
    rig.wanted = [(0, ART2)]
    await rig.tick()
    await rig.tick()
    assert [s for _, s in rig.fetches] == [ART, ART2]
    assert [gen for _, gen in rig.images()] == [1, 2]


async def test_art_that_changes_during_its_fetch_is_dropped() -> None:
    rig = Rig()
    rig.wanted = [(0, ART)]
    rig.on_fetch = lambda: setattr(rig, "wanted", [(0, ART2)])
    await rig.tick()
    assert rig.images() == []
    await rig.tick()
    assert [s for _, s in rig.fetches] == [ART, ART2] and len(rig.images()) == 1


async def test_a_camera_goes_before_art_and_missing_art_is_retried_seldom() -> None:
    rig = Rig()
    rig.wanted = [(0, A), (1, ART)]
    rig.results[ART] = None
    await rig.tick()
    await rig.tick()
    assert [s for _, s in rig.fetches] == [A, ART]
    for _ in range(int(IMAGE_RETRY_SECONDS) - 1):
        await rig.tick()
    assert len(_by(rig, ART)) == 1
    for _ in range(3):
        await rig.tick()
    assert len(_by(rig, ART)) == 2


async def test_the_pictures_of_a_long_evening_are_not_remembered() -> None:
    rig = Rig()
    for n in range(20):
        rig.wanted = [(0, f"media_player.den#{n:016x}")]
        rig.results[rig.wanted[0][1]] = None
        await rig.tick()
        await rig.tick(IMAGE_RETRY_SECONDS)
    assert len(rig.fetches) > 20
    assert len(rig.poller._attempts) <= 2  # noqa: SLF001
    assert len(rig.poller._image_failed) <= 2  # noqa: SLF001
