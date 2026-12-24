"""config.toml loader, Home Assistant address resolution and the credential token read.

PLAN.md 3.2 (config, ha.conn rows), D12, D32. Validation fails closed: every bad key is
collected and one ConfigError names them all, by key name only (a bad `cameras.radar` list is
only dropped, with a warning). A value is never echoed,
because a url may carry userinfo and a table may hold entity ids that live only in the
operator's own file. The config has no token key: the token comes from
$CREDENTIALS_DIRECTORY/hapanel-ha-token (read_token).
"""

import logging
import math
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from hapanel.engine.ha.session import validate_entity_ids
from hapanel.engine.ha_url import ha_url_problem
from hapanel.engine.switches import Switches

log = logging.getLogger(__name__)

DEFAULT_CONFIG_PATH = Path("/etc/hapanel/config.toml")
DEFAULT_LIMITED_AFTER_SECONDS = 600
CREDENTIAL_FILE_NAME = "hapanel-ha-token"
CREDENTIALS_DIRECTORY_VAR = "CREDENTIALS_DIRECTORY"

_MAX_TOKEN_FILE_BYTES = 16384
_ROTATIONS = (0, 90, 180, 270)
SCALE_MIN = 0.25
SCALE_MAX = 4.0
IDLE_OFF_MIN = 30
_TLS_PIN = re.compile(r"sha256:[0-9a-f]{64}")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,127}")
_ALSA_DEVICE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/=,+-]{0,127}")
_SCHEMA: dict[str, frozenset[str]] = {
    "ha": frozenset({"url", "tls_pin"}),
    "display": frozenset({"output", "rotation", "scale", "idle_off_seconds"}),
    "touch": frozenset({"ids"}),
    "offline": frozenset({"limited_after_seconds"}),
    "bridge": frozenset({"browser_id", "register"}),
    "cameras": frozenset({"allowlist", "radar"}),
    "weather": frozenset({"forecast_entity"}),
    "map": frozenset({"tiles"}),
    "audio": frozenset({"cameras", "device"}),
    "actions": frozenset({"remap", "confirm", "pin", "keypad"}),
}


class ConfigError(Exception):
    """The config file is missing, unreadable or invalid. Text names keys, never values."""


class TokenError(Exception):
    """The credential token could not be read. Text never carries the token or its path."""


@dataclass(frozen=True)
class Config:
    """The validated config.toml. None means the key was absent."""

    ha_url: str | None = None
    tls_pin: str | None = None
    display_output: str | None = None
    display_rotation: int = 0
    display_scale: float = 1.0  # logical viewport width = physical width / scale (Q2)
    idle_off_seconds: int | None = None  # go dark after this long without a touch; None is never
    touch_ids: tuple[str, ...] = ()
    limited_after_seconds: int | None = DEFAULT_LIMITED_AFTER_SECONDS  # None means never
    browser_id: str | None = None
    bridge_register: bool = False  # register browser_id in Browser Mod; changes Home Assistant
    camera_allowlist: tuple[str, ...] = ()
    # The pictures of the radar cards, in the order the cards come in; allowlisted too.
    radar_cameras: tuple[str, ...] = ()
    # The weather entity of the radar card's forecast strip, in place of the first weather
    # card's.
    forecast_entity: str | None = None
    # The map of a location pop-up. Off by default: with it on, Home Assistant asks the
    # OpenStreetMap tile server for the tile around a person.
    map_tiles: bool = False
    sound_cameras: tuple[str, ...] = ()  # their live picture comes with sound; allowlisted too
    audio_device: str = "default"  # the ALSA name of the speaker
    # Shape only in M1: H9 is pending, so nothing applies the table. (key, input_button target).
    action_remap: tuple[tuple[str, str], ...] = ()
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()
    # The alarm keypad on the locked screen. Off by default: the code crosses the LAN in clear
    # text until Home Assistant is reached over TLS (D11, H10).
    keypad: bool = False


def load_config(path: Path) -> Config:
    """Read and validate path; raise one ConfigError naming every bad key."""
    try:
        raw = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise ConfigError(f"cannot read the config file {path.name}") from None
    try:
        data = tomllib.loads(raw)
    except tomllib.TOMLDecodeError:
        raise ConfigError(f"the config file {path.name} is not valid TOML") from None

    bad: list[str] = []
    out: dict[str, Any] = {}

    def table(name: str) -> dict[str, Any]:
        value = data.get(name, {})
        return value if isinstance(value, dict) else {}

    for name, value in data.items():
        if name not in _SCHEMA:
            bad.append(f"{name} (unknown table)")
        elif not isinstance(value, dict):
            bad.append(f"{name} (must be a table)")
    for name, keys in _SCHEMA.items():
        for key in table(name):
            if key not in keys:
                bad.append(f"{name}.{key} (unknown key)")

    def take(table_name: str, key: str, check: Any, field: str) -> None:
        fields = table(table_name)
        if key not in fields:
            return
        try:
            out[field] = check(fields[key])
        except (ValueError, TypeError):
            bad.append(f"{table_name}.{key}")

    take("ha", "url", _check_url, "ha_url")
    take("ha", "tls_pin", _check_pin, "tls_pin")
    take("display", "output", _check_name, "display_output")
    take("display", "rotation", _check_rotation, "display_rotation")
    take("display", "scale", _check_scale, "display_scale")
    take("display", "idle_off_seconds", _check_idle, "idle_off_seconds")
    take("touch", "ids", _check_name_list, "touch_ids")
    take("offline", "limited_after_seconds", _check_offline, "limited_after_seconds")
    take("bridge", "browser_id", _check_name, "browser_id")
    take("bridge", "register", _check_flag, "bridge_register")
    take("cameras", "allowlist", _check_cameras, "camera_allowlist")
    take("weather", "forecast_entity", _check_weather, "forecast_entity")
    take("map", "tiles", _check_flag, "map_tiles")
    take("audio", "cameras", _check_cameras, "sound_cameras")
    take("audio", "device", _check_device, "audio_device")
    take("actions", "remap", _check_remap, "action_remap")
    take("actions", "confirm", _check_entities, "confirm_entities")
    take("actions", "pin", _check_entities, "pin_entities")
    take("actions", "keypad", _check_flag, "keypad")

    if not set(out.get("sound_cameras", ())) <= set(out.get("camera_allowlist", ())):
        bad.append("audio.cameras (each must be in cameras.allowlist)")

    if bad:
        raise ConfigError(f"invalid config {path.name}: " + ", ".join(bad))
    if "radar" in table("cameras"):
        out["radar_cameras"] = _radar(
            table("cameras")["radar"], out.get("camera_allowlist", ()), path.name
        )
    return Config(**out)


def _check_url(value: Any) -> str:
    if not isinstance(value, str) or ha_url_problem(value) is not None:
        raise ValueError
    return value


def _check_pin(value: Any) -> str:
    if not isinstance(value, str) or not _TLS_PIN.fullmatch(value):
        raise ValueError
    return value


def _check_name(value: Any) -> str:
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        raise ValueError
    return value


def _check_device(value: Any) -> str:
    if not isinstance(value, str) or not _ALSA_DEVICE.fullmatch(value):
        raise ValueError
    return value


def _check_name_list(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError
    return tuple(_check_name(item) for item in value)


def _check_rotation(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in _ROTATIONS:
        raise ValueError
    return value


def _check_scale(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError
    scale = float(value)
    if not math.isfinite(scale) or not SCALE_MIN <= scale <= SCALE_MAX:
        raise ValueError
    return scale


def logical_width(physical_width: float, scale: float) -> float:
    """The logical viewport width the geometry uses: physical pixels divided by the scale."""
    if not math.isfinite(scale) or not SCALE_MIN <= scale <= SCALE_MAX:
        raise ValueError("scale out of range")
    if not math.isfinite(physical_width) or physical_width <= 0:
        raise ValueError("physical width must be positive")
    return physical_width / scale


def _check_flag(value: Any) -> bool:
    if not isinstance(value, bool):
        raise ValueError
    return value


def _check_idle(value: Any) -> int | None:
    seconds = _check_offline(value)
    if seconds is not None and seconds < IDLE_OFF_MIN:
        raise ValueError
    return seconds


def _check_offline(value: Any) -> int | None:
    if value == "never" and isinstance(value, str):
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError
    return value


def _entity_list(value: Any, domain: str | None) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ValueError
    ids = validate_entity_ids(value)
    if domain is not None and any(not i.startswith(domain + ".") for i in ids):
        raise ValueError
    return tuple(ids)


def _check_entities(value: Any) -> tuple[str, ...]:
    return _entity_list(value, None)


def _check_cameras(value: Any) -> tuple[str, ...]:
    return _entity_list(value, "camera")


def _check_weather(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError
    (checked,) = _entity_list([value], "weather")
    return checked


def _radar(value: Any, allowed: tuple[str, ...], name: str) -> tuple[str, ...]:
    """The radar cameras, or none with one warning: a mistake here costs the radar pictures, not
    the panel. The list is dropped whole, since a gap would move pictures to the wrong card."""
    try:
        cameras = _check_cameras(value)
    except (ValueError, TypeError):
        problem = "not a list of camera entities"
    else:
        if set(cameras) <= set(allowed):
            return cameras
        problem = "each must be in cameras.allowlist"
    log.warning("config %s: cameras.radar ignored, no radar pictures (%s)", name, problem)
    return ()


def _check_remap(value: Any) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, dict):
        raise ValueError
    pairs: list[tuple[str, str]] = []
    for key, target in value.items():
        if not _NAME.fullmatch(key) or not isinstance(target, str):
            raise ValueError
        (checked,) = _entity_list([target], "input_button")
        pairs.append((key, checked))
    return tuple(pairs)


def resolve_ha_url(config: Config, switches: Switches) -> tuple[str, str] | None:
    """Return (url, source) per D32, or None when neither is set (the engine does not connect).

    HAPANEL_HA_URL wins; otherwise the config.toml [ha] url. Both were validated by the C11
    rule when they were parsed. The source is logged, never the url.
    """
    if switches.ha_url is not None:
        url, source = switches.ha_url, "HAPANEL_HA_URL"
    elif config.ha_url is not None:
        url, source = config.ha_url, "config.toml"
    else:
        log.info("no Home Assistant address is configured; the engine will not connect")
        return None
    log.info("using the Home Assistant address from %s", source)
    return url, source


def read_token(env: Mapping[str, str]) -> str:
    """Read $CREDENTIALS_DIRECTORY/hapanel-ha-token (systemd LoadCredential, C5).

    Strips one trailing newline. Refuses an unset variable, a missing file, empty content
    and multi-line content. Nothing raised or logged carries the token or its path.
    """
    directory = env.get(CREDENTIALS_DIRECTORY_VAR)
    if not directory:
        raise TokenError(f"{CREDENTIALS_DIRECTORY_VAR} is not set")
    try:
        with (Path(directory) / CREDENTIAL_FILE_NAME).open("rb") as handle:
            blob = handle.read(_MAX_TOKEN_FILE_BYTES + 1)
        text = blob.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        raise TokenError("the token credential cannot be read") from None
    if len(blob) > _MAX_TOKEN_FILE_BYTES:
        raise TokenError("the token credential is too large")
    if text.endswith("\n"):
        text = text[:-1]
        if text.endswith("\r"):
            text = text[:-1]
    if not text:
        raise TokenError("the token credential is empty")
    if "\n" in text or "\r" in text:
        raise TokenError("the token credential must be a single line")
    if any(not "!" <= ch <= "~" for ch in text):
        raise TokenError("the token credential must be printable ASCII with no spaces")
    return text
