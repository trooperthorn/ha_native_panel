"""`hapanel-set-token`: install the Home Assistant token from stdin (PLAN.md 12.5, C5, C7).

The token is read without echo from a terminal, or from a pipe, never from argv or the
environment. Its shape is checked (three base64url segments, JSON object header and payload,
a finite numeric `exp`) and only the days left are reported. An expired token is refused and
the existing file and latch are left alone, so pasting an old token cannot break a working
install. The file is written atomically as
root with mode 0600, any auth latch is removed, and the service restarts only when it is
enabled (D37): reset-failed first, then restart, because try-restart would leave a unit that
the latch (exit 5), the admin refusal (exit 7) or StartLimitBurst left failed. Two units can
carry the token, hapanel.service and hapanel-shadow.service; only `systemctl is-enabled` counts
(default, open to change). Both are queried after the checks and before anything is written:
if both are enabled the command refuses and changes nothing, and if neither is enabled it
installs the token and says how to enable either. `--no-restart` skips the queries and the
restart.

Every message here is fixed text. Nothing echoes the input, an exception message or the
token's fingerprint.

Exit codes: 0 installed, 1 refused or failed (a failed restart or a latch that could not be
removed leaves the token already installed, a refusal because both units are enabled
or systemctl did not answer writes nothing), 2 usage error.
"""

import base64
import binascii
import getpass
import json
import os
import re
import secrets
import subprocess
import sys
import warnings
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from hapanel.engine.ha.auth import DEFAULT_LATCH_PATH, AuthLatch, days_until_expiry, token_expiry

DEFAULT_TARGET = Path("/etc/credstore/hapanel-ha-token")
PANEL_SERVICE = "hapanel.service"
SHADOW_SERVICE = "hapanel-shadow.service"
NO_RESTART = "--no-restart"
CANNOT_RUN = 127  # what run_command returns when the command cannot run or times out
MAX_INPUT_CHARS = 8192
_SEGMENT = re.compile(r"[A-Za-z0-9_-]+")
_SYSTEMCTL_TIMEOUT_S = 60

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

Runner = Callable[[Sequence[str]], int]
_REAL_GETEUID: Callable[[], int] | None = getattr(os, "geteuid", None)


def run_command(argv: Sequence[str]) -> int:
    """Run a command with no shell and return its exit code (127 if it cannot run)."""
    try:
        return subprocess.run(  # noqa: S603
            list(argv), check=False, timeout=_SYSTEMCTL_TIMEOUT_S
        ).returncode
    except (OSError, subprocess.SubprocessError):
        return CANNOT_RUN


def _read_token(stdin: TextIO, stderr: TextIO) -> str | None:
    """Return the raw input, or None (after a fixed message) if none could be read."""
    if stdin.isatty():
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                return getpass.getpass("Token (not shown): ", stream=stderr)
        except getpass.GetPassWarning:
            print("refused: the terminal cannot hide the input", file=stderr)
        except (EOFError, KeyboardInterrupt, OSError):
            print("refused: no token was read", file=stderr)
        return None
    try:
        raw = stdin.read(MAX_INPUT_CHARS + 1)
    except (OSError, ValueError):
        print("refused: no token was read", file=stderr)
        return None
    return raw


def _decodes_to_object(segment: str) -> bool:
    try:
        decoded = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    except (binascii.Error, ValueError, RecursionError):
        return False
    return isinstance(decoded, dict)


def _shape_ok(token: str) -> bool:
    parts = token.split(".")
    if len(parts) != 3 or not all(_SEGMENT.fullmatch(part) for part in parts):
        return False
    if not (_decodes_to_object(parts[0]) and _decodes_to_object(parts[1])):
        return False
    return token_expiry(token) is not None


def _fsync_dir(directory: Path) -> None:
    # Windows has no O_DIRECTORY; the plain replace stands there.
    if hasattr(os, "O_DIRECTORY"):
        dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


def _write_atomic(target: Path, token: str) -> None:
    parent = target.parent
    if not parent.exists():
        parent.mkdir(mode=0o700, parents=True)
        parent.chmod(0o700)
    tmp = parent / f".{target.name}.{secrets.token_hex(8)}.tmp"
    flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            if hasattr(os, "fchown"):
                os.fchown(handle.fileno(), 0, 0)
            handle.write((token + "\n").encode("ascii"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def main(
    argv: Sequence[str],
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
    *,
    target: Path = DEFAULT_TARGET,
    latch_path: Path = DEFAULT_LATCH_PATH,
    runner: Runner = run_command,
    geteuid: Callable[[], int] | None = _REAL_GETEUID,
) -> int:
    """Install the token read from stdin. See the module text for the steps and exit codes."""
    if list(argv) not in ([], [NO_RESTART]):
        print(
            f"usage: hapanel-set-token [{NO_RESTART}]  (the token is read from standard input)",
            file=stderr,
        )
        return EXIT_USAGE
    restart = NO_RESTART not in argv
    if geteuid is None or geteuid() != 0:
        print("refused: run as root", file=stderr)
        return EXIT_FAILED
    raw = _read_token(stdin, stderr)
    if raw is None:
        return EXIT_FAILED
    token = raw.strip()
    if len(raw) > MAX_INPUT_CHARS or not token.isascii() or not _shape_ok(token):
        print("refused: the input is not a token of the expected shape", file=stderr)
        return EXIT_FAILED
    if target.is_symlink():
        print("refused: the target is a symbolic link", file=stderr)
        return EXIT_FAILED
    days = days_until_expiry(token, datetime.now(UTC))
    if days is None or days < 0:
        print("refused: the token has expired", file=stderr)
        return EXIT_FAILED
    print(f"token shape ok, expires in {days} days", file=stdout)
    unit: str | None = None
    if restart:
        codes = [
            runner(["systemctl", "is-enabled", "--quiet", name])
            for name in (PANEL_SERVICE, SHADOW_SERVICE)
        ]
        if CANNOT_RUN in codes:
            print(
                "refused: systemctl did not answer, nothing written; use --no-restart to install "
                "the token without it",
                file=stderr,
            )
            return EXIT_FAILED
        panel_on, shadow_on = (code == 0 for code in codes)
        if panel_on and shadow_on:
            print(
                f"refused: both {PANEL_SERVICE} and {SHADOW_SERVICE} are enabled; "
                "disable one with: systemctl disable <unit>, then run this command again",
                file=stderr,
            )
            return EXIT_FAILED
        unit = PANEL_SERVICE if panel_on else SHADOW_SERVICE if shadow_on else None
    try:
        _write_atomic(target, token)
    except OSError as exc:
        print(f"failed: could not write the token file ({type(exc).__name__})", file=stderr)
        return EXIT_FAILED
    try:
        _fsync_dir(target.parent)
    except OSError:
        print("warning: token file written but the directory sync failed", file=stderr)
    print("token file written", file=stdout)
    try:
        AuthLatch(latch_path).clear()
    except OSError:
        print(
            "failed: the token is installed but the auth latch could not be removed; "
            "delete /var/lib/hapanel/auth-latch.json",
            file=stderr,
        )
        return EXIT_FAILED
    if not restart:
        print(
            "restart skipped (--no-restart); to apply, run these for the unit you use: "
            f"systemctl reset-failed {PANEL_SERVICE}; systemctl restart {PANEL_SERVICE} "
            f"(panel), or systemctl reset-failed {SHADOW_SERVICE}; "
            f"systemctl restart {SHADOW_SERVICE} (shadow)",
            file=stdout,
        )
        return EXIT_OK
    if unit is None:
        print(
            "neither unit is enabled, nothing restarted; enable the one you use with: "
            f"systemctl enable --now {PANEL_SERVICE} or systemctl enable --now {SHADOW_SERVICE}",
            file=stdout,
        )
        return EXIT_OK
    runner(["systemctl", "reset-failed", unit])
    if runner(["systemctl", "restart", unit]) != 0:
        print("failed: the token is installed but the service did not restart", file=stderr)
        return EXIT_FAILED
    print("service restarted", file=stdout)
    return EXIT_OK


def entry() -> None:
    """Console script entry point."""
    sys.exit(main(sys.argv[1:], sys.stdin, sys.stdout, sys.stderr))
