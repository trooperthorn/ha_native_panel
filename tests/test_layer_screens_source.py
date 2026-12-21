"""The layer screens' QML source, checked without Qt (GUI-DESIGN.md 2.6, 8; PLAN.md D39 Q7)."""

import re
from pathlib import Path

import pytest

from hapanel._qmllint import QML_ROOT, lint_tree

SCREENS = ("LimitedScreen.qml", "LockedScreen.qml", "NoDataScreen.qml")


def test_the_screens_pass_the_static_lint() -> None:
    assert [str(f) for f in lint_tree()] == []
    for name in ("Main.qml", *SCREENS):
        assert (QML_ROOT / name).is_file()


def test_main_has_one_loader_per_screen_kind_with_a_literal_component() -> None:
    text = (QML_ROOT / "Main.qml").read_text(encoding="ascii")
    names = re.findall(r'objectName: "(\w+Loader)"', text)
    assert names == [
        "mainLoader", "overrideLoader", "popupLoader", "dialogLoader",
        "limitedLoader", "lockedLoader", "nodataLoader",
    ]
    assert text.count("Loader {") == 7
    assert text.count("sourceComponent: Component {") == 7
    for screen in ("main", "limited", "locked", "nodata"):
        assert f'active: layerModel.screen === "{screen}"' in text


@pytest.mark.parametrize("word", ["Button", "MouseArea", "TapHandler", "TextInput", "TextField"])
def test_the_locked_screen_has_no_control_of_its_own_but_the_optional_keypad(word: str) -> None:
    text: str = Path(QML_ROOT / "LockedScreen.qml").read_text(encoding="ascii")
    assert word not in text
    assert "Unlock at the alarm keypad." in text
    assert "active: root.keypad\n" in text
