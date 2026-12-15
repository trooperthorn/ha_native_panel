"""Minimal state text (GUI-DESIGN.md E13, M3.2).

state_text(state, registry_entry) gives the text a card shows for an entity state: a numeric
state with the registry's display_precision and the unit_of_measurement attribute, "On" and
"Off", "Unavailable", "Unknown", and any other state verbatim. Translations, timestamps and
device-class wording wait for M3.4. The result is plain text for a Text.PlainText item: control
characters become spaces and the length is capped, so a hostile state cannot flood a card.
Non-finite numbers ("nan", "inf") are not numbers here; they are shown as text, capped.
"""

import math
import re

from hapanel.engine.ha.registries import EntityEntry
from hapanel.engine.ha.store import EntityState

MAX_TEXT = 64
MAX_UNIT = 16
_NUMBER = re.compile(r"[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?")
_NO_BLANK_UNITS = frozenset({"%"})
_WORDS = {"on": "On", "off": "Off", "unavailable": "Unavailable", "unknown": "Unknown"}


def clean_text(text: str, limit: int) -> str:
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    return text if len(text) <= limit else text[: limit - 3] + "..."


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


def state_text(state: EntityState, registry_entry: EntityEntry | None = None) -> str:
    """The display text for state; registry_entry may be None."""
    raw = state.state
    word = _WORDS.get(raw)
    if word is not None:
        return word
    precision = registry_entry.display_precision if registry_entry is not None else None
    number = _number(raw.strip(), precision)
    if number is None:
        return clean_text(raw, MAX_TEXT)
    unit = state.attributes.get("unit_of_measurement")
    if not isinstance(unit, str) or not unit.strip():
        return number
    unit = clean_text(unit.strip(), MAX_UNIT)
    return clean_text(number + ("" if unit in _NO_BLANK_UNITS else " ") + unit, MAX_TEXT)
