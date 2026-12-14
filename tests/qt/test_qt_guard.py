from pathlib import Path


def test_pyside6_is_debians_not_a_wheel() -> None:
    import PySide6

    path = Path(PySide6.__file__).resolve().as_posix()
    assert path.startswith("/usr/lib/python3/dist-packages/"), path
