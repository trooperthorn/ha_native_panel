"""Isolation switches read from the environment (docs/ARCHITECTURE.md, "Isolation switches").

Every switch is safe when unset (PLAN.md D30): read-only on, actions, bridge and media off.
The production unit sets each one explicitly. HAPANEL_HA_URL has no default; an unset URL
means the engine does not connect.
"""

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

READONLY_VAR = "HAPANEL_READONLY"
ACTIONS_VAR = "HAPANEL_ACTIONS"
BRIDGE_VAR = "HAPANEL_BRIDGE"
MEDIA_VAR = "HAPANEL_MEDIA"
HA_URL_VAR = "HAPANEL_HA_URL"

_WS_PATH = "/api/websocket"


@dataclass(frozen=True)
class Switches:
    """The parsed switches. The *_off fields are True when the feature is disabled."""

    readonly: bool
    actions_off: bool
    bridge_off: bool
    media_off: bool
    ha_url: str | None

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Switches":
        return cls(
            readonly=_parse_readonly(env),
            actions_off=_parse_on_off(env, ACTIONS_VAR),
            bridge_off=_parse_on_off(env, BRIDGE_VAR),
            media_off=_parse_on_off(env, MEDIA_VAR),
            ha_url=_parse_ha_url(env),
        )


def _parse_readonly(env: Mapping[str, str]) -> bool:
    value = env.get(READONLY_VAR)
    if value is None or value == "1":
        return True
    if value == "0":
        return False
    raise ValueError(f"{READONLY_VAR} must be unset, '0' or '1', got {value!r}")


def _parse_on_off(env: Mapping[str, str], name: str) -> bool:
    """Return True when the feature is off (the default when unset)."""
    value = env.get(name)
    if value is None or value == "off":
        return True
    if value == "on":
        return False
    raise ValueError(f"{name} must be unset, 'on' or 'off', got {value!r}")


def _parse_ha_url(env: Mapping[str, str]) -> str | None:
    value = env.get(HA_URL_VAR)
    if value is None:
        return None
    # The value is never echoed: it may carry userinfo (a secret).
    reason = _ha_url_problem(value)
    if reason is not None:
        raise ValueError(f"{HA_URL_VAR} is not acceptable: {reason}")
    return value


def _ha_url_problem(value: str) -> str | None:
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
    if parts.path != _WS_PATH:
        return f"the path must be {_WS_PATH}"
    return None
