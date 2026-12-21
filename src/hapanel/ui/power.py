"""TouchGate: every touch passes here before the QML sees it (PLAN.md 10.1, C33).

An event filter on the root window and the `power` context property. While `dark` is true a press
only asks the engine to wake the screen, and that whole contact, up to its release, is swallowed.
Any other press tells the engine about the activity, at most once per `TELL_SECONDS`, which is
what the idle timer runs on. The engine decides when the panel is dark; its `on_power` runs on the
engine thread and only emits a signal.
"""

import time
from collections.abc import Callable

from PySide6.QtCore import Property, QEvent, QObject, Qt, Signal, Slot

from hapanel.engine.runtime import Touched

TELL_SECONDS = 1.0
_PRESS = (QEvent.Type.TouchBegin, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
_MOVE = (QEvent.Type.TouchUpdate, QEvent.Type.MouseMove)
_END = (QEvent.Type.TouchEnd, QEvent.Type.TouchCancel, QEvent.Type.MouseButtonRelease)
_ALL = frozenset(_PRESS + _MOVE + _END)


class TouchGate(QObject):
    changed = Signal()
    powerReady = Signal(bool)  # noqa: N815

    def __init__(
        self, clock: Callable[[], float] = time.monotonic, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._clock = clock
        self._send: Callable[[Touched], object] | None = None
        self._dark = False
        self._swallowing = False
        self._told: float | None = None
        self.powerReady.connect(self._store, Qt.ConnectionType.QueuedConnection)

    def set_send(self, send: Callable[[Touched], object]) -> None:
        self._send = send

    def on_power(self, on: bool) -> None:
        """Called on the engine thread; it only emits."""
        self.powerReady.emit(on)

    @Slot(bool)
    def _store(self, on: bool) -> None:
        if self._dark is on:
            self._dark = not on
            self.changed.emit()

    def eventFilter(self, _watched: QObject, event: QEvent) -> bool:  # noqa: N802
        kind = event.type()
        if kind not in _ALL:
            return False
        if kind in _PRESS and not self._swallowing:
            now = self._clock()
            if self._dark:
                self._swallowing = True
                self._tell(now)
            elif self._told is None or now - self._told >= TELL_SECONDS:
                self._tell(now)
        swallowed = self._swallowing
        if kind in _END:
            self._swallowing = False
        return swallowed

    def _tell(self, now: float) -> None:
        self._told = now
        if self._send is not None:
            self._send(Touched())

    def _get_dark(self) -> bool:
        return self._dark

    dark = Property(bool, _get_dark, notify=changed)
