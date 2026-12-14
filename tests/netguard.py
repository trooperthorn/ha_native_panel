"""Peer check for the outbound connection guard (see conftest.py)."""

import ipaddress
import os
import socket
from urllib.parse import urlsplit

DEVHA_VAR = "HAPANEL_DEVHA_URL"


class NonLoopbackConnectError(Exception):
    """A test tried to connect to a peer that is not loopback."""


def devha_address(env: dict[str, str] | os._Environ[str]) -> str | None:
    """The single IP literal in HAPANEL_DEVHA_URL, or None."""
    url = env.get(DEVHA_VAR)
    if not url:
        return None
    try:
        host = urlsplit(url).hostname
        return str(ipaddress.ip_address(host)) if host else None
    except ValueError:
        return None


def check_peer(family: int, address: object, allowed: str | None = None) -> None:
    """Raise NonLoopbackConnectError unless the peer is loopback or the allowed address."""
    if family == getattr(socket, "AF_UNIX", None):
        return
    host = address[0] if isinstance(address, tuple) and address else None
    try:
        ip = ipaddress.ip_address(host) if isinstance(host, str) else None
    except ValueError:
        ip = None
    if ip is not None and (ip.is_loopback or (allowed is not None and str(ip) == allowed)):
        return
    raise NonLoopbackConnectError(
        f"test guard: refused outbound connection to {host!r}; "
        "tests may only connect to loopback (127.0.0.0/8, ::1)"
    )
