"""The outbound connection guard in conftest.py."""

import importlib.util
import socket

import pytest

from netguard import NonLoopbackConnectError, check_lookup, check_peer, devha_address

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
    # The configured ini value, so an explicit -m on the command line does not fail this.
    assert "not devha" in " ".join(pytestconfig.getini("addopts"))


def test_name_lookup_is_refused() -> None:
    with pytest.raises(NonLoopbackConnectError, match="example.invalid"):
        socket.getaddrinfo("example.invalid", 80)


def test_ip_literal_lookup_passes() -> None:
    assert socket.getaddrinfo("127.0.0.1", 80)


async def test_asyncio_name_lookup_is_refused() -> None:
    import asyncio

    with pytest.raises(NonLoopbackConnectError):
        await asyncio.get_running_loop().getaddrinfo("example.invalid", 80)


@pytest.mark.parametrize("host", [None, "localhost", "127.0.0.1", "::1", "192.0.2.1"])
def test_check_lookup_accepts_local_answers(host: str | None) -> None:
    check_lookup(host)


@pytest.mark.parametrize("host", ["example.com", "homeassistant.local", "", b"example.com"])
def test_check_lookup_refuses_names(host: object) -> None:
    with pytest.raises(NonLoopbackConnectError):
        check_lookup(host)


def test_udp_sendto_non_loopback_is_refused() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        with pytest.raises(NonLoopbackConnectError):
            sock.sendto(b"x", ("192.0.2.1", 9))
        with pytest.raises(NonLoopbackConnectError):
            sock.sendto(b"x", 0, ("192.0.2.1", 9))


def test_udp_sendto_loopback_passes() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
        server.bind(("127.0.0.1", 0))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            assert client.sendto(b"x", server.getsockname()) == 1


def test_aiodns_is_not_installed() -> None:
    """aiohttp would use c-ares through aiodns and bypass the getaddrinfo guard."""
    assert importlib.util.find_spec("aiodns") is None
