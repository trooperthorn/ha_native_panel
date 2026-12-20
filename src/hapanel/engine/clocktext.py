"""Clock text: the time, the long date and the zone they are read in (GUI-DESIGN.md 6, D43).

Pure functions over an aware `datetime`; no clock of their own, no locale, no Qt. The English day
and month names are fixed here so a host locale never changes the text. The clock card
(`present.views.clock_view`) and the LIMITED screen (`ui.layer_model`) both format through this
module, so they show the same text.

Zone rule (D43): the card's own `time_zone` if it names a zone the host knows, else Home
Assistant's `time_zone` from `get_config` once known, else the host's local zone. A name that
is not a plain zone key (an absolute path, `..`, odd characters, too long) is never handed to
`zoneinfo`. A zone that fails to load counts as unknown, never as an error.
"""

import re
from datetime import datetime, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo

MAX_ZONE_NAME = 64
TIME_FORMAT_24 = "24"
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip
_ZONE_KEY = re.compile(r"[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+){0,2}")


def _open_zone(key: str) -> tzinfo:
    """Where a zone name becomes a zone; a test replaces it when the host has no tz database."""
    return ZoneInfo(key)


@lru_cache(maxsize=32)
def _zone(key: str) -> tzinfo | None:
    try:
        return _open_zone(key)
    except (ValueError, OSError, KeyError):  # ZoneInfoNotFoundError is a KeyError
        return None


def load_zone(name: object) -> tzinfo | None:
    """The zone for an IANA key, or None when it is not a string, not a plain key or not known."""
    if not isinstance(name, str) or len(name) > MAX_ZONE_NAME or not _ZONE_KEY.fullmatch(name):
        return None
    return _zone(name)


def resolve_zone(card_zone: object, ha_zone: object) -> tzinfo | None:
    """The card's zone, else Home Assistant's, else None (the host's local zone)."""
    return load_zone(card_zone) or load_zone(ha_zone)


def local_time(now: datetime, zone: tzinfo | None) -> datetime:
    """`now` read in `zone`, or in the host's local zone when `zone` is None."""
    return now.astimezone(zone)


def time_text(local: datetime, time_format: object = None, seconds: bool = False) -> str:
    """The time: 24 hour "17:05" when `time_format` is "24", else 12 hour "5:05 PM"."""
    tail = f":{local.second:02d}" if seconds else ""
    if time_format == TIME_FORMAT_24:
        return f"{local.hour:02d}:{local.minute:02d}{tail}"
    suffix = "AM" if local.hour < 12 else "PM"
    return f"{local.hour % 12 or 12}:{local.minute:02d}{tail} {suffix}"


def date_text(local: datetime) -> str:
    """The long date in English, e.g. "Monday, December 14"."""
    return f"{_DAYS[local.weekday()]}, {_MONTHS[local.month - 1]} {local.day}"
