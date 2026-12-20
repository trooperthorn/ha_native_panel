"""Camera stills: validation before any decode and the fetcher (C36, PLAN.md 8.2, E17).

The validation functions are pure. `StillsFetcher` is the only part that touches the network: it
requests `GET /api/camera_proxy/<entity>` on the Home Assistant host, runs `check_headers` and
`validate_body` and hands back bytes that passed; it never decodes. No Qt.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from contextlib import AbstractAsyncContextManager
from enum import StrEnum
from urllib.parse import urlsplit

import aiohttp

from hapanel.engine.ha_url import ha_url_problem

log = logging.getLogger(__name__)

# Default, open to change: one request, connect to last body byte.
STILL_TIMEOUT_SECONDS = 5.0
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


# ---------------------------------------------------------------------------------------------
# Fetcher (E17)

_ENTITY_ID = re.compile(r"camera\.[a-z0-9_]+")
_CAMERA_PATH = "/api/camera_proxy/"
_SCHEMES = {"ws": "http", "wss": "https"}
_READ_CHUNK = 64 * 1024
_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403

TimeoutFactory = Callable[[float], AbstractAsyncContextManager[object]]
AuthFailureCallback = Callable[[], Awaitable[None]]


class StillUrlRefused(ValueError):
    """The entity id is malformed or not on the allowlist. Raised before any request."""


def still_url(ws_url: str, entity_id: str, allowlist: Iterable[str]) -> str:
    """The camera_proxy URL on the host of the already validated Home Assistant WebSocket URL.

    ws maps to http and wss to https; host and port are those of `ws_url`. The entity id must be
    `camera.<lowercase letters, digits, underscores>` and on `allowlist`. No query string, and no
    token: the token goes only in the Authorization header.
    """
    if _ENTITY_ID.fullmatch(entity_id) is None or entity_id not in set(allowlist):
        raise StillUrlRefused("entity not allowed")
    if ha_url_problem(ws_url) is not None:
        raise StillUrlRefused("bad Home Assistant url")
    parts = urlsplit(ws_url)
    return f"{_SCHEMES[parts.scheme]}://{parts.netloc}{_CAMERA_PATH}{entity_id}"


def make_still_session() -> aiohttp.ClientSession:
    """The fetcher's own session: no decompression, no cookies, no proxy or netrc, one socket."""
    return aiohttp.ClientSession(
        auto_decompress=False,
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=False,
        connector=aiohttp.TCPConnector(limit=1),
    )


class StillsFetcher:
    """Fetches one still at a time from Home Assistant and returns only bytes that passed C36.

    Enabled only between `authenticated()` and `disconnected()`. A 401 calls `on_auth_failure`
    once and disables the fetcher for the rest of the process. A 403 stops stills until the next
    `authenticated()` (default, open to change). Every other failure returns None and is logged
    with a fixed word at most once per kind. The token is never logged, never in an error and
    never in `repr`.
    """

    def __init__(
        self,
        url: str,
        token: str,
        allowlist: Iterable[str],
        on_auth_failure: AuthFailureCallback,
        session_factory: Callable[[], aiohttp.ClientSession] = make_still_session,
        *,
        timeout: float = STILL_TIMEOUT_SECONDS,
        timeout_factory: TimeoutFactory = asyncio.timeout,
    ) -> None:
        if ha_url_problem(url) is not None:
            raise ValueError("bad Home Assistant url")
        self._url = url
        self._token = token
        self._allowlist = tuple(allowlist)
        self._on_auth_failure = on_auth_failure
        self._session_factory = session_factory
        self._timeout = timeout
        self._timeout_factory = timeout_factory
        self._session: aiohttp.ClientSession | None = None
        self._enabled = False
        self._forbidden = False
        self._latched = False
        self._closed = False
        self._logged: set[str] = set()
        # One request at a time, and `active` is checked again inside: a fetch queued behind a
        # 401 or 403 must not send the rejected token again.
        self._lock = asyncio.Lock()

    def __repr__(self) -> str:
        return f"StillsFetcher(url={self._url!r}, active={self.active})"

    @property
    def active(self) -> bool:
        return self._enabled and not (self._forbidden or self._latched or self._closed)

    def authenticated(self) -> None:
        """The current connection is CONNECTED: requests may start. Lifts a 403 stop."""
        self._forbidden = False
        self._enabled = True

    def disconnected(self) -> None:
        """The connection ended: no request until the next `authenticated()`."""
        self._enabled = False

    async def close(self) -> None:
        self._closed = True
        self._enabled = False
        session, self._session = self._session, None
        if session is not None:
            await session.close()

    async def fetch(self, entity_id: str) -> bytes | None:
        """The validated JPEG bytes for the camera, or None. Never raises for a network failure."""
        if not self.active:
            return None
        async with self._lock:
            if not self.active:
                return None
            return await self._fetch_locked(entity_id)

    async def _fetch_locked(self, entity_id: str) -> bytes | None:
        try:
            url = still_url(self._url, entity_id, self._allowlist)
        except StillUrlRefused:
            self._note("not_allowed")
            return None
        status = 0
        body = b""
        try:
            async with self._timeout_factory(self._timeout):
                if self._session is None:
                    self._session = self._session_factory()
                headers = {"Authorization": f"Bearer {self._token}"}
                async with self._session.get(url, headers=headers, allow_redirects=False) as resp:
                    status = resp.status
                    if status in (_HTTP_UNAUTHORIZED, _HTTP_FORBIDDEN):
                        pass
                    else:
                        refusal = check_headers(status, resp.headers.items())
                        if refusal is not None:
                            self._note(refusal.value)
                            return None
                        body = await self._read(resp)
        except TimeoutError:
            self._note("timeout")
            return None
        except (aiohttp.ClientError, OSError):
            self._note("request_failed")
            return None
        if status == _HTTP_UNAUTHORIZED:
            await self._latch()
            return None
        if status == _HTTP_FORBIDDEN:
            self._forbidden = True
            self._note("forbidden")
            return None
        refusal = validate_body(body)
        if refusal is not None:
            self._note(refusal.value)
            return None
        return body

    @staticmethod
    async def _read(resp: aiohttp.ClientResponse) -> bytes:
        """Read at most MAX_STILL_BYTES + 1 bytes; one more than the cap is enough to refuse."""
        buf = bytearray()
        async for chunk in resp.content.iter_chunked(_READ_CHUNK):
            buf += chunk
            if len(buf) > MAX_STILL_BYTES:
                break
        return bytes(buf[: MAX_STILL_BYTES + 1])

    async def _latch(self) -> None:
        if self._latched:
            return
        self._latched = True
        self._enabled = False
        self._note("unauthorized")
        try:
            await self._on_auth_failure()
        except Exception as exc:
            log.error("stills: auth failure callback raised %s", type(exc).__name__)

    def _note(self, kind: str) -> None:
        if kind not in self._logged:
            self._logged.add(kind)
            log.warning("stills: %s", kind)
