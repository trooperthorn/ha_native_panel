"""The outbound connection guard in conftest.py."""

import socket

import pytest

from netguard import NonLoopbackConnectError, check_peer, devha_address

# 192.0.2.0/24 is TEST-NET-1 (RFC 5737): never a real host. The guard fires before any packet.


def test_connect_to_non_loopback_is_refused() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(NonLoopbackConnectError, match="tests may only connect to loopback"):
            sock.connect(("192.0.2.1", 8123))


def test_connect_ex_to_non_loopback_is_refused() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        with pytest.raises(NonLoopbackConnectError):
            sock.connect_ex(("192.0.2.1", 8123))


def test_ipv6_non_loopback_is_refused() -> None:
    with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as sock:
        with pytest.raises(NonLoopbackConnectError):
            sock.connect(("2001:db8::1", 8123, 0, 0))


async def test_asyncio_connect_to_non_loopback_is_refused() -> None:
    import asyncio

    with pytest.raises(NonLoopbackConnectError):
        await asyncio.open_connection("192.0.2.1", 8123)


def test_loopback_connect_passes() -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        with socket.socket() as client:
            client.connect(server.getsockname())
            assert client.connect_ex(server.getsockname()) in (0, 106, 10056)


@pytest.mark.parametrize(
    ("family", "address"),
    [
        (socket.AF_INET, ("127.0.0.1", 1)),
        (socket.AF_INET, ("127.9.9.9", 1)),
        (socket.AF_INET6, ("::1", 1, 0, 0)),
    ],
)
def test_check_peer_accepts_loopback(family: int, address: tuple[object, ...]) -> None:
    check_peer(family, address)


@pytest.mark.parametrize("host", ["192.0.2.1", "10.0.0.1", "localhost", "example.com", ""])
def test_check_peer_refuses_everything_else(host: str) -> None:
    with pytest.raises(NonLoopbackConnectError):
        check_peer(socket.AF_INET, (host, 1))


def test_check_peer_allows_only_the_devha_address() -> None:
    check_peer(socket.AF_INET, ("192.0.2.7", 8123), allowed="192.0.2.7")
    with pytest.raises(NonLoopbackConnectError):
        check_peer(socket.AF_INET, ("192.0.2.8", 8123), allowed="192.0.2.7")


def test_devha_address_parsing() -> None:
    assert devha_address({}) is None
    assert devha_address({"HAPANEL_DEVHA_URL": "ws://192.0.2.7:8123/api/websocket"}) == "192.0.2.7"
    assert devha_address({"HAPANEL_DEVHA_URL": "ws://ha.local/api/websocket"}) is None


def test_devha_marker_is_deselected_by_default(pytestconfig: pytest.Config) -> None:
    assert "not devha" in pytestconfig.getoption("-m")
