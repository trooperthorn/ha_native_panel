"""Test guard: no test reaches a peer that is not loopback.

Selector event loops connect through socket.socket.connect. The Windows proactor loop connects
with overlapped ConnectEx and never calls it, so each loop's sock_connect is patched too, which
covers aiohttp on both. socket.getaddrinfo is patched so no test resolves a name (the
production HA host is also the house DNS server); asyncio's loop.getaddrinfo calls it at call
time, so that is covered too. socket.socket.sendto is patched for unconnected UDP. Tests
marked devha may also reach the one address in HAPANEL_DEVHA_URL. The devha marker is
deselected by default (pyproject addopts) and never runs in CI.
"""

import asyncio.base_events
import asyncio.proactor_events
import asyncio.selector_events
import os
import socket
import sys
from collections.abc import Iterator
from typing import Any

import pytest

from netguard import check_lookup, check_peer, devha_address


def _guarded(original: Any, allowed: str | None) -> Any:
    async def sock_connect(self: Any, sock: socket.socket, address: Any) -> None:
        check_peer(sock.family, address, allowed)
        await original(self, sock, address)

    return sock_connect


@pytest.fixture(autouse=True)
def _loopback_only(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    allowed = devha_address(os.environ) if request.node.get_closest_marker("devha") else None
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo
    real_sendto = socket.socket.sendto

    def connect(self: socket.socket, address: Any) -> None:
        check_peer(self.family, address, allowed)
        real_connect(self, address)

    def connect_ex(self: socket.socket, address: Any) -> int:
        check_peer(self.family, address, allowed)
        return real_connect_ex(self, address)

    def getaddrinfo(host: Any, *args: Any, **kwargs: Any) -> Any:
        check_lookup(host)
        return real_getaddrinfo(host, *args, **kwargs)

    def sendto(self: socket.socket, *args: Any) -> int:
        check_peer(self.family, args[-1], allowed)
        return real_sendto(self, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket.socket, "sendto", sendto)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)

    for loop_class in (
        asyncio.base_events.BaseEventLoop,
        asyncio.selector_events.BaseSelectorEventLoop,
        asyncio.proactor_events.BaseProactorEventLoop,
    ):
        if "sock_connect" in vars(loop_class):
            monkeypatch.setattr(
                loop_class, "sock_connect", _guarded(vars(loop_class)["sock_connect"], allowed)
            )
    yield


@pytest.fixture
def block_qt(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every Qt import fail, even in a process that already loaded Qt."""
    for key in ("PySide6", "shiboken6", *sys.modules):
        if key in ("PySide6", "shiboken6") or key.startswith(("PySide6.", "shiboken6.")):
            monkeypatch.setitem(sys.modules, key, None)
    # A cached submodule attribute on the package must not let `from hapanel.ui import app` win.
    import hapanel.ui

    for name in ("app", "bridge"):
        monkeypatch.delattr(hapanel.ui, name, raising=False)
    for name in ("hapanel.ui.app", "hapanel.ui.bridge"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.delenv("QT_QUICK_CONTROLS_CONF", raising=False)
