"""Signalling of the one live camera stream (M5.4, PLAN.md 8.1 to 8.4).

The GUI thread owns the WebRTC receiver; this module, on the engine loop, owns the conversation
with Home Assistant (`camera/webrtc/offer`), so the media code never sees a token. The order is:
`start` tells the GUI to make a receiver (`VideoStart`), the GUI answers with its offer
(`VideoOffer`) and its candidates, the answer goes back (`VideoAnswer`), and the GUI says when a
picture arrived or the receiver failed (`VideoState`). Every message names the stream's id, so one
of an earlier stream is ignored.

Rules: one stream at a time; host candidates only, both ways, because the panel is on the same
network as Home Assistant; an answer without `a=fingerprint` never reaches the receiver (C37, the
webrtcbin in trixie would accept it); an answer without H.264 is refused too. A stream that shows
no picture within `START_SECONDS` is given up, and the card keeps its still picture.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from hapanel.engine.ha.conn import HAConnectionError

log = logging.getLogger(__name__)

START_SECONDS = 15.0
MAX_SDP = 64 * 1024
MAX_CANDIDATES = 64
MAX_CANDIDATE = 512
_FINGERPRINT = re.compile(r"^a=fingerprint:\S+ [0-9A-Fa-f:]+\s*$", re.MULTILINE)
_H264 = re.compile(r"^a=rtpmap:\d+ H264/90000\s*$", re.MULTILINE)
_HOST = re.compile(r"\btyp host\b")


@dataclass(frozen=True, slots=True)
class VideoStart:
    """Engine to GUI: receive a stream and draw it over the picture of the card at `path`."""

    id: int
    path: str
    sound: bool = False  # ask for its sound too


@dataclass(frozen=True, slots=True)
class VideoAnswer:
    id: int
    sdp: str


@dataclass(frozen=True, slots=True)
class VideoStop:
    """Engine to GUI: stop the stream. `failed` shows that there is no live picture."""

    id: int
    failed: bool = False


@dataclass(frozen=True, slots=True)
class VideoOffer:
    """GUI to engine."""

    id: int
    sdp: str


@dataclass(frozen=True, slots=True)
class VideoCandidate:
    """A network candidate, in either direction."""

    id: int
    line: int
    candidate: str


@dataclass(frozen=True, slots=True)
class VideoState:
    """GUI to engine: the first picture was drawn (`playing`), or the receiver failed."""

    id: int
    playing: bool


VideoOrder = VideoStart | VideoAnswer | VideoCandidate | VideoStop
VideoReport = VideoOffer | VideoCandidate | VideoState


def is_host_candidate(candidate: str) -> bool:
    return len(candidate) <= MAX_CANDIDATE and _HOST.search(candidate) is not None


def usable_answer(sdp: object) -> str | None:
    """The answer with only its host candidates, or None when it must not be used."""
    if not isinstance(sdp, str) or len(sdp) > MAX_SDP:
        return None
    if not _FINGERPRINT.search(sdp) or not _H264.search(sdp):
        return None
    lines = [
        line for line in sdp.splitlines()
        if not line.startswith("a=candidate:") or is_host_candidate(line)
    ]
    return "\r\n".join(lines) + "\r\n"


class Conn(Protocol):
    async def subscribe(self, type_: str, callback: Callable[[Any], None], **fields: Any) -> int:
        ...

    async def unsubscribe(self, sub_id: int) -> None: ...

    async def send_command(self, type_: str, **fields: Any) -> Any: ...


class LiveVideo:
    """Loop-thread only."""

    def __init__(
        self, *, order: Callable[[VideoOrder], None], conn: Callable[[], Conn | None],
        sleep: Callable[[float], Awaitable[None]], clock: Callable[[], float],
    ) -> None:
        self._order = order
        self._conn = conn
        self._sleep = sleep
        self._clock = clock
        self._id = 0
        self._entity = ""  # "" while no stream is wanted
        self._session = ""
        self._answered = False
        self._playing = False
        self._began = 0.0
        self._waiting: list[VideoCandidate] = []
        self._sent = 0
        self._received = 0
        self._sub: tuple[Conn, int] | None = None
        self._limit: asyncio.Future[None] | None = None
        self._tasks: set[asyncio.Future[None]] = set()

    @property
    def active(self) -> bool:
        return bool(self._entity)

    def start(self, entity_id: str, path: str, sound: bool = False) -> None:
        self.stop()
        self._id += 1
        self._entity, self._began = entity_id, self._clock()
        log.info("live video: starting")
        self._order(VideoStart(self._id, path, sound))
        self._limit = self._run(self._give_up(self._id))

    def stop(self, failed: bool = False) -> None:
        if not self._entity:
            return
        self._entity = self._session = ""
        self._answered = self._playing = False
        self._waiting, self._sent, self._received = [], 0, 0
        limit, self._limit = self._limit, None
        if limit is not None:
            limit.cancel()
        sub, self._sub = self._sub, None
        if sub is not None:
            self._run(self._end(*sub))
        self._order(VideoStop(self._id, failed))

    def on_report(self, message: VideoReport) -> None:
        if message.id != self._id or not self._entity:
            return
        if isinstance(message, VideoOffer):
            if self._sub is None and len(message.sdp) <= MAX_SDP:
                self._run(self._offer(message, self._entity))
        elif isinstance(message, VideoCandidate):
            if is_host_candidate(message.candidate) and self._sent < MAX_CANDIDATES:
                self._sent += 1
                self._waiting.append(message)
                self._send_waiting()
        elif not message.playing:
            self._fail("the receiver failed")
        elif not self._playing:
            self._playing = True
            log.info("live video: first picture after %.1f s", self._clock() - self._began)
            if self._limit is not None:
                self._limit.cancel()
                self._limit = None

    async def aclose(self) -> None:
        self.stop()
        for task in tuple(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def _run(self, work: Any) -> asyncio.Future[None]:
        task: asyncio.Future[None] = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def _fail(self, reason: str) -> None:
        log.warning("live video: %s; the still picture stays", reason)
        self.stop(failed=True)

    async def _give_up(self, stream: int) -> None:
        await self._sleep(START_SECONDS)
        if stream == self._id and self._entity:
            self._limit = None  # this task: stopping must not cancel it
            self._fail("no picture in time")

    async def _offer(self, offer: VideoOffer, entity_id: str) -> None:
        conn = self._conn()
        if conn is None:
            self._fail("no connection")
            return
        try:
            sub_id = await conn.subscribe(
                "camera/webrtc/offer", lambda event: self._on_event(offer.id, event),
                entity_id=entity_id, offer=offer.sdp,
            )
        except HAConnectionError as error:
            if offer.id == self._id and self._entity:
                self._fail(f"the offer failed ({type(error).__name__})")
            return
        if offer.id == self._id and self._entity:
            self._sub = (conn, sub_id)
        else:  # stopped while the offer was under way
            await self._end(conn, sub_id)

    async def _end(self, conn: Conn, sub_id: int) -> None:
        try:
            await conn.unsubscribe(sub_id)  # Home Assistant closes the session with it
        except HAConnectionError:
            pass  # a lost connection ended it already

    def _on_event(self, stream: int, event: Any) -> None:
        if stream != self._id or not self._entity or not isinstance(event, Mapping):
            return
        kind = event.get("type")
        if kind == "session" and isinstance(event.get("session_id"), str):
            self._session = event["session_id"]
            self._send_waiting()
        elif kind == "answer" and not self._answered:
            answer = usable_answer(event.get("answer"))
            if answer is None:
                self._fail("the answer was refused")
                return
            self._answered = True
            self._order(VideoAnswer(stream, answer))
        elif kind == "candidate":
            raw = event.get("candidate")
            text = raw.get("candidate") if isinstance(raw, Mapping) else None
            line = raw.get("sdpMLineIndex") if isinstance(raw, Mapping) else None
            if isinstance(text, str) and is_host_candidate(text) and (
                self._received < MAX_CANDIDATES
            ):
                self._received += 1
                self._order(VideoCandidate(stream, line if isinstance(line, int) else 0, text))
        elif kind == "error":
            self._fail("Home Assistant reported an error")

    def _send_waiting(self) -> None:
        if self._session:
            waiting, self._waiting = self._waiting, []
            for candidate in waiting:
                self._run(self._send(candidate, self._entity, self._session))

    async def _send(self, message: VideoCandidate, entity_id: str, session: str) -> None:
        conn = self._conn()
        if conn is None:
            return
        try:
            await conn.send_command(
                "camera/webrtc/candidate", entity_id=entity_id, session_id=session,
                candidate={"candidate": message.candidate, "sdpMLineIndex": message.line},
            )
        except HAConnectionError as error:
            log.info("live video: a candidate was not taken (%s)", type(error).__name__)
