"""VideoPort: puts the live picture over a camera card of the open pop-up (M5.4).

`on_order` runs on the engine thread and only emits; the queued slot drives the `Receiver` on the
GUI thread. The video item is made here from a one-line QML document, not in a QML file, so the
panel's own QML loads on a machine without the GStreamer QML plugin. The item is a child of the
card's `liveSlot`, above the still picture, while a stream runs, and hangs unseen in the window
otherwise, because `qml6glsink` needs an item that belongs to a window. It is shown only once this
stream's first picture arrived, so the last picture of an earlier stream is not.

`prepare` runs once, after the panel's QML has loaded and before its first frame, so that the item
sees the window's graphics context being made.

Handing the item to `qml6glsink` from Python is UNVERIFIED until M0.5. Any failure leaves the still
picture in place.
"""

import ctypes
import logging
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtQml import QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow

from hapanel.engine.live_video import (
    VideoAnswer,
    VideoCandidate,
    VideoOrder,
    VideoReport,
    VideoStart,
    VideoState,
    VideoStop,
)
from hapanel.media.receiver import DECODER, Receiver, VideoUnavailable

log = logging.getLogger(__name__)

POLL_MS = 200
ITEM_QML = (
    b"import QtQuick\n"
    b"import org.freedesktop.gstreamer.Qt6GLVideoItem 1.0\n"
    b"GstGLQt6VideoItem { visible: false }\n"
)


def find_item(root: QQuickItem, name: str) -> QQuickItem | None:
    stack = [root]
    while stack:
        item = stack.pop()
        if item.objectName() == name:
            return item
        stack.extend(item.childItems())
    return None


def find_slot(root: QQuickItem, path: str) -> QQuickItem | None:
    """Where the live picture of the pop-up's card at `path` goes."""
    panel = find_item(root, "popupPanel")
    card = None if panel is None else find_item(panel, f"card:{path}")
    return None if card is None else find_item(card, "liveSlot")


def _capsule(address: int) -> Any:
    """A raw pointer as PyGObject takes it for a gpointer property."""
    new = ctypes.pythonapi.PyCapsule_New
    new.restype = ctypes.py_object
    new.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p]
    return new(address, None, None)


def make_receiver(
    report: Callable[[VideoReport], object], engine: QQmlEngine, window: QQuickWindow,
    decoder: str = DECODER, device: str = "default",
) -> tuple[Receiver, QQuickItem]:
    """The receiver and the item it draws in. Raises `VideoUnavailable`."""
    import shiboken6

    # Before the component: making the sink registers the QML type of the item.
    receiver = Receiver(report, decoder=decoder, device=device)
    component = QQmlComponent(engine)
    component.setData(ITEM_QML, QUrl())
    item = component.create()
    if not isinstance(item, QQuickItem):
        receiver.close()
        raise VideoUnavailable("the GStreamer QML item")
    item.setParent(window)
    item.setParentItem(window.contentItem())
    receiver.sink.set_property("widget", _capsule(shiboken6.getCppPointer(item)[0]))
    return receiver, item


class VideoPort(QObject):
    orderReady = Signal(object)  # noqa: N815
    pictureReady = Signal(int)  # noqa: N815

    def __init__(
        self, find_slot: Callable[[str], QQuickItem | None], on_failed: Callable[[], object],
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._find_slot = find_slot
        self._on_failed = on_failed
        self._send: Callable[[VideoReport], object] | None = None
        self._receiver: Any = None
        self._item: QQuickItem | None = None
        self._home: QQuickItem | None = None
        self._stream: VideoStart | None = None
        self._playing = False  # the stream has shown its first picture
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)
        self.orderReady.connect(self._take, Qt.ConnectionType.QueuedConnection)
        self.pictureReady.connect(self._show, Qt.ConnectionType.QueuedConnection)

    def prepare(
        self, make: Callable[[Callable[[VideoReport], object]], tuple[Any, QQuickItem]]
    ) -> None:
        try:
            self._receiver, item = make(self.report)
        except VideoUnavailable as missing:
            log.warning("live video is not available: missing %s", missing)
            return
        except Exception as error:  # the panel must start without it
            log.error("live video is not available: setting it up raised %s", type(error).__name__)
            return
        self._item, self._home = item, item.parentItem()

    def set_send(self, send: Callable[[VideoReport], object]) -> None:
        self._send = send

    def on_order(self, order: VideoOrder) -> None:
        """Called on the engine thread."""
        self.orderReady.emit(order)

    def report(self, message: VideoReport) -> None:
        """Called on any thread."""
        if isinstance(message, VideoState) and message.playing:
            self.pictureReady.emit(message.id)
        if self._send is not None:
            self._send(message)

    def close(self) -> None:
        self._timer.stop()
        if self._receiver is not None:
            self._receiver.close()

    @Slot(object)
    def _take(self, order: object) -> None:
        if isinstance(order, VideoStart):
            if self._receiver is None or self._receiver.broken:
                self.report(VideoState(order.id, False))
                return
            self._stream, self._playing = order, False
            self._place()
            self._timer.start()
            self._receiver.start(order.id, order.sound)
        elif isinstance(order, VideoStop):
            self._stop()
            if order.failed:
                self._on_failed()
        elif self._stream is None:
            return
        elif isinstance(order, VideoAnswer):
            self._receiver.answer(order.id, order.sdp)
        elif isinstance(order, VideoCandidate):
            self._receiver.candidate(order)

    def _stop(self) -> None:
        if self._stream is None or self._item is None:
            return
        self._stream, self._playing = None, False
        self._timer.stop()
        self._receiver.stop()
        self._item.setVisible(False)
        self._item.setParentItem(self._home)

    def _place(self) -> None:
        """Keep the item over its card, which may appear late, move or be made again. It shows only
        over a card and only once its stream has a picture."""
        slot = None if self._stream is None else self._find_slot(self._stream.path)
        if slot is not None and self._item is not None:
            if self._item.parentItem() is not slot:
                self._item.setParentItem(slot)
            self._item.setSize(slot.size())
        if self._item is not None:
            self._item.setVisible(slot is not None and self._playing)

    @Slot(int)
    def _show(self, stream: int) -> None:
        if self._stream is not None and self._stream.id == stream:
            self._playing = True
            self._place()

    @Slot()
    def _poll(self) -> None:
        self._place()
        self._receiver.poll()
