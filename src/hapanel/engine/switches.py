"""Isolation switches read from the environment (docs/ARCHITECTURE.md, "Isolation switches").

Every switch is safe when unset (PLAN.md D30): read-only on, actions, bridge and media off.
The production unit sets each one explicitly. HAPANEL_HA_URL has no default of its own: it wins
over the config.toml [ha] url when set (PLAN.md D32); when it is unset the config.toml url is
used, and with neither set the engine does not connect (see hapanel.engine.config).
"""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from hapanel.engine.ha_url import ha_url_problem

READONLY_VAR = "HAPANEL_READONLY"
ACTIONS_VAR = "HAPANEL_ACTIONS"
BRIDGE_VAR = "HAPANEL_BRIDGE"
MEDIA_VAR = "HAPANEL_MEDIA"
HA_URL_VAR = "HAPANEL_HA_URL"
FAKE_VAR = "HAPANEL_FAKE"


@dataclass(frozen=True)
class Switches:
    """The parsed switches. The *_off fields are True when the feature is disabled.

    HAPANEL_MEDIA is off (media_off), stills (media_stills) or on (neither); never both flags.
    """

    readonly: bool
    actions_off: bool
    bridge_off: bool
    media_off: bool
    ha_url: str | None
    fake: Path | None = None
    media_stills: bool = False

    def __post_init__(self) -> None:
        if self.media_off and self.media_stills:
            raise ValueError("media_off and media_stills are mutually exclusive")

    @property
    def stills_allowed(self) -> bool:
        """True for HAPANEL_MEDIA=stills or on (stills or on, and not off)."""
        return not self.media_off

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Switches":
        fake = _parse_fake(env)
        media = _parse_media(env)
        if fake is not None and HA_URL_VAR in env:
            raise ValueError(f"{FAKE_VAR} and {HA_URL_VAR} must not be set together")
        return cls(
            readonly=_parse_readonly(env),
            actions_off=_parse_on_off(env, ACTIONS_VAR),
            bridge_off=_parse_on_off(env, BRIDGE_VAR),
            media_off=media == "off",
            ha_url=_parse_ha_url(env),
            fake=fake,
            media_stills=media == "stills",
        )


def _parse_readonly(env: Mapping[str, str]) -> bool:
    value = env.get(READONLY_VAR)
    if value is None or value == "1":
        return True
    if value == "0":
        return False
    raise ValueError(f"{READONLY_VAR} must be unset, '0' or '1'")


def _parse_on_off(env: Mapping[str, str], name: str) -> bool:
    """Return True when the feature is off (the default when unset)."""
    value = env.get(name)
    if value is None or value == "off":
        return True
    if value == "on":
        return False
    raise ValueError(f"{name} must be unset, 'on' or 'off'")


def _parse_media(env: Mapping[str, str]) -> str:
    """Return 'off' (the default when unset), 'stills' or 'on'. The value is never echoed."""
    value = env.get(MEDIA_VAR)
    if value is None or value == "off":
        return "off"
    if value in ("stills", "on"):
        return value
    raise ValueError(f"{MEDIA_VAR} must be unset, 'off', 'stills' or 'on'")


def _parse_ha_url(env: Mapping[str, str]) -> str | None:
    value = env.get(HA_URL_VAR)
    if value is None:
        return None
    # The value is never echoed: it may carry userinfo (a secret).
    reason = ha_url_problem(value)
    if reason is not None:
        raise ValueError(f"{HA_URL_VAR} is not acceptable: {reason}")
    return value


def _parse_fake(env: Mapping[str, str]) -> Path | None:
    value = env.get(FAKE_VAR)
    if value is None:
        return None
    # The value is never echoed: it is a local path chosen by the operator.
    path = Path(value)
    if not value or not path.is_absolute() or not path.is_dir():
        raise ValueError(f"{FAKE_VAR} must be an absolute path to an existing directory")
    return path


def check_fake_switches(switches: Switches) -> None:
    """Refuse fake mode unless it is fully isolated: read-only on, actions and bridge off."""
    wrong = [
        message
        for message, safe in (
            ("HAPANEL_READONLY must be 1 or unset", switches.readonly),
            ("HAPANEL_ACTIONS must be off or unset", switches.actions_off),
            ("HAPANEL_BRIDGE must be off or unset", switches.bridge_off),
        )
        if not safe
    ]
    if wrong:
        raise ValueError(f"{FAKE_VAR} refuses to start: " + "; ".join(wrong))


def check_live_switches(switches: Switches) -> None:
    """Refuse the live panel a switch it cannot honour.

    HAPANEL_READONLY=0 and HAPANEL_ACTIONS=on are allowed (M4): both must be set before the gate
    sends anything, and unset still means safe (D30). `hapanel shadow` stays read-only and has its
    own check. HAPANEL_BRIDGE=on is allowed (M5.3) and needs `[bridge] browser_id`, which the
    runtime checks. HAPANEL_MEDIA=on waits for M5.4; HAPANEL_FAKE must be unset.
    """
    wrong = [
        message
        for message, safe in (
            (
                "HAPANEL_MEDIA must be off, stills or unset",
                switches.media_off or switches.media_stills,
            ),
            ("HAPANEL_FAKE must be unset", switches.fake is None),
        )
        if not safe
    ]
    if wrong:
        raise ValueError("refusing to start: " + "; ".join(wrong))
