"""Uploaded image path rule and the tokenless fetch (M3.11 image-fetch, C36, C57, Q10).

Uses the rig of tests/test_stills_fetcher.py: fakeha.py on 127.0.0.1, an injected timeout.
"""

import asyncio
import logging
import os
import struct
from pathlib import Path

import pytest
from multidict import CIMultiDict

from fakeha import TIMEOUT, TOKEN
from hapanel.engine.ha.stills import (
    FakeStills,
    StillUrlRefused,
    art_source,
    art_url,
    image_path,
    image_url,
)
from test_stills_fetcher import CAMERA, GOOD, PNG, Rig, jpeg
from test_stills_fetcher import rig as rig  # the fixture, re-exported for pytest
from test_stills_validate import png

IMAGE_ID = "0123456789abcdef0123456789abcdef"
PATH = f"/api/image/serve/{IMAGE_ID}/512x512"


@pytest.mark.parametrize("size", ["original", "256x256", "512x512"])
def test_image_path_accepts(size: str) -> None:
    path = f"/api/image/serve/{IMAGE_ID}/{size}"
    assert image_path(path) == path
    assert image_path({"media_content_id": path}) == path


@pytest.mark.parametrize(
    "value",
    [
        None,
        42,
        b"/api/image/serve/" + IMAGE_ID.encode() + b"/original",
        "",
        {},
        {"media_content_id": None},
        {"other": PATH},
        f"http://10.0.0.5:8123{PATH}",
        f"//10.0.0.5{PATH}",
        f"{PATH}?x=1",
        f"{PATH}#frag",
        f"{PATH}\n",
        f" {PATH}",
        f"/api/image/serve/{IMAGE_ID}/%6friginal",
        f"/api/image/serve/{IMAGE_ID[:-1]}%61/original",
        f"/api/image/serve/../serve/{IMAGE_ID}/original",
        f"/api/image/serve/{IMAGE_ID}/../original",
        f"/api/image/serve/./{IMAGE_ID}/original",
        f"/api/image/serve/{IMAGE_ID}/original/",
        f"/api/image/serve/{IMAGE_ID}/1024x1024",
        f"/api/image/serve/{IMAGE_ID}/Original",
        f"/api/image/serve/{IMAGE_ID.upper()}/original",
        f"/api/image/serve/{IMAGE_ID[:-1]}/original",
        f"/api/image/serve/{IMAGE_ID}0/original",
        f"/API/image/serve/{IMAGE_ID}/original",
        "/local/picture.jpg",
        "media-source://media_source/local/picture.jpg",
        {"media_content_id": "media-source://media_source/local/picture.jpg"},
        "/api/camera_proxy/camera.front",
    ],
)
def test_image_path_refuses(value: object) -> None:
    assert image_path(value) is None


def test_image_url_uses_the_configured_host_only() -> None:
    assert image_url("ws://10.0.0.5:8123/api/websocket", PATH) == f"http://10.0.0.5:8123{PATH}"
    assert image_url("wss://[2001:db8::1]:443/api/websocket", PATH) == (
        f"https://[2001:db8::1]:443{PATH}"
    )
    with pytest.raises(StillUrlRefused):
        image_url("ws://10.0.0.5:8123/api/websocket", "http://evil.example/x.jpg")
    with pytest.raises(StillUrlRefused):
        image_url("http://10.0.0.5:8123/api/websocket", PATH)


async def test_good_image_has_no_authorization_header(rig: Rig) -> None:
    await rig.connect()
    assert await rig.fetcher.fetch_image(PATH) == GOOD
    assert rig.fake.still_requests == [{"path": PATH, "query": "", "has_auth": False}]


async def test_fetch_source_routes_by_shape(rig: Rig) -> None:
    await rig.connect()
    assert await rig.fetcher.fetch_source(PATH) == GOOD
    assert await rig.fetcher.fetch_source(CAMERA) == GOOD
    assert [(r["path"], r["has_auth"]) for r in rig.fake.still_requests] == [
        (PATH, False),
        (f"/api/camera_proxy/{CAMERA}", True),
    ]


async def test_bad_path_sends_nothing(rig: Rig) -> None:
    await rig.connect()
    assert await rig.fetcher.fetch_image("http://10.0.0.5/x.jpg") is None
    assert await rig.fetcher.fetch_image(f"{PATH}?a=b") is None
    assert rig.fake.still_requests == []


async def test_redirect_not_followed(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_status = 302
    rig.fake.still_headers = {"Location": f"/api/camera_proxy/{CAMERA}"}
    assert await rig.fetcher.fetch_image(PATH) is None
    assert len(rig.fake.still_requests) == 1


async def test_png_labelled_jpeg_refused(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_body = PNG
    assert await rig.fetcher.fetch_image(PATH) is None


async def test_wrong_type_refused(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_headers = {"Content-Type": "image/gif"}
    assert await rig.fetcher.fetch_image(PATH) is None


async def test_a_png_is_taken_for_an_upload_and_never_for_a_camera(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_headers = {"Content-Type": "image/png"}
    rig.fake.still_body = png(12, 9)
    assert await rig.fetcher.fetch_source(PATH) == png(12, 9)
    assert await rig.fetcher.fetch_source(CAMERA) is None
    rig.fake.still_body = GOOD  # a JPEG that says it is a PNG
    assert await rig.fetcher.fetch_source(PATH) is None


async def test_gzip_refused(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_headers = {"Content-Type": "image/jpeg", "Content-Encoding": "gzip"}
    assert await rig.fetcher.fetch_image(PATH) is None


async def test_duplicate_headers_refused(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_headers = CIMultiDict(  # type: ignore[assignment]
        [("Content-Type", "image/jpeg"), ("Content-Type", "image/jpeg")]
    )
    assert await rig.fetcher.fetch_image(PATH) is None


async def test_oversized_refused(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_body = GOOD + b"\x00" * (2 * 1024 * 1024)
    assert await rig.fetcher.fetch_image(PATH) is None


async def test_oversized_dimensions_refused(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_body = jpeg(4097, 8)
    assert await rig.fetcher.fetch_image(PATH) is None


async def test_hang_ends_through_injected_timeout(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_hang = True
    task = asyncio.create_task(rig.fetcher.fetch_image(PATH))
    async with asyncio.timeout(TIMEOUT):
        await rig.fake.still_hung.wait()
    cm = rig.timeouts[-1]
    assert isinstance(cm, asyncio.Timeout)
    cm.reschedule(asyncio.get_running_loop().time())
    async with asyncio.timeout(TIMEOUT):
        assert await task is None
    assert rig.fetcher.active


@pytest.mark.parametrize("status", [401, 403])
async def test_401_and_403_leave_the_fetcher_active(rig: Rig, status: int) -> None:
    await rig.connect()
    rig.fake.still_status = status
    assert await rig.fetcher.fetch_image(PATH) is None
    assert rig.fetcher.active
    assert rig.auth_failures == 0
    assert not rig.latch_path.exists()
    rig.fake.still_status = 200
    assert await rig.fetcher.fetch(CAMERA) == GOOD  # a camera still still works
    assert await rig.fetcher.fetch_image(PATH) == GOOD
    assert rig.auth_failures == 0


async def test_latched_token_stops_image_requests(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_status = 401
    assert await rig.fetcher.fetch(CAMERA) is None  # a camera 401 latches
    assert not rig.fetcher.active
    before = len(rig.fake.still_requests)
    rig.fake.still_status = 200
    assert await rig.fetcher.fetch_image(PATH) is None
    assert len(rig.fake.still_requests) == before


async def test_nothing_requested_before_connect_after_disconnect_or_close(rig: Rig) -> None:
    assert await rig.fetcher.fetch_image(PATH) is None  # not yet authenticated
    await rig.connect()
    rig.fetcher.disconnected()
    assert await rig.fetcher.fetch_image(PATH) is None
    rig.fetcher.authenticated()
    await rig.fetcher.close()
    assert await rig.fetcher.fetch_image(PATH) is None
    assert rig.fake.still_requests == []


async def test_path_and_id_never_in_logs_or_repr(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    await rig.connect()
    caplog.clear()
    for status, body in ((401, GOOD), (403, GOOD), (200, PNG), (200, GOOD)):
        rig.fake.still_status = status
        rig.fake.still_body = body
        await rig.fetcher.fetch_image(PATH)
    await rig.fetcher.fetch_image(f"{PATH}?x=1")
    text = caplog.text + repr(rig.fetcher)
    assert IMAGE_ID not in text
    assert "image/serve" not in text
    assert TOKEN not in text


# Album art ----------------------------------------------------------------------------------

ART = "media_player.den#0123456789abcdef"
ART_PATH = "/api/media_player_proxy/media_player.den"


@pytest.mark.parametrize(("entity", "digest"), [
    ("media_player.den", None), ("media_player.den", "0123"), ("media_player.den", ""),
    ("media_player.den/../x", "0" * 16), ("media_player.den?a=b", "0" * 16),
    ("media_player.Den", "0" * 16), ("media_player.den\n", "0" * 16), ("camera.a", "0" * 16),
    ("media_player.den", "0" * 16 + "\n"),
])
def test_art_source_refuses(entity: str, digest: object) -> None:
    assert art_source(entity, digest) is None


def test_the_art_url_is_the_fixed_path_of_the_player_on_the_configured_host() -> None:
    assert art_source("media_player.den", "0123456789abcdef") == ART
    assert art_url("ws://10.0.0.5:8123/api/websocket", ART) == f"http://10.0.0.5:8123{ART_PATH}"
    for source in ("media_player.den", ART_PATH, f"{ART}?token=x", "camera.a#" + "0" * 16):
        with pytest.raises(StillUrlRefused):
            art_url("ws://10.0.0.5:8123/api/websocket", source)
    with pytest.raises(StillUrlRefused):
        art_url("http://10.0.0.5:8123/api/websocket", ART)


async def test_art_is_asked_for_with_the_token_in_the_header_only(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    assert await rig.fetcher.fetch_source(ART) is None  # not yet authenticated
    await rig.connect()
    assert await rig.fetcher.fetch_source(ART) == GOOD
    assert rig.fake.still_requests == [{"path": ART_PATH, "query": "", "has_auth": True}]
    rig.fake.still_headers = {"Content-Type": "image/png"}
    rig.fake.still_body = png(12, 9)
    assert await rig.fetcher.fetch_source(ART) == png(12, 9)
    caplog.clear()
    rig.fake.still_status = 404
    assert await rig.fetcher.fetch_source(ART) is None
    assert "media_player" not in caplog.text and TOKEN not in caplog.text


@pytest.mark.parametrize("knobs", [
    {"still_status": 302, "still_headers": {"Location": "/api/camera_proxy/camera.x"}},
    {"still_headers": {"Content-Type": "image/webp"}},
    {"still_body": GOOD + b"\x00" * (2 * 1024 * 1024)},
    {"still_body": jpeg(4097, 8)},
    {"still_body": PNG},
])
async def test_art_has_the_limits_of_an_uploaded_image(rig: Rig, knobs: dict[str, object]) -> None:
    await rig.connect()
    for name, value in knobs.items():
        setattr(rig.fake, name, value)
    assert await rig.fetcher.fetch_source(ART) is None
    assert len(rig.fake.still_requests) == 1 and rig.fetcher.active


async def test_a_token_refused_for_art_is_refused_for_good(rig: Rig) -> None:
    await rig.connect()
    rig.fake.still_status = 401
    assert await rig.fetcher.fetch_source(ART) is None
    assert not rig.fetcher.active and rig.auth_failures == 1
    assert await rig.fetcher.fetch_source(ART) is None
    assert len(rig.fake.still_requests) == 1


async def test_fake_art_is_a_file_named_after_the_player(tmp_path: Path) -> None:
    root = _root(tmp_path)
    fake = FakeStills(root, ())
    assert await fake.fetch_source(ART) is None
    (root / "images" / "media_player.den.jpg").write_bytes(GOOD)
    assert await fake.fetch_source(ART) == GOOD


# FakeStills ---------------------------------------------------------------------------------


def _root(tmp_path: Path) -> Path:
    (tmp_path / "images").mkdir(parents=True)
    return tmp_path


async def test_fake_good_image_and_routing(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "images" / f"{IMAGE_ID}.jpg").write_bytes(GOOD)
    (root / "stills").mkdir()
    (root / "stills" / f"{CAMERA}.jpg").write_bytes(jpeg(9, 9))
    fake = FakeStills(root, (CAMERA,))
    assert await fake.fetch_image(PATH) == GOOD
    assert await fake.fetch_source(PATH) == GOOD
    assert await fake.fetch_source(CAMERA) == jpeg(9, 9)


async def test_fake_refuses_bad_path_and_missing_file(tmp_path: Path) -> None:
    root = _root(tmp_path)
    fake = FakeStills(root, (CAMERA,))
    assert await fake.fetch_image(f"{PATH}?x=1") is None
    assert await fake.fetch_image(PATH) is None  # no such file


async def test_fake_takes_a_png(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "images" / f"{IMAGE_ID}.png").write_bytes(png(5, 5))
    assert await FakeStills(root, ()).fetch_image(PATH) == png(5, 5)


async def test_fake_refuses_bad_bytes(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "images" / f"{IMAGE_ID}.jpg").write_bytes(PNG)
    assert await FakeStills(root, ()).fetch_image(PATH) is None
    (root / "images" / f"{IMAGE_ID}.jpg").write_bytes(
        b"\xff\xd8\xff" + struct.pack(">H", 99) + b"x"
    )
    assert await FakeStills(root, ()).fetch_image(PATH) is None


async def test_fake_refuses_a_link_that_leaves_the_root(tmp_path: Path) -> None:
    root = _root(tmp_path / "scenario")
    outside = tmp_path / "outside.jpg"
    outside.write_bytes(GOOD)
    link = root / "images" / f"{IMAGE_ID}.jpg"
    try:
        os.symlink(outside, link)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    assert await FakeStills(root, ()).fetch_image(PATH) is None


async def test_fake_dot_dot_id_never_reaches_the_file_system(tmp_path: Path) -> None:
    root = _root(tmp_path / "scenario")
    (tmp_path / "secret.jpg").write_bytes(GOOD)
    fake = FakeStills(root, ())
    assert await fake.fetch_image("/api/image/serve/../../secret/original") is None
    assert await fake.fetch_source("../secret") is None


def test_logging_is_quiet_for_good_use(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    assert image_path(PATH) == PATH
    assert caplog.text == ""
