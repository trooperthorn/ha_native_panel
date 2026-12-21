"""The geometry comparator (tools/geometry-dump/compare.py) and the browser script's limits."""

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parent.parent / "tools" / "geometry-dump"
_spec = importlib.util.spec_from_file_location("geometry_compare", TOOL / "compare.py")
assert _spec is not None and _spec.loader is not None
compare = importlib.util.module_from_spec(_spec)
sys.modules["geometry_compare"] = compare
_spec.loader.exec_module(compare)

A, B = "views[0].sections[0].cards[0]", "views[0].sections[0].cards[1]"


def card(path: str, *rect: float, visible: bool = True) -> dict[str, Any]:
    x, y, width, height = rect or (0.0, 0.0, 0.0, 0.0)
    return {
        "path": path, "type": "tile", "visible": visible,
        "x": x, "y": y, "width": width, "height": height,
    }


def run(
    tmp_path: Path, panel: list[dict[str, Any]], browser: list[dict[str, Any]],
    capsys: pytest.CaptureFixture[str], browser_width: float = 1080, *args: str,
) -> tuple[int, list[str], str]:
    files = []
    for source, width, cards in (("panel", 1080, panel), ("browser", browser_width, browser)):
        path = tmp_path / f"{source}.json"
        data = {"source": source, "version": 1, "viewport_width": width, "cards": cards}
        path.write_text(json.dumps(data), encoding="utf-8")
        files.append(str(path))
    code = compare.main([*files, *args])
    captured = capsys.readouterr()
    return code, captured.out.splitlines(), captured.err


def test_four_pixels_pass_and_more_fails(tmp_path: Path, capsys: Any) -> None:
    panel = [card(A, 2, 60, 100, 56), card(B, 2, 118, 100, 56)]
    ok = [card(A, 2, 56, 100, 60), card(B, 6, 118, 100, 56)]
    assert run(tmp_path, panel, ok, capsys)[:2] == (
        0, ["2 cards compared, 0 problems, tolerance 4 px"]
    )
    bad = [card(A, 2, 60, 100, 60.5), card(B, 2, 122.5, 100, 56)]
    code, out, _ = run(tmp_path, panel, bad, capsys)
    assert code == 1
    assert out[0].split() == [
        "size", A, "(tile):", "x", "+0.0,", "y", "+0.0,", "width", "+0.0,", "height", "-4.5"
    ]
    assert out[1].startswith("moved ") and "y -4.5" in out[1]
    assert run(tmp_path, panel, bad, capsys, 1080, "--tolerance", "5")[0] == 0


def test_visible_on_one_side_only_is_a_problem(tmp_path: Path, capsys: Any) -> None:
    panel = [card(A, 2, 60, 100, 56), card(B, visible=False)]
    browser = [card(A, visible=False), card(B, 2, 60, 100, 56)]
    code, out, _ = run(tmp_path, panel, browser, capsys)
    assert code == 1
    assert [line.split(" views")[0].strip() for line in out[:2]] == ["panel only", "browser only"]


def test_a_card_missing_from_either_dump_is_reported(tmp_path: Path, capsys: Any) -> None:
    code, out, _ = run(
        tmp_path, [card(A, 0, 0, 9, 9)], [card(B, 0, 0, 9, 9)], capsys
    )
    assert code == 1
    assert out[0].startswith("unmatched") and A in out[0]
    assert out[1].startswith("browser only") and B in out[1]


def test_a_wrapper_child_is_compared_with_its_wrapper(tmp_path: Path, capsys: Any) -> None:
    panel = [card(f"{A}.card", 0, 0, 100, 56)]
    assert run(tmp_path, panel, [card(A, 0, 0, 100, 56)], capsys)[0] == 0
    # The browser may list both the wrapper and the child.
    both = [card(A, 0, 0, 100, 56), card(f"{A}.card", 0, 0, 100, 56)]
    assert run(tmp_path, panel, both, capsys)[0] == 0


def test_nothing_visible_to_compare_is_not_a_pass(tmp_path: Path, capsys: Any) -> None:
    hidden = [card(A, visible=False)]
    assert run(tmp_path, hidden, hidden, capsys)[0] == 1


def test_different_view_widths_are_refused(tmp_path: Path, capsys: Any) -> None:
    cards = [card(A, 0, 0, 9, 9)]
    code, out, err = run(tmp_path, cards, cards, capsys, 1064)
    assert (code, out) == (2, [])
    assert "panel 1080, browser 1064" in err


@pytest.mark.parametrize("text", ["", "[]", '{"source": "panel", "version": 1, "cards": []}'])
def test_a_bad_file_is_refused_with_its_name(tmp_path: Path, capsys: Any, text: str) -> None:
    path = tmp_path / "panel.json"
    path.write_text(text, encoding="utf-8")
    assert compare.main([str(path), str(path)]) == 2
    assert "panel.json" in capsys.readouterr().err


def test_the_browser_script_sends_nothing() -> None:
    text = (TOOL / "dump.js").read_text(encoding="ascii")
    for word in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "callService", "hass"):
        assert word not in text, word
