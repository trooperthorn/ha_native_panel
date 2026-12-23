"""The root QML and the layer screens: loading, fixed text, and switching one Loader at a time."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.config import Config
from hapanel.engine.layer import Content
from hapanel.engine.present.frame import ConnView, LayerView, UiFrame
from hapanel.engine.runtime import PanelRuntime
from test_runtime_fake import ManualClock, _scenario, _switches

QML_DIR = Path(__file__).resolve().parents[2] / "src" / "hapanel" / "ui" / "qml"
WAIT_MS = 10000
LOADERS = ("mainLoader", "limitedLoader", "lockedLoader", "nodataLoader")
TOKEN_TEXT = "Token rejected. Install a new token with hapanel-set-token."  # noqa: S105
BANNED_TEXT = "This address is banned by Home Assistant. Retrying every 5 minutes."
ADMIN_TEXT = "The token belongs to an administrator. The panel will not run with it."


def _frame(
    content: Content,
    console: str = "normal",
    locked_kind: str | None = None,
    threat_test: bool = False,
    conn: str = "connected",
) -> UiFrame:
    layer = LayerView(content, False, False, console, threat_test, locked_kind, conn, None)
    return UiFrame(1, 0.0, layer, ConnView(conn, False, None))


def main_context() -> dict[str, Any]:
    """The context properties the main view reads; the caller's `Loaded` keeps them alive."""
    from hapanel.ui.view_root import ViewRoot
    from hapanel.ui.viewport import ViewportReporter

    return {"viewRoot": ViewRoot(), "viewportReporter": ViewportReporter(lambda _m: None)}


class Loaded:
    """A QML file loaded with captured warnings; `find` looks up an item by objectName."""

    def __init__(
        self, name: str, model: Any = None, context: dict[str, Any] | None = None
    ) -> None:
        from PySide6.QtCore import QObject, QUrl, qInstallMessageHandler
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQml import QQmlApplicationEngine

        self.messages: list[str] = []
        self.keep: list[Any] = []  # wrappers a test must not let go of early
        # Hold the model for the window's life: a context property does not keep the
        # Python object alive, and a collected model reads as null in every binding.
        self.model = model
        from hapanel.ui.actions import ActionPort
        from hapanel.ui.popup import PopupPort
        from hapanel.ui.power import TouchGate

        self.context = {
            "actionPort": ActionPort(), "power": TouchGate(), "popupPort": PopupPort(),
            **(context or {}),
        }
        self._qobject = QObject
        qInstallMessageHandler(lambda _mode, _ctx, message: self.messages.append(message))
        self.app = QGuiApplication.instance() or QGuiApplication([])
        self.engine = QQmlApplicationEngine()
        self.engine_destroyed = False
        self.engine.destroyed.connect(self._mark_destroyed)
        self.engine.warnings.connect(lambda ws: self.messages.extend(w.toString() for w in ws))
        if model is not None:
            self.engine.rootContext().setContextProperty("layerModel", model)
        for key, value in self.context.items():
            self.engine.rootContext().setContextProperty(key, value)
        self.engine.load(QUrl.fromLocalFile(str(QML_DIR / name)))
        self.roots = self.engine.rootObjects()

    def _mark_destroyed(self, *_args: Any) -> None:
        self.engine_destroyed = True

    @property
    def root(self) -> Any:
        assert len(self.roots) == 1
        return self.roots[0]

    def find(self, name: str, parent: Any = None) -> Any:
        base = parent if parent is not None else self.root
        found = base.findChild(self._qobject, name)
        if found is None and hasattr(base, "contentItem"):
            found = base.contentItem().findChild(self._qobject, name)
        return found

    def close(self) -> None:
        from PySide6.QtCore import QEvent, qInstallMessageHandler

        try:
            for root in self.roots:
                if hasattr(root, "setVisible"):
                    root.setVisible(False)
                root.deleteLater()
            self.engine.deleteLater()
            self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
            assert self.engine_destroyed, "the engine's deferred delete did not run"
        finally:
            qInstallMessageHandler(None)


@pytest.fixture
def loaded() -> Any:
    items: list[Loaded] = []

    def load(name: str, model: Any = None, context: dict[str, Any] | None = None) -> Loaded:
        item = Loaded(name, model, context)
        items.append(item)
        return item

    yield load
    for item in items:
        item.close()


def _active(window: Loaded) -> list[str]:
    return [n for n in LOADERS if window.find(n).property("active")]


def _text(window: Loaded, loader: str, name: str) -> str:
    item = window.find(loader).property("item")
    assert item is not None
    return str(window.find(name, item).property("text"))


@pytest.mark.parametrize(
    "name", ["LimitedScreen.qml", "LockedScreen.qml", "NoDataScreen.qml", "Main.qml"]
)
def test_each_screen_loads_with_no_warning(loaded: Any, name: str) -> None:
    from hapanel.ui.layer_model import LayerModel

    window = loaded(name, LayerModel())
    assert len(window.roots) == 1
    assert window.messages == []


def test_the_model_formats_the_clock_and_the_long_date() -> None:
    from hapanel.ui.layer_model import LayerModel

    model = LayerModel(lambda: datetime(2026, 12, 14, 14, 41))
    assert model.property("clockText") == "2:41 PM"
    assert model.property("dateText") == "Monday, December 14"
    midnight = LayerModel(lambda: datetime(2026, 1, 1, 0, 5))
    assert midnight.property("clockText") == "12:05 AM"


def test_the_limited_screen_shows_the_clock_date_and_two_status_lines(loaded: Any) -> None:
    from hapanel.ui.layer_model import LayerModel

    model = LayerModel(lambda: datetime(2026, 12, 14, 14, 41))
    window = loaded("Main.qml", model)
    assert _active(window) == ["limitedLoader"]
    assert _text(window, "limitedLoader", "clock") == "2:41 PM"
    assert _text(window, "limitedLoader", "date") == "Monday, December 14"
    assert _text(window, "limitedLoader", "connLine") == "Home Assistant: connecting"
    assert _text(window, "limitedLoader", "consoleLine") == "Console: unknown"
    model.apply(_frame(Content.LIMITED, "normal", None, False, "reconnecting"))
    assert _text(window, "limitedLoader", "connLine") == "Home Assistant: reconnecting"
    assert _text(window, "limitedLoader", "consoleLine") == "Console: normal"
    assert window.messages == []


@pytest.mark.parametrize(
    ("kind", "title", "threat_test"),
    [
        ("away", "Console Locked", False),
        ("unknown", "Console Locked", False),
        ("threat", "Threat Detected", False),
        ("threat", "Threat Detected", True),
    ],
)
def test_the_locked_screen_text(loaded: Any, kind: str, title: str, threat_test: bool) -> None:
    from hapanel.ui.layer_model import LayerModel

    model = LayerModel()
    window = loaded("Main.qml", model)
    model.apply(_frame(Content.LOCKED, "away_locked", kind, threat_test))
    assert _active(window) == ["lockedLoader"]
    assert _text(window, "lockedLoader", "title") == title
    assert _text(window, "lockedLoader", "unlockLine") == "Unlock at the alarm keypad."
    item = window.find("lockedLoader").property("item")
    assert bool(window.find("threatTestLine", item).property("visible")) is threat_test
    assert window.messages == []


@pytest.mark.parametrize(
    ("content", "text"),
    [
        (Content.TOKEN_REJECTED, TOKEN_TEXT),
        (Content.BANNED, BANNED_TEXT),
        (Content.ADMIN_REFUSED, ADMIN_TEXT),
    ],
)
def test_the_no_data_screens_show_their_fixed_string(
    loaded: Any, content: Content, text: str
) -> None:
    from hapanel.ui.layer_model import LayerModel

    model = LayerModel()
    window = loaded("Main.qml", model)
    model.apply(_frame(content, conn=content.value))
    assert _active(window) == ["nodataLoader"]
    assert _text(window, "nodataLoader", "message") == text
    assert window.messages == []


def test_full_activates_only_the_main_view(loaded: Any) -> None:
    from hapanel.ui.layer_model import LayerModel

    model = LayerModel()
    window = loaded("Main.qml", model, main_context())
    model.apply(_frame(Content.FULL))
    assert _active(window) == ["mainLoader"]
    assert window.find("mainLoader").property("item").objectName() == "mainView"
    assert window.find("limitedLoader").property("item") is None
    assert window.messages == []


def test_scripted_frames_switch_the_screens_one_loader_at_a_time(
    tmp_path: Path, loaded: Any
) -> None:
    from PySide6.QtCore import QEventLoop, QObject, Qt, QTimer, Slot

    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel

    event = {"c": {"input_select.console_state": {"+": {"s": "away_locked", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": event}, {"at": 2.0, "conn": "LATCHED"}])
    model = LayerModel()
    window = loaded("Main.qml", model, main_context())
    loop = QEventLoop()

    class Watcher(QObject):
        def __init__(self) -> None:
            super().__init__()
            self.seen: list[tuple[str, list[str]]] = []

        @Slot(object)
        def got(self, _frame: object) -> None:
            # Queued after LayerModel.apply, so the bindings and the Loaders have switched.
            self.seen.append((str(model.property("screen")), _active(window)))
            if model.property("screen") == "nodata":
                loop.quit()

    bridge = UiBridge()
    bridge.frame.connect(model.apply, Qt.ConnectionType.QueuedConnection)
    watcher = Watcher()
    bridge.frame.connect(watcher.got, Qt.ConnectionType.QueuedConnection)
    clock = ManualClock()
    runtime = PanelRuntime(
        Config(), _switches(scenario), tmp_path / "state", BridgeSink(bridge), clock,
        sleep=clock.sleep,
    )  # fmt: skip
    try:
        runtime.start()
        QTimer.singleShot(WAIT_MS, loop.quit)
        loop.exec()
    finally:
        runtime.stop()
    assert watcher.seen == [
        ("limited", ["limitedLoader"]),
        ("main", ["mainLoader"]),
        ("locked", ["lockedLoader"]),
        ("nodata", ["nodataLoader"]),
    ]
    assert _text(window, "nodataLoader", "message") == TOKEN_TEXT
    assert window.messages == []


def _timeline_frame(
    content: Content, reconnecting: bool, stale: bool, last_fresh: float | None
) -> UiFrame:
    layer = LayerView(
        content, reconnecting, False, "normal", False, None, "reconnecting", last_fresh
    )
    return UiFrame(1, 0.0, layer, ConnView("reconnecting", stale, last_fresh))


def test_the_model_turns_last_fresh_into_a_wall_clock_since_time() -> None:
    from hapanel.ui.layer_model import LayerModel

    # Engine time 1000 s is now 14:41:30 wall time; the data was fresh at 14:02:00 (2370 s ago).
    model = LayerModel(lambda: datetime(2026, 12, 14, 14, 41, 30), monotonic=lambda: 3370.0)
    model.apply(_timeline_frame(Content.FULL, True, True, 1000.0))
    assert model.property("reconnectText") == "reconnecting since 14:02"
    assert model.property("stale") is True
    model.apply(_timeline_frame(Content.FULL, True, True, None))
    assert model.property("reconnectText") == "reconnecting"
    model.apply(_timeline_frame(Content.FULL, False, False, 3370.0))
    assert model.property("reconnectText") == ""
    assert model.property("stale") is False
    model.apply(_timeline_frame(Content.LIMITED, True, True, 1000.0))
    assert model.property("reconnectText") == ""  # LIMITED draws its own lines


def test_the_reconnect_line_shows_and_hides_on_a_scripted_timeline(loaded: Any) -> None:
    from hapanel.ui.layer_model import LayerModel

    model = LayerModel(lambda: datetime(2026, 12, 14, 14, 41, 30), monotonic=lambda: 3370.0)
    window = loaded("Main.qml", model, main_context())
    steps = [
        (_timeline_frame(Content.FULL, False, False, 3370.0), False, ""),
        (_timeline_frame(Content.FULL, True, True, 1000.0), True, "reconnecting since 14:02"),
        (_timeline_frame(Content.FULL, True, True, 1000.0), True, "reconnecting since 14:02"),
        (_timeline_frame(Content.FULL, False, False, 3370.0), False, ""),
    ]
    for frame, shown, text in steps:
        model.apply(frame)
        assert _active(window) == ["mainLoader"]
        view = window.find("mainLoader").property("item")
        line = window.find("reconnectLine", view)
        assert bool(line.property("visible")) is shown
        assert line.property("text") == text
        assert bool(view.property("dataStale")) is frame.conn.stale
    assert window.messages == []


def test_the_override_bar_counts_down(loaded: Any) -> None:
    from hapanel.ui.layer_model import LayerModel, override_text

    now = [datetime(2026, 12, 14, 14, 0, tzinfo=UTC)]
    model = LayerModel(lambda: now[0])
    window = loaded("Main.qml", model, main_context())
    layer = LayerView(
        Content.FULL, False, True, "owner_override", False, None, "connected", None,
        override_until=now[0].timestamp() + 754,
    )
    model.apply(UiFrame(1, 0.0, layer, ConnView("connected", False, None)))
    bar = window.find("overrideLoader").property("item")
    assert window.find("overrideText", bar).property("text") == "Owner override, 12:34 left"
    now[0] += timedelta(seconds=10)
    model.refresh_clock()
    assert window.find("overrideText", bar).property("text") == "Owner override, 12:24 left"
    assert override_text(3725.0, 0.0) == "Owner override, 1:02:05 left"
    assert override_text(5.0, 9.0) == override_text(None, 0.0) == "Owner override"
    assert window.messages == []


@pytest.mark.parametrize(("conn", "stale", "console", "last_fresh", "note"), [
    ("connected", False, "away_locked", 3370.0, ""),
    ("connected", False, "unknown", 3370.0, "Console state unknown"),
    ("connected", False, "unavailable", 3370.0, "Console state unknown"),
    ("connected", True, "away_locked", None, "Home Assistant: connected"),
    ("connecting", True, "unknown", None, "Home Assistant: connecting"),
    ("reconnecting", True, "away_locked", 1000.0, "Home Assistant: reconnecting since 14:02"),
])
def test_the_locked_screen_says_when_home_assistant_is_out_of_reach(
    loaded: Any, conn: str, stale: bool, console: str, last_fresh: float | None, note: str
) -> None:
    from hapanel.ui.layer_model import LayerModel

    model = LayerModel(lambda: datetime(2026, 12, 14, 14, 41, 30), monotonic=lambda: 3370.0)
    window = loaded("Main.qml", model)
    layer = LayerView(
        Content.LOCKED, False, False, console, False, "unknown", conn, last_fresh
    )
    model.apply(UiFrame(1, 0.0, layer, ConnView(conn, stale, last_fresh)))
    assert _text(window, "lockedLoader", "lockedNote") == note
    assert _text(window, "lockedLoader", "unlockLine") == "Unlock at the alarm keypad."
    assert window.messages == []


@pytest.mark.parametrize(("days", "failed", "lines"), [
    (None, False, []),
    (21, False, ["Home Assistant token expires in 21 days"]),
    (1, True, ["Home Assistant token expires in 1 day",
               "Dashboard not loaded, this layout may be old"]),
    (0, False, ["Home Assistant token expires today"]),
    (-1, False, ["Home Assistant token has expired"]),
])
def test_the_main_view_shows_its_notices_on_a_ground(
    loaded: Any, days: int | None, failed: bool, lines: list[str]
) -> None:
    from hapanel.ui.layer_model import LayerModel

    model = LayerModel()
    window = loaded("Main.qml", model, main_context())
    layer = LayerView(
        Content.FULL, False, False, "normal", False, None, "connected", None,
        token_days=days, import_failed=failed,
    )
    model.apply(UiFrame(1, 0.0, layer, ConnView("connected", False, None)))
    view = window.find("mainLoader").property("item")
    assert model.property("notices") == lines
    box = window.find("statusBox", view)
    assert bool(box.property("visible")) is bool(lines)
    # One line is 14 px text; the ground grows with each (4 px above and below).
    assert box.property("height") >= 8 + 14 * len(lines)
    assert window.messages == []
