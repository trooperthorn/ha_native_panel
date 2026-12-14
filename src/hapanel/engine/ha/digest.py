"""Spot-check digests for the store-equals-HA checks (PLAN.md 14.2, M2).

A digest is the first 12 hex characters of SHA-256 over the entity id, the state and the
last_changed time, joined by newlines. last_changed is written one way only: UTC, ISO 8601, six
fractional digits and a +00:00 offset, built from the epoch seconds the store holds. Whatever a
person types for `hapanel digest` goes through the same parse and format as the store's value, so
Developer Tools text and a stored value give the same prefix. Nothing but the prefix is logged.
A state with few possible values can be guessed from its digest, so this is for the bench only.
"""

import hashlib
from collections.abc import Iterable
from datetime import UTC, datetime

from hapanel.engine.ha.session import validate_entity_ids
from hapanel.engine.ha.store import EntityState

MAX_DIGEST_IDS = 20
PREFIX_LEN = 12


def is_entity_id(value: str) -> bool:
    """True for a lowercase entity id in Home Assistant's form; the case is not folded."""
    try:
        return validate_entity_ids([value]) == [value]
    except ValueError:
        return False


def check_digest_ids(ids: Iterable[str]) -> list[str]:
    """The ids as a list, de-duplicated. Raises ValueError with a fixed text, never an id."""
    out: list[str] = []
    for value in ids:
        if not is_entity_id(value):
            raise ValueError("invalid entity id")
        if value not in out:
            out.append(value)
    if len(out) > MAX_DIGEST_IDS:
        raise ValueError(f"at most {MAX_DIGEST_IDS} entity ids")
    return out


def format_last_changed(epoch: float) -> str:
    """Epoch seconds as UTC ISO 8601 with microseconds."""
    moment = datetime.fromtimestamp(round(epoch * 1_000_000) / 1_000_000, UTC)
    return moment.isoformat(timespec="microseconds")


def parse_last_changed(text: str) -> float:
    """An ISO 8601 time as epoch seconds; a time with no offset is read as UTC, as the store does.

    Raises ValueError with a fixed text.
    """
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise ValueError("invalid last_changed") from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.timestamp()


def digest_prefix(entity_id: str, state: str, last_changed: str) -> str:
    """The prefix for a canonical last_changed text (see format_last_changed)."""
    data = "\n".join((entity_id, state, last_changed)).encode("utf-8")
    return hashlib.sha256(data).hexdigest()[:PREFIX_LEN]


def digest_of_text(entity_id: str, state: str, last_changed: str) -> str:
    """The prefix for what Developer Tools shows. Raises ValueError with a fixed text."""
    if not is_entity_id(entity_id):
        raise ValueError("invalid entity id")
    return digest_prefix(entity_id, state, format_last_changed(parse_last_changed(last_changed)))


def digest_of_state(entity: EntityState) -> str:
    """The prefix for a stored state."""
    return digest_prefix(entity.entity_id, entity.state, format_last_changed(entity.last_changed))
