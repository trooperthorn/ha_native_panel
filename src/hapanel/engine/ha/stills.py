"""Validation of a camera still before any decode (C36, PLAN.md 8.2). Pure: no Qt, no network."""

from collections.abc import Iterable, Mapping
from enum import StrEnum

MAX_STILL_BYTES = 2 * 1024 * 1024
MAX_STILL_DIMENSION = 4096
# UNVERIFIED (default, open to change): the most marker segments read before the frame header.
MAX_JPEG_MARKERS = 256

_SOF_MARKERS = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)
_STANDALONE_MARKERS = frozenset({0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7})
_SOS = 0xDA
_EOI = 0xD9
_MAX_LENGTH_DIGITS = 10


class StillRefusal(StrEnum):
    """Why a still was refused. Fixed words only; they go into logs once per kind."""

    STATUS = "status"
    CONTENT_TYPE = "content_type"
    CONTENT_ENCODING = "content_encoding"
    CONTENT_LENGTH = "content_length"
    DUPLICATE_HEADER = "duplicate_header"
    TOO_LARGE = "too_large"
    NOT_JPEG = "not_jpeg"
    DIMENSIONS = "dimensions"


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from the first frame header, or None when the bytes are not a usable JPEG."""
    if data[:3] != b"\xff\xd8\xff":
        return None
    size = len(data)
    pos = 2
    for _ in range(MAX_JPEG_MARKERS):
        if pos >= size or data[pos] != 0xFF:
            return None
        while pos < size and data[pos] == 0xFF:  # fill bytes
            pos += 1
        if pos >= size:
            return None
        marker = data[pos]
        pos += 1
        if marker == 0x00 or marker == _SOS or marker == _EOI:
            return None
        if marker in _STANDALONE_MARKERS:
            continue
        if pos + 2 > size:
            return None
        length = (data[pos] << 8) | data[pos + 1]
        if length < 2 or pos + length > size:
            return None
        if marker in _SOF_MARKERS:
            if length < 8:
                return None
            height = (data[pos + 3] << 8) | data[pos + 4]
            width = (data[pos + 5] << 8) | data[pos + 6]
            if width == 0 or height == 0:
                return None
            return width, height
        pos += length
    return None


def _pairs(headers: Mapping[str, str] | Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    items = headers.items() if isinstance(headers, Mapping) else headers
    return [(name.lower(), value) for name, value in items]


def check_headers(
    status: int, headers: Mapping[str, str] | Iterable[tuple[str, str]]
) -> StillRefusal | None:
    """Refusal for a response's status and headers, or None. Only a plain 200 passes."""
    if status != 200:
        return StillRefusal.STATUS
    pairs = _pairs(headers)
    types = [v for n, v in pairs if n == "content-type"]
    lengths = [v for n, v in pairs if n == "content-length"]
    if len(types) > 1 or len(lengths) > 1:
        return StillRefusal.DUPLICATE_HEADER
    if not types or types[0].split(";", 1)[0].strip().lower() != "image/jpeg":
        return StillRefusal.CONTENT_TYPE
    for n, v in pairs:
        if n == "content-encoding" and v.strip().lower() not in ("", "identity"):
            return StillRefusal.CONTENT_ENCODING
    if lengths:
        text = lengths[0].strip()
        if not (text.isascii() and text.isdecimal()) or len(text) > _MAX_LENGTH_DIGITS:
            return StillRefusal.CONTENT_LENGTH
        if int(text) > MAX_STILL_BYTES:
            return StillRefusal.CONTENT_LENGTH
    return None


def validate_body(body: bytes) -> StillRefusal | None:
    """Refusal for a still's bytes (size, then the JPEG header's dimensions), or None."""
    if len(body) > MAX_STILL_BYTES:
        return StillRefusal.TOO_LARGE
    dims = jpeg_size(body)
    if dims is None:
        return StillRefusal.NOT_JPEG
    if dims[0] > MAX_STILL_DIMENSION or dims[1] > MAX_STILL_DIMENSION:
        return StillRefusal.DIMENSIONS
    return None
