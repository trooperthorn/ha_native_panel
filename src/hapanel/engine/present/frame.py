"""UiFrame, the layer and connection views, the UiSink protocol and the frame throttle.

The engine's only call into the GUI is `UiSink.on_frame(frame)` with a frozen frame (GUI-DESIGN.md
1.3, 1.4). `LayerView` carries fixed words only: the console text is normalised to a known value
or "unknown", so no free Home Assistant text reaches the GUI through it. A frame with a `tree`
also carries every `CardView` in `views`. A tree is sent on a new model hash or on a resync
(entering FULL, or after a sink or presenter error). A tree frame carries every view and may also
carry `cards` deltas newer than those views, so a receiver applies the views first and then the
cards. A frame without a tree carries `cards`, the `CardDelta`s of the changed fields only. A
frame with a `tree` also carries the `ThemeTokens` in `theme`, which the GUI applies once.
`subtrees` (M3.5 part 2, additive, D42) are the structural updates below an auto-entities
container: a receiver applies the tree and views first, then each subtree in order (remove its
`removed` paths, add its views with their parents), then `cards`. A frame never has a new tree for
a membership change.
`stills` (M3.7) are the `StillDelta`s of the frame: a camera still for a slot the presenter
numbered, with its generation. A receiver applies the views and `cards` first, then the stills.
`StillDelta.data` is None for an age update of a still the receiver already holds. The bytes
are never shown by `repr`.

`FrameThrottle` emits at most one frame per 16 ms on an injected clock and drops a frame that
would change nothing. A tree or deltas offered while a frame is held are kept: deltas merge by
path (a later value of a field wins) and a newer tree replaces the older tree, deltas and subtrees.
Subtrees offered while a frame is held are appended in order, and a held delta for a path a newer
subtree removed or added again is dropped (`views.merge_structure`). Stills offered while a frame
is held merge by slot (the latest value of a slot wins), ride only a FULL frame and are dropped
for any other layer, as cards are.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from hapanel.engine.ha.store import EntityStore
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.layer import Content, LayerResult
from hapanel.engine.present.views import (
    CardDelta,
    CardTree,
    CardView,
    SubtreeUpdate,
    merge_structure,
)
from hapanel.engine.theme import ThemeTokens

CONSOLE_STATE_ENTITY = "input_select.console_state"
THREAT_TEST_ENTITY = "input_boolean.console_threat_test"

OVERRIDE_TIMER_ENTITY = "timer.console_override"

CONSOLE_UNKNOWN = "unknown"
CONSOLE_TEXTS = frozenset(
    {"normal", "owner_override", "away_locked", "threat_locked", "unavailable", CONSOLE_UNKNOWN}
)
_LOCKED_KINDS = {"away_locked": "away", "threat_locked": "threat"}

FRAME_INTERVAL = 0.016


@dataclass(frozen=True, slots=True)
class LayerView:
    content: Content
    reconnecting: bool
    override_banner: bool
    console_text: str  # one of CONSOLE_TEXTS, never free text
    threat_test: bool
    locked_kind: str | None  # "away", "threat" or "unknown" while LOCKED, else None
    conn_state: str  # ConnState.value, for the LIMITED screen's "connecting" text
    last_fresh: float | None  # engine monotonic time of the last fresh data
    override_until: float | None = None  # epoch seconds of the end of a running owner override
    token_days: int | None = None  # days until the token expires, once that is near
    import_failed: bool = False  # the dashboard on screen is an older one


@dataclass(frozen=True, slots=True)
class ConnView:
    state: str  # ConnState.value
    stale: bool
    last_fresh: float | None  # engine monotonic time of the last fresh data


@dataclass(frozen=True, slots=True)
class StillDelta:
    """One camera still for the GUI: `slot` is the presenter's integer, never an entity id."""

    slot: int
    generation: int
    data: bytes | None = field(repr=False)  # validated bytes, or None for an age update
    age: float  # seconds since the still was fetched
    upload: bool = False  # an uploaded image, which may be a PNG; a camera's is always a JPEG


@dataclass(frozen=True, slots=True)
class UiFrame:
    seq: int
    received_at: float  # engine monotonic time of the oldest change in the frame
    layer: LayerView
    conn: ConnView
    model_hash: str | None = None
    tree: CardTree | None = None  # on a new model hash or a resync; views first, then cards
    cards: tuple[CardDelta, ...] = ()
    stills: tuple[StillDelta, ...] = ()  # after `cards`; at most one per slot
    views: tuple[CardView, ...] = ()  # every CardView in full, with `tree`
    theme: ThemeTokens | None = None  # the tokens, with `tree`; None when unchanged
    subtrees: tuple[SubtreeUpdate, ...] = ()  # after the views, before `cards`; see the docstring


class UiSink(Protocol):
    def on_frame(self, frame: UiFrame) -> None: ...


def normalise_console_text(value: str | None) -> str:
    """Return a known console text, or "unknown" for anything else."""
    return value if value in CONSOLE_TEXTS else CONSOLE_UNKNOWN


def override_end(store: EntityStore) -> float | None:
    """When the owner override ends (epoch seconds), from the timer's `finishes_at`; None when
    the timer does not run or gives no usable time."""
    timer = store.get(OVERRIDE_TIMER_ENTITY)
    raw = timer.attributes.get("finishes_at") if timer is not None else None
    if timer is None or timer.state != "active" or not isinstance(raw, str):
        return None
    try:
        end = datetime.fromisoformat(raw)
        return end.timestamp() if end.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def layer_view(
    result: LayerResult, conn: ConnState, store: EntityStore, last_fresh: float | None,
    token_days: int | None = None, import_failed: bool = False,
) -> LayerView:
    """Build the layer view from fixed words, numbers and flags only."""
    entity = store.get(CONSOLE_STATE_ENTITY)
    text = normalise_console_text(entity.state if entity is not None else None)
    threat = store.get(THREAT_TEST_ENTITY)
    locked_kind = _LOCKED_KINDS.get(text, "unknown") if result.content is Content.LOCKED else None
    return LayerView(
        content=result.content,
        reconnecting=result.reconnecting,
        override_banner=result.override_banner,
        console_text=text,
        threat_test=threat is not None and threat.state == "on",
        locked_kind=locked_kind,
        conn_state=conn.value,
        last_fresh=last_fresh,
        override_until=override_end(store) if text == "owner_override" else None,
        token_days=token_days,
        import_failed=import_failed,
    )


def conn_view(conn: ConnState, stale: bool, last_fresh: float | None) -> ConnView:
    return ConnView(conn.value, stale, last_fresh)


class FrameThrottle:
    """At most one frame per `interval` seconds; a frame equal to the last one is dropped.

    `offer` records the newest content and emits it when due. `poll` emits a held frame once the
    interval has passed. `received_at` is the time of the oldest change not yet emitted.
    """

    def __init__(
        self,
        sink: UiSink,
        clock: Callable[[], float],
        interval: float = FRAME_INTERVAL,
    ) -> None:
        self._sink = sink
        self._clock = clock
        self._interval = interval
        self._seq = 0
        self._last_emit: float | None = None
        self._last: tuple[LayerView, ConnView, str | None] | None = None
        self._pending: tuple[LayerView, ConnView, str | None] | None = None
        self._pending_since = 0.0
        self._tree: CardTree | None = None
        self._views: tuple[CardView, ...] = ()
        self._cards: tuple[CardDelta, ...] = ()
        self._subtrees: tuple[SubtreeUpdate, ...] = ()
        self._theme: ThemeTokens | None = None
        self._stills: dict[int, StillDelta] = {}

    @property
    def has_pending(self) -> bool:
        """True while a frame is held until the interval has passed."""
        return self._pending is not None

    def offer(
        self,
        layer: LayerView,
        conn: ConnView,
        model_hash: str | None = None,
        tree: CardTree | None = None,
        views: tuple[CardView, ...] = (),
        cards: tuple[CardDelta, ...] = (),
        theme: ThemeTokens | None = None,
        subtrees: tuple[SubtreeUpdate, ...] = (),
        stills: tuple[StillDelta, ...] = (),
    ) -> bool:
        """Record the newest content; return True if a frame was emitted.

        Cards only ride a FULL frame: offered while the layer is not FULL they are dropped, and
        so is anything held for a frame that will now resolve to another layer.
        """
        content = (layer, conn, model_hash)
        if layer.content is not Content.FULL:
            self._tree, self._views, self._cards, self._theme = None, (), (), None
            self._subtrees = ()
            self._stills = {}
        elif tree is not None:
            self._tree, self._views, self._cards, self._theme = tree, views, cards, theme
            self._subtrees = subtrees
            self._stills = {}  # a new tree renumbers slots: held stills belong to the old one
        elif cards or subtrees:
            self._cards, self._subtrees = merge_structure(
                self._cards, self._subtrees, cards, subtrees
            )
        if layer.content is Content.FULL:
            for still in stills:
                self._stills[still.slot] = still
        if (
            content == self._last
            and self._tree is None
            and not self._cards
            and not self._subtrees
            and not self._stills
        ):
            self._pending = None
            return False
        if self._pending is None:
            self._pending_since = self._clock()
        self._pending = content
        return self.poll()

    def poll(self) -> bool:
        """Emit the held frame if the interval has passed; return True if one went out."""
        if self._pending is None:
            return False
        now = self._clock()
        if self._last_emit is not None and now - self._last_emit < self._interval:
            return False
        layer, conn, model_hash = self._pending
        self._seq += 1
        frame = UiFrame(
            self._seq, self._pending_since, layer, conn, model_hash,
            self._tree, self._cards, tuple(self._stills[slot] for slot in sorted(self._stills)),
            self._views, self._theme, self._subtrees,
        )
        self._last = self._pending
        self._pending = None
        self._tree, self._views, self._cards, self._theme = None, (), (), None
        self._subtrees = ()
        self._stills = {}
        self._last_emit = now
        try:
            self._sink.on_frame(frame)
        except BaseException:
            self._last = None  # not delivered: an identical offer must be emitted again
            raise
        return True
