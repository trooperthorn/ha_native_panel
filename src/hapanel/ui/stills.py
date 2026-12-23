"""Stills in the GUI: decode with an explicit format, a decode worker and the image provider.

GUI-DESIGN.md 3.4 and 2.5, PLAN.md C36 and C57. The engine has already fetched the bytes and
checked the headers, the size and the picture's own size; this module is the second gate and the
only place a still becomes pixels.

`decode_jpeg(data)` accepts bytes that start with the JPEG signature `FF D8 FF` and reads them
through a `QImageReader` that is told the format (`jpeg`) and told never to guess another one
(`setAutoDetectImageFormat(False)`, `setDecideFormatFromContent(False)`), under an allocation
limit. A PNG, an SVG or any other bytes, even when the engine labelled them JPEG, give None.
`decode_upload(data)` is for an image uploaded to Home Assistant (`StillDelta.upload`): it also
takes bytes that start with the PNG signature, under the same rules with the format `png`. A
camera's still never reaches it.
`QImage.fromData` and `loadFromData` are never used: they sniff the content (C57); a source test
(`tests/test_stills_ui_source.py`) keeps it so.

`StillDecoder` (a QObject on the main thread) takes the `StillDelta`s of each frame, decodes them
one at a time in a one-thread `QThreadPool`, and posts each result back through a queued signal.
A result older than `MAX_RESULT_AGE` seconds on the injected monotonic clock, from before the last
tree, or older than a newer one for the same slot is dropped; a failed decode changes nothing, so
the last good image stays on screen. A good result goes into the `StillsProvider` and the
`ready(slot, generation)` signal tells the view root that `image://stills/<slot>/<generation>` now
answers.

`StillsProvider` is the `QQuickImageProvider` registered as `stills`. It answers only that id
form from a small dict of decoded images and returns an empty image for anything else, so QML
never fetches anything and the id never carries a host. It does no network access: it is handed
decoded images.
"""

import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import (
    QBuffer,
    QByteArray,
    QIODevice,
    QObject,
    QRunnable,
    Qt,
    QThreadPool,
    Signal,
    Slot,
)
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtQuick import QQuickImageProvider

from hapanel.engine.layer import Content
from hapanel.engine.present.frame import UiFrame

log = logging.getLogger(__name__)

JPEG_SIGNATURE = b"\xff\xd8\xff"
JPEG_FORMAT = b"jpeg"
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_FORMAT = b"png"
MAX_SIDE = 4096  # pixels per side, the engine's own bound (C36)
ALLOCATION_LIMIT_MB = 64  # UNVERIFIED: Qt's per-image allocation limit for the reader
MAX_RESULT_AGE = 2.0  # seconds: a decoded still older than this is dropped (GUI-DESIGN 3.4)
MAX_PENDING = 16  # decodes queued or running at once; more are dropped
MAX_STORED = 16  # decoded images the provider holds, newest last (UNVERIFIED)
MAX_STORED_BYTES = 128 * 1024 * 1024  # decoded bytes the provider holds (UNVERIFIED)
PROVIDER_ID = "stills"
_ID = re.compile(r"^([0-9]{1,6})/([0-9]{1,12})$")


def decode_jpeg(data: object) -> QImage | None:
    """The image of explicit JPEG bytes, or None for anything else. Never guesses a format."""
    return _decode(data, JPEG_SIGNATURE, JPEG_FORMAT)


def decode_upload(data: object) -> QImage | None:
    """The image of an uploaded picture's JPEG or PNG bytes, or None for anything else."""
    if isinstance(data, bytes) and data.startswith(PNG_SIGNATURE):
        return _decode(data, PNG_SIGNATURE, PNG_FORMAT)
    return decode_jpeg(data)


def _decode(data: object, signature: bytes, name: bytes) -> QImage | None:
    if not isinstance(data, bytes) or not data.startswith(signature):
        return None
    payload = QByteArray(data)
    buffer = QBuffer(payload)
    if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
        return None
    reader = QImageReader(buffer, QByteArray(name))
    reader.setAutoDetectImageFormat(False)
    reader.setDecideFormatFromContent(False)
    reader.setAllocationLimit(ALLOCATION_LIMIT_MB)
    size = reader.size()  # reads the header only
    if size.width() <= 0 or size.height() <= 0:
        return None
    if size.width() > MAX_SIDE or size.height() > MAX_SIDE:
        return None
    image = reader.read()
    if image.isNull() or image.width() > MAX_SIDE or image.height() > MAX_SIDE:
        return None
    return image


class StillsProvider(QQuickImageProvider):
    """`image://stills/<slot>/<generation>` from a bounded dict of decoded images."""

    def __init__(self) -> None:
        super().__init__(QQuickImageProvider.ImageType.Image)
        self._lock = threading.Lock()
        self._images: OrderedDict[tuple[int, int], QImage] = OrderedDict()
        self._bytes = 0

    def put(self, slot: int, generation: int, image: QImage) -> None:
        """Hold an image; the oldest go first when a bound is exceeded."""
        with self._lock:
            old = self._images.pop((slot, generation), None)
            if old is not None:
                self._bytes -= int(old.sizeInBytes())
            self._images[(slot, generation)] = image
            self._bytes += int(image.sizeInBytes())
            while len(self._images) > 1 and (
                len(self._images) > MAX_STORED or self._bytes > MAX_STORED_BYTES
            ):
                _key, gone = self._images.popitem(last=False)
                self._bytes -= int(gone.sizeInBytes())

    def forget_older(self, slot: int, generation: int) -> None:
        """Drop the images of a slot below `generation` (the view shows the newest one)."""
        with self._lock:
            for key in [k for k in self._images if k[0] == slot and k[1] < generation]:
                self._bytes -= int(self._images.pop(key).sizeInBytes())

    def forget_slots(self, slots: set[int]) -> None:
        with self._lock:
            for key in [k for k in self._images if k[0] in slots]:
                self._bytes -= int(self._images.pop(key).sizeInBytes())

    def clear(self) -> None:
        with self._lock:
            self._images.clear()
            self._bytes = 0

    def count(self) -> int:
        with self._lock:
            return len(self._images)

    def requestImage(  # noqa: N802 (Qt's name)
        self, id: str, size: Any, requestedSize: Any  # noqa: A002, N803
    ) -> QImage:
        found = _ID.match(id) if isinstance(id, str) else None
        if found is None:
            return QImage()
        with self._lock:
            image = self._images.get((int(found.group(1)), int(found.group(2))))
        return QImage() if image is None else image


@dataclass(frozen=True, slots=True)
class StillResult:
    """One finished decode on its way back to the main thread."""

    slot: int
    generation: int
    epoch: int  # the decoder epoch it was submitted in; a new tree starts a new one
    submitted: float  # the injected clock when it was submitted
    image: Any  # a QImage, or None when the decode failed


class _Job(QRunnable):
    def __init__(
        self, decoder: "StillDecoder", result: StillResult, data: bytes, upload: bool
    ) -> None:
        super().__init__()
        self._decoder = decoder
        self._result = result
        self._data = data
        self._decode = decode_upload if upload else decode_jpeg

    def run(self) -> None:
        r = self._result
        image = self._decode(self._data) if self._decoder.current(r.slot, r) else None
        self._data = b""
        self._decoder.finished.emit(StillResult(r.slot, r.generation, r.epoch, r.submitted, image))


class StillDecoder(QObject):
    """Decode the stills of each frame in one worker thread and hand the results to the provider."""

    finished = Signal(object)  # a StillResult, from the worker thread
    ready = Signal(int, int)  # slot, generation: the provider now holds this image

    def __init__(
        self,
        provider: StillsProvider,
        clock: Callable[[], float] = time.monotonic,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._provider = provider
        self._clock = clock
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._epoch = 0
        self._pending = 0
        self._newest: dict[int, int] = {}  # slot -> newest generation submitted or accepted
        self._logged: set[str] = set()
        self.finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

    def current(self, slot: int, result: StillResult) -> bool:
        """True while a queued job is still worth decoding (read from the worker thread)."""
        return result.epoch == self._epoch and self._newest.get(slot, 0) <= result.generation

    def reset(self) -> None:
        """Forget everything: a new tree renumbers the slots, a leaving FULL destroys the cards."""
        self._epoch += 1
        self._provider.forget_slots(set(self._newest))  # another decoder may share the provider
        self._newest = {}

    def on_frame(self, frame: UiFrame) -> None:
        """Apply a frame's stills (after its cards): reset on a tree or a layer other than FULL."""
        if frame.layer.content is not Content.FULL:
            self.reset()
            return
        if frame.tree is not None:
            self.reset()
        for still in frame.stills:
            if still.data is not None:
                self.submit(still.slot, still.generation, still.data, still.upload)

    def submit(self, slot: int, generation: int, data: bytes, upload: bool = False) -> bool:
        """Queue one decode; False when it is refused (stale, bad values or too many pending)."""
        if not (isinstance(slot, int) and isinstance(generation, int)) or slot < 0:
            return False
        if generation <= 0 or self._newest.get(slot, 0) > generation:
            return False
        if self._pending >= MAX_PENDING:
            self._log_once("busy", "dropped a still: the decoder is busy")
            return False
        self._newest[slot] = generation
        self._pending += 1
        result = StillResult(slot, generation, self._epoch, self._clock(), None)
        self._pool.start(_Job(self, result, data, upload))
        return True

    @Slot(object)
    def _on_finished(self, result: object) -> None:
        self._pending = max(0, self._pending - 1)
        if isinstance(result, StillResult):
            self.accept(result)

    def accept(self, result: StillResult) -> bool:
        """Take a finished decode into the provider; False when it is dropped."""
        if result.epoch != self._epoch:
            return False
        if self._newest.get(result.slot, 0) > result.generation:
            return False  # a newer still for the slot was submitted or accepted
        if self._clock() - result.submitted > MAX_RESULT_AGE:
            return False
        if result.image is None:
            self._log_once("decode", "a still did not decode; the last good image stays")
            return False
        self._newest[result.slot] = result.generation
        self._provider.put(result.slot, result.generation, result.image)
        self._provider.forget_older(result.slot, result.generation)
        self.ready.emit(result.slot, result.generation)
        return True

    def wait(self, msecs: int) -> bool:
        """Wait for the worker to finish (shutdown and tests); False on a timeout."""
        return bool(self._pool.waitForDone(msecs))

    def _log_once(self, kind: str, text: str) -> None:
        if kind not in self._logged:
            self._logged.add(kind)
            log.warning(text)
