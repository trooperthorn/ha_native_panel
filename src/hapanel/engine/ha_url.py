"""The C11 rule for a Home Assistant WebSocket address (docs/ARCHITECTURE.md, "Isolation switches").

Shared by the HAPANEL_HA_URL switch and the config.toml [ha] url, so both are held to one rule.
"""

import ipaddress
from urllib.parse import urlsplit

WS_PATH = "/api/websocket"


def ha_url_problem(value: str) -> str | None:
    # urlsplit strips and drops whitespace and control characters, so refuse them first:
    # the string that is validated must be the string that is used.
    if any(not "!" <= ch <= "~" for ch in value):
        return "it must contain only printable ASCII with no spaces"
    if not value.startswith(("ws://", "wss://")):
        return "the scheme must be ws or wss"
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return "it is not a valid URL"
    if parts.netloc.endswith(":"):
        return "the port must not be empty"
    if port == 0:
        return "the port must not be 0"
    if "@" in parts.netloc:
        return "it must not contain userinfo"
    if "?" in value:
        return "it must not contain a query"
    if "#" in value:
        return "it must not contain a fragment"
    host = parts.hostname
    if not host or "%" in host:
        return "the host must be an IP literal"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "the host must be an IP literal, not a name"
    if ip.is_unspecified or ip.is_multicast:
        return "the host must not be an unspecified or multicast address"
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return "the host must not be an IPv4-mapped IPv6 address"
    if parts.path != WS_PATH:
        return f"the path must be {WS_PATH}"
    return None
