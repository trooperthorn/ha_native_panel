"""Coverage check for the ha-config repository, run by the pre-push hook (PLAN.md 5.5).

Runs `hapanel import` for every dashboard named in check.toml, the ratchet against each
dashboard's baseline and the card-mod fingerprint check, by calling `hapanel.cli.main`
in-process. It reads only files under `dashboards/` and `themes/` of the checkout; a configured
path outside those two directories is refused. It prints counts, types, paths and reasons only:
the output of hapanel is filtered to the lines known to hold nothing else, so no file content and
no value from a failed load is echoed.

check.toml (next to this file; fill it in, no real path is committed):

    root = "/path/to/ha-config"          # optional; default is the current directory
    theme = "themes/optimized.yaml"      # themes file, under themes/
    theme_name = "optimized"             # theme name inside that file

    [[dashboard]]
    name = "Overview"
    path = "dashboards/overview.yaml"    # under dashboards/
    baseline = "baseline-overview.json"  # recorded report, inside the check.toml folder

Baselines are read from the check.toml folder; a baseline that resolves outside it is refused.
The recorded card-mod fingerprint is always the committed tools/card_mod_fingerprint.txt.

Exit code 0 when every check passes, 1 otherwise.
"""

import argparse
import contextlib
import io
import sys
import tempfile
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from hapanel import cli

FINGERPRINT = Path(__file__).resolve().parent.parent / "card_mod_fingerprint.txt"
ALLOWED_DIRS = ("dashboards", "themes")
_SAFE_PREFIXES = ("import issue:", "ratchet failure:", "fingerprint failure:")
_SAFE_LINES = ("ratchet: ok", "fingerprint: ok")


class CheckError(Exception):
    """A configuration problem; the text names a key, never a value from a dashboard."""


def _inside(root: Path, rel: object, directory: str, key: str) -> Path:
    """`rel` resolved under root, which must lie inside root/<directory>."""
    if not isinstance(rel, str) or not rel:
        raise CheckError(f"{key} must be a non-empty string")
    base = (root / directory).resolve()
    path = (root / rel).resolve()
    if path == base or base not in path.parents:
        raise CheckError(f"{key} is outside {directory}/")
    return path


def _config_file(config_dir: Path, rel: object, key: str) -> Path:
    if not isinstance(rel, str) or not rel:
        raise CheckError(f"{key} must be a non-empty string")
    path = (config_dir / rel).resolve()
    if config_dir not in path.parents:
        raise CheckError(f"{key} is outside the check.toml folder")
    return path


def _load_config(path: Path) -> Mapping[str, Any]:
    try:
        with open(path, "rb") as handle:
            data = tomllib.load(handle)
    except OSError as error:
        raise CheckError(f"check.toml cannot be read ({type(error).__name__})") from None
    except tomllib.TOMLDecodeError:
        raise CheckError("check.toml is not valid TOML") from None
    return data


def _call(argv: Sequence[str]) -> tuple[int, list[str]]:
    """Run hapanel in-process; return the exit code and the safe lines of its output."""
    buffer = io.StringIO()
    internal = ""
    with contextlib.redirect_stdout(buffer), contextlib.redirect_stderr(buffer):
        try:
            code = cli.main(list(argv))
        except SystemExit as error:
            code = error.code if isinstance(error.code, int) else cli.EXIT_FAILED
        except Exception as error:
            code = cli.EXIT_FAILED
            internal = f"internal error: {type(error).__name__}"
    lines = [
        line
        for line in buffer.getvalue().splitlines()
        if line.startswith(_SAFE_PREFIXES) or line in _SAFE_LINES
    ]
    if internal:
        lines.append(internal)
    return code, lines


def run(config_path: Path, out: Any = None) -> int:
    out = out or sys.stdout
    try:
        config = _load_config(config_path)
        config_dir = config_path.resolve().parent
        root = Path(config.get("root") or Path.cwd()).resolve()
        dashboards = config.get("dashboard")
        if not isinstance(dashboards, list) or not dashboards:
            raise CheckError("check.toml needs at least one [[dashboard]]")
        theme = _inside(root, config.get("theme"), "themes", "theme")
        theme_name = config.get("theme_name")
        if not isinstance(theme_name, str) or not theme_name:
            raise CheckError("theme_name must be a non-empty string")
        entries = []
        for index, entry in enumerate(dashboards):
            if not isinstance(entry, Mapping):
                raise CheckError(f"dashboard {index} is not a table")
            name = entry.get("name")
            if not isinstance(name, str) or not name:
                raise CheckError(f"dashboard {index} needs a name")
            path = _inside(root, entry.get("path"), "dashboards", f"dashboard {name} path")
            baseline = _config_file(config_dir, entry.get("baseline"), f"dashboard {name} baseline")
            entries.append((name, path, baseline))
    except CheckError as error:
        print(f"ha-config check: configuration error: {error}", file=out)
        return 1

    dash_root = (root / "dashboards").resolve()
    failed = False
    with tempfile.TemporaryDirectory(prefix="hapanel-check-") as tmp:
        for position, (name, path, baseline) in enumerate(entries):
            report = Path(tmp) / f"coverage-{position}.json"
            code, lines = _call(
                [
                    "import", "--root", str(dash_root),
                    "--dashboard", path.relative_to(dash_root).as_posix(),
                    "--report", str(report),
                ]
            )
            for line in lines:
                print(f"{name}: {line}", file=out)
            if code != cli.EXIT_OK:
                print(f"{name}: FAIL import (exit {code})", file=out)
                failed = True
                continue
            argv = ["coverage", "--report", str(report), "--baseline", str(baseline)]
            if position == 0:
                argv += [
                    "--theme-root", str((root / "themes").resolve()),
                    "--theme", theme.relative_to((root / "themes").resolve()).as_posix(),
                    "--theme-name", theme_name,
                    "--fingerprint", str(FINGERPRINT),
                ]
            code, lines = _call(argv)
            for line in lines:
                print(f"{name}: {line}", file=out)
            if code != cli.EXIT_OK:
                print(f"{name}: FAIL coverage (exit {code})", file=out)
                failed = True
            else:
                print(f"{name}: ok", file=out)
    print("ha-config check: " + ("FAILED" if failed else "passed"), file=out)
    return 1 if failed else 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="check.py", description=__doc__.split("\n")[0])
    parser.add_argument(
        "--config", type=Path, default=Path(__file__).resolve().with_name("check.toml")
    )
    args = parser.parse_args(argv)
    return run(args.config)


if __name__ == "__main__":
    sys.exit(main())
