"""The `hapanel` command line: `import`, `coverage`, `digest`, `shadow`, `panel` (PLAN.md 5.5).

`import` and `coverage` work offline on files. `shadow` follows Home Assistant read-only (see
hapanel.shadow). `import` loads a dashboard tree with the offline loader,
optionally reads registry and state JSON files captured earlier, runs the import pipeline and
writes coverage.json (and, if asked, model.json). `coverage` prints a report's totals and the U23
counts under both rules, and checks the ratchet against a baseline report and the card-mod
fingerprint against the recorded value.

Output holds file names, line numbers, codes, type names and numbers, never a config value. A
`!secret` refusal and any other load error name the file and line only.

Exit codes: 0 success, 1 load, import or start failure, 2 usage error (argparse), 3 ratchet
failure, 4 fingerprint mismatch (3 wins when both fail); `shadow` adds 5 latched, 6 banned and 7
admin refused.
"""

import argparse
import json
import logging
import os
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

from hapanel.engine.config import Config, ConfigError, load_config
from hapanel.engine.ha.digest import MAX_DIGEST_IDS, digest_of_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, states_from_get_states
from hapanel.engine.importer.coverage import (
    FingerprintError,
    build_report,
    card_mod_fingerprint,
    compare_fingerprint,
    load_theme,
    ratchet,
    read_recorded_fingerprint,
    read_report,
    report_text,
)
from hapanel.engine.importer.model import PolicyInputs
from hapanel.engine.importer.pipeline import import_dashboard, model_file_text
from hapanel.engine.importer.yaml_loader import YamlLoadError, load_dashboard
from hapanel.engine.runtime import PanelRuntimeError
from hapanel.engine.switches import Switches, check_live_switches
from hapanel.shadow import ShadowError, cmd_shadow, resolve_state_dir

PANEL_FAKE_HA_URL = "HAPANEL_FAKE refuses to start: the [ha] url key in config.toml must not be set"
PANEL_NO_QT = "hapanel panel: PySide6 is not installed; the panel needs python3-pyside6"
_QT_ROOTS = frozenset({"PySide6", "shiboken6"})

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_RATCHET = 3
EXIT_FINGERPRINT = 4

_REGISTRY_KEYS = ("entities", "devices", "areas", "floors", "labels")


class _NoActions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


class _CliError(Exception):
    """A failure to report on stderr; the text names a file or a code, never a value."""


def _read_json(path: Path, what: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as error:
        kind = type(error).__name__
        raise _CliError(f"{what} file {path.name} cannot be read ({kind})") from None


def _load_registries(path: Path | None) -> Registries:
    if path is None:
        return Registries.from_payloads()
    data = _read_json(path, "registries")
    if not isinstance(data, Mapping):
        raise _CliError(f"registries file {path.name} is not a JSON object")
    unknown = sorted(str(k) for k in data if k not in _REGISTRY_KEYS)
    if unknown:
        raise _CliError(f"registries file {path.name} has unknown keys: {', '.join(unknown)}")
    try:
        return Registries.from_payloads(**{k: data.get(k) for k in _REGISTRY_KEYS})
    except Exception as error:
        kind = type(error).__name__
        raise _CliError(f"registries file {path.name} is invalid ({kind})") from None


def _load_states(path: Path | None) -> Mapping[str, EntityState]:
    if path is None:
        return {}
    payload = _read_json(path, "states")
    if not isinstance(payload, list):
        raise _CliError(f"states file {path.name} is not a JSON list")
    return states_from_get_states(payload)


def _cmd_import(args: argparse.Namespace, out: TextIO) -> int:
    try:
        raw = load_dashboard(args.root, args.dashboard)
    except YamlLoadError as error:
        raise _CliError(str(error)) from None
    except OSError as error:
        raise _CliError(f"dashboard cannot be read ({type(error).__name__})") from None
    registries = _load_registries(args.registries)
    states = _load_states(args.states)
    if args.config is None:
        policy = PolicyInputs(_NoActions())
    else:
        try:
            config = load_config(args.config)
            policy = PolicyInputs(config, pin_enabled=bool(config.pin_entities))
        except ConfigError as error:
            raise _CliError(str(error)) from None
    result = import_dashboard(raw, registries, states, policy)
    for issue in result.errors:
        print(f"import issue: {issue.code} {issue.path}".rstrip(), file=out)
    if result.model is None:
        raise _CliError("import failed")
    report = build_report(
        result.model, result.wrappers_expanded, result.expanded_paths,
        "none" if args.config is None else "config",
    )
    files = [(args.report, report_text(report))]
    if args.model is not None:
        files.append((args.model, model_file_text(result.model)[0]))
    _write_all(files)
    totals = report["totals"]
    print(f"imported: {totals['live']} live rows, {totals['placeholders']} placeholders", file=out)
    print(f"model hash: {result.model_hash}", file=out)
    print(f"report: {args.report.name}", file=out)
    return EXIT_OK


def _print_rules(report: Mapping[str, Any], out: TextIO) -> None:
    rules = report.get("rules")
    if not isinstance(rules, Mapping):
        return
    print("U23 counts", file=out)
    for name in ("card_node_rule", "typed_node_rule"):
        counts = rules.get(name)
        if isinstance(counts, Mapping):
            parts = ", ".join(f"{k}={v}" for k, v in counts.items())
            print(f"  {name}: {parts}", file=out)
    entity = rules.get("entity_rule")
    if isinstance(entity, Mapping):
        for name, counts in entity.items():
            if isinstance(counts, Mapping):
                parts = ", ".join(f"{k}={v}" for k, v in counts.items())
                print(f"  entity_rule.{name}: {parts}", file=out)


def _print_totals(report: Mapping[str, Any], out: TextIO) -> None:
    totals = report.get("totals")
    if not isinstance(totals, Mapping):
        return
    print(
        f"rows={totals.get('rows')} live={totals.get('live')} not_live={totals.get('not_live')}",
        file=out,
    )
    by_class = totals.get("by_class")
    if isinstance(by_class, Mapping):
        print("by class: " + ", ".join(f"{k}={v}" for k, v in by_class.items()), file=out)
    print(f"placeholders={totals.get('placeholders')}", file=out)
    unsupported = totals.get("unsupported_types") or []
    print("unsupported types: " + (", ".join(unsupported) if unsupported else "none"), file=out)


def _current_fingerprint(args: argparse.Namespace) -> str:
    try:
        return card_mod_fingerprint(load_theme(args.theme_root, args.theme_name, args.theme))
    except FingerprintError as error:
        raise _CliError(str(error)) from None
    except YamlLoadError as error:
        raise _CliError(str(error)) from None
    except OSError as error:
        raise _CliError(f"theme file cannot be read ({type(error).__name__})") from None


def _write_failure(path: Path, error: OSError) -> str:
    return f"cannot write {path.name} ({type(error).__name__})"


def _write_all(files: Sequence[tuple[Path, str]]) -> None:
    """Write every file to its own temp file first, then replace them all.

    If any temp write fails no target is replaced, the temp files are removed and a _CliError is
    raised. A replace failure after the first leaves the earlier targets replaced; that is the
    best a directory-level rename allows.
    """
    temps: list[tuple[str, Path]] = []
    try:
        for path, text in files:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                fd, temp_name = tempfile.mkstemp(
                    dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
                )
            except OSError as error:
                raise _CliError(_write_failure(path, error)) from None
            temps.append((temp_name, path))
            try:
                with os.fdopen(fd, "w", encoding="ascii", newline="\n") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
            except OSError as error:
                raise _CliError(_write_failure(path, error)) from None
        while temps:
            temp_name, path = temps[0]
            try:
                os.replace(temp_name, path)
            except OSError as error:
                raise _CliError(_write_failure(path, error)) from None
            temps.pop(0)
    finally:
        for temp_name, _ in temps:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def _cmd_coverage(args: argparse.Namespace, out: TextIO, err: TextIO) -> int:
    try:
        report = read_report(args.report)
    except ValueError as error:
        raise _CliError(str(error)) from None
    _print_totals(report, out)
    _print_rules(report, out)
    theme_args = (args.theme_root, args.theme, args.theme_name, args.fingerprint)
    if any(a is not None for a in theme_args) and not all(a is not None for a in theme_args):
        raise _CliError("--theme-root, --theme, --theme-name and --fingerprint go together")
    if args.write_baseline and args.baseline is None:
        raise _CliError("--write-baseline needs --baseline")
    if args.write_fingerprint and args.fingerprint is None:
        raise _CliError("--write-fingerprint needs the theme options")
    current = _current_fingerprint(args) if args.fingerprint is not None else None
    writes: list[tuple[Path, str]] = []
    if args.write_baseline:
        writes.append((args.baseline, report_text(report)))
    if args.write_fingerprint and current is not None:
        writes.append((
            args.fingerprint,
            f"# sha256 of the card-mod keys of the theme; review before changing\n{current}\n",
        ))
    _write_all(writes)
    if args.write_baseline:
        print(f"baseline written: {args.baseline.name}", file=out)
    if args.write_fingerprint and current is not None:
        print(f"fingerprint written: {args.fingerprint.name}", file=out)
    code = EXIT_OK
    if args.baseline is not None:
        try:
            baseline = read_report(args.baseline)
        except ValueError as error:
            raise _CliError(f"baseline: {error}") from None
        failures = ratchet(baseline, report)
        for failure in failures:
            print(f"ratchet failure: {failure}", file=err)
        if failures:
            code = EXIT_RATCHET
        else:
            print("ratchet: ok", file=out)
    if current is not None:
        problems = compare_fingerprint(read_recorded_fingerprint(args.fingerprint), current)
        for problem in problems:
            print(f"fingerprint failure: {problem}", file=err)
        if problems:
            code = code or EXIT_FINGERPRINT
        else:
            print("fingerprint: ok", file=out)
    return code


def _cmd_digest(args: argparse.Namespace, out: TextIO) -> int:
    try:
        print(digest_of_text(args.entity_id, args.state, args.last_changed), file=out)
    except ValueError as error:
        raise _CliError(str(error)) from None
    return EXIT_OK


def _cmd_panel(args: argparse.Namespace, err: TextIO) -> int:
    try:
        config = Config() if args.config is None else load_config(args.config)
        switches = Switches.from_env(os.environ)
    except (ConfigError, ValueError) as error:
        raise _CliError(str(error)) from None
    if switches.fake is not None and config.ha_url is not None:
        # The runtime ignores the key; refusing matches the HAPANEL_HA_URL rule. Never the value.
        raise _CliError(PANEL_FAKE_HA_URL)
    state_dir: Path | None = args.state_dir
    if switches.fake is None:
        # The live source: every isolation switch must be safe, and the state directory is the
        # shadow's (--state-dir, then $STATE_DIRECTORY, then the default).
        try:
            check_live_switches(switches)
            state_dir = resolve_state_dir(args.state_dir, os.environ)
        except (ValueError, ShadowError) as error:
            raise _CliError(str(error)) from None
    # Qt is imported here and nowhere else in this module, so the other commands never load it.
    try:
        from hapanel.ui import app
    except ImportError as error:
        if (error.name or "").split(".")[0] not in _QT_ROOTS:
            raise
        print(PANEL_NO_QT, file=err)
        return EXIT_FAILED
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    try:
        return app.run(
            config, switches, state_dir, env=os.environ, geometry_out=args.geometry_out
        )
    except (ConfigError, PanelRuntimeError, NotImplementedError, ValueError) as error:
        raise _CliError(str(error)) from None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="hapanel", description="hapanel offline tools")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import", help="import a dashboard tree and write coverage.json")
    imp.add_argument("--root", type=Path, required=True, help="dashboard root directory")
    imp.add_argument("--dashboard", required=True, help="dashboard file, relative to --root")
    imp.add_argument("--registries", type=Path, help="JSON object of config/*_registry/list")
    imp.add_argument("--states", type=Path, help="get_states JSON")
    imp.add_argument("--report", type=Path, default=Path("coverage.json"), help="coverage.json")
    imp.add_argument("--config", type=Path, help="config.toml; its confirm and pin lists set gates")
    imp.add_argument("--model", type=Path, help="also write model.json here")
    cov = sub.add_parser("coverage", help="print a report and check the ratchet and fingerprint")
    cov.add_argument("--report", type=Path, required=True, help="coverage.json")
    cov.add_argument("--baseline", type=Path, help="baseline report for the ratchet")
    cov.add_argument("--theme-root", type=Path, help="themes root directory")
    cov.add_argument("--theme", help="themes file, relative to --theme-root")
    cov.add_argument("--theme-name", help="theme name inside the themes file")
    cov.add_argument("--fingerprint", type=Path, help="recorded card-mod fingerprint file")
    cov.add_argument("--write-baseline", action="store_true", help="record --report as baseline")
    cov.add_argument(
        "--write-fingerprint", action="store_true", help="record the current fingerprint"
    )
    shadow = sub.add_parser("shadow", help="follow Home Assistant read-only and log counts")
    shadow.add_argument("--config", type=Path, required=True, help="config.toml")
    shadow.add_argument(
        "--state-dir", type=Path, default=None,
        help="holds auth-latch.json and model.json "
        "(default $STATE_DIRECTORY, then /var/lib/hapanel)",
    )
    shadow.add_argument("--once", action="store_true", help="stop after startup completes")
    shadow.add_argument(
        "--digest", nargs="+", metavar="ENTITY_ID", default=[],
        help=f"bench only: log a SHA-256 prefix of up to {MAX_DIGEST_IDS} entities' "
        "id, state and last_changed after startup and on each change",
    )
    panel = sub.add_parser("panel", help="show the panel (HAPANEL_FAKE scenario, or live)")
    panel.add_argument("--config", type=Path, default=None, help="config.toml")
    panel.add_argument(
        "--state-dir", type=Path, default=None,
        help="holds layer.json (live also auth-latch.json and model.json; default "
        "$STATE_DIRECTORY, then /var/lib/hapanel); fake: a temporary directory removed at exit",
    )
    panel.add_argument(
        "--geometry-out", type=Path, default=None, metavar="FILE",
        help="bench only: write the card rectangles as JSON when the panel stops in the main "
        "view (overwrites FILE)",
    )
    dig = sub.add_parser("digest", help="print the shadow digest prefix of an entity's state")
    dig.add_argument("entity_id")
    dig.add_argument("state")
    dig.add_argument("last_changed", help="ISO 8601 time as Developer Tools shows it")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        if args.command == "shadow":
            if not logging.getLogger().handlers:
                logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
            state_dir = resolve_state_dir(args.state_dir, os.environ)
            return cmd_shadow(args.config, state_dir, args.once, args.digest)
        if args.command == "panel":
            return _cmd_panel(args, sys.stderr)
        if args.command == "digest":
            return _cmd_digest(args, sys.stdout)
        if args.command == "import":
            return _cmd_import(args, sys.stdout)
        return _cmd_coverage(args, sys.stdout, sys.stderr)
    except ShadowError as error:
        print(f"hapanel shadow: {error}", file=sys.stderr)
        return EXIT_FAILED
    except _CliError as error:
        print(f"hapanel {args.command}: {error}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
