"""UiBridge: frames from a plain thread arrive on the main thread (GUI-DESIGN.md 1.3)."""

import threading

from hapanel.engine.layer import Content
from hapanel.engine.present.frame import ConnView, LayerView, UiFrame

WAIT_MS = 10000


def _frame(seq: int) -> UiFrame:
    layer = LayerView(Content.LIMITED, False, False, "unknown", False, None, "connecting", None)
    return UiFrame(seq, 0.0, layer, ConnView("connecting", False, None))


def test_frame_from_a_plain_thread_is_delivered_on_the_main_thread() -> None:
    from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Qt, QThread, QTimer, Slot
    from PySide6.QtGui import QGuiApplication

    from hapanel.ui.bridge import BridgeSink, UiBridge

    app = QGuiApplication.instance() or QGuiApplication([])

    class Receiver(QObject):
        def __init__(self, loop: QEventLoop) -> None:
            super().__init__()
            self.loop = loop
            self.seen: list[tuple[int, QThread]] = []

        @Slot(object)
        def got(self, frame: object) -> None:
            assert isinstance(frame, UiFrame)
            self.seen.append((threading.get_ident(), QThread.currentThread()))
            self.loop.quit()

    loop = QEventLoop()
    bridge = UiBridge()
    receiver = Receiver(loop)
    bridge.frame.connect(receiver.got, Qt.ConnectionType.QueuedConnection)
    main_ident = threading.get_ident()
    emitted: list[int] = []
    frame = _frame(1)

    def emit() -> None:
        emitted.append(threading.get_ident())
        BridgeSink(bridge).on_frame(frame)

    worker = threading.Thread(target=emit, name="not-qt")
    worker.start()
    worker.join(10)
    assert not worker.is_alive()
    # Queued: nothing ran in the emitting thread, the slot waits for the main thread's loop.
    assert receiver.seen == []
    QTimer.singleShot(WAIT_MS, loop.quit)
    loop.exec()
    assert emitted and emitted[0] != main_ident
    assert len(receiver.seen) == 1
    ident, qthread = receiver.seen[0]
    assert ident == main_ident
    assert qthread == app.thread() == QCoreApplication.instance().thread()
    assert bridge.latest is frame


def test_heartbeat_timer_is_five_seconds_and_calls_the_runtime() -> None:
    from PySide6.QtGui import QGuiApplication

    from hapanel.ui.bridge import UiBridge

    QGuiApplication.instance() or QGuiApplication([])
    calls: list[int] = []
    bridge = UiBridge(lambda: calls.append(1))
    assert bridge.heartbeat_timer.interval() == 5000
    assert not bridge.heartbeat_timer.isActive()
    bridge.start_heartbeat()
    assert bridge.heartbeat_timer.isActive()
    bridge.heartbeat_timer.timeout.emit()
    bridge.stop_heartbeat()
    assert calls == [1]
    assert not bridge.heartbeat_timer.isActive()
