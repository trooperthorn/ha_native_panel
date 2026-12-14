"""UiBridge: the engine thread's way into the Qt main thread (GUI-DESIGN.md 1.3).

`UiBridge` is a QObject that lives on the main thread. `BridgeSink` is the plain `UiSink` the
engine calls; its `on_frame` emits `UiBridge.frame` from the engine thread. A receiver must
connect with `Qt.QueuedConnection`, so its slot runs on the main thread. The bridge's own
connection does the same and keeps the newest frame in `latest`. The payload is a frozen
dataclass tree, so it is shared across threads without a copy. A QTimer on the main thread calls
`runtime.gui_heartbeat` every 5 s.
"""

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from hapanel.engine.present.frame import UiFrame

HEARTBEAT_MS = 5000


class UiBridge(QObject):
    frame = Signal(object)

    def __init__(
        self, heartbeat: Callable[[], Any] | None = None, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.latest: UiFrame | None = None
        self._heartbeat_call = heartbeat
        self.frame.connect(self._remember, Qt.ConnectionType.QueuedConnection)
        self.heartbeat_timer = QTimer(self)
        self.heartbeat_timer.setInterval(HEARTBEAT_MS)
        self.heartbeat_timer.timeout.connect(self._beat)

    def set_heartbeat(self, heartbeat: Callable[[], Any]) -> None:
        self._heartbeat_call = heartbeat

    def start_heartbeat(self) -> None:
        self.heartbeat_timer.start()

    def stop_heartbeat(self) -> None:
        self.heartbeat_timer.stop()

    @Slot(object)
    def _remember(self, frame: object) -> None:
        if isinstance(frame, UiFrame):
            self.latest = frame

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
