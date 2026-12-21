"""Bench helpers of `hapanel panel` (E23, GUI-DESIGN.md 6.3 and 6.4).

`FrameTimer` measures the frame slot on the GUI thread and, for one delta frame in
`LATENCY_EVERY`, the time from `UiFrame.received_at` to the `frameSwapped` that follows. That
time starts when the engine offers the change, so it leaves out the WebSocket parse and the
16 ms batch window; `loop_lag_ms` shows a long parse. The window is asked to draw after a
sampled frame, because a change outside the visible area would otherwise swap nothing.

`geometry_dump` is the panel's half of the geometry check (tools/geometry-dump): card paths,
types, visibility and rectangles in logical pixels, no text and no entity id.
"""

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Slot
from PySide6.QtQuick import QQuickWindow

from hapanel.engine.health import GuiStats
from hapanel.engine.present.frame import UiFrame
from hapanel.ui.view_root import ViewRoot

log = logging.getLogger(__name__)


class FrameTimer(QObject):
    def __init__(
        self, stats: GuiStats, clock: Callable[[], float] = time.monotonic,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._stats = stats
        self._clock = clock
        self._window: QQuickWindow | None = None
        self._pending: float | None = None

    def watch(self, window: QQuickWindow) -> None:
        """The owner keeps the window alive. The signal may come from the render thread."""
        self._window = window
        window.frameSwapped.connect(self._swapped, Qt.ConnectionType.QueuedConnection)

    def applied(self, frame: UiFrame, started: float) -> None:
        """The frame slot began at `started` and has just finished with `frame`."""
        sample = self._stats.on_frame(
            len(frame.cards), self._clock() - started, build=frame.tree is not None
        )
        if sample and self._window is not None and self._pending is None:
            self._pending = frame.received_at
            self._window.update()

    def now(self) -> float:
        return self._clock()

    @Slot()
    def _swapped(self) -> None:
        if self._pending is not None:
            self._stats.on_latency(self._clock() - self._pending)
            self._pending = None


def geometry_dump(view_root: ViewRoot, viewport_width: float) -> str:
    cards = [
        {
            "path": path, "parent": view_root.parentOf(path), "type": proxy.cardType,
            "visible": bool(proxy.visible),
            "x": proxy.rect.x(), "y": proxy.rect.y(),
            "width": proxy.rect.width(), "height": proxy.rect.height(),
        }
        for path, proxy in view_root.proxies.items()
    ]
    return json.dumps(
        {"source": "panel", "version": 1, "viewport_width": viewport_width, "cards": cards},
        indent=1,
    )


def write_geometry(path: Path, view_root: ViewRoot, viewport_width: float | None) -> None:
    """Write the dump; one fixed line instead when the main view is not up or the write fails."""
    if viewport_width is None or not view_root.proxies:
        log.error("geometry not written: the main view is not on screen")
        return
    try:
        path.write_text(geometry_dump(view_root, viewport_width), encoding="utf-8")
    except OSError as error:
        log.error("geometry not written (%s)", type(error).__name__)
        return
    log.info("geometry written, %d cards", len(view_root.proxies))
