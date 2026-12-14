"""The import pipeline, the model hash and the versioned last good model (PLAN.md 5.9).

`import_dashboard(raw_config, registries, states, policy_inputs)` runs `expand_dashboard`, then
`build_model`, and returns an `ImportResult`: the model (None when the import failed), the errors
and the model hash. An error is a fixed code and a model path, never a value or a message built
from the config. A card that cannot be expanded or validated is a placeholder in the model and is
reported with its code, so it does not fail the import; an import fails when the config is not a
map, has no views, or a step raises. The raw config is never logged or stored; only the hash of
the model is.

`model_hash` is the SHA-256 of a canonical JSON encoding of the model (sorted keys, fixed
separators, key paths for the side table). `save_model` writes `{"version": 1, ...}` holding only
what the model holds: schema-validated fields, type names and key paths (fidelity P1). The write
is atomic (a temp file in the same directory, fsync, `os.replace`). `load_model` never raises: a
missing file is MISSING (first boot), a malformed file, an unknown version or a hash that does not
match is UNREADABLE and the caller resolves to LOCKED (PLAN.md D33). `import_and_store` keeps the
last good model: a failed import returns its errors and leaves the file untouched.
"""

from __future__ import annotations

import dataclasses
import enum
import hashlib
import json
import logging
import os
import tempfile
import types
import typing
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any

from hapanel.engine.actions.policy import GateClass
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, _freeze
from hapanel.engine.importer.decluttering import expand_dashboard
from hapanel.engine.importer.model import Dashboard, PolicyInputs, build_model

_LOG = logging.getLogger(__name__)

MODEL_VERSION = 1
DEFAULT_MODEL_PATH = Path("/var/lib/hapanel/model.json")

# Expansion reasons are fixed texts, some with a template name inside; the code is the first
# matching fragment's code, so no name or value from the config reaches an error.
_CODES: tuple[tuple[str, str], ...] = (
    ("nested too deeply", "too_deep"),
    ("repeat is not supported", "repeat_unsupported"),
    ("no template name", "template_name_missing"),
    ("was not found", "template_not_found"),
    ("references itself", "template_cycle"),
    ("variables must be", "variables_invalid"),
    ("each variable must be", "variables_invalid"),
    ("no card, row or element content", "template_empty"),
    ("not valid JSON", "expansion_invalid"),
    ("is not JSON", "expansion_invalid"),
    ("for_each", "for_each_invalid"),
)
CODE_NOT_A_MAP = "config_not_a_map"
CODE_NO_VIEWS = "no_views"
CODE_EXPANSION_RAISED = "expansion_raised"
CODE_BUILD_RAISED = "build_raised"
CODE_OTHER = "expansion_failed"


@dataclass(frozen=True)
class ImportIssue:
    code: str
    path: str = ""


@dataclass(frozen=True)
class ImportResult:
    model: Dashboard | None
    errors: tuple[ImportIssue, ...]
    model_hash: str = ""
    wrappers_expanded: int = 0  # decluttering wrappers the expander replaced (U23 count)


class LoadStatus(enum.Enum):
    OK = "ok"
    MISSING = "missing"
    UNREADABLE = "unreadable"


@dataclass(frozen=True)
class LoadResult:
    status: LoadStatus
    model: Dashboard | None = None


# --- encoding -----------------------------------------------------------------------------


def _encode(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _encode(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, Mapping):
        return {str(k): _encode(v) for k, v in value.items()}
    if isinstance(value, (frozenset, set)):
        return sorted((_encode(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(value, (list, tuple)):
        return [_encode(v) for v in value]
    return value


def _canonical(encoded: Any) -> str:
    return json.dumps(
        encoded, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def model_hash(model: Dashboard) -> str:
    """SHA-256 (hex) of the canonical JSON encoding of the model."""
    return hashlib.sha256(_canonical(_encode(model)).encode("ascii")).hexdigest()


# --- decoding -----------------------------------------------------------------------------

class _Undecodable(Exception):
    pass


# Fields the builder keeps as the plain dicts and lists of the config; every other Any is frozen.
_PLAIN_FIELDS = frozenset({"selector", "data"})


def _decode(value: Any, hint: Any, plain: bool = False) -> Any:
    if hint is Any:
        return value if plain else _freeze(value)
    origin = typing.get_origin(hint)
    args = typing.get_args(hint)
    if origin in (typing.Union, types.UnionType):
        if value is None:
            if type(None) in args:
                return None
            raise _Undecodable
        options = [a for a in args if a is not type(None)]
        if len(options) == 1:
            return _decode(value, options[0], plain)
        if isinstance(value, (int, float, str)) and not isinstance(value, bool):
            return value
        raise _Undecodable
    if origin is tuple:
        if not isinstance(value, list):
            raise _Undecodable
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_decode(v, args[0], plain) for v in value)
        if len(args) != len(value):
            raise _Undecodable
        return tuple(_decode(v, a) for v, a in zip(value, args, strict=True))
    if origin is frozenset:
        if not isinstance(value, list):
            raise _Undecodable
        return frozenset(_decode(v, args[0]) for v in value)
    if origin in (Mapping, dict):
        if not isinstance(value, dict):
            raise _Undecodable
        items = {k: _decode(v, args[1], plain) for k, v in value.items()}
        return items if plain else MappingProxyType(items)
    if isinstance(hint, type):
        if issubclass(hint, enum.Enum):
            return hint(value)
        if dataclasses.is_dataclass(hint):
            return _decode_dataclass(value, hint)
        if hint in (int, float, str, bool):
            if hint is float and isinstance(value, int) and not isinstance(value, bool):
                return float(value)
            if not isinstance(value, hint) or (hint is int and isinstance(value, bool)):
                raise _Undecodable
            return value
    raise _Undecodable


def _decode_dataclass(value: Any, cls: type) -> Any:
    if not isinstance(value, dict):
        raise _Undecodable
    hints = typing.get_type_hints(cls)
    kwargs: dict[str, Any] = {}
    for f in dataclasses.fields(cls):
        if f.name not in value:
            raise _Undecodable
        raw = value[f.name]
        if cls.__name__ == "ActionSpec" and f.name == "gate_classes":
            kwargs[f.name] = tuple(
                (_decode(pair[0], str), _decode_dataclass(pair[1], GateClass))
                for pair in _pairs(raw)
            )
        else:
            kwargs[f.name] = _decode(raw, hints[f.name], f.name in _PLAIN_FIELDS)
    return cls(**kwargs)


def _pairs(raw: Any) -> list[Any]:
    if not isinstance(raw, list) or any(not isinstance(p, list) or len(p) != 2 for p in raw):
        raise _Undecodable
    return raw


# --- the file -----------------------------------------------------------------------------


def save_model(model: Dashboard, path: Path = DEFAULT_MODEL_PATH) -> str:
    """Write the model atomically and return its hash."""
    encoded = _encode(model)
    digest = hashlib.sha256(_canonical(encoded).encode("ascii")).hexdigest()
    text = _canonical({"version": MODEL_VERSION, "model_hash": digest, "dashboard": encoded})
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return digest


def _unreadable(reason: str) -> LoadResult:
    _LOG.warning("model file unreadable: %s", reason)
    return LoadResult(LoadStatus.UNREADABLE)


def load_model(path: Path = DEFAULT_MODEL_PATH) -> LoadResult:
    """Read the last good model. Never raises; the log line names a reason, never a value."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return LoadResult(LoadStatus.MISSING)
    except OSError as error:
        return _unreadable(f"read failed ({type(error).__name__})")
    try:
        document = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return _unreadable("not valid JSON")
    if not isinstance(document, dict):
        return _unreadable("top level is not a map")
    version = document.get("version")
    if type(version) is not int or version != MODEL_VERSION:
        return _unreadable("unknown version")
    try:
        model = _decode_dataclass(document.get("dashboard"), Dashboard)
        stored = document.get("model_hash")
        if not isinstance(stored, str) or stored != model_hash(model):
            return _unreadable("hash does not match")
    except (_Undecodable, ValueError, TypeError, KeyError, RecursionError):
        return _unreadable("content does not match the model schema")
    return LoadResult(LoadStatus.OK, model)


# --- the pipeline -------------------------------------------------------------------------


def _code(reason: str) -> str:
    for fragment, code in _CODES:
        if fragment in reason:
            return code
    return CODE_OTHER


def import_dashboard(
    raw_config: Any,
    registries: Registries,
    states: Mapping[str, EntityState],
    policy_inputs: PolicyInputs,
) -> ImportResult:
    """Expand, then build. Never raises, never logs the config."""
    if not isinstance(raw_config, Mapping):
        return ImportResult(None, (ImportIssue(CODE_NOT_A_MAP),))
    views = raw_config.get("views")
    if not isinstance(views, list) or not views:
        return ImportResult(None, (ImportIssue(CODE_NO_VIEWS, "views"),))
    try:
        expansion = expand_dashboard(raw_config)
    except Exception as error:
        _LOG.warning("dashboard expansion raised %s", type(error).__name__)
        return ImportResult(None, (ImportIssue(CODE_EXPANSION_RAISED),))
    issues = tuple(ImportIssue(_code(e.reason), e.path) for e in expansion.errors)
    try:
        model = build_model(expansion.config, registries, states, policy_inputs)
    except Exception as error:
        _LOG.warning("model build raised %s", type(error).__name__)
        return ImportResult(None, (*issues, ImportIssue(CODE_BUILD_RAISED)))
    return ImportResult(model, issues, model_hash(model), expansion.expanded)


def import_and_store(
    raw_config: Any,
    registries: Registries,
    states: Mapping[str, EntityState],
    policy_inputs: PolicyInputs,
    path: Path = DEFAULT_MODEL_PATH,
) -> ImportResult:
    """Import and save. A failed import leaves the file untouched (the last good model)."""
    result = import_dashboard(raw_config, registries, states, policy_inputs)
    if result.model is not None:
        save_model(result.model, path)
    return result
