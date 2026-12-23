"""Still validation before decode (C36, C57; PLAN.md 8.2)."""

import struct

import pytest

from hapanel.engine.ha.stills import (
    MAX_JPEG_MARKERS,
    MAX_STILL_BYTES,
    StillRefusal,
    check_headers,
    jpeg_size,
    validate_body,
)

SOI = b"\xff\xd8"
EOI = b"\xff\xd9"
OK_HEADERS = {"Content-Type": "image/jpeg", "Content-Length": "1000"}


def seg(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def sof(width: int, height: int, marker: int = 0xC0) -> bytes:
    return seg(marker, b"\x08" + struct.pack(">HH", height, width) + b"\x01\x01\x11\x00")


def jpeg(width: int, height: int, marker: int = 0xC0) -> bytes:
    return SOI + seg(0xE0, b"JFIF\x00") + sof(width, height, marker) + seg(0xDA, b"\x00") + EOI


PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
SOS_FIRST = SOI + b"\xff\xe0\x00\x02" + seg(0xDA, b"\x00") + sof(10, 10) + EOI
FLOOD = SOI + seg(0xE1, b"x") * (MAX_JPEG_MARKERS + 1) + sof(10, 10)

REFUSED_BODIES = [
    ("png", PNG, StillRefusal.NOT_JPEG),
    ("gif", b"GIF89a" + b"\x00" * 32, StillRefusal.NOT_JPEG),
    ("svg", b"<svg xmlns='http://www.w3.org/2000/svg'/>", StillRefusal.NOT_JPEG),
    ("soi_only", SOI, StillRefusal.NOT_JPEG),
    ("empty", b"", StillRefusal.NOT_JPEG),
    ("truncated_length", SOI + b"\xff\xe0\x00", StillRefusal.NOT_JPEG),
    ("segment_past_end", SOI + b"\xff\xe0\xff\xff\x00", StillRefusal.NOT_JPEG),
    ("zero_width", jpeg(0, 10), StillRefusal.NOT_JPEG),
    ("zero_height", jpeg(10, 0), StillRefusal.NOT_JPEG),
    ("sof_after_sos", SOS_FIRST, StillRefusal.NOT_JPEG),
    ("dht_is_not_sof", SOI + seg(0xC4, b"\x00" * 10) + EOI, StillRefusal.NOT_JPEG),
    ("marker_flood", FLOOD, StillRefusal.NOT_JPEG),
    ("4097_wide", jpeg(4097, 10), StillRefusal.DIMENSIONS),
    ("4097_high", jpeg(10, 4097), StillRefusal.DIMENSIONS),
    ("over_cap", jpeg(10, 10) + b"\x00" * MAX_STILL_BYTES, StillRefusal.TOO_LARGE),
]


@pytest.mark.parametrize(
    ("name", "body", "why"), REFUSED_BODIES, ids=[r[0] for r in REFUSED_BODIES]
)
def test_body_refused(name: str, body: bytes, why: StillRefusal) -> None:
    refusal = validate_body(body)
    assert refusal is why
    assert body[:8].hex() not in str(refusal) or not body
    assert "PNG" not in str(refusal) and "GIF" not in str(refusal)


def test_exact_cap_is_accepted_size() -> None:
    body = jpeg(10, 10)
    assert validate_body(body + b"\x00" * (MAX_STILL_BYTES - len(body))) is None
    assert (
        validate_body(body + b"\x00" * (MAX_STILL_BYTES - len(body) + 1)) is StillRefusal.TOO_LARGE
    )


def test_max_dimensions_accepted() -> None:
    assert validate_body(jpeg(4096, 4096)) is None
    assert jpeg_size(jpeg(4096, 4096)) == (4096, 4096)


@pytest.mark.parametrize(
    "marker", [0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF]
)
def test_every_sof_kind_gives_size(marker: int) -> None:
    assert jpeg_size(jpeg(640, 480, marker)) == (640, 480)
    assert validate_body(jpeg(640, 480, marker)) is None


def test_fill_bytes_and_standalone_markers_are_skipped() -> None:
    data = SOI + b"\xff\xff\xff" + b"\xe0\x00\x04ab" + b"\xff\xd0" + sof(32, 16) + EOI
    assert jpeg_size(data) == (32, 16)


def test_marker_bound_boundary() -> None:
    ok = SOI + seg(0xE1, b"x") * (MAX_JPEG_MARKERS - 1) + sof(10, 10)
    assert jpeg_size(ok) == (10, 10)


@pytest.mark.parametrize(
    ("status", "headers", "why"),
    [
        (302, OK_HEADERS, StillRefusal.STATUS),
        (204, OK_HEADERS, StillRefusal.STATUS),
        (200, {"Content-Type": "image/png"}, StillRefusal.CONTENT_TYPE),
        (200, {}, StillRefusal.CONTENT_TYPE),
        (200, {"Content-Type": "image/jpeg2"}, StillRefusal.CONTENT_TYPE),
        (200, {**OK_HEADERS, "Content-Encoding": "gzip"}, StillRefusal.CONTENT_ENCODING),
        (
            200,
            {**OK_HEADERS, "Content-Length": str(MAX_STILL_BYTES + 1)},
            StillRefusal.CONTENT_LENGTH,
        ),
        (200, {**OK_HEADERS, "Content-Length": "12abc"}, StillRefusal.CONTENT_LENGTH),
        (200, {**OK_HEADERS, "Content-Length": "-5"}, StillRefusal.CONTENT_LENGTH),
        (200, {**OK_HEADERS, "Content-Length": "1,2"}, StillRefusal.CONTENT_LENGTH),
        (200, {**OK_HEADERS, "Content-Length": ""}, StillRefusal.CONTENT_LENGTH),
        (200, {**OK_HEADERS, "Content-Length": "9" * 40}, StillRefusal.CONTENT_LENGTH),
        (
            200,
            [("Content-Type", "image/jpeg"), ("content-type", "image/jpeg")],
            StillRefusal.DUPLICATE_HEADER,
        ),
        (
            200,
            [("Content-Type", "image/jpeg"), ("Content-Length", "1"), ("content-length", "1")],
            StillRefusal.DUPLICATE_HEADER,
        ),
    ],
)
def test_headers_refused(status: int, headers: object, why: StillRefusal) -> None:
    assert check_headers(status, headers) is why  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "headers",
    [
        OK_HEADERS,
        {"content-type": "IMAGE/JPEG; charset=binary"},
        {"Content-Type": "image/jpeg", "Content-Encoding": "identity"},
        {"Content-Type": "image/jpeg", "Content-Length": str(MAX_STILL_BYTES)},
        [("Content-Type", "image/jpeg")],
    ],
)
def test_headers_accepted(headers: object) -> None:
    assert check_headers(200, headers) is None  # type: ignore[arg-type]


def test_refusal_words_are_fixed() -> None:
    assert {r.value for r in StillRefusal} == {
        "status", "content_type", "content_encoding", "content_length",
        "duplicate_header", "too_large", "not_jpeg", "not_png", "dimensions",
    }  # fmt: skip


def png(width: int, height: int) -> bytes:
    return (
        PNG[:8] + b"\x00\x00\x00\rIHDR" + width.to_bytes(4, "big") + height.to_bytes(4, "big")
        + b"\x08\x02\x00\x00\x00" + b"\x00" * 4
    )  # fmt: skip


@pytest.mark.parametrize(
    ("body", "why"),
    [
        (png(4096, 4096), None),
        (png(4097, 10), StillRefusal.DIMENSIONS),
        (png(10, 4097), StillRefusal.DIMENSIONS),
        (png(2**31, 1), StillRefusal.DIMENSIONS),
        (png(0, 10), StillRefusal.NOT_PNG),
        (png(10, 0), StillRefusal.NOT_PNG),
        (png(10, 10)[:-1], StillRefusal.NOT_PNG),
        (PNG, StillRefusal.NOT_PNG),
        (png(10, 10).replace(b"IHDR", b"CgBI"), StillRefusal.NOT_PNG),
        (jpeg(10, 10), StillRefusal.NOT_PNG),
        (png(10, 10) + b"\x00" * MAX_STILL_BYTES, StillRefusal.TOO_LARGE),
    ],
)
def test_a_png_body(body: bytes, why: StillRefusal | None) -> None:
    assert validate_body(body, png=True) is why


def test_a_png_passes_only_when_asked_for() -> None:
    assert validate_body(png(10, 10)) is StillRefusal.NOT_JPEG
    headers = {"Content-Type": "image/png"}
    assert check_headers(200, headers) is StillRefusal.CONTENT_TYPE
    assert check_headers(200, headers, png=True) is None
    assert check_headers(200, {"Content-Type": "image/gif"}, png=True) is StillRefusal.CONTENT_TYPE
