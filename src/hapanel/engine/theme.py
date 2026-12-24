"""Theme tokens and the card-mod style rule (GUI-DESIGN.md 2.4, E14; PLAN.md 5.7).

Home Assistant theme variables are free text and reach the panel from `frontend/get_themes` (or
`themes/optimized.yaml` in fake mode). Nothing here passes CSS text on: `parse_colour` accepts
only `#hex`, `rgb()`, `rgba()`, `hsl()`, `hsla()` and `var(--name)` (resolved against the same
theme to a depth of `MAX_VAR_DEPTH`) and returns `#rrggbb` or `#aarrggbb` (the Qt order, alpha
first). Anything else, a value over `MAX_COLOUR_LENGTH` characters, a non-string, a cycle or a
chain deeper than the limit gives the variable's default.

`ThemeTokens.from_theme(variables)` builds the frozen tokens: dark mode only (`modes.dark`
overlays the top level; every other mode is ignored), the 2 px gaps and square corners fixed, no
shadows. Variables the panel does not know are listed as key paths in `unknown_keys` and their
values are never read into the result; a key that is not a plain variable name is counted, not
named. `select_theme(payload)` picks the variables out of a `frontend/get_themes` result.

`card_style(entity_state, tokens)` is the card-mod rule of `themes/optimized.yaml:44-77`: `off`
gives the card colour (`card-off` only with `room=True`, the bubble-card room button) with
disabled-grey text, `unavailable` gives `card-unavailable`
with red text and red icon and `interactive` False (the rule's `pointer-events: none`), and any
other state, numeric ones included, gives `card-on` with the state colour (`primary-color`) as
text. The icon is the state colour only when `on`, red when unavailable and grey otherwise. The
rule's key names and the choice of grey and red variables are UNVERIFIED (agents do not read
ha-config); the fingerprint check in `importer.coverage` forces a review when the rule changes.

`flat_cards(tokens)` is the panel's own look, a deliberate departure from the theme: the card
colour and `card-on` become the page colour. The runtime applies it to every token set it takes,
so the only grey card left is a room that is off and the only red one is an unavailable card.
"""

import colorsys
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

from hapanel.engine.importer.coverage import FingerprintError, load_theme
from hapanel.engine.importer.yaml_loader import YamlLoadError

log = logging.getLogger(__name__)

MAX_VAR_DEPTH: Final = 4
MAX_COLOUR_LENGTH: Final = 64
MAX_UNKNOWN_KEYS: Final = 64
GAP: Final = 2.0
CORNER_RADIUS: Final = 0.0
THEME_FILE: Final = "themes/optimized.yaml"
THEME_NAME: Final = "optimized"

_HEX = re.compile(r"#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})")
_FUNCTION = re.compile(r"(rgba?|hsla?)\(([0-9a-zA-Z.%,/ ]{1,56})\)")
_VAR = re.compile(r"var\(\s*--([a-z0-9-]{1,48})\s*\)")
_NUMBER = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,4})?|\.[0-9]{1,4}")
_SEPARATORS = re.compile(r"\s*[,/]\s*|\s+")
_KEY = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_EPSILON = 1e-9


def _number(text: str, percent: bool = False) -> float | None:
    """A plain number, or with `percent` True a number with a % sign, as a float."""
    has_sign = text.endswith("%")
    if has_sign != percent:
        return None
    body = text[:-1] if has_sign else text
    return float(body) if _NUMBER.fullmatch(body) else None


def _byte(fraction: float) -> int:
    return max(0, min(255, int(fraction * 255 + 0.5 + _EPSILON)))


def _channel(text: str) -> float | None:
    """An rgb channel (0 to 255 or 0% to 100%) as a fraction."""
    if text.endswith("%"):
        value = _number(text, percent=True)
        return None if value is None else min(value, 100.0) / 100
    plain = _number(text)
    return None if plain is None else min(plain, 255.0) / 255


def _alpha(text: str | None) -> float | None:
    """The alpha (0 to 1 or 0% to 100%) as a fraction; None for a bad value."""
    if text is None:
        return 1.0
    if text.endswith("%"):
        value = _number(text, percent=True)
        return None if value is None else min(value, 100.0) / 100
    plain = _number(text)
    return None if plain is None else min(plain, 1.0)


def _assemble(red: float, green: float, blue: float, alpha: float) -> str:
    alpha_byte = _byte(alpha)
    body = f"{_byte(red):02x}{_byte(green):02x}{_byte(blue):02x}"
    return f"#{body}" if alpha_byte == 255 else f"#{alpha_byte:02x}{body}"


def _from_hex(text: str) -> str:
    digits = text[1:].lower()
    if len(digits) in (3, 4):
        digits = "".join(c * 2 for c in digits)
    alpha = digits[6:] or "ff"
    return f"#{digits[:6]}" if alpha == "ff" else f"#{alpha}{digits[:6]}"


def _from_function(name: str, inner: str) -> str | None:
    parts = [p for p in _SEPARATORS.split(inner.strip()) if p]
    if len(parts) not in (3, 4):
        return None
    alpha = _alpha(parts[3] if len(parts) == 4 else None)
    if alpha is None:
        return None
    if name.startswith("rgb"):
        channels = [_channel(p) for p in parts[:3]]
        if any(c is None for c in channels):
            return None
        red, green, blue = (c for c in channels if c is not None)
        return _assemble(red, green, blue, alpha)
    hue_text = parts[0][:-3] if parts[0].endswith("deg") else parts[0]
    hue = _number(hue_text)
    saturation = _number(parts[1], percent=True)
    lightness = _number(parts[2], percent=True)
    if hue is None or saturation is None or lightness is None:
        return None
    r, g, b = colorsys.hls_to_rgb(
        (hue % 360) / 360, min(lightness, 100.0) / 100, min(saturation, 100.0) / 100
    )
    return _assemble(r, g, b, alpha)


def parse_colour(
    value: object, default: str, variables: Mapping[str, Any] | None = None, *, depth: int = 0
) -> str:
    """`value` as `#rrggbb` or `#aarrggbb`, or `default` for anything not on the allowlist."""
    if not isinstance(value, str) or len(value) > MAX_COLOUR_LENGTH or not value.isascii():
        return default
    text = value.strip()
    if _HEX.fullmatch(text):
        return _from_hex(text)
    function = _FUNCTION.fullmatch(text.lower())
    if function is not None:
        return _from_function(function.group(1), function.group(2)) or default
    reference = _VAR.fullmatch(text)
    if reference is not None and variables is not None and depth < MAX_VAR_DEPTH:
        return parse_colour(variables.get(reference.group(1)), default, variables, depth=depth + 1)
    return default


# Variable name -> (field, default). The defaults are dashboard-inventory.md 4.2, already
# normalised, so a theme that sets nothing still draws the panel.
_COLOURS: Final[Mapping[str, tuple[str, str]]] = {
    "primary-color": ("primary_color", "#1a80e6"),
    "accent-color": ("accent_color", "#1a80e6"),
    "primary-text-color": ("primary_text", "#ffffff"),
    "secondary-text-color": ("secondary_text", "#bfbfbf"),
    "disabled-text-color": ("disabled_text", "#727272"),
    "divider-color": ("divider", "#333333"),
    "primary-background-color": ("page_background", "#000000"),
    "card-background-color": ("card_background", "#1a1a1a"),
    "card-on": ("card_on", "#242424"),
    "card-off": ("card_off", "#121212"),
    "card-unavailable": ("card_unavailable", "#330000"),
    "state-icon-color": ("state_icon", "#666666"),
    "state-icon-unavailable-color": ("state_icon_unavailable", "#424242"),
    "state-inactive-color": ("state_inactive", "#333333"),
    "ha-dialog-surface-background": ("dialog_surface", "#1a1a1a"),
    "mdc-dialog-scrim-color": ("dialog_scrim", "#e6000000"),
    "error-color": ("error", "#f44336"),
    # Frontend 20260930.5 defaults (hass_frontend, --success-color, --warning-color, --info-color).
    "success-color": ("success_color", "#43a047"),
    "warning-color": ("warning_color", "#ffa600"),
    "info-color": ("info_color", "#039be5"),
}
# Recognised and not used: aliases of a mapped variable, geometry the panel fixes, and the
# card-mod rule itself (replaced by `card_style`). None of these is reported as unknown.
_IGNORED: Final = frozenset(
    {
        "lovelace-background", "ha-card-background", "bubble-main-background-color",
        "ha-card-border-radius", "ha-card-border-width", "ha-card-box-shadow",
        "ha-dialog-border-radius", "ha-dialog-box-shadow", "dialog-box-shadow",
        "ha-dialog-scrim-backdrop-filter", "ha-view-sections-column-min-width",
        "ha-view-sections-column-gap", "ha-view-sections-row-gap",
        "ha-section-grid-column-gap", "ha-section-grid-row-gap", "modes",
    }
)
_CARD_MOD_PREFIX: Final = "card-mod"


def _variable_name(key: object) -> str | None:
    return key if isinstance(key, str) and _KEY.fullmatch(key) else None


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    """What the `theme` context property shows: colours, two fixed numbers, a key-path list."""

    primary_color: str = "#1a80e6"
    accent_color: str = "#1a80e6"
    primary_text: str = "#ffffff"
    secondary_text: str = "#bfbfbf"
    disabled_text: str = "#727272"
    divider: str = "#333333"
    page_background: str = "#000000"
    card_background: str = "#1a1a1a"
    card_on: str = "#242424"
    card_off: str = "#121212"
    card_unavailable: str = "#330000"
    state_icon: str = "#666666"
    state_icon_unavailable: str = "#424242"
    state_inactive: str = "#333333"
    dialog_surface: str = "#1a1a1a"
    dialog_scrim: str = "#e6000000"
    error: str = "#f44336"
    success_color: str = "#43a047"
    warning_color: str = "#ffa600"
    info_color: str = "#039be5"
    gap: float = GAP
    corner_radius: float = CORNER_RADIUS
    unknown_keys: tuple[str, ...] = ()
    unknown_count: int = 0

    @classmethod
    def from_theme(cls, variables: object) -> "ThemeTokens":
        """Tokens from one theme's variables; anything that is not a mapping gives the defaults."""
        if not isinstance(variables, Mapping):
            return cls()
        merged: dict[str, Any] = {}
        for key, value in variables.items():
            name = _variable_name(key)
            if name is not None and name != "modes":
                merged[name] = value
        modes = variables.get("modes")
        dark = modes.get("dark") if isinstance(modes, Mapping) else None
        if isinstance(dark, Mapping):
            for key, value in dark.items():
                name = _variable_name(key)
                if name is not None:
                    merged[name] = value
        fields: dict[str, Any] = {
            field: parse_colour(merged.get(name), default, merged)
            for name, (field, default) in _COLOURS.items()
        }
        named, count = _unknown_paths(variables, dark)
        return cls(**fields, unknown_keys=named, unknown_count=count)


def _is_known(key: object) -> bool:
    name = _variable_name(key)
    return name is not None and (
        name in _COLOURS or name in _IGNORED or name.startswith(_CARD_MOD_PREFIX)
    )


def _unknown_paths(variables: Mapping[Any, Any], dark: object) -> tuple[tuple[str, ...], int]:
    """Unknown key paths (named when plain, else only counted) and the number of unknown keys."""
    paths: list[str] = []
    count = 0
    groups: list[tuple[str, Mapping[Any, Any]]] = [("", variables)]
    if isinstance(dark, Mapping):
        groups.append(("modes.dark.", dark))
    for prefix, group in groups:
        for key in group:
            if _is_known(key):
                continue
            count += 1
            name = _variable_name(key)
            if name is not None:
                paths.append(prefix + name)
    return tuple(sorted(paths)[:MAX_UNKNOWN_KEYS]), count


def select_theme(payload: object) -> Mapping[str, Any]:
    """The variables of the dark default theme in a `frontend/get_themes` result, else empty.

    The theme is `default_dark_theme`, or `default_theme` when that is unset; a name that is not
    a key of `themes` gives an empty mapping (the built-in HA theme sets no variables here).
    """
    if not isinstance(payload, Mapping):
        return {}
    themes = payload.get("themes")
    if not isinstance(themes, Mapping):
        return {}
    for key in ("default_dark_theme", "default_theme"):
        name = payload.get(key)
        if isinstance(name, str) and name in themes:
            chosen = themes[name]
            return chosen if isinstance(chosen, Mapping) else {}
    return {}


@dataclass(frozen=True, slots=True)
class CardStyle:
    """What one card draws: colours from the tokens, and whether a press gives feedback."""

    background: str
    text: str
    icon: str
    dimmed: bool
    interactive: bool
    name_text: str  # the tile name colour
    state_text: str  # the tile state line colour


# The frontend's named colours (color.globals.ts of frontend 20260826.7).
_NAMED: Final = {
    "red": "#f44336", "pink": "#e91e63", "purple": "#926bc7", "deep-purple": "#6e41ab",
    "indigo": "#3f51b5", "blue": "#2196f3", "light-blue": "#03a9f4", "cyan": "#00bcd4",
    "teal": "#009688", "green": "#4caf50", "light-green": "#8bc34a", "lime": "#cddc39",
    "yellow": "#ffeb3b", "amber": "#ffc107", "orange": "#ff9800", "deep-orange": "#ff6f22",
    "brown": "#795548", "light-grey": "#bdbdbd", "grey": "#9e9e9e", "dark-grey": "#606060",
    "blue-grey": "#607d8b", "black": "#000000", "white": "#ffffff",
}


def named_colour(value: object, tokens: ThemeTokens) -> str | None:
    """A card's `color` option: a colour name or an allowlisted colour; None for `state`, `none`
    and anything else, which leave the card's own rule."""
    if not isinstance(value, str):
        return None
    name = value.strip().lower().replace("_", "-")
    if name == "primary":
        return tokens.primary_color
    if name == "accent":
        return tokens.accent_color
    if name == "disabled":
        return tokens.disabled_text
    if name == "primary-text":
        return tokens.primary_text
    if name == "secondary-text":
        return tokens.secondary_text
    return _NAMED.get(name) or parse_colour(value, "") or None


def flat_cards(tokens: ThemeTokens) -> ThemeTokens:
    """The panel's own look: every card on the page colour. `card_off` stays for rooms."""
    page = tokens.page_background
    return replace(tokens, card_background=page, card_on=page)


def card_style(entity_state: Any, tokens: ThemeTokens, *, room: bool = False) -> CardStyle:
    """The card-mod rule for one entity state (an `EntityState`, a state string or None).

    `room` is a bubble-card room button: the only card that keeps `card_off` while it is off."""
    raw = getattr(entity_state, "state", entity_state)
    state = raw if isinstance(raw, str) else "unknown"
    if state == "off":
        return CardStyle(
            tokens.card_off if room else tokens.card_background,
            tokens.disabled_text,
            tokens.state_icon,
            dimmed=True,
            interactive=True,
            name_text=tokens.disabled_text,
            state_text=tokens.disabled_text,
        )
    if state == "unavailable":
        return CardStyle(
            tokens.card_unavailable,
            tokens.disabled_text,
            tokens.state_icon,
            dimmed=True,
            interactive=False,
            name_text=tokens.disabled_text,
            state_text=tokens.disabled_text,
        )
    icon = tokens.primary_color if state == "on" else tokens.state_icon
    return CardStyle(
        tokens.card_on,
        tokens.primary_color,
        icon,
        dimmed=False,
        interactive=True,
        name_text=tokens.primary_text,
        state_text=tokens.secondary_text,
    )


def load_fake_tokens(root: str | Path) -> ThemeTokens:
    """Tokens for fake mode: `themes/optimized.yaml` under a scenario root, else the defaults.

    The file is read by the offline loader (`coverage.load_theme`), so `!secret` is refused and
    nothing outside `root` is read. A missing file, a missing `optimized` theme or an unreadable
    file gives the defaults; the log names only the exception class.
    """
    if not (Path(root) / THEME_FILE).is_file():
        return ThemeTokens()
    try:
        return ThemeTokens.from_theme(load_theme(root, THEME_NAME, THEME_FILE))
    except (FingerprintError, YamlLoadError) as exc:
        log.warning("theme file not used: %s", type(exc).__name__)
        return ThemeTokens()
