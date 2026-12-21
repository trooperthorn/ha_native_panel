"""PopupPort: the surface above the main view, as the GUI sees it (M5, `popupPort` in QML).

`on_popup` and `on_frame` run on the engine thread and only emit; the queued slots store what is
open and hand the frames to the pop-up's own ViewRoot and StillDecoder. The pop-up's reporter wraps
each message in `PopupInput`, so the engine can tell its sizes, gestures and controls from
the main view's: `gestures` is the pop-up's own ActionPort.
"""

from collections.abc import Callable

from PySide6.QtCore import Property, QObject, Qt, Signal, Slot

from hapanel.engine.popup import VIEW, ClosePopup, PopupView
from hapanel.engine.present.frame import UiFrame
from hapanel.engine.runtime import PopupInput, UiMessage
from hapanel.ui.actions import ActionPort
from hapanel.ui.stills import StillDecoder, StillsProvider
from hapanel.ui.view_root import ViewRoot
from hapanel.ui.viewport import ViewportReporter


class PopupPort(QObject):
    changed = Signal()
    popupReady = Signal(object)  # noqa: N815
    frameReady = Signal(object)  # noqa: N815

    def __init__(
        self,
        provider: StillsProvider | None = None,
        display_scale: float = 1.0,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._send: Callable[[UiMessage], object] | None = None
        self._view: PopupView | None = None
        self._live_failed = False
        self._root = ViewRoot(self)
        self._reporter = ViewportReporter(self._report, display_scale, self)
        self._gestures = ActionPort(parent=self)
        self._gestures.set_send(self._report)
        self._decoder: StillDecoder | None = None
        if provider is not None:
            self._decoder = StillDecoder(provider, parent=self)
            self._decoder.ready.connect(self._root.set_still_ready)
        self.popupReady.connect(self._store, Qt.ConnectionType.QueuedConnection)
        self.frameReady.connect(self._apply, Qt.ConnectionType.QueuedConnection)

    def set_send(self, send: Callable[[UiMessage], object]) -> None:
        self._send = send

    def on_popup(self, view: PopupView | None) -> None:
        self.popupReady.emit(view)

    def on_frame(self, frame: UiFrame) -> None:
        self.frameReady.emit(frame)

    @Slot(object)
    def _store(self, view: object) -> None:
        self._view = view if isinstance(view, PopupView) else None
        self._live_failed = False
        if self._view is None:
            self._root.clear()
            if self._decoder is not None:
                self._decoder.reset()
        self.changed.emit()

    @Slot(object)
    def _apply(self, frame: object) -> None:
        if self._view is None or not isinstance(frame, UiFrame):
            return
        self._root.apply(frame)
        if self._decoder is not None:
            self._decoder.on_frame(frame)

    def live_failed(self) -> None:
        """GUI thread: the open pop-up has no live picture; its still picture stays."""
        self._live_failed = self._view is not None
        self.changed.emit()

    def _report(self, message: object) -> None:
        if self._send is not None and self._view is not None:
            self._send(PopupInput(self._view.id, message))  # type: ignore[arg-type]

    @Slot()
    def close(self) -> None:
        if self._send is not None and self._view is not None and self._view.dismissable:
            self._send(ClosePopup(self._view.id))

    def _get_open(self) -> bool:
        return self._view is not None

    def _get_title(self) -> str:
        return "" if self._view is None else self._view.title

    def _get_wide(self) -> bool:
        return self._view is not None and self._view.kind == VIEW

    def _get_dismissable(self) -> bool:
        return self._view is not None and self._view.dismissable

    def _get_live_failed(self) -> bool:
        return self._live_failed

    def _get_root(self) -> QObject:
        return self._root

    def _get_gestures(self) -> QObject:
        return self._gestures

    def _get_reporter(self) -> QObject:
        return self._reporter

    shown = Property(bool, _get_open, notify=changed)
    title = Property(str, _get_title, notify=changed)
    wide = Property(bool, _get_wide, notify=changed)
    dismissable = Property(bool, _get_dismissable, notify=changed)
    liveFailed = Property(bool, _get_live_failed, notify=changed)  # noqa: N815
    cards = Property(QObject, _get_root, constant=True)
    gestures = Property(QObject, _get_gestures, constant=True)
    reporter = Property(QObject, _get_reporter, constant=True)
