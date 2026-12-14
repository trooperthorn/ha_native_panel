"""Forced dashboard reload guard (PLAN.md 4.9; ha-protocol.md 4.4).

`lovelace/config` with `force` true bypasses HA's mtime cache and fires `lovelace_updated` to every
client, the tablets included (`lovelace/websocket.py:130-146`, `dashboard.py:246-252`; how the
tablets react is UNVERIFIED, U22). So `ForcedReload.request` is for an explicit operator refresh
only (the bridge or the CLI), never for a `lovelace_updated` handler, and nothing calls it in M1.

Rules, checked in this order:

1. While read-only is on (E2) nothing is sent: the shadow must never make the tablets reload.
2. The time of the last forced load is kept in force-reload.json, `{"version": 1, "at": <epoch>}`,
   written atomically, so a restart loop cannot repeat it. A missing file means no earlier forced
   load. A corrupt file or an unknown version refuses the reload (fail closed) and sets
   `persisted_unreadable`, the input the layer resolver reads (D33). The file is also read when
   the guard is built, so the flag is set at startup even while read-only. Unless read-only is
   on, an unreadable file is then rewritten with the current time, which counts as a forced load
   (so the next one waits 60 s), and the flag clears once that write succeeds (D36). Read-only
   writes nothing, so there the flag stays set until a later rewrite.
3. At most one forced load per 60 s. A recorded time more than 60 s in the future is a clock step
   and counts as no earlier load.

The time is recorded before the command is sent, so a crash or a failed send still counts.
"""

import enum
import json
import logging
import math
import os
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger(__name__)

DEFAULT_RELOAD_PATH = Path("/var/lib/hapanel/force-reload.json")
MIN_INTERVAL_SECONDS = 60.0
_VERSION = 1


class _Connection(Protocol):
    async def send_command(self, type_: str, **fields: Any) -> Any: ...


class _SwitchesLike(Protocol):
    @property
    def readonly(self) -> bool: ...


class ReloadOutcome(enum.Enum):
    SENT = "sent"
    READONLY = "readonly"
    RATE_LIMITED = "rate_limited"
    UNREADABLE = "unreadable"


class _Unreadable(Exception):
    pass


class ForcedReload:
    """Sends a forced `lovelace/config` at most once per 60 s, across restarts."""

    def __init__(
        self,
        switches: _SwitchesLike,
        path: Path = DEFAULT_RELOAD_PATH,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._switches = switches
        self._path = path
        self._clock = clock
        self._unreadable = False
        self.check()

    @property
    def persisted_unreadable(self) -> bool:
        """True when force-reload.json was found corrupt or of an unknown version."""
        return self._unreadable

    def check(self) -> bool:
        """Read the state file, set `persisted_unreadable` and send nothing. True if readable."""
        try:
            self._read_last()
        except _Unreadable:
            self._unreadable = True
            self._repair()
            return False
        self._unreadable = False
        return True

    def _repair(self) -> None:
        """Rewrite an unreadable file with the current time (D36). Never while read-only."""
        if self._switches.readonly:
            return
        try:
            self._write(self._clock())
        except OSError as exc:
            log.error("force-reload state rewrite failed (%s)", type(exc).__name__)
            return
        log.warning("force-reload state was unreadable; rewritten with the current time")
        self._unreadable = False

    async def request(self, conn: _Connection) -> tuple[ReloadOutcome, Any]:
        """Send the forced load if allowed. Returns the outcome and the HA result (None if unsent).

        A CommandError from the send propagates; the time is already recorded.
        """
        if self._switches.readonly:
            return ReloadOutcome.READONLY, None
        try:
            last = self._read_last()
        except _Unreadable:
            self._unreadable = True
            self._repair()
            return ReloadOutcome.UNREADABLE, None
        now = self._clock()
        if last is not None:
            if now - last < -MIN_INTERVAL_SECONDS:
                log.warning("force-reload time is in the future; treating as a clock step")
            elif now - last < MIN_INTERVAL_SECONDS:
                return ReloadOutcome.RATE_LIMITED, None
        self._write(now)
        self._unreadable = False  # D36: cleared by a successful rewrite, not by a read
        result = await conn.send_command("lovelace/config", force=True)
        return ReloadOutcome.SENT, result

    def _read_last(self) -> float | None:
        try:
            raw = self._path.read_bytes()
        except FileNotFoundError:
            return None
        except OSError as exc:
            log.error("force-reload state unreadable (%s); refusing", type(exc).__name__)
            raise _Unreadable from exc
        try:
            data = json.loads(raw)
            if not isinstance(data, dict) or data.get("version") != _VERSION:
                raise ValueError("unknown shape or version")
            at = data["at"]
            if isinstance(at, bool) or not isinstance(at, int | float) or not math.isfinite(at):
                raise ValueError("at is not a finite number")
        except (ValueError, KeyError, RecursionError, OverflowError) as exc:
            log.error("force-reload state corrupt (%s); refusing", type(exc).__name__)
            raise _Unreadable from exc
        return float(at)

    def _write(self, at: float) -> None:
        data = (json.dumps({"version": _VERSION, "at": at}) + "\n").encode("ascii")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=self._path.parent, prefix=".force-reload-")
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
