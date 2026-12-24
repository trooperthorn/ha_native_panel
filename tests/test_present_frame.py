"""UiFrame, the layer and connection views and the frame throttle (GUI-DESIGN.md 1.4, E3, E10)."""

import dataclasses

import pytest

from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.layer import Content, LayerResult
from hapanel.engine.present.frame import (
    CONSOLE_STATE_ENTITY,
    FRAME_INTERVAL,
    THREAT_TEST_ENTITY,
    ConnView,
    FrameThrottle,
    LayerView,
    UiFrame,
    UiSink,
    conn_view,
    layer_view,
)
from hapanel.engine.present.views import (
    NO_RECT,
    CardDelta,
    CardTree,
    CardView,
    PlaceholderView,
    SubtreeUpdate,
    ViewStyle,
    merge_structure,
)
from hapanel.engine.theme import ThemeTokens


def make_store(console: str | None = None, threat: str | None = None) -> EntityStore:
    store = EntityStore()
    added: dict[str, object] = {}
    if console is not None:
        added[CONSOLE_STATE_ENTITY] = {"s": console, "a": {}, "c": "c1", "lc": 1.0}
    if threat is not None:
        added[THREAT_TEST_ENTITY] = {"s": threat, "a": {}, "c": "c2", "lc": 1.0}
    store.apply({"a": added})
    return store


@pytest.mark.parametrize("content", list(Content))
@pytest.mark.parametrize("reconnecting", [False, True])
@pytest.mark.parametrize("banner", [False, True])
@pytest.mark.parametrize("threat", ["on", "off", None])
def test_layer_view_table(
    content: Content, reconnecting: bool, banner: bool, threat: str | None
) -> None:
    result = LayerResult(content, reconnecting=reconnecting, override_banner=banner)
    view = layer_view(result, ConnState.CONNECTED, make_store("normal", threat), 5.0)
    assert view.content is content
    assert view.reconnecting is reconnecting
    assert view.override_banner is banner
    assert view.threat_test is (threat == "on")
    assert view.console_text == "normal"
    assert view.conn_state == "connected"
    assert view.last_fresh == 5.0
    assert (view.locked_kind is not None) is (content is Content.LOCKED)


@pytest.mark.parametrize(
    ("console", "text", "kind"),
    [
        ("away_locked", "away_locked", "away"),
        ("threat_locked", "threat_locked", "threat"),
        ("unknown", "unknown", "unknown"),
        ("unavailable", "unavailable", "unknown"),
        ("owner_override", "owner_override", "unknown"),
        (None, "unknown", "unknown"),
    ],
)
def test_locked_kind_and_console_text(console: str | None, text: str, kind: str) -> None:
    view = layer_view(LayerResult(Content.LOCKED), ConnState.CONNECTED, make_store(console), None)
    assert (view.console_text, view.locked_kind) == (text, kind)


@pytest.mark.parametrize("raw", ["<b>hi</b>", "NORMAL", "", "normal ", "x" * 500])
def test_unexpected_console_state_is_unknown(raw: str) -> None:
    view = layer_view(LayerResult(Content.LIMITED), ConnState.CONNECTING, make_store(raw), None)
    assert view.console_text == "unknown"
    assert raw not in repr(view) or raw == ""


def test_threat_test_off_when_entity_missing() -> None:
    view = layer_view(LayerResult(Content.FULL), ConnState.CONNECTED, make_store("normal"), 1.0)
    assert view.threat_test is False


def test_conn_view_carries_state_name() -> None:
    assert conn_view(ConnState.RECONNECTING, True, 3.5) == ConnView("reconnecting", True, 3.5)


def lv(content: Content = Content.FULL) -> LayerView:
    return layer_view(LayerResult(content), ConnState.CONNECTED, make_store("normal"), 1.0)


def test_frame_types_frozen_and_hashable() -> None:
    frame = UiFrame(1, 0.5, lv(), ConnView("connected", False, 1.0))
    assert frame.tree is None
    assert frame.cards == ()
    assert frame.stills == ()
    assert isinstance(hash(frame), int)
    assert hash(frame.layer) == hash(lv())
    for obj, attr in ((frame, "seq"), (frame.layer, "content"), (frame.conn, "stale")):
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(obj, attr, None)


class Recorder:
    def __init__(self) -> None:
        self.frames: list[UiFrame] = []

    def on_frame(self, frame: UiFrame) -> None:
        self.frames.append(frame)


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_recorder_is_a_sink() -> None:
    sink: UiSink = Recorder()
    assert sink is not None


def test_throttle_one_frame_per_16_ms() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    assert throttle.offer(lv(Content.FULL), conn) is True
    clock.now += 0.005
    assert throttle.offer(lv(Content.LIMITED), conn) is False
    clock.now += 0.005
    assert throttle.offer(lv(Content.LOCKED), conn) is False
    assert len(sink.frames) == 1
    assert throttle.poll() is False
    clock.now += 0.0061  # just over 16 ms since the first emit
    assert throttle.poll() is True
    assert [f.layer.content for f in sink.frames] == [Content.FULL, Content.LOCKED]
    assert [f.seq for f in sink.frames] == [1, 2]
    assert sink.frames[1].received_at == pytest.approx(100.005)
    assert throttle.poll() is False


def test_throttle_drops_identical_frame() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    assert throttle.offer(lv(), conn) is True
    clock.now += 1.0
    assert throttle.offer(lv(), conn) is False
    assert len(sink.frames) == 1


def test_throttle_drops_pending_that_reverts_to_last() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    throttle.offer(lv(Content.FULL), conn)
    clock.now += 0.001
    throttle.offer(lv(Content.LIMITED), conn)
    throttle.offer(lv(Content.FULL), conn)
    clock.now += 1.0
    assert throttle.poll() is False
    assert len(sink.frames) == 1


def test_throttle_model_hash_change_is_a_frame() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    throttle.offer(lv(), conn, "a")
    clock.now += 0.0161
    assert throttle.offer(lv(), conn, "b") is True
    assert [f.model_hash for f in sink.frames] == ["a", "b"]


def test_throttle_merges_held_deltas_by_path() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    assert throttle.offer(lv(), conn, "a") is True
    clock.now += 0.001
    assert throttle.offer(lv(), conn, "a", cards=(CardDelta("p", (("x", 1), ("y", 1))),)) is False
    clock.now += 0.001
    other = (CardDelta("q", (("x", 2),)), CardDelta("p", (("x", 3),)))
    assert throttle.offer(lv(), conn, "a", cards=other) is False
    assert throttle.has_pending
    clock.now += 0.02
    assert throttle.poll() is True
    assert sink.frames[1].cards == (
        CardDelta("p", (("x", 3), ("y", 1))),
        CardDelta("q", (("x", 2),)),
    )
    assert sink.frames[1].tree is None


def test_throttle_keeps_a_held_tree_through_a_layer_only_offer_and_a_newer_tree_wins() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    throttle.offer(lv(), conn, "a")
    clock.now += 0.001
    first = CardTree(("p",), ("tile",), ("s",))
    throttle.offer(lv(), conn, "a", first, (), ())
    throttle.offer(lv(), conn, "a")  # the same layer again must not drop the held tree
    assert throttle.has_pending
    second = CardTree(("p", "q"), ("tile", "tile"), ("s", "s"))
    throttle.offer(lv(), conn, "a", second, (), (CardDelta("p", (("x", 1),)),))
    clock.now += 0.02
    assert throttle.poll() is True
    frame = sink.frames[1]
    assert frame.tree == second
    assert frame.cards == (CardDelta("p", (("x", 1),)),)
    clock.now += 0.02
    assert throttle.offer(lv(), conn, "a") is False  # nothing is carried into the next frame
    assert len(sink.frames) == 2


def test_throttle_carries_the_theme_with_the_tree_only() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    tree = CardTree(("p",), ("tile",), ("s",))
    tokens = ThemeTokens(primary_color="#112233")
    assert throttle.offer(lv(), conn, "a", tree, (), (), tokens) is True
    clock.now += 0.02
    assert throttle.offer(lv(), conn, "a", cards=(CardDelta("p", (("x", 1),)),)) is True
    clock.now += 0.02
    assert throttle.offer(lv(Content.LIMITED), conn, "a", tree, (), (), tokens) is True
    clock.now += 0.02
    assert throttle.offer(lv(), conn, "a", tree, (), (), tokens) is True
    assert [f.theme for f in sink.frames] == [tokens, None, None, tokens]


def test_sink_error_frame_is_resent() -> None:
    class Flaky(Recorder):
        def __init__(self) -> None:
            super().__init__()
            self.failed = False

        def on_frame(self, frame: UiFrame) -> None:
            if not self.failed:
                self.failed = True
                raise RuntimeError("sink down")
            super().on_frame(frame)

    sink, clock = Flaky(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    with pytest.raises(RuntimeError):
        throttle.offer(lv(Content.LOCKED), conn)
    clock.now += FRAME_INTERVAL + 0.001
    assert throttle.offer(lv(Content.LOCKED), conn) is True
    assert [f.layer.content for f in sink.frames] == [Content.LOCKED]


def test_tree_frame_carries_later_deltas() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    throttle.offer(lv(), conn, "a")
    clock.now += 0.001
    tree = CardTree(("p",), ("tile",), ("s",))
    style = ViewStyle("#000000", "#ffffff", "#fefefe", "#bcbcbc")
    view = CardView("p", "tile", NO_RECT, True, False, style)
    throttle.offer(lv(), conn, "a", tree, (view,), ())
    clock.now += 0.001
    throttle.offer(lv(), conn, "a", cards=(CardDelta("p", (("x", 1), ("y", 1))),))
    throttle.offer(lv(), conn, "a", cards=(CardDelta("p", (("x", 2),)),))
    clock.now += 0.02
    assert throttle.poll() is True
    frame = sink.frames[1]
    assert frame.tree == tree
    assert frame.views == (view,)
    assert frame.cards == (CardDelta("p", (("x", 2), ("y", 1))),)


# --- subtree updates (M3.5 part 2, D42) -----------------------------------------------------------


def _sub(root: str, removed: tuple[str, ...] = (), added: tuple[str, ...] = ()) -> SubtreeUpdate:
    views = tuple(
        PlaceholderView(
            p, "placeholder", NO_RECT, True, False, ViewStyle("a", "b", "c", "d"), "x", "y"
        )
        for p in added
    )
    tree = CardTree(added, ("placeholder",) * len(added), (root,) * len(added))
    return SubtreeUpdate(root, removed, tree, views)


def test_a_frame_carries_subtrees_and_defaults_to_none() -> None:
    assert UiFrame(1, 0.5, lv(), ConnView("connected", False, 1.0)).subtrees == ()
    sub = _sub("r", (), ("a",))
    frame = UiFrame(1, 0.5, lv(), ConnView("connected", False, 1.0), subtrees=(sub,))
    assert isinstance(hash(frame), int)


def test_throttle_sends_subtrees_in_order_and_drops_held_deltas_they_replace() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    assert throttle.offer(lv(), conn, "a") is True
    clock.now += 0.001
    held = (
        CardDelta("r.a", (("x", 1),)), CardDelta("r.b", (("x", 1),)), CardDelta("r", (("y", 1),))
    )
    assert throttle.offer(lv(), conn, "a", cards=held) is False
    first, second = _sub("r", ("r.a",), ("r.c",)), _sub("r", ("r.c",), ("r.d",))
    assert throttle.offer(lv(), conn, "a", subtrees=(first,)) is False
    newer = (CardDelta("r.d", (("x", 2),)),)
    assert throttle.offer(lv(), conn, "a", cards=newer, subtrees=(second,)) is False
    clock.now += 0.02
    assert throttle.poll() is True
    frame = sink.frames[1]
    assert frame.tree is None and frame.views == ()
    assert frame.subtrees == (first, second)
    # r.a was removed and r.c, r.d were added by newer subtrees: their held deltas are gone.
    assert frame.cards == (
        CardDelta("r.b", (("x", 1),)),
        CardDelta("r", (("y", 1),)),
        CardDelta("r.d", (("x", 2),)),
    )
    clock.now += 0.02
    assert throttle.offer(lv(), conn, "a") is False  # nothing is carried into the next frame
    assert len(sink.frames) == 2


def test_a_held_tree_keeps_the_subtrees_offered_after_it_and_a_newer_tree_drops_them() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    throttle.offer(lv(), conn, "a")
    clock.now += 0.001
    tree = CardTree(("r", "r.a"), ("container", "tile"), ("s", "r"))
    throttle.offer(lv(), conn, "a", tree, (), ())
    sub = _sub("r", ("r.a",), ("r.b",))
    throttle.offer(lv(), conn, "a", subtrees=(sub,))
    clock.now += 0.02
    assert throttle.poll() is True
    assert sink.frames[1].tree == tree and sink.frames[1].subtrees == (sub,)
    clock.now += 0.001
    throttle.offer(lv(), conn, "a", subtrees=(sub,))  # held: inside the frame interval
    assert throttle.has_pending
    throttle.offer(lv(), conn, "a", tree, (), ())  # a newer tree replaces the held subtrees
    clock.now += 0.02
    assert throttle.poll() is True
    assert sink.frames[2].subtrees == ()


def test_a_subtree_offered_while_not_full_is_dropped() -> None:
    sink, clock = Recorder(), Clock()
    throttle = FrameThrottle(sink, clock)
    conn = ConnView("connected", False, 1.0)
    throttle.offer(lv(Content.LIMITED), conn, "a", subtrees=(_sub("r", ("r.a",)),))
    assert sink.frames[0].subtrees == ()


def test_merge_structure_keeps_older_deltas_of_untouched_paths_first() -> None:
    old = (CardDelta("p", (("x", 1),)), CardDelta("q", (("x", 1),)))
    sub = _sub("r", ("q",), ())
    deltas, subtrees = merge_structure(old, (), (CardDelta("p", (("y", 2),)),), (sub,))
    assert deltas == (CardDelta("p", (("x", 1), ("y", 2))),)
    assert subtrees == (sub,)


@pytest.mark.parametrize(("state", "finishes", "end"), [
    ("active", "2026-12-20T12:00:00+00:00", 1797768000.0),
    ("active", "2026-12-20T06:00:00-06:00", 1797768000.0),
    ("active", "2026-12-20T12:00:00", None),  # no zone
    ("active", "soon", None), ("active", 5, None), ("active", None, None),
    ("idle", "2026-12-20T12:00:00+00:00", None), ("paused", None, None),
])
def test_the_owner_override_ends_when_its_timer_does(
    state: str, finishes: object, end: float | None
) -> None:
    store = make_store("owner_override")
    store._set(EntityState("timer.console_override", state, {"finishes_at": finishes}))
    full = LayerResult(Content.FULL)
    assert layer_view(full, ConnState.CONNECTED, store, None).override_until == end
    store._set(EntityState("input_select.console_state", "normal", {}))
    assert layer_view(full, ConnState.CONNECTED, store, None).override_until is None
