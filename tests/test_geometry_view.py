"""View columns and section placement (PLAN.md 5.6, cards review G1)."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from hapanel.engine.importer.model import Section, View
from hapanel.engine.layout import (
    SectionGaps,
    column_layout,
    place_sections,
)

REPO = Path(__file__).resolve().parent.parent
GOLDEN = Path(__file__).parent / "fixtures" / "geometry.golden.json"


def _tool() -> ModuleType:
    path = REPO / "tools" / "regen_geometry_golden.py"
    spec = importlib.util.spec_from_file_location("regen_geometry_golden", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sec(i: int, span: int = 1, rows: int = 1, hidden: bool = False) -> Section:
    return Section(
        path=f"s{i}", type="grid", column_span=span, row_span=rows,
        visibility=(), disabled=hidden, cards=(),
    )


def make_view(sections: list[Section], max_columns: int = 4, dense: bool = False) -> View:
    return View(
        path="home", node_path="views[0]", type="sections", max_columns=max_columns,
        dense_section_placement=dense, theme=None, badges=(), header=None,
        sections=tuple(sections),
    )


def cols(width: float, max_columns: int = 4, n_sections: int = 8, gaps: SectionGaps | None = None):
    view = make_view([sec(i) for i in range(n_sections)], max_columns)
    return column_layout(width, view, view.sections, gaps or SectionGaps())


def place(width: float, sections: list[Section], heights: dict[str, float], **kw: Any):
    view = make_view(sections, kw.pop("max_columns", 4), kw.pop("dense", False))
    return place_sections(width, view, lambda s, _w: heights[s.path], lambda _s: True, **kw)


def rect(grid, path: str):
    return next(p for p in grid.sections if p.path == path)


# column count -------------------------------------------------------------------------------

@pytest.mark.parametrize(
    ("width", "expected"),
    [(100, 1), (200, 1), (405, 1), (406, 2), (607, 2), (608, 3), (809, 3), (810, 4), (5000, 4)],
)
def test_column_count_follows_the_minimum(width: float, expected: int) -> None:
    # gap 2, minimum 200: n = floor((W - 2) / 202), so n columns first fit at 202 n + 2.
    # The narrow gap is set to 2 so that widths of 600 px and less follow the same formula.
    assert cols(width, gaps=SectionGaps(narrow_column_gap=2)).columns == expected


def test_narrow_gap_at_600_and_not_at_601() -> None:
    narrow = cols(600)
    assert narrow.column_gap == 8.0
    assert narrow.columns == 2  # floor((600 - 16 + 8) / 208) = 2
    assert narrow.column_width == 288.0  # (600 - 16 - 8) / 2
    wide = cols(601)
    assert wide.column_gap == 2.0
    assert wide.columns == 2  # floor(599 / 202) = 2
    assert wide.column_width == 297.5  # (601 - 4 - 2) / 2


def test_narrow_gap_is_an_input() -> None:
    layout = cols(500, gaps=SectionGaps(narrow_column_gap=4))
    assert layout.column_gap == 4.0
    assert layout.columns == 2  # floor((500 - 8 + 4) / 204) = 2


def test_default_max_columns_is_four_and_three_limits_it() -> None:
    assert cols(3000).columns == 4
    assert cols(3000, max_columns=3).columns == 3
    assert cols(3000, max_columns=6).columns == 6


def test_zero_max_columns_means_the_default() -> None:
    assert cols(3000, max_columns=0).columns == 4


def test_columns_limited_by_total_column_span() -> None:
    view = make_view([sec(0), sec(1, span=2)])
    assert column_layout(3000, view, view.sections).columns == 3
    one = make_view([sec(0)])
    assert column_layout(3000, one, one.sections).columns == 1
    assert column_layout(3000, one, ()).columns == 1  # no sections still gives one column


def test_hidden_sections_do_not_count_toward_the_span() -> None:
    view = make_view([sec(0), sec(1, hidden=True), sec(2)])
    grid = place(3000, list(view.sections), {"s0": 10, "s2": 10})
    assert grid.layout.columns == 2


# width and centring -------------------------------------------------------------------------

def test_column_width_is_capped_at_500_and_block_centred() -> None:
    layout = cols(1920, max_columns=3)
    assert layout.column_width == 500.0
    assert layout.wrapper_width == 1504.0  # 3 x 500 + 2 x 2
    assert layout.wrapper_x == 208.0  # (1920 - 1504) / 2


def test_uncapped_block_fills_the_wrapper() -> None:
    layout = cols(1000)
    assert layout.columns == 4
    assert layout.column_width == 247.5  # (1000 - 4 - 6) / 4
    assert layout.wrapper_x == 2.0
    assert layout.wrapper_width == 996.0


# placement ----------------------------------------------------------------------------------

def test_column_span_is_clamped_to_the_column_count() -> None:
    grid = place(450, [sec(0, span=3), sec(1)], {"s0": 50, "s1": 60})
    assert grid.layout.columns == 2
    wide = rect(grid, "s0")
    assert wide.columns == 2
    assert wide.width == grid.layout.wrapper_width
    assert rect(grid, "s1").row == 1


def test_row_span_holds_the_cells_below() -> None:
    sections = [sec(0, rows=2), sec(1), sec(2), sec(3)]
    grid = place(450, sections, {"s0": 100, "s1": 20, "s2": 20, "s3": 20})
    assert (rect(grid, "s1").column, rect(grid, "s1").row) == (1, 0)
    # s2 cannot use the cell under s0, so it goes to column 1 of row 1
    assert (rect(grid, "s2").column, rect(grid, "s2").row) == (1, 1)
    assert (rect(grid, "s3").column, rect(grid, "s3").row) == (0, 2)
    assert rect(grid, "s0").rows == 2
    assert rect(grid, "s0").height == 100.0


def test_huge_row_span_model_places_at_once() -> None:
    from hapanel.engine.ha.registries import Registries
    from hapanel.engine.importer.model import PolicyInputs, build_model

    class _A:
        confirm_entities: tuple[str, ...] = ()
        pin_entities: tuple[str, ...] = ()

    config = {"views": [{"type": "sections", "sections": [
        {"row_span": 1000000000, "cards": []}, {"cards": []}]}]}
    view = build_model(config, Registries.from_payloads(), {}, PolicyInputs(_A())).views[0]
    grid = place_sections(450, view, lambda *_: 10, lambda _s: True)
    assert [p.path for p in grid.sections] == [s.path for s in view.sections]
    assert rect(grid, view.sections[0].path).rows == 1


def test_row_span_grows_its_rows_when_it_is_the_tallest() -> None:
    grid = place(450, [sec(0, rows=2), sec(1), sec(2)], {"s0": 100, "s1": 20, "s2": 20})
    # rows hold 20 and 20 with a 2 px gap = 42; s0 needs 58 more, 29 per row
    assert rect(grid, "s2").y == 2 + (20 + 29) + 2


def test_hidden_section_takes_no_cell() -> None:
    sections = [sec(0), sec(1, hidden=True), sec(2)]
    grid = place(450, sections, {"s0": 10, "s1": 999, "s2": 10})
    assert [p.path for p in grid.sections] == ["s0", "s2"]
    assert rect(grid, "s2").column == 1
    assert grid.height == 14.0


def test_visible_predicate_hides_a_section() -> None:
    view = make_view([sec(0), sec(1)])
    grid = place_sections(450, view, lambda *_: 10, lambda s: s.path != "s0")
    assert [p.path for p in grid.sections] == ["s1"]


def test_second_row_starts_below_the_tallest_section_of_the_first() -> None:
    sections = [sec(0), sec(1), sec(2)]
    grid = place(450, sections, {"s0": 40, "s1": 130, "s2": 10})
    assert rect(grid, "s0").y == 2.0
    assert rect(grid, "s1").y == 2.0
    assert rect(grid, "s0").height == 40.0  # align-items start: no stretch
    assert rect(grid, "s2").y == 2 + 130 + 2


def test_non_dense_cursor_does_not_back_fill() -> None:
    # s0 takes one of two columns, s1 needs both and so wraps; s2 must not fill the hole
    grid = place(450, [sec(0), sec(1, span=2), sec(2)], {"s0": 10, "s1": 10, "s2": 10})
    assert rect(grid, "s1").row == 1
    assert (rect(grid, "s2").row, rect(grid, "s2").column) == (2, 0)


def test_header_height_and_padding() -> None:
    grid = place(450, [sec(0)], {"s0": 50}, header_height=48)
    assert rect(grid, "s0").y == 50.0  # header + one row gap of padding
    assert grid.height == 48 + 2 + 50 + 2


def test_empty_view() -> None:
    grid = place(450, [], {}, header_height=10)
    assert grid.sections == ()
    assert grid.height == 14.0


def test_dense_placement_is_reported_unsupported() -> None:
    grid = place(450, [sec(0)], {"s0": 10}, dense=True)
    assert grid.unsupported == ("dense_section_placement",)
    assert place(450, [sec(0)], {"s0": 10}).unsupported == ()


def test_section_height_receives_the_section_width() -> None:
    seen: list[float] = []
    view = make_view([sec(0, span=2), sec(1)])
    place_sections(1000, view, lambda s, w: seen.append(w) or 10.0, lambda _s: True)
    # three columns of (1000 - 4 - 4) / 3 and a span of two: 2 x 330.67 + 2
    assert seen == [pytest.approx(663.33, abs=0.01), pytest.approx(330.67, abs=0.01)]


# golden -------------------------------------------------------------------------------------

def _close(a: Any, b: Any, path: str = "") -> None:
    if isinstance(a, dict):
        assert a.keys() == b.keys(), path
        for key in a:
            _close(a[key], b[key], f"{path}.{key}")
    elif isinstance(a, list):
        assert len(a) == len(b), path
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            _close(x, y, f"{path}[{i}]")
    elif isinstance(a, float) or isinstance(b, float):
        assert a == pytest.approx(b, abs=0.01), path
    else:
        assert a == b, path


def test_golden_rectangles_match_to_a_hundredth_of_a_pixel() -> None:
    golden = json.loads(GOLDEN.read_text(encoding="ascii"))
    tool = _tool()
    assert sorted(k for k in golden if k != "nested") == sorted(tool.CASES)  # nested: cards tests
    for name, case in tool.CASES.items():
        _close(tool.compute(case), golden[name], name)


def test_golden_hand_checked_values() -> None:
    golden = json.loads(GOLDEN.read_text(encoding="ascii"))
    desk = golden["desktop_four_columns"]
    assert desk["layout"]["column_width"] == 477.5  # (1920 - 4 - 6) / 4
    second = desk["sections"][4]  # the two-column section wraps below the tallest first-row one
    assert second["y"] == 2 + 300 + 2
    assert second["width"] == 957.0  # 2 x 477.5 + 2
    three = golden["max_columns_three_centred"]
    assert three["layout"]["wrapper_x"] == 208.0
    assert three["sections"][0]["y"] == 50.0
    phone = golden["phone_narrow_gap"]
    assert phone["layout"]["column_gap"] == 8.0
    assert golden["dense_unsupported"]["unsupported"] == ["dense_section_placement"]


def test_regeneration_gives_no_diff() -> None:
    assert _tool().render() == GOLDEN.read_text(encoding="ascii")
