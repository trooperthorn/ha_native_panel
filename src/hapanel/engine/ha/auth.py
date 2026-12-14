"""Authentication-failure latch and local token expiry (PLAN.md 3.2, 4.1, 4.10).

The latch persists the fact that Home Assistant rejected the current token, so a restart
loop cannot spend login attempts toward the IP ban. The file holds a SHA-256 fingerprint
prefix and a UTC time, never the token. Installing a new token changes the fingerprint,
which clears the effect. A latch file that cannot be read fails closed.

Nothing here logs or raises with the token text.
"""

import base64
import binascii
import hashlib
import json
import logging
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_LATCH_PATH = Path("/var/lib/hapanel/auth-latch.json")
BANNER_DAYS = 30
_FINGERPRINT_LEN = 16


def token_fingerprint(token: str) -> str:
    """Return the first 16 hex characters of the SHA-256 of the token."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:_FINGERPRINT_LEN]


class AuthLatch:
    """File-backed latch naming the token fingerprint that Home Assistant rejected."""

    def __init__(self, path: Path = DEFAULT_LATCH_PATH) -> None:
        self._path = path

    def __repr__(self) -> str:
        return f"AuthLatch(path={str(self._path)!r})"

    def is_latched_for(self, token: str) -> bool:
        """True if the latch names this token, or if the latch file cannot be trusted."""
        try:
            raw = self._path.read_bytes()
        except FileNotFoundError:
            return False
        except OSError as exc:
            log.error("auth latch unreadable (%s); treating as latched", type(exc).__name__)
            return True
        try:
            data = json.loads(raw)
            stored = data["fingerprint"]
            if not isinstance(stored, str):
                raise TypeError("fingerprint is not a string")
        except (ValueError, KeyError, TypeError, RecursionError) as exc:
            log.error("auth latch corrupt (%s); treating as latched", type(exc).__name__)
            return True
        return stored == token_fingerprint(token)

    def latch(self, token: str, now: datetime) -> None:
        """Record that this token was rejected. The write is atomic."""
        payload = {
            "fingerprint": token_fingerprint(token),
            "latched_at": now.astimezone(UTC).isoformat(),
        }
        data = (json.dumps(payload) + "\n").encode("ascii")
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=self._path.parent, prefix=".auth-latch-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        # Make the rename durable. Windows has no O_DIRECTORY and keeps the plain replace.
        if hasattr(os, "O_DIRECTORY"):
            dfd = os.open(self._path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)

    def clear(self) -> None:
        """Remove the latch. A missing file is already clear."""
        self._path.unlink(missing_ok=True)


def token_expiry(token: str) -> datetime | None:
    """Return the JWT exp claim as an aware UTC time, or None if absent or unreadable.

    The signature is not verified: this only drives the on-screen banner.
    """
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4))
        claims = json.loads(payload)
    except (binascii.Error, ValueError):
        return None
    if not isinstance(claims, dict):
        return None
    exp = claims.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, int | float):
        return None
    try:
        return datetime.fromtimestamp(exp, tz=UTC)
    except (OverflowError, OSError, ValueError):
        return None


def days_until_expiry(token: str, now: datetime) -> int | None:
    """Whole days left before the token expires (negative once expired), or None if unknown.

    The banner shows when this is at most BANNER_DAYS. `now` must be timezone-aware.
    """
    expiry = token_expiry(token)
    if expiry is None:
        return None
    return (expiry - now).days
