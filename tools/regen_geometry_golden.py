"""Regenerate tests/fixtures/geometry.golden.json from the layout module.

Run from the dev venv:

    python tools/regen_geometry_golden.py [--out PATH]

Each case is a synthetic view: a viewport width, the view settings and a list of sections with
their column span, row span, hidden flag and own height. The golden file holds the column layout
and the section rectangles `hapanel.engine.layout.place_sections` gives. A few values of
these cases are checked by hand in tests/test_geometry_view.py; the rest is frozen output of
place_sections, and the M3 browser dump is the acceptance test. tests/test_geometry_view.py checks
that regeneration gives no diff.
"""

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from hapanel.engine.importer.model import Section, View  # noqa: E402
from hapanel.engine.layout import place_sections  # noqa: E402

GOLDEN = REPO / "tests" / "fixtures" / "geometry.golden.json"

# name -> (viewport_width, view settings, header_height, sections as (span, rows, hidden, height))
CASES: dict[str, dict[str, Any]] = {
    "desktop_four_columns": {
        "width": 1920, "header": 0,
        "sections": [(1, 1, False, 300), (1, 1, False, 120), (1, 1, False, 80), (1, 1, False, 200),
                     (2, 1, False, 90), (1, 1, False, 400)],
    },
    "max_columns_three_centred": {
        "width": 1920, "max_columns": 3, "header": 48,
        "sections": [(1, 1, False, 100), (1, 1, False, 100), (1, 1, False, 100),
                     (1, 1, False, 250)],
    },
    "tablet_two_columns": {
        "width": 601, "header": 0,
        "sections": [(1, 1, False, 100), (1, 1, False, 160), (3, 1, False, 70),
                     (1, 2, False, 300), (1, 1, True, 999), (1, 1, False, 50)],
    },
    "phone_narrow_gap": {
        "width": 390, "header": 0,
        "sections": [(1, 1, False, 120), (2, 1, False, 80)],
    },
    "dense_unsupported": {
        "width": 1000, "dense": True, "header": 0,
        "sections": [(2, 1, False, 100), (2, 1, False, 100), (1, 1, False, 100)],
    },
}


def build(case: dict[str, Any]) -> tuple[View, dict[str, float]]:
    sections = []
    heights: dict[str, float] = {}
    for i, (span, rows, hidden, height) in enumerate(case["sections"]):
        path = f"views[0].sections[{i}]"
        heights[path] = float(height)
        sections.append(Section(
            path=path, type="grid", column_span=span, row_span=rows,
            visibility=(), disabled=hidden, cards=(),
        ))
    view = View(
        path="home", node_path="views[0]", type="sections",
        max_columns=case.get("max_columns", 4),
        dense_section_placement=case.get("dense", False),
        theme=None, badges=(), header=None, sections=tuple(sections),
    )
    return view, heights


def compute(case: dict[str, Any]) -> dict[str, Any]:
    view, heights = build(case)
    grid = place_sections(
        case["width"], view, lambda s, _w: heights[s.path], lambda _s: True,
        header_height=float(case["header"]),
    )
    return {
        "layout": dataclasses.asdict(grid.layout),
        "height": grid.height,
        "unsupported": list(grid.unsupported),
        "sections": [dataclasses.asdict(p) for p in grid.sections],
    }


def render() -> str:
    golden = {name: compute(case) for name, case in CASES.items()}
    return json.dumps(golden, indent=2, ensure_ascii=True) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=GOLDEN)
    args = parser.parse_args()
    with args.out.open("w", encoding="ascii", newline="\n") as handle:
        handle.write(render())
    return 0


if __name__ == "__main__":
    sys.exit(main())
