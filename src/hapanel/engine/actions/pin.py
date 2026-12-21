"""The optional panel PIN (PLAN.md 10.3, D15): an Argon2id hash and a persisted failure count.

`read_pin_hash(env)` reads the hash from `$CREDENTIALS_DIRECTORY/hapanel-pin`, which
`hapanel-set-pin` writes and the unit imports. No file means no PIN: a call that needs one is
refused, never waved through.

`PinGuard.verify` counts the attempt on disk before it checks the PIN, so pulling the power cannot
save an attempt; a right PIN clears the count. After `FREE_FAILURES` failures the guard locks for
60 s, doubling with each further failure up to one hour. The lock runs on the monotonic clock. A
restart keeps the count and starts the lock again in full, so it needs no wall clock (the Pi has
no battery-backed one). A count file that cannot be read counts as `FREE_FAILURES`, and one that
cannot be written refuses the attempt.

The PIN is never stored, logged or put in an exception. It never unlocks the LOCKED layer. It
stops a person at an intact panel and nothing else: the token can still call the service.
"""

import asyncio
import enum
import json
import logging
import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path

from hapanel.engine.config import CREDENTIALS_DIRECTORY_VAR

log = logging.getLogger(__name__)

PIN_CREDENTIAL = "hapanel-pin"
ATTEMPTS_FILE = "pin-attempts.json"
PIN_SHAPE = re.compile(r"[0-9]{4,12}")
FREE_FAILURES = 5
LOCK_SECONDS = 60.0
MAX_LOCK_SECONDS = 3600.0
_VERSION = 1
_MAX_HASH_BYTES = 512
_HASH_SHAPE = re.compile(
    r"\$argon2id\$v=19\$m=\d{1,7},t=\d{1,3},p=\d{1,3}\$[A-Za-z0-9+/]+\$[A-Za-z0-9+/]+"
)

Check = Callable[[str, str], bool]


class PinResult(enum.Enum):
    RIGHT = "right"
    WRONG = "wrong"
    LOCKED = "locked"
    FAILED = "failed"  # the count could not be saved, or the check itself failed


def hash_pin(pin: str) -> str:
    from argon2 import PasswordHasher

    return str(PasswordHasher().hash(pin))


def check_pin(hashed: str, pin: str) -> bool:
    from argon2 import PasswordHasher
    from argon2.exceptions import VerifyMismatchError

    try:
        return bool(PasswordHasher().verify(hashed, pin))
    except VerifyMismatchError:
        return False


def valid_hash(text: str) -> bool:
    return _HASH_SHAPE.fullmatch(text) is not None


def read_pin_hash(env: Mapping[str, str]) -> str | None:
    """The credential's hash, or None when there is none or it is not an Argon2id hash."""
    directory = env.get(CREDENTIALS_DIRECTORY_VAR)
    if not directory:
        return None
    try:
        with (Path(directory) / PIN_CREDENTIAL).open("rb") as handle:
            blob = handle.read(_MAX_HASH_BYTES + 1)
        text = blob.decode("ascii").strip()
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError):
        text = ""
    if len(text) > _MAX_HASH_BYTES or not valid_hash(text):
        log.error("the PIN credential is unusable; calls that need a PIN are refused")
        return None
    return text


class PinGuard:
    def __init__(
        self, hashed: str, path: Path, clock: Callable[[], float], check: Check = check_pin
    ) -> None:
        self._hash = hashed
        self._path = path
        self._clock = clock
        self._check = check
        self._busy = False
        self._failures = self._load()
        self._until = clock() + self._lock_length()

    def __repr__(self) -> str:
        return "PinGuard()"

    def locked_for(self) -> float:
        """Seconds until the next attempt is allowed; 0 when it is allowed now."""
        return max(0.0, self._until - self._clock())

    async def verify(self, pin: str) -> PinResult:
        if self._busy or self.locked_for() > 0:
            return PinResult.LOCKED
        self._busy = True
        try:
            self._failures += 1
            if not self._save():
                return PinResult.FAILED
            right = PIN_SHAPE.fullmatch(pin) is not None and await asyncio.to_thread(
                self._check, self._hash, pin
            )
        except Exception as error:
            log.error("the PIN check failed: %s", type(error).__name__)
            return PinResult.FAILED
        finally:
            self._busy = False
            self._until = self._clock() + self._lock_length()
        if not right:
            log.warning("wrong panel PIN, %d in a row", self._failures)
            return PinResult.WRONG
        self._failures = 0
        self._until = self._clock()
        self._save()
        return PinResult.RIGHT

    def _lock_length(self) -> float:
        over = self._failures - FREE_FAILURES
        if over < 0:
            return 0.0
        return float(min(MAX_LOCK_SECONDS, LOCK_SECONDS * 2 ** min(over, 10)))

    def _load(self) -> int:
        try:
            data = json.loads(self._path.read_bytes())
            count = data["failures"]
            if data["version"] != _VERSION or type(count) is not int or count < 0:
                raise ValueError
            return count
        except FileNotFoundError:
            return 0
        except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
            log.error("%s is unreadable (%s)", ATTEMPTS_FILE, type(error).__name__)
            return FREE_FAILURES

    def _save(self) -> bool:
        tmp = self._path.with_name(f".{self._path.name}.tmp")
        try:
            with tmp.open("w", encoding="ascii") as handle:
                json.dump({"version": _VERSION, "failures": self._failures}, handle)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self._path)
        except OSError as error:
            log.error("%s was not saved (%s)", ATTEMPTS_FILE, type(error).__name__)
            return False
        return True
