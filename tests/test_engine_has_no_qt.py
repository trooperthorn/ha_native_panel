"""The engine imports no Qt: PLAN.md 3.4 ("The engine contains no Qt from the first commit")."""

from pathlib import Path

import pytest

import hapanel.engine
from hapanel._imports import find_forbidden_imports


def _package(tmp_path: Path, source: str) -> Path:
    root = tmp_path / "engine"
    root.mkdir()
    (root / "__init__.py").write_text("", encoding="utf-8")
    sub = root / "sub"
    sub.mkdir()
    (sub / "mod.py").write_text(source, encoding="utf-8")
    return root


@pytest.mark.parametrize(
    ("source", "module"),
    [
        ("import PySide6\n", "PySide6"),
        ("import PySide6.QtCore\n", "PySide6.QtCore"),
        ("import PySide6.QtCore as qc\n", "PySide6.QtCore"),
        ("from PySide6 import QtCore\n", "PySide6"),
        ("from PySide6.QtQuick import QQuickView\n", "PySide6.QtQuick"),
        ("import shiboken6\n", "shiboken6"),
        ("import PyQt5.QtWidgets\n", "PyQt5.QtWidgets"),
        ("from PyQt6.QtCore import QObject\n", "PyQt6.QtCore"),
        ("import gi\n", "gi"),
        ("from gi.repository import Gst\n", "gi.repository"),
        ("import os, gi\n", "gi"),
        ("def f() -> None:\n    from PySide6 import QtGui\n", "PySide6"),
    ],
)
def test_scanner_catches_forbidden_import(tmp_path: Path, source: str, module: str) -> None:
    root = _package(tmp_path, source)
    found = find_forbidden_imports(root)
    assert [name for _, _, name in found] == [module]
    assert found[0][0].name == "mod.py"


@pytest.mark.parametrize(
    "source",
    [
        "import asyncio\nimport json\n",
        "from pathlib import Path\n",
        "import giraffe\n",
        "import PySide6_extras\n",
        "from . import sibling\n",
        "from .PySide6 import thing\n",
        "x = 'import PySide6'\n# import gi\n",
    ],
)
def test_scanner_ignores_allowed_import(tmp_path: Path, source: str) -> None:
    root = _package(tmp_path, source)
    assert find_forbidden_imports(root) == []


def test_scanner_reports_line_numbers(tmp_path: Path) -> None:
    root = _package(tmp_path, "import os\n\nimport gi\n")
    found = find_forbidden_imports(root)
    assert [(line, name) for _, line, name in found] == [(3, "gi")]


def test_scanner_walks_nested_packages(tmp_path: Path) -> None:
    root = tmp_path / "engine"
    deep = root / "a" / "b"
    deep.mkdir(parents=True)
    (deep / "deep.py").write_text("import PyQt5\n", encoding="utf-8")
    assert [name for _, _, name in find_forbidden_imports(root)] == ["PyQt5"]


def test_real_engine_package_is_clean() -> None:
    engine_dir = Path(hapanel.engine.__file__).parent
    assert find_forbidden_imports(engine_dir) == []
