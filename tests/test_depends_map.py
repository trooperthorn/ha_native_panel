"""Every QML import and PySide6 module the panel uses maps to a debian/control Depends entry.

Offline and static: it reads the QML and Python sources and debian/control. That the names
resolve in trixie is proven only by the CI deb job (apt-cache show).
"""

import ast
import re
import tomllib
from pathlib import Path

import pytest

from hapanel import _qmllint

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "hapanel"
QML = SRC / "ui" / "qml"

# The one explicit table: QML import to the Debian package that ships the module.
QML_IMPORT_DEPENDS: dict[str, str] = {
    "QtQuick": "qml6-module-qtquick",
    "QtQuick.Shapes": "qml6-module-qtquick-shapes",
    "QtQuick.Controls": "qml6-module-qtquick-controls",
    "QtQuick.Layouts": "qml6-module-qtquick-layouts",
    "QtQuick3D": "qml6-module-qtquick3d",
}

# Python module to Debian package (Debian splits PySide6 per module, 6.8.2.1-4 in trixie).
PYSIDE_DEPENDS: dict[str, str] = {
    "PySide6.QtCore": "python3-pyside6.qtcore",
    "PySide6.QtGui": "python3-pyside6.qtgui",
    "PySide6.QtQml": "python3-pyside6.qtqml",
    "PySide6.QtQuick": "python3-pyside6.qtquick",
    "PySide6.QtNetwork": "python3-pyside6.qtnetwork",
    "shiboken6": "python3-pyside6.qtcore",  # PySide6 itself imports it, so its package needs it
}

# In Depends because the design requires them, but not imported by any source file today.
DECLARED_NOT_IMPORTED: dict[str, str] = {
    "qml6-module-qtquick-controls": (
        "GUI-DESIGN.md 9.1: the Basic style named by qtquickcontrols2.conf is loaded by the "
        "Qt Quick Controls plugin even when no QML file writes the import"
    ),
    "qml6-module-qtquick-layouts": "GUI-DESIGN.md 9.1: declared by the spec for later cards",
}

# Not import-driven: the labwc session, the Wayland platform plugin and the text font.
SESSION_DEPENDS: frozenset[str] = frozenset(
    {"qt6-wayland", "fonts-roboto", "fonts-noto-color-emoji", "labwc", "wlr-randr", "wlopm"}
)

TEMPLATE_DEPENDS: frozenset[str] = frozenset({"${misc:Depends}", "${python3:Depends}"})

_QML_IMPORT = re.compile(r"^\s*import\s+([A-Za-z_][\w.]*)", re.M)


def qml_imports(root: Path = QML) -> set[str]:
    found: set[str] = set()
    for path in sorted(root.rglob("*.qml")):
        found.update(_QML_IMPORT.findall(path.read_text(encoding="utf-8")))
    return {m for m in found if m != _qmllint.OWN_MODULE}


def pyside_imports(root: Path = SRC) -> set[str]:
    found: set[str] = set()
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            for name in names:
                top = name.split(".")[0]
                if top in ("PySide6", "shiboken6"):
                    found.add(".".join(name.split(".")[:2]) if top == "PySide6" else name)
    return found


def map_to_depends(qml: set[str], pyside: set[str]) -> set[str]:
    """Return the Depends entries the imports need; an unmapped import raises ValueError."""
    out: set[str] = set()
    for module in sorted(qml):
        if module not in QML_IMPORT_DEPENDS:
            raise ValueError(f"QML import {module!r} has no Depends entry")
        out.add(QML_IMPORT_DEPENDS[module])
    for module in sorted(pyside):
        if module not in PYSIDE_DEPENDS:
            raise ValueError(f"Python import {module!r} has no Depends entry")
        out.add(PYSIDE_DEPENDS[module])
    return out


def _control_depends() -> set[str]:
    text = (ROOT / "debian" / "control").read_text(encoding="ascii")
    binary = next(s for s in text.split("\n\n") if s.startswith("Package:"))
    block = binary.split("Depends:", 1)[1].split("\nSuggests:", 1)[0]
    return {d.strip() for d in block.split(",") if d.strip()}


def test_every_import_maps_to_a_depends_entry() -> None:
    needed = map_to_depends(qml_imports(), pyside_imports())
    assert needed
    depends = _control_depends() - TEMPLATE_DEPENDS
    assert needed <= depends


def test_depends_has_no_unexplained_entry() -> None:
    needed = map_to_depends(qml_imports(), pyside_imports())
    depends = _control_depends() - TEMPLATE_DEPENDS
    assert depends == needed | set(DECLARED_NOT_IMPORTED) | SESSION_DEPENDS


def test_declared_not_imported_is_really_not_imported() -> None:
    needed = map_to_depends(qml_imports(), pyside_imports())
    assert needed.isdisjoint(DECLARED_NOT_IMPORTED)
    assert set(DECLARED_NOT_IMPORTED) <= set(QML_IMPORT_DEPENDS.values())


def test_qmllint_allowed_imports_follow_the_table() -> None:
    assert set(_qmllint.ALLOWED_IMPORTS) - {"QtTest"} == set(QML_IMPORT_DEPENDS)


def test_unknown_qml_import_fails() -> None:
    with pytest.raises(ValueError, match="QtQuick.VectorImage"):
        map_to_depends({"QtQuick", "QtQuick.VectorImage"}, set())


def test_unknown_pyside_module_fails() -> None:
    with pytest.raises(ValueError, match="PySide6.QtMultimedia"):
        map_to_depends(set(), {"PySide6.QtCore", "PySide6.QtMultimedia"})


def test_scanners_see_the_known_sources() -> None:
    assert {"QtQuick", "QtQuick.Shapes"} <= qml_imports()
    assert "PySide6.QtQuick" in pyside_imports()


def test_scanner_reads_plain_and_dotted_imports(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(
        "import PySide6.QtWidgets\nfrom PySide6 import QtSvg\nimport os\n", encoding="utf-8"
    )
    assert pyside_imports(tmp_path) == {"PySide6.QtWidgets", "PySide6"}


def test_package_data_covers_every_non_python_file() -> None:
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = config["tool"]["setuptools"]["package-data"]
    covered: set[Path] = set()
    for package, globs in patterns.items():
        base = SRC / Path(*package.split(".")[1:])
        for pattern in globs:
            covered.update(p for p in base.glob(pattern) if p.is_file())
    data = {
        p
        for p in SRC.rglob("*")
        if p.is_file() and p.suffix not in (".py", ".pyc") and "__pycache__" not in p.parts
    }
    assert data - covered == set()
    names = {p.name for p in covered}
    for expected in (
        "qtquickcontrols2.conf", "py.typed", "LICENSE", "_variables.scss",
        "materialdesignicons-webfont.ttf", "Main.qml", "Tile.qml",
    ):
        assert expected in names
