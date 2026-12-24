"""Map tiles from Home Assistant's own proxy: the source rule, the fetch and the poll.

Uses the rig of tests/test_stills_fetcher.py (fakeha.py on 127.0.0.1) and the poller rig of
tests/test_stills_poll.py.
"""

from pathlib import Path

import pytest

from fakeha import TOKEN
from hapanel.engine.ha.stills import (
    IMAGE_RETRY_SECONDS,
    FakeStills,
    StillUrlRefused,
    is_image,
    is_tile,
    tile_source,
    tile_url,
)
from test_stills_fetcher import CAMERA, GOOD, Rig
from test_stills_fetcher import rig as rig  # the fixture, re-exported for pytest
from test_stills_poll import Rig as PollRig
from test_stills_validate import png

TILE = "/api/map_tiles/raster/16/1000/2000.png"
OTHER = "/api/map_tiles/raster/15/500/1000.png"
PNG_HEADERS = {"Content-Type": "image/png"}


def test_a_tile_source_is_the_fixed_path_of_one_tile() -> None:
    assert tile_source(16, 1000, 2000) == TILE
    assert tile_source(0, 0, 0) == "/api/map_tiles/raster/0/0/0.png"
    assert tile_source(19, 2**19 - 1, 0) is not None
    assert is_tile(TILE) and is_image(TILE)


@pytest.mark.parametrize(("zoom", "x", "y"), [
    (20, 0, 0), (16, 2**16, 0), (16, 0, 2**16), (-1, 0, 0), (16, -1, 0), (1, 2, 0),
])
def test_a_tile_outside_the_grid_is_no_source(zoom: int, x: int, y: int) -> None:
    assert tile_source(zoom, x, y) is None


@pytest.mark.parametrize("source", [
    f"{TILE}?token=x", f"{TILE}\n", f"http://example.com{TILE}", TILE.replace(".png", ".mvt"),
    "/api/map_tiles/raster/16/1000/../2000.png", "/api/map_tiles/raster/016/1000/2000.png",
    "/api/map_tiles/raster/16/01000/2000.png", "/api/map_tiles/raster/16/1000/2000",
    "/api/map_tiles/vector/14/1000/2000.png", "/api/map_tiles/raster/16/%31000/2000.png",
    "/api/map_tiles/raster/20/0/0.png", "/api/map_tiles/raster/2/4/0.png", "camera.a", "",
])
def test_anything_else_is_not_a_tile(source: str) -> None:
    assert not is_tile(source)
    with pytest.raises(StillUrlRefused):
        tile_url("ws://10.0.0.5:8123/api/websocket", source)


def test_the_tile_url_is_on_the_configured_host_only() -> None:
    assert tile_url("ws://10.0.0.5:8123/api/websocket", TILE) == f"http://10.0.0.5:8123{TILE}"
    assert tile_url("wss://[2001:db8::1]:443/api/websocket", TILE) == (
        f"https://[2001:db8::1]:443{TILE}"
    )
    with pytest.raises(StillUrlRefused):
        tile_url("http://10.0.0.5:8123/api/websocket", TILE)


async def test_a_tile_is_asked_for_with_the_token_in_the_header_only(rig: Rig) -> None:
    assert await rig.fetcher.fetch_source(TILE) is None  # not yet authenticated
    await rig.connect()
    rig.fake.still_headers = PNG_HEADERS
    rig.fake.still_body = png(256, 256)
    assert await rig.fetcher.fetch_source(TILE) == png(256, 256)
    assert rig.fake.still_requests == [{"path": TILE, "query": "", "has_auth": True}]


@pytest.mark.parametrize("knobs", [
    {"still_status": 302, "still_headers": {"Location": "/api/camera_proxy/camera.x"}},
    {"still_headers": {"Content-Type": "text/html"}},
    {"still_headers": {**PNG_HEADERS, "Content-Encoding": "gzip"}},
    {"still_body": png(256, 256) + b"\x00" * (2 * 1024 * 1024)},
    {"still_body": png(4097, 256)},
    {"still_body": GOOD},  # a JPEG that says it is a PNG
    {"still_status": 404},  # a Home Assistant without the proxy, or a tile outside the grid
    {"still_status": 502},  # the tile server did not answer Home Assistant
])
async def test_a_tile_has_the_limits_of_an_uploaded_image(
    rig: Rig, knobs: dict[str, object]
) -> None:
    await rig.connect()
    rig.fake.still_headers = PNG_HEADERS
    rig.fake.still_body = png(256, 256)
    for name, value in knobs.items():
        setattr(rig.fake, name, value)
    assert await rig.fetcher.fetch_source(TILE) is None
    assert len(rig.fake.still_requests) == 1 and rig.fetcher.active
    assert rig.auth_failures == 0


async def test_a_403_on_a_tile_does_not_stop_the_camera_stills(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_status = 403
    assert await rig.fetcher.fetch_source(TILE) is None
    assert rig.fetcher.active and rig.auth_failures == 0
    rig.fake.still_status = 200
    assert await rig.fetcher.fetch(CAMERA) == GOOD
    rig.fake.still_status = 403
    assert await rig.fetcher.fetch(CAMERA) is None  # on a camera it still stops them
    assert not rig.fetcher.active


async def test_a_token_refused_for_a_tile_is_refused_for_good(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_status = 401
    assert await rig.fetcher.fetch_source(TILE) is None
    assert not rig.fetcher.active and rig.auth_failures == 1
    assert await rig.fetcher.fetch_source(TILE) is None
    assert len(rig.fake.still_requests) == 1


async def test_a_tile_is_never_named_in_logs_or_repr(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.connect()
    caplog.clear()
    for status in (403, 404, 502, 200):
        rig.fake.still_status = status
        await rig.fetcher.fetch_source(TILE)
    await rig.fetcher.fetch_source(f"{TILE}?x=1")
    text = caplog.text + repr(rig.fetcher)
    for word in ("map_tiles", "1000", "2000", TOKEN):
        assert word not in text


async def test_a_fake_tile_is_a_file_named_after_its_numbers(tmp_path: Path) -> None:
    fake = FakeStills(tmp_path, ())
    assert await fake.fetch_source(TILE) is None  # no such file
    (tmp_path / "tiles").mkdir()
    (tmp_path / "tiles" / "16-1000-2000.png").write_bytes(png(256, 256))
    assert await fake.fetch_source(TILE) == png(256, 256)
    assert await fake.fetch_source(OTHER) is None
    (tmp_path / "tiles" / "15-500-1000.png").write_bytes(GOOD)  # not a PNG
    assert await fake.fetch_source(OTHER) is None


async def test_a_tile_waits_for_the_cameras_and_is_shared_like_an_image() -> None:
    rig = PollRig()
    rig.wanted = [(0, "camera.a"), (1, TILE), (2, TILE)]
    await rig.tick()
    await rig.tick()
    assert [s for _, s in rig.fetches] == ["camera.a", TILE]
    assert sorted(slot for slot, _gen in rig.images()) == [0, 1, 2]
    assert rig.poller.uploaded(1) and not rig.poller.uploaded(0)


async def test_a_tile_that_is_left_is_dropped_and_the_next_one_fetched() -> None:
    rig = PollRig()
    rig.wanted = [(1, TILE)]
    await rig.tick()
    rig.wanted = [(1, OTHER)]
    await rig.tick()
    assert [s for _, s in rig.fetches] == [TILE, OTHER]
    assert [held.entity for held in rig.poller._held.values()] == [OTHER]  # noqa: SLF001


async def test_the_tiles_of_a_long_trip_are_not_remembered() -> None:
    rig = PollRig()
    for n in range(20):
        rig.wanted = [(0, f"/api/map_tiles/raster/16/{n}/7.png")]
        await rig.tick()
        await rig.tick(IMAGE_RETRY_SECONDS)
    assert len(rig.fetches) >= 20
    assert len(rig.poller._attempts) <= 2  # noqa: SLF001
