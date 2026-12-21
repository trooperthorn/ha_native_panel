"""Layer resolver, power state and the persisted last known console state (PLAN.md 9.1, 11).

`resolve_layer` is a pure function. Content is FULL, LIMITED or LOCKED from `console_state`, or
one of the no-data screens (TOKEN_REJECTED, BANNED, ADMIN_REFUSED) from the connection state.
Every doubt fails closed: an unknown, unavailable or missing `console_state` is LOCKED, and so is
a persisted state file that cannot be read (D33).

While the store is stale the resolver acts as if no `console_state` has arrived since the drop.
The caller measures `offline_seconds` from the last fresh data, so a reconnect does not reset it,
and FULL is never entered from LIMITED or LOCKED until a fresh value arrives (fidelity L2).
Before the first fresh value (`boot`), the persisted last known state decides: LOCKED if it was
locked, LIMITED if it was not or if the file is missing (PLAN.md 4.2 step 1, 11.4).

`PowerControl` holds ON or DARK from screen commands, an optional idle timer and touch; the first
touch after DARK only wakes the panel (C33). `LayerStore` persists `{"version", "console_state",
"saved_at"}` atomically.
"""

import enum
import json
import logging
import os
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from hapanel.engine.ha.supervisor import ConnState

log = logging.getLogger(__name__)

DEFAULT_LAYER_PATH = Path("/var/lib/hapanel/layer.json")
LAYER_VERSION = 1

STATE_NORMAL = "normal"
STATE_OWNER_OVERRIDE = "owner_override"
STATE_AWAY_LOCKED = "away_locked"
STATE_THREAT_LOCKED = "threat_locked"
CONSOLE_STATES = frozenset({
    STATE_NORMAL, STATE_OWNER_OVERRIDE, STATE_AWAY_LOCKED, STATE_THREAT_LOCKED,
})
_FULL_STATES = frozenset({STATE_NORMAL, STATE_OWNER_OVERRIDE})
_LOCKED_STATES = frozenset({STATE_AWAY_LOCKED, STATE_THREAT_LOCKED})

JOURNAL_ADMIN_REFUSED = "admin_refused"


class Content(enum.Enum):
    FULL = "full"
    LIMITED = "limited"
    LOCKED = "locked"
    TOKEN_REJECTED = "token_rejected"  # noqa: S105  (a screen name, not a secret)
    BANNED = "banned"
    ADMIN_REFUSED = "admin_refused"


class LayerLoad(enum.Enum):
    """What `LayerStore.load` found."""

    MISSING = "missing"
    LOCKED = "locked"
    NOT_LOCKED = "not_locked"
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class LayerInputs:
    """Inputs of `resolve_layer`.

    `persisted_unreadable` is the OR of three per-file flags: `LayerStore.unreadable`,
    `StartupSequence.model_unreadable` and `ForcedReload.persisted_unreadable`. Each flag clears
    once its own file has been rewritten successfully (D36): layer.json on the next save,
    model.json on the next successful `save_model`, force-reload.json on the next successful
    write. A failed rewrite leaves the flag set. Until every flag has cleared the panel is LOCKED,
    even with a fresh, normal `console_state`.
    """

    console_state: str | None  # latest value in the store; None if absent from the snapshot
    stale: bool  # EntitySession.is_stale
    conn: ConnState
    offline_seconds: float  # time since the last fresh data
    boot: bool  # no fresh console_state has arrived since start
    last_known: LayerLoad  # the persisted layer.json result
    persisted_unreadable: bool = False  # layer.json, model.json or force-reload.json unreadable
    limited_after_seconds: int | None = 600  # None means never


@dataclass(frozen=True, slots=True)
class LayerResult:
    content: Content
    reconnecting: bool = False  # FULL shown on stale data: draw the "reconnecting" marker
    override_banner: bool = False  # owner_override: draw the countdown banner
    journal: str | None = None  # an event the caller writes to the journal


_NO_DATA = {
    ConnState.LATCHED: Content.TOKEN_REJECTED,
    ConnState.BANNED: Content.BANNED,
    ConnState.ADMIN_REFUSED: Content.ADMIN_REFUSED,
}


def resolve_layer(inputs: LayerInputs) -> LayerResult:
    """Return the content layer and markers for these inputs."""
    no_data = _NO_DATA.get(inputs.conn)
    if no_data is not None:
        journal = JOURNAL_ADMIN_REFUSED if no_data is Content.ADMIN_REFUSED else None
        return LayerResult(no_data, journal=journal)
    if inputs.persisted_unreadable:
        return LayerResult(Content.LOCKED)
    if inputs.stale and inputs.boot:
        if inputs.last_known in (LayerLoad.MISSING, LayerLoad.NOT_LOCKED):
            return LayerResult(Content.LIMITED)
        return LayerResult(Content.LOCKED)  # LOCKED and UNREADABLE
    state = inputs.console_state
    if state in _LOCKED_STATES or state not in _FULL_STATES:
        return LayerResult(Content.LOCKED)  # includes unavailable, unknown and missing (D33)
    banner = state == STATE_OWNER_OVERRIDE
    if not inputs.stale:
        return LayerResult(Content.FULL, override_banner=banner)
    limit = inputs.limited_after_seconds
    if limit is not None and inputs.offline_seconds >= limit:
        return LayerResult(Content.LIMITED)
    return LayerResult(Content.FULL, reconnecting=True, override_banner=banner)


class Power(enum.Enum):
    ON = "on"
    DARK = "dark"


class PowerControl:
    """ON or DARK from screen commands, an optional idle timer (default never) and touch."""

    def __init__(
        self,
        idle_after_seconds: float | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._idle_after = idle_after_seconds
        self._clock = clock
        self._power = Power.ON
        self._last_activity = clock()

    @property
    def power(self) -> Power:
        self.tick()
        return self._power

    def tick(self) -> None:
        """Go DARK once the idle timer, if any, has run out."""
        if (
            self._power is Power.ON
            and self._idle_after is not None
            and self._clock() - self._last_activity >= self._idle_after
        ):
            self._power = Power.DARK

    def screen_on(self) -> None:
        self._power = Power.ON
        self._last_activity = self._clock()

    def screen_off(self) -> None:
        self._power = Power.DARK

    def touch(self) -> bool:
        """Record a touch. Returns True when it only woke the panel and must be swallowed (C33)."""
        self.tick()
        wake_only = self._power is Power.DARK
        self._power = Power.ON
        self._last_activity = self._clock()
        return wake_only


class LayerStore:
    """File-backed last known console state."""

    def __init__(self, path: Path = DEFAULT_LAYER_PATH) -> None:
        self._path = path
        self._unreadable = False

    @property
    def unreadable(self) -> bool:
        """True after `load` found layer.json unreadable, until a `save` succeeds (D36)."""
        return self._unreadable

    def __repr__(self) -> str:
        return f"LayerStore(path={str(self._path)!r})"

    def load(self) -> LayerLoad:
        """Never raises. A corrupt file or an unknown version is UNREADABLE (D33).

        Sets `unreadable` to match the result.
        """
        result = self._load()
        self._unreadable = result is LayerLoad.UNREADABLE
        return result

    def _load(self) -> LayerLoad:
        try:
            raw = self._path.read_bytes()
        except FileNotFoundError:
            return LayerLoad.MISSING
        except OSError as exc:
            log.error("layer.json unreadable (%s)", type(exc).__name__)
            return LayerLoad.UNREADABLE
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise TypeError("not an object")
            version = data["version"]
            state = data["console_state"]
            saved_at = data["saved_at"]
            if type(version) is not int or version != LAYER_VERSION:
                raise ValueError("unknown version")
            if not isinstance(state, str) or not isinstance(saved_at, str):
                raise TypeError("wrong field type")
        except (ValueError, KeyError, TypeError, RecursionError) as exc:
            log.error("layer.json corrupt (%s)", type(exc).__name__)
            return LayerLoad.UNREADABLE
        # Fail closed: only the two known unlocked states count as not locked.
        return LayerLoad.NOT_LOCKED if state in _FULL_STATES else LayerLoad.LOCKED

    def save(self, console_state: str, saved_at: datetime) -> None:
        """Write the state atomically: temp file, fsync, `os.replace`, directory fsync.

        Clears `unreadable` once the file is in place; a failed write leaves it set.
        """
        payload = {
            "version": LAYER_VERSION,
            "console_state": console_state,
            "saved_at": saved_at.astimezone(UTC).isoformat(),
        }
        data = (json.dumps(payload, ensure_ascii=True) + "\n").encode("ascii")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=self._path.parent, prefix=".layer-", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        if hasattr(os, "O_DIRECTORY"):
            dfd = os.open(self._path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        self._unreadable = False
