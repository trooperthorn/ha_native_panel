"""sd_notify client and watchdog interval (PLAN.md 12.6)."""

import asyncio
import logging
import os
import shutil
import socket
import sys
import tempfile
from collections.abc import Iterator

import pytest

from hapanel.engine.health import (
    GuiHeartbeat,
    LoopTick,
    SdNotifier,
    run_watchdog,
    watchdog_interval,
)

unix_only = pytest.mark.skipif(
    not hasattr(socket, "AF_UNIX") or sys.platform == "win32",
    reason="needs AF_UNIX datagram sockets",
)

SECRET = "SECRETVALUE"


def test_unset_is_noop() -> None:
    n = SdNotifier.from_env({})
    assert not n.enabled
    assert n.ready() is False
    assert n.watchdog() is False
    assert n.stopping() is False
    assert n.status("x") is False


@pytest.mark.parametrize(
    "value",
    ["", f"relative/{SECRET}", SECRET, "/" + SECRET * 20, "@", "@" + SECRET * 20, f"/a\0{SECRET}"],
)
def test_bad_values_refused_without_echo(value: str, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        n = SdNotifier.from_env({"NOTIFY_SOCKET": value})
    assert not n.enabled
    assert n.ready() is False
    assert SECRET not in caplog.text


def test_vsock_is_noop_with_one_line(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.DEBUG):
        n = SdNotifier.from_env({"NOTIFY_SOCKET": f"vsock:{SECRET}:1234"})
    assert not n.enabled
    assert len(caplog.records) == 1
    assert "vsock unsupported" in caplog.text
    assert SECRET not in caplog.text


def test_no_af_unix_is_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delattr(socket, "AF_UNIX", raising=False)
    n = SdNotifier.from_env({"NOTIFY_SOCKET": "/run/systemd/notify"})
    assert not n.enabled
    assert n.ready() is False


@pytest.mark.parametrize(
    ("env", "expected"),
    [
        ({}, None),
        ({"WATCHDOG_USEC": "30000000"}, 15.0),
        ({"WATCHDOG_USEC": "30000000", "WATCHDOG_PID": "42"}, 15.0),
        ({"WATCHDOG_USEC": "30000000", "WATCHDOG_PID": "43"}, None),
        ({"WATCHDOG_USEC": "30000000", "WATCHDOG_PID": "abc"}, None),
        ({"WATCHDOG_USEC": "0"}, None),
        ({"WATCHDOG_USEC": "-5"}, None),
        ({"WATCHDOG_USEC": "1.5"}, None),
        ({"WATCHDOG_USEC": ""}, None),
        ({"WATCHDOG_USEC": "abc"}, None),
        ({"WATCHDOG_USEC": "1000000"}, 0.5),
    ],
)
def test_watchdog_interval(env: dict[str, str], expected: float | None) -> None:
    assert watchdog_interval(env, 42) == expected


@pytest.fixture
def sock_dir() -> Iterator[str]:
    d = tempfile.mkdtemp(prefix="hpn", dir="/tmp")
    yield d
    shutil.rmtree(d, ignore_errors=True)


def _bind(path: str) -> socket.socket:
    assert len(path) < 108
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    s.settimeout(2.0)
    s.bind(path)
    return s


@unix_only
def test_datagrams_received(sock_dir: str) -> None:
    path = os.path.join(sock_dir, "n.sock")
    server = _bind(path)
    try:
        n = SdNotifier.from_env({"NOTIFY_SOCKET": path})
        assert n.enabled
        assert n.ready() and n.watchdog() and n.stopping() and n.status("loop ok")
        got = [server.recv(256) for _ in range(4)]
    finally:
        server.close()
    assert got == [b"READY=1", b"WATCHDOG=1", b"STOPPING=1", b"STATUS=loop ok"]


@unix_only
def test_status_cannot_inject_fields(sock_dir: str) -> None:
    path = os.path.join(sock_dir, "n.sock")
    server = _bind(path)
    try:
        SdNotifier.from_env({"NOTIFY_SOCKET": path}).status("a\nREADY=1")
        assert server.recv(256) == b"STATUS=a READY=1"
    finally:
        server.close()


@unix_only
@pytest.mark.skipif(sys.platform != "linux", reason="abstract sockets are Linux only")
def test_abstract_socket() -> None:
    name = f"hpn-test-{os.getpid()}"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    server.settimeout(2.0)
    server.bind("\0" + name)
    try:
        assert SdNotifier.from_env({"NOTIFY_SOCKET": "@" + name}).ready()
        assert server.recv(256) == b"READY=1"
    finally:
        server.close()


@unix_only
def test_send_failure_logged_by_class_and_swallowed(
    sock_dir: str, caplog: pytest.LogCaptureFixture
) -> None:
    path = os.path.join(sock_dir, "n.sock")
    server = _bind(path)
    n = SdNotifier.from_env({"NOTIFY_SOCKET": path})
    server.close()
    os.unlink(path)
    with caplog.at_level(logging.WARNING):
        assert n.ready() is False
    assert "FileNotFoundError" in caplog.text
    assert sock_dir not in caplog.text


def test_status_with_lone_surrogate_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[bytes] = []

    class FakeSocket:
        def __init__(self, *args: object) -> None:
            pass

        def __enter__(self) -> "FakeSocket":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def settimeout(self, value: float) -> None:
            pass

        def sendto(self, payload: bytes, address: bytes) -> None:
            sent.append(payload)

    monkeypatch.setattr(socket, "socket", FakeSocket)
    monkeypatch.setattr(socket, "AF_UNIX", 1, raising=False)
    assert SdNotifier(b"/run/x").status("a\udc80") is True
    assert sent == [b"STATUS=a?"]


class _Pings:
    def __init__(self) -> None:
        self.count = 0

    def watchdog(self) -> bool:
        self.count += 1
        return True


def _drive(
    gui: GuiHeartbeat,
    steps: list[bool],
    period: float = 15.0,
    gate_on: bool = True,
) -> list[int]:
    """Run run_watchdog for len(steps) periods on an injected clock and sleep.

    The loop tick is beaten on every step; a True step also beats the GUI heartbeat first.
    Returns the cumulative ping count after each period.
    """
    now = [0.0]
    pings = _Pings()
    tick = LoopTick()
    seen: list[int] = []
    plan = iter(steps)

    async def sleep(seconds: float) -> None:
        if seen:
            seen.append(pings.count)
        else:
            seen.append(-1)
        try:
            beat = next(plan)
        except StopIteration:
            raise asyncio.CancelledError from None
        now[0] += seconds
        tick.beat(now[0])
        if beat:
            gui.beat(now[0])

    async def main() -> None:
        try:
            await run_watchdog(
                pings, tick, period, lambda: now[0], sleep, gui.fresh if gate_on else None
            )
        except asyncio.CancelledError:
            pass

    asyncio.run(main())
    return seen[1:]


def test_gui_heartbeat_grace_then_stale() -> None:
    gui = GuiHeartbeat(100.0, grace=30.0)
    assert gui.fresh(100.0)
    assert gui.fresh(130.0)
    assert not gui.fresh(130.1)


def test_gui_heartbeat_age_after_first_beat() -> None:
    gui = GuiHeartbeat(0.0, grace=30.0)
    gui.beat(50.0)
    assert gui.fresh(60.0)
    assert not gui.fresh(60.1)
    assert not gui.fresh(20.0 + 50.0)  # the grace no longer applies
    gui.beat(80.0)
    assert gui.fresh(85.0)


def test_no_ping_when_heartbeat_stale() -> None:
    gui = GuiHeartbeat(0.0, grace=5.0)
    counts = _drive(gui, [False, False, False])
    # Checks at 15, 30 and 45 s: the grace is over, no beat ever came.
    assert counts == [0, 0, 0]


def test_pings_during_grace() -> None:
    gui = GuiHeartbeat(0.0, grace=30.0)
    counts = _drive(gui, [False, False, False])
    # Ticks at 15 and 30 s are inside the grace; 45 s is not.
    assert counts == [1, 2, 2]


def test_pings_resume_after_beat() -> None:
    gui = GuiHeartbeat(0.0, grace=5.0)
    counts = _drive(gui, [False, False, True, True])
    # The beat at 45 s makes the 45 s check pass.
    assert counts == [0, 0, 1, 2]


def test_pings_stop_again_when_beats_stop() -> None:
    gui = GuiHeartbeat(0.0, grace=5.0)
    counts = _drive(gui, [True, False, False, False])
    # Beat at 15 s gives one ping; at 30 s the beat is 15 s old, so no more.
    assert counts == [1, 1, 1, 1]


def test_without_gate_pings_regardless_of_gui() -> None:
    gui = GuiHeartbeat(0.0, grace=0.0)
    counts = _drive(gui, [False, False, False], gate_on=False)
    assert counts == [1, 2, 3]
