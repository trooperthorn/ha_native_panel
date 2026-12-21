"""UiBridge: the engine thread's way into the Qt main thread (GUI-DESIGN.md 1.3).

`UiBridge` is a QObject that lives on the main thread. `BridgeSink` is the plain `UiSink` the
engine calls; its `on_frame` emits `UiBridge.frame` from the engine thread. A receiver must
connect with `Qt.QueuedConnection`, so its slot runs on the main thread. The bridge's own
connection does the same, keeps the newest frame in `latest` and routes it on the main thread: the
layer to the LayerModel, the theme to the `theme` context property, then the tree and cards to the
ViewRoot, in that order (the layer first, so a screen's Loader is gone before its proxies), and
last the frame's stills to the StillDecoder (M3.7); a FrameTimer, when named, times it all. The
payload is a frozen dataclass tree, so it is shared across threads without a copy. A QTimer on
the main thread calls `runtime.gui_heartbeat` every 5 s.
"""

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from hapanel.engine.present.frame import UiFrame
from hapanel.ui.bench import FrameTimer
from hapanel.ui.layer_model import LayerModel
from hapanel.ui.stills import StillDecoder
from hapanel.ui.theme import Theme
from hapanel.ui.view_root import ViewRoot

HEARTBEAT_MS = 5000


class UiBridge(QObject):
    frame = Signal(object)

    def __init__(
        self, heartbeat: Callable[[], Any] | None = None, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.latest: UiFrame | None = None
        self._layer_model: LayerModel | None = None
        self._theme: Theme | None = None
        self._view_root: ViewRoot | None = None
        self._stills: StillDecoder | None = None
        self._timer: FrameTimer | None = None
        self._heartbeat_call = heartbeat
        self.frame.connect(self._remember, Qt.ConnectionType.QueuedConnection)
        self.heartbeat_timer = QTimer(self)
        self.heartbeat_timer.setInterval(HEARTBEAT_MS)
        self.heartbeat_timer.timeout.connect(self._beat)

    def route(
        self,
        layer_model: LayerModel | None = None,
        theme: Theme | None = None,
        view_root: ViewRoot | None = None,
        stills: StillDecoder | None = None,
        timer: FrameTimer | None = None,
    ) -> None:
        """Name the objects each frame is applied to. The caller keeps them alive."""
        self._layer_model = layer_model
        self._theme = theme
        self._view_root = view_root
        self._stills = stills
        self._timer = timer

    def set_heartbeat(self, heartbeat: Callable[[], Any]) -> None:
        self._heartbeat_call = heartbeat

    def start_heartbeat(self) -> None:
        self.heartbeat_timer.start()

    def stop_heartbeat(self) -> None:
        self.heartbeat_timer.stop()

    @Slot(object)
    def _remember(self, frame: object) -> None:
        if isinstance(frame, UiFrame):
            started = 0.0 if self._timer is None else self._timer.now()
            self.latest = frame
            if self._layer_model is not None:
                self._layer_model.apply(frame)
            if self._theme is not None and frame.theme is not None:
                self._theme.apply(frame.theme)
            if self._view_root is not None:
                self._view_root.apply(frame)
            if self._stills is not None:
                self._stills.on_frame(frame)  # after the cards: a still names a slot they made
            if self._timer is not None:
                self._timer.applied(frame, started)

    @Slot()
    def _beat(self) -> None:
        if self._heartbeat_call is not None:
            self._heartbeat_call()


class BridgeSink:
    """The engine's UiSink. Called on the engine thread; it only emits a signal."""

    def __init__(self, bridge: UiBridge) -> None:
        self._bridge = bridge

    def on_frame(self, frame: UiFrame) -> None:
        self._bridge.frame.emit(frame)
