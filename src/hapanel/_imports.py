"""Static import scanning, used to keep Qt out of the engine package."""

from __future__ import annotations

import ast
from pathlib import Path

FORBIDDEN_IN_ENGINE: frozenset[str] = frozenset({"PySide6", "shiboken6", "PyQt5", "PyQt6", "gi"})


def find_forbidden_imports(
    root: Path, forbidden: frozenset[str] = FORBIDDEN_IN_ENGINE
) -> list[tuple[Path, int, str]]:
    """Return (file, line, module) for every forbidden import under root.

    A module is forbidden when its top-level package name is in ``forbidden``,
    so ``import PySide6.QtCore`` and ``from gi.repository import Gst`` both match.
    Relative imports never match. A file that does not parse raises SyntaxError.
    Only import statements are scanned; dynamic imports through importlib or
    ``__import__`` are not detected.
    """
    found: list[tuple[Path, int, str]] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Import | ast.ImportFrom):
                continue
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                if name.split(".")[0] in forbidden:
                    found.append((path, node.lineno, name))
    return sorted(found, key=lambda item: (str(item[0]), item[1], item[2]))
