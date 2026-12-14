"""Offline dashboard YAML loader with Home Assistant's include semantics (PLAN.md 5.1).

`load_dashboard(root, relpath)` reads a dashboard file under `root` and resolves the include tags
the way annotatedyaml 1.0.2 (the version Home Assistant 2026.12 pins) does, with these deliberate
differences:

- Every resolved path must stay under `root` after `resolve()`; `..` and escaping symlinks are
  refused (PathEscape).
- `!include` accepts only .yaml and .yml files; `secrets.yaml` is never opened.
- `!secret`, `!env_var`, `!input` and every other tag are refused. `!secret` raises SecretRefused
  naming the file and line, never the key.
- A directory's files are listed before its subdirectories' files, and subdirectories are sorted
  (Home Assistant leaves their order to the filesystem).

Directory tags match only `*.yaml`, prune names that start with '.', skip `secrets.yaml` without
opening it and sort files by name. Errors name the file and line and PyYAML's problem
description, which can quote a short token from the file (an anchor, tag or escape character).
Dashboard content is never logged, only its SHA-256.
"""

import hashlib
import json
import logging
import os
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

SECRETS_FILE = "secrets.yaml"
_MAX_DEPTH = 32


class YamlLoadError(Exception):
    """The dashboard could not be loaded."""


class SecretRefused(YamlLoadError):
    """A `!secret` tag was found; the offline loader never resolves secrets."""


class PathEscape(YamlLoadError):
    """A path resolved outside the dashboard root."""


class _Ctx:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.stack: list[Path] = []

    def where(self, name: str, line: int | None = None) -> str:
        try:
            shown = os.path.relpath(name, self.root).replace(os.sep, "/")
        except ValueError:
            shown = Path(name).name
        return f"{shown}:{line}" if line is not None else shown

    def confine(self, path: Path, where: str) -> Path:
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise PathEscape(f"{where}: path leaves the dashboard root")
        return resolved

    def load_file(self, path: Path, where: str) -> Any:
        """Parse one file. An empty file gives None, as in annotatedyaml's internal loader."""
        resolved = self.confine(path, where)
        if resolved.name == SECRETS_FILE:
            raise YamlLoadError(f"{where}: {SECRETS_FILE} is never read")
        if resolved in self.stack or len(self.stack) >= _MAX_DEPTH:
            raise YamlLoadError(f"{where}: include cycle or nesting too deep")
        try:
            text = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise YamlLoadError(f"{where}: cannot read file ({type(exc).__name__})") from None
        loader = _Loader(text, self)
        loader.name = str(path)
        self.stack.append(resolved)
        try:
            return loader.get_single_data()
        except yaml.YAMLError as exc:
            mark = getattr(exc, "problem_mark", None) or getattr(exc, "context_mark", None)
            line = mark.line + 1 if mark is not None else None
            problem = getattr(exc, "problem", None) or "invalid YAML"
            raise YamlLoadError(f"{self.where(str(path), line)}: {problem}") from None
        finally:
            self.stack.pop()
            loader.dispose()

    def find_files(self, directory: Path, where: str) -> list[Path]:
        """`*.yaml` files, directory first then sorted subdirectories, hidden names pruned."""
        self.confine(directory, where)
        if not directory.is_dir():
            raise YamlLoadError(f"{where}: not a directory")
        entries = sorted(os.scandir(directory), key=lambda e: e.name)
        files: list[Path] = []
        subdirs: list[Path] = []
        for entry in entries:
            if entry.name.startswith("."):
                continue
            path = directory / entry.name
            if entry.is_dir():
                self.confine(path, where)
                if not entry.is_symlink():
                    subdirs.append(path)
            elif (
                entry.is_file()
                and entry.name.endswith(".yaml")
                and entry.name != SECRETS_FILE
            ):
                files.append(path)
        for sub in subdirs:
            files.extend(self.find_files(sub, where))
        return files


class _Loader(yaml.SafeLoader):
    def __init__(self, stream: str, ctx: _Ctx) -> None:
        super().__init__(stream)
        self.ctx = ctx

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
        seen: set[Any] = set()
        self.flatten_mapping(node)
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=True)
            try:
                dup = key in seen
            except TypeError:
                continue  # unhashable; super() reports it
            if dup:
                log.warning(
                    "duplicate key in %s, the last value wins",
                    self.ctx.where(key_node.start_mark.name, key_node.start_mark.line + 1),
                )
            seen.add(key)
        return super().construct_mapping(node, deep)

    def _target(self, node: yaml.Node) -> tuple[Path, str]:
        name = node.start_mark.name
        where = self.ctx.where(name, node.start_mark.line + 1)
        if not isinstance(node, yaml.ScalarNode) or not node.value:
            raise YamlLoadError(f"{where}: include needs a non-empty path")
        return Path(os.path.dirname(name)) / node.value, where


def _include(loader: _Loader, node: yaml.Node) -> Any:
    path, where = loader._target(node)
    if path.suffix not in (".yaml", ".yml"):
        raise YamlLoadError(f"{where}: !include reads only .yaml or .yml files")
    data = loader.ctx.load_file(path, where)
    return {} if data is None else data


def _dir_loaded(loader: _Loader, node: yaml.Node) -> list[tuple[Path, Any]]:
    path, where = loader._target(node)
    ctx = loader.ctx
    return [(f, ctx.load_file(f, where)) for f in ctx.find_files(path, where)]


def _include_dir_list(loader: _Loader, node: yaml.Node) -> list[Any]:
    return [data for _, data in _dir_loaded(loader, node) if data is not None]


def _include_dir_named(loader: _Loader, node: yaml.Node) -> dict[str, Any]:
    return {f.stem: ({} if data is None else data) for f, data in _dir_loaded(loader, node)}


def _include_dir_merge_list(loader: _Loader, node: yaml.Node) -> list[Any]:
    merged: list[Any] = []
    for _, data in _dir_loaded(loader, node):
        if isinstance(data, list):
            merged.extend(data)
    return merged


def _include_dir_merge_named(loader: _Loader, node: yaml.Node) -> dict[Any, Any]:
    merged: dict[Any, Any] = {}
    for _, data in _dir_loaded(loader, node):
        if isinstance(data, dict):
            merged.update(data)
    return merged


def _secret(loader: _Loader, node: yaml.Node) -> Any:
    where = loader.ctx.where(node.start_mark.name, node.start_mark.line + 1)
    raise SecretRefused(f"{where}: !secret is refused by the offline loader")


def _refused(loader: _Loader, tag_suffix: str, node: yaml.Node) -> Any:
    where = loader.ctx.where(node.start_mark.name, node.start_mark.line + 1)
    raise YamlLoadError(f"{where}: tag !{tag_suffix} is refused by the offline loader")


_Loader.add_constructor("!include", _include)
_Loader.add_constructor("!include_dir_list", _include_dir_list)
_Loader.add_constructor("!include_dir_named", _include_dir_named)
_Loader.add_constructor("!include_dir_merge_list", _include_dir_merge_list)
_Loader.add_constructor("!include_dir_merge_named", _include_dir_merge_named)
_Loader.add_constructor("!secret", _secret)
_Loader.add_multi_constructor("!", _refused)


def load_dashboard(root: str | Path, relpath: str | Path) -> Any:
    """Load `relpath` under `root`, resolving includes. An empty file gives {}."""
    ctx = _Ctx(Path(root))
    where = str(relpath).replace("\\", "/")
    data = ctx.load_file(Path(ctx.root) / relpath, where)
    if data is None:
        data = {}
    digest = hashlib.sha256(
        json.dumps(data, default=str, ensure_ascii=True).encode("utf-8")
    ).hexdigest()
    log.info("loaded dashboard %s sha256=%s", where, digest)
    return data
