"""ViewportReporter: the main view's size on its way to the engine (GUI-DESIGN.md 1.3, E21).

A QObject on the main thread. The Flickable in `MainView.qml` calls `report(width, height)` when
its size changes; the reporter hands a `Viewport` message to `send`, which is
`PanelRuntime.ui_input` (it crosses to the engine thread with `call_soon_threadsafe`). A size that
is not a finite positive number is dropped here, so the engine never sees it. The owner keeps the
reporter alive: QML does not.

The reported size is in physical pixels (the Flickable's own size). The reporter also carries the
`[display] scale` as the constant `displayScale` property: `MainView.qml` scales the card layer
by it, so the engine's logical rectangles (physical width / scale) are drawn at physical size.
"""

import math
from collections.abc import Callable

from PySide6.QtCore import Property, QObject, Slot

from hapanel.engine.present.measure import HeightGate
from hapanel.engine.runtime import MeasuredHeight, ScrollWindow, Viewport

MAX_PATH_CHARS = 512  # a longer card path is dropped
MAX_GATED_PATHS = 1024  # the height gate's own bound; it clears itself when full
SCROLL_STEP = 1.0  # a scroll window that moved less than this many pixels is not sent


class ViewportReporter(QObject):
    def __init__(
        self,
        send: Callable[[Viewport | MeasuredHeight | ScrollWindow], object],
        display_scale: float = 1.0,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._send = send
        self._scale = float(display_scale)
        self._gate = HeightGate(MAX_GATED_PATHS)
        self._window: tuple[float, float] | None = None
        self.logical_width: float | None = None  # the last reported width, for the bench dump

    def _get_display_scale(self) -> float:
        return self._scale

    displayScale = Property(float, _get_display_scale, constant=True)  # noqa: N815

    @Slot(float, float)
    def report(self, width: float, height: float) -> None:
        if not (math.isfinite(width) and math.isfinite(height)) or width <= 0 or height <= 0:
            return
        self.logical_width = float(width) / self._scale
        self._send(Viewport(float(width), float(height)))

    @Slot(float, float)
    def reportScroll(self, top: float, height: float) -> None:  # noqa: N802
        """The visible part of the scroll area (physical pixels), for the engine's stills poller.

        A value that is not finite, a negative top and a height that is not positive are dropped;
        a window within `SCROLL_STEP` of the last one sent in both numbers is not sent again.
        """
        if not (math.isfinite(top) and math.isfinite(height)) or top < 0 or height <= 0:
            return
        last = self._window
        if (
            last is not None
            and abs(top - last[0]) < SCROLL_STEP
            and abs(height - last[1]) < SCROLL_STEP
        ):
            return
        self._window = (float(top), float(height))
        self._send(ScrollWindow(float(top), float(height)))

    @Slot(str, float, float)
    def reportHeight(self, path: str, width: float, height: float) -> None:  # noqa: N802
        """A measured card height: bad values are dropped, then the gate decides."""
        if len(path) > MAX_PATH_CHARS or not (math.isfinite(width) and math.isfinite(height)):
            return
        if width <= 0 or height <= 0:
            return
        if self._gate.should_send(path, float(width), float(height)):
            self._send(MeasuredHeight(path, float(width), float(height)))

    @Slot()
    def resetHeights(self) -> None:  # noqa: N802
        """Forget what was sent (the main view calls it when it rebuilds its cards)."""
        self._gate.reset()
