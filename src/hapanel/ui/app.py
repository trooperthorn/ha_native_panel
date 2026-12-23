"""The Qt adapter shell behind `hapanel panel` (GUI-DESIGN.md 1.3, 9.2, E26).

Imported only by the `panel` command, because it imports PySide6. `run` sets
QT_QUICK_CONTROLS_CONF (Style=Basic) before the QGuiApplication exists, refuses every QML
network request, starts the PanelRuntime with a sink that emits `UiBridge.frame`, and runs the
Qt event loop on the main thread. The root QML binds to the `layerModel` context property (a
`LayerModel` fed by the bridge); the bridge also feeds the `theme` and `viewRoot` context
properties (`viewRoot` is a `ViewRoot` holding one `CardProxy` per live card); the
`viewportReporter` context property sends the main view's physical size to
`PanelRuntime.ui_input` and carries `[display] scale` for the main view to draw by. The
`actionPort` context property carries card gestures to the engine and its dialog back. The
`stills` image provider is added before the QML loads (Python keeps the reference; no
`qmlRegister*`); a `StillDecoder` fed by the bridge decodes each frame's stills in one worker.
The runtime is stopped and joined on every way out.

SIGTERM and SIGINT are caught before the runtime starts: the handler queues `app.quit` on the
event loop (a quit before `exec` would be lost), so the run ends through the same path as any
other exit and returns 0; the old handlers come back on every way out. Under a Wayland platform
the root window is asked for full screen (UNVERIFIED until M0.9); other platforms keep their size.
"""

import logging
import os
import signal
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import FrameType

from PySide6.QtCore import QObject, QTimer, QUrl
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QWindow
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtQml import QQmlApplicationEngine, QQmlNetworkAccessManagerFactory
from PySide6.QtQuick import QQuickItem, QQuickWindow

from hapanel.engine.config import Config
from hapanel.engine.health import GuiStats
from hapanel.engine.icons import MDI_FONT_FAMILY, MDI_FONT_PATH, load_codepoints
from hapanel.engine.runtime import PanelRuntime
from hapanel.engine.switches import Switches
from hapanel.ui.actions import ActionPort
from hapanel.ui.bench import FrameTimer, write_geometry
from hapanel.ui.bridge import BridgeSink, UiBridge
from hapanel.ui.layer_model import LayerModel
from hapanel.ui.popup import PopupPort
from hapanel.ui.power import TouchGate
from hapanel.ui.stills import PROVIDER_ID, StillDecoder, StillsProvider
from hapanel.ui.theme import NAME as THEME_NAME
from hapanel.ui.theme import Theme
from hapanel.ui.video import VideoPort, find_slot, make_receiver
from hapanel.ui.view_root import ViewRoot
from hapanel.ui.viewport import ViewportReporter

log = logging.getLogger(__name__)
TEXT_FONT = "Roboto"  # Home Assistant's own (Q4); from the fonts-roboto package
LOAD_FAILED = "the main QML did not load"
FONT_FAILED = "the icon font did not load; tiles keep the plain square"
UI_DIR = Path(__file__).resolve().parent
MAIN_QML = UI_DIR / "qml" / "Main.qml"
CONTROLS_CONF = UI_DIR / "qtquickcontrols2.conf"
CONF_VAR = "QT_QUICK_CONTROLS_CONF"
CLOCK_MS = 1000
DECODER_WAIT_MS = 2000  # at most this long for the decode worker on the way out
LAYER_MODEL_NAME = "layerModel"
VIEW_ROOT_NAME = "viewRoot"
REPORTER_NAME = "viewportReporter"
ACTIONS_NAME = "actionPort"
POWER_NAME = "power"
POPUP_NAME = "popupPort"
STOP_SIGNALS = (signal.SIGTERM, signal.SIGINT)
FULL_SCREEN_PLATFORM_PREFIX = "wayland"
# A scheme no handler knows: the request fails at once with ProtocolUnknownError, off the wire.
_REFUSED = QUrl("hapanel-refused:")


def configure_environment() -> None:
    """Point Qt Quick Controls at the packaged conf. Call before QGuiApplication exists."""
    os.environ[CONF_VAR] = str(CONTROLS_CONF)


def wants_full_screen(platform_name: str) -> bool:
    """True under a Wayland platform (wayland, wayland-egl); other platforms keep their size."""
    return platform_name.startswith(FULL_SCREEN_PLATFORM_PREFIX)


def install_stop_handlers(app: QGuiApplication) -> Callable[[], None]:
    """Make SIGTERM and SIGINT queue `app.quit`; the returned callable restores the old ones."""

    def handler(signum: int, frame: FrameType | None) -> None:
        QTimer.singleShot(0, app.quit)

    old = {sig: signal.signal(sig, handler) for sig in STOP_SIGNALS}

    def restore() -> None:
        for sig, previous in old.items():
            signal.signal(sig, previous)

    return restore


class RefusingNam(QNetworkAccessManager):
    """A network access manager that never sends a request."""

    def createRequest(  # noqa: N802 (Qt's name)
        self, op: QNetworkAccessManager.Operation, request: QNetworkRequest, outgoing: object = None
    ) -> QNetworkReply:
        return super().createRequest(op, QNetworkRequest(_REFUSED), None)


class RefusingNamFactory(QQmlNetworkAccessManagerFactory):
    def create(self, parent: QObject) -> QNetworkAccessManager:  # noqa: A003
        return RefusingNam(parent)


def use_text_font() -> None:
    """Draw all text in `TEXT_FONT`; without it the system's font stays, and one line says so."""
    if TEXT_FONT in QFontDatabase.families():
        QGuiApplication.setFont(QFont(TEXT_FONT))
    else:
        log.warning("the text font %s is not installed", TEXT_FONT)


def load_icon_codepoints(font_path: Path = MDI_FONT_PATH) -> Mapping[str, int]:
    """Register the vendored icon font; its name to codepoint table, or {} when it did not load.

    Call after the QGuiApplication exists and before the QML loads. With an empty table no tile
    gets a glyph, so no missing-glyph box is drawn. Logs one fixed line on failure.
    """
    font_id = QFontDatabase.addApplicationFont(str(font_path))
    if font_id < 0 or MDI_FONT_FAMILY not in QFontDatabase.applicationFontFamilies(font_id):
        log.warning(FONT_FAILED)
        return {}
    return load_codepoints()


def run(
    config: Config,
    switches: Switches,
    state_dir: Path | None,
    argv: Sequence[str] = (),
    env: Mapping[str, str] | None = None,
    geometry_out: Path | None = None,
) -> int:
    """Run the panel until the event loop ends. Returns 0, or 1 when the QML did not load.

    `geometry_out` (bench only) gets the card rectangles when the loop ends in the main view.
    """
    configure_environment()
    app = QGuiApplication.instance() or QGuiApplication([sys.argv[0], *argv])
    use_text_font()
    codepoints = load_icon_codepoints()
    bridge = UiBridge()
    stats = GuiStats()
    timer = FrameTimer(stats)
    port = ActionPort(config.keypad)
    gate = TouchGate()
    provider = StillsProvider()  # the engine owns it once added; Python keeps its own reference
    popup = PopupPort(provider, config.display_scale)

    def slot_of(path: str) -> QQuickItem | None:
        return find_slot(root.contentItem(), path) if isinstance(root, QQuickWindow) else None

    video = VideoPort(slot_of, popup.live_failed)
    runtime = PanelRuntime(
        config, switches, state_dir, BridgeSink(bridge), env=env, codepoints=codepoints,
        stats=stats, on_dialog=port.on_dialog, on_power=gate.on_power,
        on_popup=popup.on_popup, on_popup_frame=popup.on_frame, on_video=video.on_order,
    )
    video.set_send(runtime.ui_input)
    popup.set_send(runtime.ui_input)
    gate.set_send(runtime.ui_input)
    port.set_send(runtime.ui_input)
    bridge.set_heartbeat(runtime.gui_heartbeat)
    layer_model = LayerModel()
    # The owners below stay local variables of `run`: QML does not keep them alive.
    theme = Theme()
    view_root = ViewRoot()
    reporter = ViewportReporter(runtime.ui_input, config.display_scale)
    decoder = StillDecoder(provider)
    decoder.ready.connect(view_root.set_still_ready)
    bridge.route(layer_model, theme, view_root, decoder, timer)
    clock_timer = QTimer()
    clock_timer.setInterval(CLOCK_MS)
    clock_timer.timeout.connect(layer_model.refresh_clock)
    factory = RefusingNamFactory()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty(LAYER_MODEL_NAME, layer_model)
    engine.rootContext().setContextProperty(THEME_NAME, theme)
    engine.rootContext().setContextProperty(VIEW_ROOT_NAME, view_root)
    engine.rootContext().setContextProperty(REPORTER_NAME, reporter)
    engine.rootContext().setContextProperty(ACTIONS_NAME, port)
    engine.rootContext().setContextProperty(POWER_NAME, gate)
    engine.rootContext().setContextProperty(POPUP_NAME, popup)
    engine.setNetworkAccessManagerFactory(factory)
    engine.addImageProvider(PROVIDER_ID, provider)
    engine.load(QUrl.fromLocalFile(str(MAIN_QML)))
    if not engine.rootObjects():
        log.error(LOAD_FAILED)
        return 1
    root = engine.rootObjects()[0]
    if isinstance(root, QQuickWindow):
        timer.watch(root)
        root.installEventFilter(gate)
        if switches.fake is None and not switches.media_off and not switches.media_stills:
            video.prepare(
                lambda report: make_receiver(report, engine, root, device=config.audio_device)
            )
    if wants_full_screen(QGuiApplication.platformName()) and isinstance(root, QWindow):
        root.showFullScreen()
    restore_signals = install_stop_handlers(app)
    try:
        runtime.start()
        try:
            try:
                bridge.start_heartbeat()
                clock_timer.start()
                code = int(app.exec())
                if geometry_out is not None:
                    write_geometry(geometry_out, view_root, reporter.logical_width)
                return code
            finally:
                try:
                    clock_timer.stop()
                finally:
                    try:
                        bridge.stop_heartbeat()
                    finally:
                        decoder.wait(DECODER_WAIT_MS)
        finally:
            runtime.stop()
            video.close()
    finally:
        restore_signals()
