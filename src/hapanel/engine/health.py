"""systemd readiness and watchdog notifications (PLAN.md 12.6) and the health report (12.7).

`SdNotifier` speaks the sd_notify protocol: one datagram of newline-separated `KEY=VALUE` fields
sent over an AF_UNIX SOCK_DGRAM socket to the address in `NOTIFY_SOCKET`. It is a no-op object
when that variable is unset or unusable, when it names a vsock address, or when the platform has
no AF_UNIX. A bad value is never echoed into the log; only a fixed reason is. A socket is opened
per datagram, so nothing touches the network stack at import time. `watchdog_interval` turns
`WATCHDOG_USEC` and `WATCHDOG_PID` into the ping period (half the interval).
"""

import asyncio
import logging
import socket
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from hapanel.engine.ha.supervisor import ConnState

log = logging.getLogger(__name__)

_SUN_PATH_MAX = 108
_SEND_TIMEOUT_S = 1.0


def _parse_address(value: str) -> bytes | None:
    """The socket address for a NOTIFY_SOCKET value, or None (reason logged, value not echoed)."""
    if not value:
        log.warning("NOTIFY_SOCKET ignored: empty")
        return None
    if value.startswith("vsock:"):
        log.info("NOTIFY_SOCKET ignored: vsock unsupported")
        return None
    if "\0" in value:
        log.warning("NOTIFY_SOCKET ignored: contains NUL")
        return None
    if value.startswith("@"):
        if len(value) == 1:
            log.warning("NOTIFY_SOCKET ignored: empty abstract name")
            return None
        try:
            raw = b"\0" + value[1:].encode("utf-8")
        except UnicodeEncodeError:
            log.warning("NOTIFY_SOCKET ignored: not encodable")
            return None
        if len(raw) > _SUN_PATH_MAX:
            log.warning("NOTIFY_SOCKET ignored: too long")
            return None
        return raw
    if not value.startswith("/"):
        log.warning("NOTIFY_SOCKET ignored: not an absolute path")
        return None
    try:
        raw = value.encode("utf-8")
    except UnicodeEncodeError:
        log.warning("NOTIFY_SOCKET ignored: not encodable")
        return None
    if len(raw) >= _SUN_PATH_MAX:
        log.warning("NOTIFY_SOCKET ignored: too long")
        return None
    return raw


class SdNotifier:
    """Sends sd_notify datagrams; with no address it does nothing."""

    def __init__(self, address: bytes | None = None) -> None:
        self._address = address if hasattr(socket, "AF_UNIX") else None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "SdNotifier":
        value = env.get("NOTIFY_SOCKET")
        if value is None:
            return cls(None)
        address = _parse_address(value)
        if address is not None and not hasattr(socket, "AF_UNIX"):
            log.info("NOTIFY_SOCKET ignored: no AF_UNIX on this platform")
            return cls(None)
        return cls(address)

    @property
    def enabled(self) -> bool:
        return self._address is not None

    def notify(self, *fields: str) -> bool:
        """Send one datagram; True if it was sent. Never raises: an OSError is logged by class."""
        if self._address is None or not fields:
            return False
        payload = "\n".join(fields).encode("utf-8", "replace")
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:  # type: ignore[attr-defined,unused-ignore]
                sock.settimeout(_SEND_TIMEOUT_S)
                sock.sendto(payload, self._address)
        except OSError as exc:
            log.warning("sd_notify send failed: %s", type(exc).__name__)
            return False
        return True

    def ready(self) -> bool:
        return self.notify("READY=1")

    def watchdog(self) -> bool:
        return self.notify("WATCHDOG=1")

    def stopping(self) -> bool:
        return self.notify("STOPPING=1")

    def status(self, text: str) -> bool:
        clean = " ".join(text.split())
        return self.notify(f"STATUS={clean}")


def _digits(value: str | None) -> int | None:
    if value is None or not (value.isascii() and value.isdigit()):
        return None
    return int(value)


def watchdog_interval(env: Mapping[str, str], pid: int) -> float | None:
    """The ping period in seconds (half of WATCHDOG_USEC), or None when no watchdog applies."""
    raw = env.get("WATCHDOG_USEC")
    if raw is None:
        return None
    usec = _digits(raw)
    if usec is None or usec <= 0:
        log.warning("WATCHDOG_USEC ignored: not a positive integer")
        return None
    if "WATCHDOG_PID" in env:
        target = _digits(env["WATCHDOG_PID"])
        if target is None:
            log.warning("WATCHDOG_PID ignored: not an integer")
            return None
        if target != pid:
            return None
    return usec / 2_000_000


LOOP_TICK_PERIOD_S = 1.0
LOOP_TICK_MAX_AGE_S = 10.0


class LoopTick:
    """The last time the engine's event loop ran the ticker, on an injected monotonic clock."""

    def __init__(self) -> None:
        self._last: float | None = None

    def beat(self, now: float) -> None:
        self._last = now

    def fresh(self, now: float, max_age: float = LOOP_TICK_MAX_AGE_S) -> bool:
        """True when a tick was recorded no more than `max_age` seconds ago."""
        return self._last is not None and now - self._last <= max_age


GUI_HEARTBEAT_MAX_AGE_S = 10.0
GUI_STARTUP_GRACE_S = 30.0


class GuiHeartbeat:
    """The last GUI heartbeat on an injected monotonic clock, with a grace before the first.

    `started` is the clock value at creation. Until the first `beat`, `fresh` holds for
    `grace` seconds after `started`, so a slow GUI start does not stop the watchdog pings;
    after the first beat only the beat age counts. Both calls run on the engine loop thread
    (the GUI thread enters through `PanelRuntime.gui_heartbeat`).
    """

    def __init__(self, started: float, grace: float = GUI_STARTUP_GRACE_S) -> None:
        self._started = started
        self._grace = grace
        self._last: float | None = None

    def beat(self, now: float) -> None:
        self._last = now

    def fresh(self, now: float, max_age: float = GUI_HEARTBEAT_MAX_AGE_S) -> bool:
        """True when the last beat is no more than `max_age` old, or in the startup grace."""
        if self._last is None:
            return now - self._started <= self._grace
        return now - self._last <= max_age


async def run_ticker(
    tick: LoopTick,
    clock: Callable[[], float],
    sleep: Callable[[float], Awaitable[None]],
    period: float = LOOP_TICK_PERIOD_S,
    on_lag: Callable[[float], None] | None = None,
) -> None:
    """Record a tick every `period` seconds; a stalled engine loop stops it.

    `on_lag`, when given, gets the seconds each wake came late: how long the loop was busy.
    """
    while True:
        start = clock()
        tick.beat(start)
        await sleep(period)
        if on_lag is not None:
            on_lag(max(0.0, clock() - start - period))


async def run_watchdog(
    notifier: "WatchdogNotifier",
    tick: LoopTick,
    period: float,
    clock: Callable[[], float],
    sleep: Callable[[float], Awaitable[None]],
    gate: Callable[[float], bool] | None = None,
) -> None:
    """Send WATCHDOG=1 every `period` seconds, but only while the loop tick is fresh (12.6).

    `gate`, when given, is a second freshness check called with the clock value (the panel
    passes `GuiHeartbeat.fresh`); both must hold. The shadow passes none.
    """
    while True:
        await sleep(period)
        now = clock()
        if tick.fresh(now) and (gate is None or gate(now)):
            notifier.watchdog()


class WatchdogNotifier(Protocol):
    def watchdog(self) -> bool: ...


_MAX_REASONS = 64
_OTHER_REASON = "other"


class HealthCounters:
    """Event counts for the health report (PLAN.md 12.7), fed by the supervisor callbacks.

    `on_closed` takes the reason codes of `ConnectionSupervisor`; `on_state` takes its state
    changes. Every disconnect is counted by reason code (at most 64 distinct codes, then `other`).
    `auth_failures` counts the codes `AuthInvalid` and `http_401`, once per event. The LATCHED
    state that follows a 401 is counted only as a latched event, and so is a latch found at
    startup, which is not a failure. `bans` counts every `http_403`, `admin_refused` every
    `AdminTokenRefused`. States feed `connects` and `reconnects` only; the supervisor reports a
    state when it changes, so a run of failed retries is one reconnect.
    """

    def __init__(self) -> None:
        self.connects = 0
        self.reconnects = 0
        self.latched_events = 0
        self.auth_failures = 0
        self.bans = 0
        self.admin_refused = 0
        self.disconnects: dict[str, int] = {}

    def on_closed(self, reason: str) -> None:
        if reason in self.disconnects or len(self.disconnects) < _MAX_REASONS:
            key = reason
        else:
            key = _OTHER_REASON
        self.disconnects[key] = self.disconnects.get(key, 0) + 1
        if reason in ("AuthInvalid", "http_401"):
            self.auth_failures += 1
        elif reason == "http_403":
            self.bans += 1
        elif reason == "AdminTokenRefused":
            self.admin_refused += 1

    def on_state(self, state: ConnState) -> None:
        if state is ConnState.CONNECTED:
            self.connects += 1
        elif state is ConnState.RECONNECTING:
            self.reconnects += 1
        elif state is ConnState.LATCHED:
            self.latched_events += 1

    def snapshot(self) -> dict[str, Any]:
        """A copy of every counter, safe to serialise."""
        return {
            "connects": self.connects,
            "reconnects": self.reconnects,
            "latched_events": self.latched_events,
            "auth_failures": self.auth_failures,
            "bans": self.bans,
            "admin_refused": self.admin_refused,
            "disconnects": dict(self.disconnects),
        }


MEMORY_TARGET_BYTES = 600 * 1024 * 1024
DEFAULT_REPORT_INTERVAL_S = 1800.0
_NONE = "none"


def _read_bytes_field(path: Path) -> int | None:
    try:
        text = path.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        return None
    return _digits(text)


def read_rss_bytes(proc_status: Path = Path("/proc/self/status")) -> int | None:
    """Resident set size from the `VmRSS` line of a status file, or None when unreadable."""
    try:
        text = proc_status.read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            parts = line[len("VmRSS:") :].split()
            if len(parts) == 2 and parts[1] == "kB":
                kib = _digits(parts[0])
                return None if kib is None else kib * 1024
            return None
    return None


class CgroupMemory(NamedTuple):
    current: int | None
    peak: int | None


def read_cgroup_memory(
    proc_cgroup: Path = Path("/proc/self/cgroup"),
    cgroup_root: Path = Path("/sys/fs/cgroup"),
) -> CgroupMemory:
    """`memory.current` and `memory.peak` of the cgroup v2 entry (`0::` line) of a process.

    Each value is None when the file is missing, unreadable or not a number. The cgroup path
    must stay under `cgroup_root` (no `..` part, no symlink out); otherwise both are None.
    """
    none = CgroupMemory(None, None)
    try:
        text = proc_cgroup.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return none
    rel: str | None = None
    for line in text.splitlines():
        if line.startswith("0::"):
            rel = line[3:]
            break
    if rel is None or not rel.startswith("/") or "\0" in rel:
        return none
    if ".." in rel.split("/"):
        return none
    try:
        root = cgroup_root.resolve()
        directory = (root / rel.lstrip("/")).resolve()
    except (OSError, RuntimeError, ValueError):
        return none
    if not directory.is_relative_to(root):
        return none
    return CgroupMemory(
        _read_bytes_field(directory / "memory.current"),
        _read_bytes_field(directory / "memory.peak"),
    )


LATENCY_EVERY = 50  # one delta frame in this many is timed to the glass (GUI-DESIGN.md 6.4)


class GuiStats:
    """Bench measurements of the panel (E23), written by the GUI thread and the engine loop.

    `take` returns the fields of a health line and starts a new window, so every line covers
    only the time since the line before it. A maximum with no sample is None. A frame that
    builds the whole card tree counts in `build_ms`, not in `max_batch_ms`.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._since_sample = 0
        self._reset()

    def _reset(self) -> None:
        self._frames = 0
        self._deltas = 0
        self._batch: float | None = None
        self._build: float | None = None
        self._latency: float | None = None
        self._samples = 0
        self._lag: float | None = None

    def on_frame(self, deltas: int, seconds: float, *, build: bool) -> bool:
        """Count one applied frame; True when this frame's latency should be sampled."""
        with self._lock:
            self._frames += 1
            self._deltas += deltas
            if build:
                self._build = _larger(self._build, seconds)
                return False
            self._batch = _larger(self._batch, seconds)
            if deltas == 0:
                return False
            self._since_sample += 1
            if self._since_sample < LATENCY_EVERY:
                return False
            self._since_sample = 0
            return True

    def on_latency(self, seconds: float) -> None:
        with self._lock:
            self._latency = _larger(self._latency, seconds)
            self._samples += 1

    def on_loop_lag(self, seconds: float) -> None:
        with self._lock:
            self._lag = _larger(self._lag, seconds)

    def take(self) -> str:
        with self._lock:
            text = (
                f"frames={self._frames} deltas={self._deltas}"
                f" max_batch_ms={_ms(self._batch)} build_ms={_ms(self._build)}"
                f" latency_ms={_ms(self._latency)} latency_samples={self._samples}"
                f" loop_lag_ms={_ms(self._lag)}"
            )
            self._reset()
            return text


def _larger(old: float | None, new: float) -> float:
    return new if old is None else max(old, new)


def _ms(seconds: float | None) -> str:
    return _NONE if seconds is None else f"{seconds * 1000:.1f}"


def _num(value: int | None) -> str:
    return _NONE if value is None else str(value)


class HealthReporter:
    """Logs one `key=value` health line at start, every interval and at stop (PLAN.md 12.7).

    Only numbers and fixed reason codes are logged. `memory_target` is the proposed 600 MB
    ceiling (U42), logged for comparison; nothing enforces it in M2. The panel passes `gui`,
    whose fields end the line; the shadow passes none and its line does not change.
    """

    def __init__(
        self,
        counters: HealthCounters,
        *,
        interval: float = DEFAULT_REPORT_INTERVAL_S,
        sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        proc_status: Path = Path("/proc/self/status"),
        proc_cgroup: Path = Path("/proc/self/cgroup"),
        cgroup_root: Path = Path("/sys/fs/cgroup"),
        gui: GuiStats | None = None,
    ) -> None:
        self._counters = counters
        self._gui = gui
        self._interval = interval
        self._sleep = sleep
        self._monotonic = monotonic
        self._proc_status = proc_status
        self._proc_cgroup = proc_cgroup
        self._cgroup_root = cgroup_root
        self._started = monotonic()

    def line(self, event: str) -> str:
        mem = read_cgroup_memory(self._proc_cgroup, self._cgroup_root)
        snap = self._counters.snapshot()
        reasons = ",".join(f"{k}:{v}" for k, v in sorted(snap["disconnects"].items())) or _NONE
        return (
            f"health event={event}"
            f" rss={_num(read_rss_bytes(self._proc_status))}"
            f" memory_current={_num(mem.current)}"
            f" memory_peak={_num(mem.peak)}"
            f" memory_target={MEMORY_TARGET_BYTES}"
            f" uptime={int(self._monotonic() - self._started)}"
            f" connects={snap['connects']} reconnects={snap['reconnects']}"
            f" latched_events={snap['latched_events']} auth_failures={snap['auth_failures']}"
            f" bans={snap['bans']} admin_refused={snap['admin_refused']}"
            f" disconnects={reasons}"
            + ("" if self._gui is None else f" {self._gui.take()}")
        )

    async def run(self) -> None:
        """Report until cancelled; the stop line is logged on cancel, which is re-raised."""
        self._started = self._monotonic()
        log.info("%s", self.line("start"))
        try:
            while True:
                await self._sleep(self._interval)
                log.info("%s", self.line("report"))
        finally:
            log.info("%s", self.line("stop"))
