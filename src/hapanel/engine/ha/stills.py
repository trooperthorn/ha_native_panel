"""Camera stills: validation before any decode, the fetcher and the poller (C36, PLAN.md 8.2, E17).

The validation functions are pure. `StillsFetcher` is the only part that touches the network: it
requests `GET /api/camera_proxy/<entity>`, or an uploaded image's `/api/image/serve/` path without
the token, on the Home Assistant host, runs `check_headers` and `validate_body` and hands back
bytes that passed; it never decodes. `FakeStills` gives the same bytes from `stills/<entity>.jpg`
or `images/<id>.jpg` (or `.png`) under a scenario root, through the same two checks.

`StillsPoller` decides what to fetch and when (M3.7, GUI-DESIGN.md 3.4). It is driven by an
injected clock and sleep, one tick per second, and takes its inputs as callables: the wanted
(slot, entity) pairs, a gate and the fetch. A tick fetches nothing while the gate is closed, and
at most one camera otherwise (one request in flight), the due one that has waited longest, each
camera at most every `STILL_REFRESH_SECONDS`. One that failed `STILL_FAILURES` times in a row is
tried only every `STILL_RETRY_SECONDS`, so that its timeouts leave room for the others. While
the `fast` callable is true (a camera pop-up with no live picture) the interval of a camera that
is not failing is `POPUP_REFRESH_SECONDS`; a held radar picture keeps its own. A slot
that has no still takes one under `STILL_REUSE_SECONDS` old from
another slot of the same camera. A slot that leaves the wanted set is forgotten at once, and all
held bytes go when the gate closes (C30); the attempt times stay, so the rate bound survives a
card scrolling out and back. Generations come from one counter that never repeats, so an image
key is never reused. The time a camera picture was taken outlives its bytes: the GUI may still
show the picture, so a wanted slot goes on getting its true age until a new one arrives.

A wanted source is a camera entity or an uploaded image path (`image_path`). Cameras follow the
rule above unchanged. An image is fetched only on a tick where no camera is due, so a camera that
is due on every tick (many cameras, one request per tick) delays an image, and a slow image can
hold back a camera that falls due meanwhile by up to `STILL_TIMEOUT_SECONDS`. A held image is
fetched again after `IMAGE_REFRESH_SECONDS`, so one whose decode the GUI dropped comes back. A
failed one is retried after `IMAGE_RETRY_SECONDS`. One that is no longer held (scrolled out, or
the gate closed) may be fetched again after `STILL_REFRESH_SECONDS`. A slot that has no image
takes the held bytes of another slot with the same path at any age, because an uploaded image
does not change.

Album art is a third kind of source (`art_source`): `media_player.<name>#<digest>`, where the
digest stands for the picture playing now and is never sent. It is fetched from the player's fixed
/api/media_player_proxy/ path with the token in the header, as for a camera, and has the format
and size limits of an uploaded image. It follows the image rules above, except that held art is
never fetched again: a new picture is a new source.

A map tile is a fourth kind (`tile_source`): the path of one raster tile on Home Assistant's own
map_tiles proxy (2026.9 or newer), which fetches it from OpenStreetMap, so the panel asks nobody
else. It is fetched with the token in the header and has the limits of an uploaded image (the
proxy answers with a PNG). It follows the image rules above. A 403 on one only leaves the map
empty; a 404 (no such proxy) and a 502 (no answer from the tile server) do the same. Neither a
tile nor its numbers are ever logged: they say where somebody is. No Qt.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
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
# Default, open to change: each camera is polled this often, and a still younger than the reuse
# age is handed to another card of the same camera instead of being fetched again.
STILL_REFRESH_SECONDS = 10.0
STILL_REUSE_SECONDS = 2.0
# UNVERIFIED (default, open to change; not measured on the Home Assistant host): the still of
# a camera pop-up that has no live picture is fetched this often.
POPUP_REFRESH_SECONDS = 2.0
# Default, open to change: a camera that keeps failing is tried less often.
STILL_FAILURES = 3  # in a row; a short outage keeps the normal rate
STILL_RETRY_SECONDS = 60.0
# Default, open to change: a held radar picture is fetched again this often (new radar data comes
# every few minutes).
RADAR_REFRESH_SECONDS = 120.0
STILL_TICK_SECONDS = 1.0
# Default, open to change: a held uploaded image is fetched again this often, a failed one
# is retried after the retry age.
IMAGE_REFRESH_SECONDS = 900.0
IMAGE_RETRY_SECONDS = 300.0
MAX_SHOWN = 64  # slots whose picture time is remembered
MAX_POLLED_SLOTS = 16  # a defensive bound; the presenter offers at most 8 cameras and 4 images

_SOF_MARKERS = frozenset(
    {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
)
_STANDALONE_MARKERS = frozenset({0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7})
_SOS = 0xDA
_EOI = 0xD9
_MAX_LENGTH_DIGITS = 10
_PNG_START = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"  # the signature and the first chunk's head
_PNG_HEADER_BYTES = 33  # the signature and the whole IHDR chunk with its checksum
_JPEG_TYPE = "image/jpeg"
_PNG_TYPE = "image/png"


class StillRefusal(StrEnum):
    """Why a still was refused. Fixed words only; they go into logs once per kind."""

    STATUS = "status"
    CONTENT_TYPE = "content_type"
    CONTENT_ENCODING = "content_encoding"
    CONTENT_LENGTH = "content_length"
    DUPLICATE_HEADER = "duplicate_header"
    TOO_LARGE = "too_large"
    NOT_JPEG = "not_jpeg"
    NOT_PNG = "not_png"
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


def png_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) from the IHDR chunk, which must come first, or None."""
    if data[:16] != _PNG_START or len(data) < _PNG_HEADER_BYTES:
        return None
    width, height = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    return (width, height) if width and height else None


def _pairs(headers: Mapping[str, str] | Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    items = headers.items() if isinstance(headers, Mapping) else headers
    return [(name.lower(), value) for name, value in items]


def check_headers(
    status: int, headers: Mapping[str, str] | Iterable[tuple[str, str]], *, png: bool = False
) -> StillRefusal | None:
    """Refusal for a response's status and headers, or None. Only a plain 200 passes, and only a
    JPEG, or with `png` (an uploaded image, never a camera) also a PNG."""
    if status != 200:
        return StillRefusal.STATUS
    pairs = _pairs(headers)
    types = [v for n, v in pairs if n == "content-type"]
    lengths = [v for n, v in pairs if n == "content-length"]
    if len(types) > 1 or len(lengths) > 1:
        return StillRefusal.DUPLICATE_HEADER
    allowed = (_JPEG_TYPE, _PNG_TYPE) if png else (_JPEG_TYPE,)
    if not types or types[0].split(";", 1)[0].strip().lower() not in allowed:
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


def validate_body(body: bytes, *, png: bool = False) -> StillRefusal | None:
    """Refusal for a still's bytes (size, then the header's dimensions), or None. The bytes must
    be a JPEG, or with `png` (the response said so) a PNG: never either one."""
    if len(body) > MAX_STILL_BYTES:
        return StillRefusal.TOO_LARGE
    dims = png_size(body) if png else jpeg_size(body)
    if dims is None:
        return StillRefusal.NOT_PNG if png else StillRefusal.NOT_JPEG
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


def still_entity_allowed(entity_id: str, allowlist: Iterable[str]) -> bool:
    """True for `camera.<lowercase letters, digits, underscores>` that is on `allowlist`."""
    return _ENTITY_ID.fullmatch(entity_id) is not None and entity_id in set(allowlist)


def still_url(ws_url: str, entity_id: str, allowlist: Iterable[str]) -> str:
    """The camera_proxy URL on the host of the already validated Home Assistant WebSocket URL.

    ws maps to http and wss to https; host and port are those of `ws_url`. The entity id must be
    `camera.<lowercase letters, digits, underscores>` and on `allowlist`. No query string, and no
    token: the token goes only in the Authorization header.
    """
    if not still_entity_allowed(entity_id, allowlist):
        raise StillUrlRefused("entity not allowed")
    if ha_url_problem(ws_url) is not None:
        raise StillUrlRefused("bad Home Assistant url")
    parts = urlsplit(ws_url)
    return f"{_SCHEMES[parts.scheme]}://{parts.netloc}{_CAMERA_PATH}{entity_id}"


# Uploaded images (picture-glance, M3.11): only this exact shape, on the configured host.
_IMAGE_PATH = re.compile(r"/api/image/serve/[0-9a-f]{32}/(?:original|256x256|512x512)")
_IMAGE_PREFIX = "/api/image/serve/"


def image_path(value: object) -> str | None:
    """The path itself when `value` is a strict /api/image/serve/<id>/<size> path, else None.

    `value` is that string, or a map whose `media_content_id` is that string. Nothing else passes:
    no URL, query, fragment, percent escape, dot segment, /local/ or media-source id, and no
    trailing newline (full match). The result is safe to append to the Home Assistant origin.
    """
    if isinstance(value, Mapping):
        value = value.get("media_content_id")
    if isinstance(value, str) and _IMAGE_PATH.fullmatch(value) is not None:
        return value
    return None


def image_url(ws_url: str, path: str) -> str:
    """The URL of an already checked image path on the host of the Home Assistant WebSocket URL."""
    if image_path(path) is None:
        raise StillUrlRefused("image path not allowed")
    if ha_url_problem(ws_url) is not None:
        raise StillUrlRefused("bad Home Assistant url")
    parts = urlsplit(ws_url)
    return f"{_SCHEMES[parts.scheme]}://{parts.netloc}{path}"


# Album art: the player and the store's digest of its picture, never Home Assistant's address.
_ART = re.compile(r"(media_player\.[a-z0-9_]+)#[0-9a-f]{16}")
_ART_PATH = "/api/media_player_proxy/"


def art_source(entity_id: str, digest: object) -> str | None:
    """The source name of the picture `digest` of a media player, or None for bad parts."""
    source = f"{entity_id}#{digest}"
    return source if is_art(source) else None


def is_art(source: str) -> bool:
    return _ART.fullmatch(source) is not None


# Map tiles: only this exact shape, on the configured host (homeassistant/components/map_tiles/
# views.py, MapTilesRasterView, core 2026.12.3).
_TILE = re.compile(
    r"/api/map_tiles/raster/(0|[1-9]\d?)/(0|[1-9]\d{0,6})/(0|[1-9]\d{0,6})\.png"
)
_TILE_PREFIX = "/api/map_tiles/raster/"
MAX_TILE_ZOOM = 19  # the proxy's RASTER_MAX_ZOOM


def tile_source(zoom: int, column: int, row: int) -> str | None:
    """The source name of one raster tile, which is its path, or None outside the grid."""
    source = f"{_TILE_PREFIX}{zoom}/{column}/{row}.png"
    return source if is_tile(source) else None


def is_tile(source: str) -> bool:
    match = _TILE.fullmatch(source)
    if match is None:
        return False
    zoom, column, row = (int(part) for part in match.groups())
    return zoom <= MAX_TILE_ZOOM and column < 2**zoom and row < 2**zoom


def tile_url(ws_url: str, source: str) -> str:
    """The map_tiles URL of a tile source, on the host of the WebSocket URL."""
    if not is_tile(source):
        raise StillUrlRefused("tile source not allowed")
    if ha_url_problem(ws_url) is not None:
        raise StillUrlRefused("bad Home Assistant url")
    parts = urlsplit(ws_url)
    return f"{_SCHEMES[parts.scheme]}://{parts.netloc}{source}"


def is_image(source: str) -> bool:
    """An uploaded image, album art or a map tile: anything but a camera."""
    return image_path(source) is not None or is_art(source) or is_tile(source)


def art_url(ws_url: str, source: str) -> str:
    """The media_player_proxy URL of an art source, on the host of the WebSocket URL."""
    match = _ART.fullmatch(source)
    if match is None:
        raise StillUrlRefused("art source not allowed")
    if ha_url_problem(ws_url) is not None:
        raise StillUrlRefused("bad Home Assistant url")
    parts = urlsplit(ws_url)
    return f"{_SCHEMES[parts.scheme]}://{parts.netloc}{_ART_PATH}{match[1]}"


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

    Enabled only between `authenticated()` and `disconnected()`. A 401 on a camera still, on
    album art or on a map tile calls
    `on_auth_failure` once and disables the fetcher for the rest of the process. A 403 on a camera
    still or on album art stops
    stills until the next `authenticated()` (default, open to change); on a map tile it only
    leaves the map empty. On an uploaded image,
    requested without the token, both only leave the area empty. Every other failure returns None
    and is logged with a fixed word at most once per kind. The token is never logged, never in an
    error and never in `repr`.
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

    async def fetch(self, source: str) -> bytes | None:
        """The validated bytes for a camera (a JPEG) or for album art or a map tile (a JPEG or
        PNG), or None. Never raises for a network failure."""
        if not self.active:
            return None
        async with self._lock:
            if not self.active:
                return None
            return await self._fetch_locked(source)

    async def fetch_source(self, source: str) -> bytes | None:
        """An image path goes to `fetch_image`, anything else to `fetch` (a camera, art or a
        map tile)."""
        if image_path(source) is not None:
            return await self.fetch_image(source)
        return await self.fetch(source)

    async def fetch_image(self, path: str) -> bytes | None:
        """The validated JPEG or PNG bytes of an uploaded image, or None. Sends no token (M3.11).

        Home Assistant serves /api/image/serve/ without authentication, so a 401 or 403 here is
        an empty area, never a token verdict: it neither calls `on_auth_failure` nor stops
        stills. Everything else is as for a camera still. Needs `active`.
        """
        if not self.active:
            return None
        async with self._lock:
            if not self.active:
                return None
            try:
                url = image_url(self._url, path)
            except StillUrlRefused:
                self._note("not_allowed")
                return None
            return await self._get(url, authorized=False, png=True)

    async def _fetch_locked(self, source: str) -> bytes | None:
        art, tile = is_art(source), is_tile(source)
        try:
            url = (
                tile_url(self._url, source) if tile
                else art_url(self._url, source) if art
                else still_url(self._url, source, self._allowlist)
            )
        except StillUrlRefused:
            self._note("not_allowed")
            return None
        return await self._get(url, authorized=True, png=art or tile, stop_on_403=not tile)

    async def _get(
        self, url: str, *, authorized: bool, png: bool = False, stop_on_403: bool = True
    ) -> bytes | None:
        status = 0
        is_png = False
        body = b""
        try:
            async with self._timeout_factory(self._timeout):
                if self._session is None:
                    self._session = self._session_factory()
                headers = {"Authorization": f"Bearer {self._token}"} if authorized else {}
                async with self._session.get(url, headers=headers, allow_redirects=False) as resp:
                    status = resp.status
                    if status in (_HTTP_UNAUTHORIZED, _HTTP_FORBIDDEN):
                        pass
                    else:
                        refusal = check_headers(status, resp.headers.items(), png=png)
                        if refusal is not None:
                            self._note(refusal.value)
                            return None
                        is_png = png and resp.content_type == _PNG_TYPE
                        body = await self._read(resp)
        except TimeoutError:
            self._note("timeout")
            return None
        except (aiohttp.ClientError, OSError):
            self._note("request_failed")
            return None
        if status in (_HTTP_UNAUTHORIZED, _HTTP_FORBIDDEN) and not authorized:
            self._note("image_refused")
            return None
        if status == _HTTP_UNAUTHORIZED:
            await self._latch()
            return None
        if status == _HTTP_FORBIDDEN and not stop_on_403:
            self._note("tile_refused")
            return None
        if status == _HTTP_FORBIDDEN:
            self._forbidden = True
            self._note("forbidden")
            return None
        refusal = validate_body(body, png=is_png)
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


# ---------------------------------------------------------------------------------------------
# Fake stills (the HAPANEL_FAKE scenario source)

FAKE_STILLS_DIR = "stills"
FAKE_IMAGES_DIR = "images"
FAKE_TILES_DIR = "tiles"


class FakeStills:
    """`stills/<entity>.jpg` under a scenario root, validated exactly like a live still.

    The path must resolve inside the root (a link or `..` that leaves it is refused, the rule of
    the offline YAML loader), be a regular file, and its size is checked before the read. The
    bytes then go through `check_headers` (as a plain 200) and `validate_body`. Only
    allowlisted camera entities are read. A refusal returns None and is logged with a fixed word
    at most once per kind.
    """

    def __init__(self, root: Path, allowlist: Iterable[str]) -> None:
        self._root = root.resolve()
        self._allowlist = tuple(allowlist)
        self._logged: set[str] = set()

    async def fetch(self, entity_id: str) -> bytes | None:
        if not still_entity_allowed(entity_id, self._allowlist):
            self._note("not_allowed")
            return None
        return self._checked(FAKE_STILLS_DIR, f"{entity_id}.jpg")

    async def fetch_image(self, path: str) -> bytes | None:
        """`images/<id>.jpg`, or `.png` when there is one, for a strict image path; same checks.
        The id of album art is its media player. A map tile is `tiles/<zoom>-<column>-<row>.png`."""
        if not is_image(path):
            self._note("not_allowed")
            return None
        if is_tile(path):
            name = path.removeprefix(_TILE_PREFIX).replace("/", "-")
            return self._checked(FAKE_TILES_DIR, name, png=True)
        image_id = path.split("#")[0].removeprefix(_IMAGE_PREFIX).split("/", 1)[0]
        png = (self._root / FAKE_IMAGES_DIR / f"{image_id}.png").is_file()
        return self._checked(FAKE_IMAGES_DIR, f"{image_id}.{'png' if png else 'jpg'}", png=png)

    async def fetch_source(self, source: str) -> bytes | None:
        """An image path, album art or a map tile goes to `fetch_image`, anything else to
        `fetch`."""
        if is_image(source):
            return await self.fetch_image(source)
        return await self.fetch(source)

    def _checked(self, subdir: str, name: str, *, png: bool = False) -> bytes | None:
        headers = {"Content-Type": _PNG_TYPE if png else _JPEG_TYPE}
        refusal = check_headers(200, headers, png=png)
        if refusal is not None:  # cannot happen; the same call as a live still makes
            self._note(refusal.value)
            return None
        body = self._read(subdir, name)
        if body is None:
            return None
        refusal = validate_body(body, png=png)
        if refusal is not None:
            self._note(refusal.value)
            return None
        return body

    def _read(self, subdir: str, name: str) -> bytes | None:
        try:
            path = (self._root / subdir / name).resolve()
            if not path.is_relative_to(self._root):
                self._note("path_escape")
                return None
            if not path.is_file():
                self._note("missing")
                return None
            if path.stat().st_size > MAX_STILL_BYTES:
                self._note(StillRefusal.TOO_LARGE.value)
                return None
            with path.open("rb") as handle:
                return handle.read(MAX_STILL_BYTES + 1)
        except (OSError, ValueError):
            self._note("unreadable")
            return None

    def _note(self, kind: str) -> None:
        if kind not in self._logged:
            self._logged.add(kind)
            log.warning("stills: fake %s", kind)


# ---------------------------------------------------------------------------------------------
# Poller (M3.7)

Fetch = Callable[[str], Awaitable[bytes | None]]
WantedSlots = Callable[[], Sequence[tuple[int, str]]]
Gate = Callable[[], bool]
# (slot, generation, data, age seconds); data is None for an age update of a held still.
OnStill = Callable[[int, int, bytes | None, float], None]
Sleep = Callable[[float], Awaitable[None]]


@dataclass(slots=True)
class _Held:
    entity: str
    generation: int
    data: bytes = field(repr=False)
    fetched_at: float


class StillsPoller:
    """Visibility-driven polling of camera stills; see the module docstring."""

    def __init__(
        self,
        fetch: Fetch,
        wanted: WantedSlots,
        gate: Gate,
        on_still: OnStill,
        clock: Callable[[], float],
        sleep: Sleep = asyncio.sleep,
        slow: Iterable[str] = (),
        surface_slot: int = 1000,
        fast: Callable[[], bool] = lambda: False,
    ) -> None:
        self._fetch = fetch
        self._wanted = wanted
        self._fast = fast  # true while the wanted cameras are polled at the pop-up rate
        self._slow = frozenset(slow)  # the radar cameras
        self._surface_slot = surface_slot  # slots from here on belong to pop-ups
        self._gate = gate
        self._on_still = on_still
        self._clock = clock
        self._sleep = sleep
        self._held: dict[int, _Held] = {}
        self._attempts: dict[str, float] = {}
        self._image_failed: set[str] = set()
        self._failures: dict[str, int] = {}  # camera -> failures in a row
        self._shown: dict[int, tuple[str, int, float]] = {}  # slot -> camera, generation, time
        self._generation = 0
        self._logged = False

    def __repr__(self) -> str:
        return f"StillsPoller(held={len(self._held)})"

    async def run(self) -> None:
        """Tick once per `STILL_TICK_SECONDS` until cancelled; a failed tick is logged once."""
        while True:
            await self._sleep(STILL_TICK_SECONDS)
            try:
                await self.tick()
            except Exception as exc:
                if not self._logged:
                    self._logged = True
                    log.error("stills: tick failed (%s)", type(exc).__name__)

    def forget(self) -> None:
        """Drop every held still now (the gate closed); attempt times stay. A camera that failed
        gets a fresh start when the gate opens."""
        self._held.clear()
        self._failures.clear()

    def tree_sent(self) -> None:
        """The GUI built the main view again: only the pictures still held are on the screen."""
        self._shown = {
            slot: shown for slot, shown in self._shown.items()
            if slot >= self._surface_slot or slot in self._held
        }

    def uploaded(self, slot: int) -> bool:
        """True when the still held for `slot` is an uploaded image or art, not a camera's."""
        held = self._held.get(slot)
        return held is not None and is_image(held.entity)

    def _wanted_now(self) -> list[tuple[int, str]]:
        return list(self._wanted())[:MAX_POLLED_SLOTS]

    def resend(self) -> tuple[tuple[int, int, bytes, float], ...]:
        """The latest good still of every wanted slot, as (slot, generation, data, age), for a
        tree frame; empty while the gate is closed."""
        if not self._gate():
            return ()
        wanted = set(self._wanted_now())
        now = self._clock()
        return tuple(
            (slot, held.generation, held.data, max(0.0, now - held.fetched_at))
            for slot, held in sorted(self._held.items())
            if (slot, held.entity) in wanted
        )

    async def tick(self) -> None:
        wanted = self._wanted_now()
        if not self._gate():
            self.forget()  # C30: no image bytes outside FULL
            return
        wanted_set = set(wanted)
        self._held = {
            slot: held for slot, held in self._held.items() if (slot, held.entity) in wanted_set
        }
        now = self._clock()
        sources = {source for _slot, source in wanted}
        self._attempts = {  # every song and every map tile is a new source: the old ones go
            source: at for source, at in self._attempts.items()
            if source in sources or not (is_art(source) or is_tile(source))
            or now - at < IMAGE_RETRY_SECONDS
        }
        self._image_failed.intersection_update(self._attempts)
        for slot, held in sorted(self._held.items()):
            self._on_still(slot, held.generation, None, max(0.0, now - held.fetched_at))
        for slot, entity in wanted:
            if slot not in self._held:
                self._reuse(slot, entity, now)
            if slot not in self._held:
                shown = self._shown.get(slot)
                if shown is not None and shown[0] == entity:
                    self._on_still(slot, shown[1], None, max(0.0, now - shown[2]))
        held_sources = {held.entity for held in self._held.values()}
        due = [
            entity for _slot, entity in wanted
            if not is_image(entity) and self._camera_due(entity, now, held_sources)
        ]
        if due:
            entity = min(due, key=lambda e: self._attempts.get(e, float("-inf")))
            self._attempts[entity] = now
            await self._fetch_one(entity)
            return  # one request per tick
        for _slot, source in wanted:  # no camera is due: an image may use this tick
            if is_image(source) and self._image_due(source, now, held_sources):
                self._attempts[source] = now
                await self._fetch_one(source)
                return

    def _camera_due(self, entity: str, now: float, held_sources: set[str]) -> bool:
        last = self._attempts.get(entity)
        if last is None:
            return True
        if self._failures.get(entity, 0) >= STILL_FAILURES:
            return now - last >= STILL_RETRY_SECONDS
        if entity in self._slow and entity in held_sources:
            return now - last >= RADAR_REFRESH_SECONDS
        return now - last >= (POPUP_REFRESH_SECONDS if self._fast() else STILL_REFRESH_SECONDS)

    def _image_due(self, path: str, now: float, held_sources: set[str]) -> bool:
        last = self._attempts.get(path)
        if last is None:
            return True
        if path in self._image_failed:
            return now - last >= IMAGE_RETRY_SECONDS
        if path in held_sources:
            return not is_art(path) and now - last >= IMAGE_REFRESH_SECONDS
        return now - last >= STILL_REFRESH_SECONDS

    def _reuse(self, slot: int, entity: str, now: float) -> None:
        for other in self._held.values():
            if other.entity == entity and (
                is_image(entity) or now - other.fetched_at < STILL_REUSE_SECONDS
            ):
                self._store(slot, entity, other.data, other.fetched_at, now)
                return

    def _store(self, slot: int, entity: str, data: bytes, fetched_at: float, now: float) -> None:
        self._generation += 1
        self._held[slot] = _Held(entity, self._generation, data, fetched_at)
        if not is_image(entity):  # an uploaded image does not grow old
            self._shown.pop(slot, None)
            self._shown[slot] = (entity, self._generation, fetched_at)
            if len(self._shown) > MAX_SHOWN:  # every pop-up brings new slots: those go first
                old = next((s for s in self._shown if s >= self._surface_slot), None)
                del self._shown[next(iter(self._shown)) if old is None else old]
        self._on_still(slot, self._generation, data, max(0.0, now - fetched_at))

    async def _fetch_one(self, entity: str) -> None:
        if is_image(entity):
            self._image_failed.add(entity)  # until it succeeds, also when the fetch raises
        else:
            self._failures[entity] = self._failures.get(entity, 0) + 1
        data = await self._fetch(entity)
        if data is not None:
            self._image_failed.discard(entity)
            self._failures.pop(entity, None)
        if data is None or not self._gate():
            return
        now = self._clock()
        for slot, wanted_entity in self._wanted_now():  # the window may have moved meanwhile
            if wanted_entity == entity:
                self._store(slot, entity, data, now, now)
