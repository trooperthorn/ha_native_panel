"""`hapanel-set-pin`: set or remove the panel PIN (PLAN.md 10.3, D15).

The PIN (4 to 12 digits) is read twice without echo from a terminal, or once from a pipe, never
from argv or the environment. Only its Argon2id hash is written, as root with mode 0600, to
/etc/credstore/hapanel-pin, which hapanel.service imports. `--clear` removes the file: calls that
need a PIN are then refused. The running panel keeps the old PIN until it restarts, so the command
restarts hapanel.service when it is active, unless `--no-restart` is given.

Every message is fixed text; nothing echoes the input. Exit codes: 0 done, 1 refused or failed,
2 usage error.
"""

import getpass
import os
import sys
import warnings
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from hapanel.engine.actions.pin import PIN_SHAPE, hash_pin, valid_hash
from hapanel.settoken import (
    NO_RESTART,
    PANEL_SERVICE,
    Runner,
    _fsync_dir,
    _write_atomic,
    run_command,
)

DEFAULT_TARGET = Path("/etc/credstore/hapanel-pin")
CLEAR = "--clear"
MAX_INPUT_CHARS = 64

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

_REAL_GETEUID: Callable[[], int] | None = getattr(os, "geteuid", None)


def _read_pin(stdin: TextIO, stderr: TextIO) -> str | None:
    """The PIN, or None after a fixed message."""
    try:
        if stdin.isatty():
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                pin = getpass.getpass("New PIN (not shown): ", stream=stderr)
                again = getpass.getpass("Again: ", stream=stderr)
            if pin != again:
                print("refused: the two entries differ", file=stderr)
                return None
        else:
            pin = stdin.read(MAX_INPUT_CHARS).strip()
    except getpass.GetPassWarning:
        print("refused: the terminal cannot hide the input", file=stderr)
        return None
    except (EOFError, KeyboardInterrupt, OSError, ValueError):
        print("refused: no PIN was read", file=stderr)
        return None
    if not PIN_SHAPE.fullmatch(pin):
        print("refused: a PIN is 4 to 12 digits", file=stderr)
        return None
    return pin


def main(
    argv: Sequence[str],
    stdin: TextIO,
    stdout: TextIO,
    stderr: TextIO,
    *,
    target: Path = DEFAULT_TARGET,
    runner: Runner = run_command,
    geteuid: Callable[[], int] | None = _REAL_GETEUID,
    hasher: Callable[[str], str] = hash_pin,
) -> int:
    options = list(argv)
    if len(set(options)) != len(options) or not set(options) <= {CLEAR, NO_RESTART}:
        print(
            f"usage: hapanel-set-pin [{CLEAR}] [{NO_RESTART}]  "
            "(the PIN is read from standard input)",
            file=stderr,
        )
        return EXIT_USAGE
    if geteuid is None or geteuid() != 0:
        print("refused: run as root", file=stderr)
        return EXIT_FAILED
    if target.is_symlink():
        print("refused: the target is a symbolic link", file=stderr)
        return EXIT_FAILED
    try:
        if CLEAR in options:
            target.unlink(missing_ok=True)
            print("PIN removed; calls that need one are refused", file=stdout)
        else:
            pin = _read_pin(stdin, stderr)
            if pin is None:
                return EXIT_FAILED
            hashed = hasher(pin)
            if not valid_hash(hashed):
                print("failed: the hash has an unexpected shape", file=stderr)
                return EXIT_FAILED
            _write_atomic(target, hashed)
            print("PIN hash written", file=stdout)
        if target.parent.exists():
            _fsync_dir(target.parent)
    except OSError as error:
        print(f"failed: could not change the PIN file ({type(error).__name__})", file=stderr)
        return EXIT_FAILED
    if NO_RESTART in options:
        print(f"restart skipped; to apply: systemctl try-restart {PANEL_SERVICE}", file=stdout)
        return EXIT_OK
    if runner(["systemctl", "try-restart", PANEL_SERVICE]) != 0:
        print("failed: the PIN file is changed but the panel did not restart", file=stderr)
        return EXIT_FAILED
    print("panel restarted if it was running", file=stdout)
    return EXIT_OK


def entry() -> None:
    """Console script entry point."""
    sys.exit(main(sys.argv[1:], sys.stdin, sys.stdout, sys.stderr))
