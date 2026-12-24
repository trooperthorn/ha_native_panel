"""Minimal state text (GUI-DESIGN.md E13, M3.2).

state_text(state, registry_entry, translations) gives the text a card shows for an entity state:
a numeric state with the registry's display_precision and the unit_of_measurement attribute,
"On" and "Off", "Unavailable", "Unknown", and any other state verbatim. With a Translations
table (E9) a non-numeric state shows its translated name first. Timestamps, durations and
currency wait. The result is plain text for a Text.PlainText item: control characters become
spaces and the length is capped, so a hostile state cannot flood a card.
Non-finite numbers ("nan", "inf") are not numbers here; they are shown as text, capped.
"""

import math
import re

from hapanel.engine.ha.registries import EntityEntry
from hapanel.engine.ha.store import EntityState
from hapanel.engine.translations import Translations

MAX_TEXT = 64
MAX_UNIT = 16
_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_NO_BLANK_UNITS = frozenset({"%"})
# A zero with a minus sign that stands alone, not in "-0.05", "-00:30" or "unit-0". A state and a
# text attribute follow the rule.
_MINUS_ZERO = re.compile(r"(?<!\S)-(?=0+(?:\.0*)?(?![\d.:]))")
_WORDS = {"on": "On", "off": "Off", "unavailable": "Unavailable", "unknown": "Unknown"}


def clean_text(text: str, limit: int) -> str:
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def unsigned_zeros(text: str) -> str:
    """The text with a zero written without a minus sign."""
    return _MINUS_ZERO.sub("", text)


def _grouped(number: str) -> str:
    """The number with a comma between its thousands; one with an exponent stays as it is."""
    sign = number[:1] if number[:1] in "+-" else ""
    whole, point, rest = number[len(sign):].partition(".")
    return f"{sign}{int(whole):,}{point}{rest}" if whole.isdecimal() and len(whole) > 3 else number


def _number(text: str, precision: int | None) -> str | None:
    """The numeric text, or None when text is not a finite number."""
    if len(text) > MAX_TEXT or not _NUMBER.fullmatch(text):
        return None
    value = float(text)
    if not math.isfinite(value):
        return None
    if precision is None:
        return text
    shown = f"{value:.{precision}f}"
    if len(shown) > MAX_TEXT:
        return None
    if float(shown) == 0:
        shown = shown.lstrip("-")
    return shown


def measure_text(value: object, unit: object, precision: int | None = None) -> str:
    """An attribute number with its unit, e.g. 21.5 and "C" give "21.5 C"; "" when `value` is not
    a finite number (a bool is not one). `precision` rounds as for a state; "%" takes no blank."""
    if isinstance(value, bool) or not isinstance(value, int | float | str):
        return ""
    number = _number(str(value).strip(), precision)
    if number is None:
        return ""
    if not isinstance(unit, str) or not unit.strip():
        return number
    return _with_unit(number, unit)


def _with_unit(number: str, unit: str) -> str:
    unit = clean_text(unit.strip(), MAX_UNIT)
    # The owner's choice: the frontend keeps W.
    if unit == "W" and "e" not in number.lower() and abs(float(number)) >= 1000:
        number, unit = f"{float(number) / 1000:.1f}", "kW"
    return clean_text(
        _grouped(number) + ("" if unit in _NO_BLANK_UNITS else " ") + unit, MAX_TEXT
    )


def state_text(
    state: EntityState,
    registry_entry: EntityEntry | None = None,
    translations: Translations | None = None,
) -> str:
    """The display text for state; registry_entry and translations may be None."""
    raw = unsigned_zeros(state.state)
    if raw in ("unavailable", "unknown"):
        return _WORDS[raw]
    precision = registry_entry.display_precision if registry_entry is not None else None
    number = _number(raw.strip(), precision)
    if number is None:
        if translations is not None:
            device_class = state.attributes.get("device_class")
            translated = translations.state(
                state.entity_id,
                registry_entry,
                device_class if isinstance(device_class, str) else None,
                raw,
            )
            if translated is not None:
                return clean_text(translated, MAX_TEXT)
        word = _WORDS.get(raw)
        return word if word is not None else clean_text(raw, MAX_TEXT)
    unit = state.attributes.get("unit_of_measurement")
    if not isinstance(unit, str) or not unit.strip():
        # Only a measured value is grouped; a bare number may be a year or a code.
        return _grouped(number) if "state_class" in state.attributes else number
    return _with_unit(number, unit)
