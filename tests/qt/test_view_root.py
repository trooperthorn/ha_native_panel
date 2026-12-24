"""CardProxy, ViewRoot, Theme and the bridge routing (GUI-DESIGN.md 3.2, 8, C30)."""

import subprocess
import sys
from pathlib import Path
from typing import Any

from hapanel.engine.config import Config
from hapanel.engine.layer import Content
from hapanel.engine.present.frame import ConnView, LayerView, UiFrame
from hapanel.engine.present.views import (
    CardDelta,
    CardTree,
    MapView,
    PlaceholderView,
    Rect,
    TileView,
    ViewStyle,
)
from hapanel.engine.runtime import PanelRuntime
from hapanel.engine.theme import ThemeTokens
from test_runtime_fake import ManualClock, _scenario, _switches

WAIT_MS = 10000
BETA = "views[0].sections[1].cards[2]"


def _app() -> Any:
    from PySide6.QtGui import QGuiApplication

    return QGuiApplication.instance() or QGuiApplication([])


def _layer(content: Content = Content.FULL) -> LayerView:
    return LayerView(content, False, False, "normal", False, None, "connected", None)


def _tile(path: str = "p0", state: str = "On") -> TileView:
    return TileView(
        path, "tile", Rect(1.0, 2.0, 30.0, 40.0), True, True,
        ViewStyle("#242424", "#ffffff", "#fefefe", "#bcbcbc"),
        "mdi:lightbulb", "", "Lamp", state,
    )  # fmt: skip


def _placeholder(path: str = "p1") -> PlaceholderView:
    return PlaceholderView(
        path, "placeholder", Rect(0.0, 0.0, 5.0, 5.0), True, False,
        ViewStyle("#1a1a1a", "#666666", "#fefefe", "#bcbcbc"),
        "markdown", "not drawn in this build",
    )  # fmt: skip


def _tree_frame(*views: Any, content: Content = Content.FULL, hash_: str = "h1") -> UiFrame:
    tree = CardTree(
        tuple(v.path for v in views), tuple(v.type for v in views), ("s",) * len(views)
    )
    return UiFrame(
        1, 0.0, _layer(content), ConnView("connected", False, None), hash_, tree, (), (), views
    )


def _delta_frame(*deltas: CardDelta, content: Content = Content.FULL) -> UiFrame:
    return UiFrame(
        2, 0.0, _layer(content), ConnView("connected", False, None), "h1", None, deltas
    )


def _drain() -> None:
    from PySide6.QtCore import QCoreApplication, QEvent

    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def test_a_proxy_starts_from_its_view_and_exposes_every_field() -> None:
    from hapanel.ui.proxy import CardProxy

    _app()
    proxy = CardProxy(_tile())
    assert proxy.property("path") == "p0"
    assert proxy.property("cardType") == "tile"
    assert proxy.property("stateText") == "On"
    assert proxy.property("name") == "Lamp"
    assert proxy.property("icon") == "mdi:lightbulb"
    assert proxy.property("iconGlyph") == ""
    assert proxy.property("background") == "#242424"
    assert proxy.property("iconColor") == "#ffffff"
    assert proxy.property("nameColor") == "#fefefe"
    assert proxy.property("stateColor") == "#bcbcbc"
    assert proxy.property("visible") is True
    assert proxy.property("interactive") is True
    assert proxy.property("controls") == []
    rect = proxy.property("rect")
    assert (rect.x(), rect.y(), rect.width(), rect.height()) == (1.0, 2.0, 30.0, 40.0)
    other = CardProxy(_placeholder())
    assert other.property("typeName") == "markdown"
    assert other.property("reason") == "not drawn in this build"
    assert other.property("stateText") == ""


def test_apply_notifies_only_the_changed_fields_once_each() -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.proxy import FIELDS, CardProxy

    _app()
    proxy = CardProxy(_tile())
    spies = {
        names[0]: QSignalSpy(getattr(proxy, names[1])) for names in FIELDS.values()
    }
    fired = proxy.apply((("state_text", "Off"), ("background", "#121212"), ("name", "Lamp")))
    assert fired == ["stateText", "background"]
    counts = {name: spy.count() for name, spy in spies.items()}
    assert counts == {name: int(name in fired) for name in counts}
    assert proxy.property("stateText") == "Off"
    assert proxy.property("background") == "#121212"
    assert proxy.apply((("rect", Rect(1.0, 2.0, 30.0, 40.0)),)) == []
    assert proxy.apply((("rect", Rect(1.0, 2.0, 31.0, 40.0)),)) == ["rect"]
    assert proxy.property("rect").width() == 31.0
    assert proxy.apply((("no_such_field", 1),)) == []


def test_view_root_builds_proxies_and_applies_deltas() -> None:
    from hapanel.ui.view_root import ViewRoot

    _app()
    root = ViewRoot()
    root.apply(_tree_frame(_tile("p0"), _placeholder("p1")))
    assert root.model_hash == "h1"
    assert list(root.proxies) == ["p0", "p1"]
    assert root.property("paths") == ["p0", "p1"]
    assert root.proxy("p0").property("stateText") == "On"
    assert root.parentOf("p1") == "s"
    root.apply(
        _delta_frame(CardDelta("p0", (("state_text", "Off"),)), CardDelta("zz", (("x", 1),)))
    )
    assert root.proxy("p0").property("stateText") == "Off"
    assert root.proxy("zz") is None


def test_a_tree_frame_also_applies_the_deltas_it_carries() -> None:
    from hapanel.ui.view_root import ViewRoot

    _app()
    root = ViewRoot()
    base = _tree_frame(_tile("p0"), _tile("p2"))
    deltas = (CardDelta("p0", (("state_text", "Off"),)),)
    frame = UiFrame(3, 0.0, base.layer, base.conn, "h2", base.tree, deltas, (), base.views)
    root.apply(frame)
    assert root.proxy("p0").property("stateText") == "Off"
    assert root.proxy("p2").property("stateText") == "On"


def test_a_tree_path_without_a_view_makes_no_proxy_and_logs(caplog: Any) -> None:
    from hapanel.ui.view_root import ViewRoot

    _app()
    root = ViewRoot()
    full = _tree_frame(_tile("p0"), _tile("p2"))
    frame = UiFrame(
        1, 0.0, full.layer, full.conn, "h1", full.tree, (), (), (_tile("p0"),)
    )  # fmt: skip
    with caplog.at_level("WARNING", logger="hapanel.ui.view_root"):
        root.apply(frame)
    assert list(root.proxies) == ["p0"]
    assert "p2" in caplog.text


def test_a_new_tree_destroys_and_recreates_the_proxies() -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.view_root import ViewRoot

    _app()
    root = ViewRoot()
    root.apply(_tree_frame(_tile("p0")))
    first = root.proxy("p0")
    gone = QSignalSpy(first.destroyed)
    rebuilt = QSignalSpy(root.rebuilt)
    root.apply(_tree_frame(_tile("p0"), _tile("p2"), hash_="h2"))
    _drain()
    assert gone.count() == 1
    assert rebuilt.count() == 1
    assert root.model_hash == "h2"
    assert list(root.proxies) == ["p0", "p2"]
    assert root.proxy("p0") is not first


def test_a_frame_that_leaves_full_destroys_every_proxy() -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.view_root import ViewRoot

    _app()
    root = ViewRoot()
    root.apply(_tree_frame(_tile("p0"), _placeholder("p1")))
    gone = [QSignalSpy(p.destroyed) for p in root.proxies.values()]
    cleared = QSignalSpy(root.cleared)
    root.apply(UiFrame(3, 0.0, _layer(Content.LOCKED), ConnView("connected", False, None)))
    _drain()
    assert [spy.count() for spy in gone] == [1, 1]
    assert cleared.count() == 1
    assert root.proxies == {}
    assert root.model_hash is None
    # Already empty: another non-FULL frame clears nothing and says nothing.
    root.apply(UiFrame(4, 0.0, _layer(Content.LIMITED), ConnView("connected", False, None)))
    assert cleared.count() == 1
    # Back in FULL, the tree builds new proxies.
    root.apply(_tree_frame(_tile("p0")))
    assert list(root.proxies) == ["p0"]


def test_the_theme_changes_once_per_theme_frame() -> None:
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.theme import Theme

    _app()
    theme = Theme()
    spy = QSignalSpy(theme.changed)
    assert theme.property("primaryColor") == "#1a80e6"
    assert theme.property("gap") == 2.0
    new = ThemeTokens(primary_color="#112233", card_on="#445566")
    theme.apply(new)
    assert spy.count() == 1
    assert theme.property("primaryColor") == "#112233"
    assert theme.property("cardOn") == "#445566"
    theme.apply(new)  # the same tokens again: nothing changed
    assert spy.count() == 1
    theme.apply(ThemeTokens())
    assert spy.count() == 2
    theme.apply("not tokens")
    assert spy.count() == 2


def test_the_bridge_routes_layer_theme_tree_and_cards() -> None:
    from PySide6.QtCore import QEventLoop, Qt, QTimer
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.theme import Theme
    from hapanel.ui.view_root import ViewRoot

    _app()
    bridge = UiBridge()
    layer_model, theme, root = LayerModel(), Theme(), ViewRoot()
    bridge.route(layer_model, theme, root)
    theme_spy = QSignalSpy(theme.changed)
    loop = QEventLoop()
    seen: list[int] = []
    bridge.frame.connect(
        lambda f: (seen.append(f.seq), len(seen) == 2 and loop.quit()),
        Qt.ConnectionType.QueuedConnection,
    )
    sink = BridgeSink(bridge)
    first = _tree_frame(_tile("p0"))
    first = UiFrame(
        1, 0.0, first.layer, first.conn, "h1", first.tree, (), (), first.views,
        ThemeTokens(primary_color="#abcdef"),
    )  # fmt: skip
    sink.on_frame(first)
    sink.on_frame(_delta_frame(CardDelta("p0", (("state_text", "Off"),))))
    QTimer.singleShot(WAIT_MS, loop.quit)
    loop.exec()
    assert seen == [1, 2]
    assert layer_model.property("screen") == "main"
    assert theme.property("primaryColor") == "#abcdef"
    assert theme_spy.count() == 1
    assert root.proxy("p0").property("stateText") == "Off"


def _wait(loop: Any) -> None:
    from PySide6.QtCore import QTimer

    QTimer.singleShot(WAIT_MS, loop.quit)
    loop.exec()


def test_one_entity_change_notifies_exactly_one_property_set(tmp_path: Path) -> None:
    """GUI-DESIGN 3.2: a spy on every CardProxy notify signal sees only the expected pairs."""
    from PySide6.QtCore import QEventLoop, Qt
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.proxy import FIELDS
    from hapanel.ui.theme import Theme
    from hapanel.ui.view_root import ViewRoot

    _app()
    event = {"c": {"light.fx_beta": {"+": {"s": "off", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": event}])
    bridge = UiBridge()
    layer_model, theme, root = LayerModel(), Theme(), ViewRoot()
    bridge.route(layer_model, theme, root)
    loop = QEventLoop()
    spies: list[tuple[str, str, Any]] = []
    state = {"deltas": 0, "armed": False}

    def on_frame(frame: UiFrame) -> None:
        # Queued after the bridge's own routing, so the proxies exist and hold this frame.
        if frame.tree is not None and not state["armed"]:
            state["armed"] = True
            for path, proxy in root.proxies.items():
                for names in FIELDS.values():
                    spies.append((path, names[0], QSignalSpy(getattr(proxy, names[1]))))
        if frame.cards:
            state["deltas"] += 1
            loop.quit()

    bridge.frame.connect(on_frame, Qt.ConnectionType.QueuedConnection)
    clock = ManualClock()
    runtime = PanelRuntime(
        Config(), _switches(scenario), tmp_path / "state", BridgeSink(bridge), clock,
        sleep=clock.sleep,
    )  # fmt: skip
    try:
        runtime.start()
        _wait(loop)
    finally:
        runtime.stop()
    assert state["deltas"] == 1
    assert len(root.proxies) == 66  # 50 cards, 15 stack children and the badges row
    fired = sorted((path, name) for path, name, spy in spies if spy.count())
    # The beta light also leaves the "Lights on" list: the list loses a row and is shorter, so
    # the eleven cards after it in its section move up (one `rect` each), and so do the two tiles
    # of the vertical-stack-in-card among them.
    lights = "views[0].sections[4].cards[1].card"
    after_it = [(f"views[0].sections[4].cards[{i}]", "rect") for i in range(2, 13)]
    after_it += [(f"views[0].sections[4].cards[6].cards[{i}]", "rect") for i in range(2)]
    # The three bubble room buttons on light.fx_beta change colour and icon, nothing else (their
    # name, state line and sub-buttons do not read the state).
    rooms = [
        (path, name)
        for path in (
            "views[0].sections[1].cards[9]",
            "views[0].sections[4].cards[10]",
            "views[0].sections[5].cards[4]",
        )
        for name in ("background", "iconColor", "nameColor", "stateColor", "icon")
    ]
    assert fired == sorted(
        [
            # The tile keeps its background: off is the page colour too, as on was.
            (BETA, "stateText"), (BETA, "iconColor"),
            (BETA, "nameColor"), (BETA, "stateColor"), (BETA, "icon"),
            (lights, "rect"), (lights, "items"), *after_it, *rooms,
        ]
    )
    assert all(spy.count() == 1 for _p, _n, spy in spies if spy.count())
    assert root.proxy(BETA).property("stateText") == "Off"


def test_leaving_full_through_the_runtime_destroys_every_proxy(tmp_path: Path) -> None:
    from PySide6.QtCore import QEventLoop, Qt
    from PySide6.QtTest import QSignalSpy

    from hapanel.ui.bridge import BridgeSink, UiBridge
    from hapanel.ui.layer_model import LayerModel
    from hapanel.ui.theme import Theme
    from hapanel.ui.view_root import ViewRoot

    _app()
    event = {"c": {"input_select.console_state": {"+": {"s": "away_locked", "lu": 1796205601.0}}}}
    scenario = _scenario(tmp_path, [{"at": 1.0, "event": event}])
    bridge = UiBridge()
    layer_model, theme, root = LayerModel(), Theme(), ViewRoot()
    bridge.route(layer_model, theme, root)
    loop = QEventLoop()
    gone: list[Any] = []
    held: dict[str, Any] = {}

    def on_frame(frame: UiFrame) -> None:
        if frame.tree is not None and not gone:
            held.update(root.proxies)  # a reference, so the Python wrappers stay alive
            gone.extend(QSignalSpy(p.destroyed) for p in held.values())
        if frame.layer.content is Content.LOCKED:
            loop.quit()

    bridge.frame.connect(on_frame, Qt.ConnectionType.QueuedConnection)
    clock = ManualClock()
    runtime = PanelRuntime(
        Config(), _switches(scenario), tmp_path / "state", BridgeSink(bridge), clock,
        sleep=clock.sleep,
    )  # fmt: skip
    try:
        runtime.start()
        _wait(loop)
    finally:
        runtime.stop()
    _drain()
    assert len(gone) == 66
    assert all(spy.count() == 1 for spy in gone)
    assert root.proxies == {}
    assert layer_model.property("screen") == "locked"


def test_the_theme_context_property_reaches_qml_and_children_still_compile() -> None:
    probe = Path(__file__).parent / "theme_probe.py"
    result = subprocess.run(  # noqa: S603
        [sys.executable, str(probe)], capture_output=True, text=True, timeout=120, check=False
    )
    assert result.returncode == 0, result.stderr
    assert "SEEN #1a80e6" in result.stdout.splitlines(), result.stdout + result.stderr


def test_run_builds_one_view_root_under_the_published_name() -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QGuiApplication

    from hapanel.engine.switches import Switches
    from hapanel.ui import app

    assert app.VIEW_ROOT_NAME == "viewRoot"
    gui = QGuiApplication.instance() or QGuiApplication([])
    scenario = Path(__file__).parent.parent / "fixtures" / "scenarios" / "overview-synthetic"
    switches = Switches(True, True, True, True, None, scenario)
    seen: list[Any] = []
    real = app.ViewRoot

    class Spy(real):  # type: ignore[misc, valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            seen.append(self)

    app.ViewRoot = Spy
    try:
        QTimer.singleShot(0, gui.quit)
        assert app.run(Config(), switches, None) == 0
    finally:
        app.ViewRoot = real
    assert len(seen) == 1


def test_a_subtree_replaces_only_the_proxies_below_its_root() -> None:
    from hapanel.engine.present.views import ContainerView, SubtreeUpdate
    from hapanel.ui.view_root import ViewRoot

    _app()
    root = ViewRoot()
    box = ContainerView(
        "c", "container", Rect(0.0, 0.0, 30.0, 40.0), True, False,
        ViewStyle("transparent", "#ffffff", "#fefefe", "#bcbcbc"),
        ("c.cards[0]", "c.cards[1]"), "",
    )  # fmt: skip
    tree = CardTree(
        ("c", "c.cards[0]", "c.cards[1]", "t"), ("container", "tile", "tile", "tile"),
        ("s", "c", "c", "s"),
    )
    views = (box, _tile("c.cards[0]"), _tile("c.cards[1]"), _tile("t"))
    root.apply(UiFrame(
        1, 0.0, _layer(), ConnView("connected", False, None), "h1", tree, (), (), views
    ))
    assert root.proxy("c.cards[0]").property("parentPath") == "c"
    assert root.proxy("c").property("childPaths") == ["c.cards[0]", "c.cards[1]"]
    kept, other = root.proxy("c.cards[0]"), root.proxy("t")
    seen: list[Any] = []
    root.subtreeChanged.connect(lambda r, g, a: seen.append((r, g, a)))
    swap = SubtreeUpdate(
        "c", ("c.cards[1]",), CardTree(("c.cards[2]",), ("tile",), ("c",)), (_tile("c.cards[2]"),)
    )
    delta = CardDelta("c", (("child_paths", ("c.cards[0]", "c.cards[2]")),))
    root.apply(UiFrame(
        2, 0.0, _layer(), ConnView("connected", False, None), "h1", None, (delta,), (), (),
        None, (swap,),
    ))
    assert list(root.proxies) == ["c", "c.cards[0]", "t", "c.cards[2]"]
    assert root.proxy("c.cards[0]") is kept and root.proxy("t") is other
    assert root.parentOf("c.cards[2]") == "c" and root.parentOf("c.cards[1]") == ""
    assert root.proxy("c").property("childPaths") == ["c.cards[0]", "c.cards[2]"]
    assert seen == [("c", ["c.cards[1]"], ["c.cards[2]"])]
    # A tree frame builds from scratch and does not announce its subtrees.
    root.apply(UiFrame(
        3, 0.0, _layer(), ConnView("connected", False, None), "h2", tree, (), (), views,
        None, (swap,),
    ))
    assert len(seen) == 1
    _drain()


def test_a_decoded_tile_reaches_the_map_card_and_a_map_that_comes_to_its_slot() -> None:
    _app()
    from hapanel.ui.view_root import ViewRoot

    view = MapView(
        "p0", "map", Rect(0.0, 0.0, 300.0, 396.0), True, False,
        ViewStyle("#242424", "#ffffff", "#fefefe", "#bcbcbc"),
        slot=-1, generation=0, has_still=False, pin_x=0.5, pin_y=0.5, pin_radius=0.0,
        state_text="Work", distance_text="", changed_text="", note="Map not available",
    )
    root = ViewRoot()
    root.apply(_tree_frame(view))
    proxy = root.proxies["p0"]
    assert (proxy.pinX, proxy.pinY, proxy.pinRadius) == (0.5, 0.5, 0.0)
    assert (proxy.distanceText, proxy.changedText, proxy.noteText) == ("", "", "Map not available")
    root.set_still_ready(7, 5)
    assert proxy.stillGeneration == 0  # not its slot
    root.apply(_delta_frame(CardDelta("p0", (("slot", 7),))))
    assert proxy.stillGeneration == 5  # decoded before the card came to the slot
    root.set_still_ready(7, 6)
    assert proxy.stillGeneration == 6


def test_a_photo_follows_its_slot_and_comes_back_with_its_tile() -> None:
    _app()
    from dataclasses import replace

    from hapanel.ui.view_root import ViewRoot

    root = ViewRoot()
    first = replace(_tile("p0"), slot=1, has_still=True)
    root.apply(_tree_frame(first))
    root.set_still_ready(1, 4)
    root.set_still_ready(2, 6)
    tile = root.proxies["p0"]
    assert tile.stillGeneration == 4
    root.apply(_delta_frame(CardDelta("p0", (("slot", 3), ("has_still", False)))))
    assert tile.stillGeneration == 0  # another person, whose photo is not here yet
    root.apply(_delta_frame(CardDelta("p0", (("slot", 2), ("has_still", True)))))
    assert tile.stillGeneration == 6  # decoded before the tile came to it
    root.apply(_tree_frame(first))
    assert root.proxies["p0"].stillGeneration == 0  # a tree numbers the slots again
