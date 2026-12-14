"""Isolation switches read from the environment (docs/ARCHITECTURE.md, "Isolation switches").

Every switch is safe when unset (PLAN.md D30): read-only on, actions, bridge and media off.
The production unit sets each one explicitly. HAPANEL_HA_URL has no default of its own: it wins
over the config.toml [ha] url when set (PLAN.md D32); when it is unset the config.toml url is
used, and with neither set the engine does not connect (see hapanel.engine.config).
"""

from collections.abc import Mapping
from dataclasses import dataclass

from hapanel.engine.ha_url import ha_url_problem

READONLY_VAR = "HAPANEL_READONLY"
ACTIONS_VAR = "HAPANEL_ACTIONS"
BRIDGE_VAR = "HAPANEL_BRIDGE"
MEDIA_VAR = "HAPANEL_MEDIA"
HA_URL_VAR = "HAPANEL_HA_URL"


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
    reason = ha_url_problem(value)
    if reason is not None:
        raise ValueError(f"{HA_URL_VAR} is not acceptable: {reason}")
    return value
