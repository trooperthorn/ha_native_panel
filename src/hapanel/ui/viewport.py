"""ViewportReporter: the main view's size on its way to the engine (GUI-DESIGN.md 1.3, E21).

A QObject on the main thread. The Flickable in `MainView.qml` calls `report(width, height)` when
its size changes; the reporter hands a `Viewport` message to `send`, which is
`PanelRuntime.ui_input` (it crosses to the engine thread with `call_soon_threadsafe`). A size that
is not a finite positive number is dropped here, so the engine never sees it. The owner keeps the
reporter alive: QML does not.
"""

import math
from collections.abc import Callable

from PySide6.QtCore import QObject, Slot

from hapanel.engine.runtime import Viewport


class ViewportReporter(QObject):
    def __init__(
        self, send: Callable[[Viewport], object], parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._send = send

    @Slot(float, float)
    def report(self, width: float, height: float) -> None:
        if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height <= 0:
            return
        self._send(Viewport(float(width), float(height)))
