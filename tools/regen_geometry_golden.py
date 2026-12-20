"""Regenerate tests/fixtures/geometry.golden.json from the layout module.

Run from the dev venv:

    python tools/regen_geometry_golden.py [--out PATH]

Each case is a synthetic view: a viewport width, the view settings and a list of sections with
their column span, row span, hidden flag and own height. The golden file holds the column layout
and the section rectangles `hapanel.engine.layout.place_sections` gives. A few values of
these cases are checked by hand in tests/test_geometry_view.py; the rest is frozen output of
place_sections, and the M3 browser dump is the acceptance test. tests/test_geometry_view.py checks
that regeneration gives no diff.

The "nested" key holds the rectangles `place_descendants` gives for containers of the synthetic
overview scenario (its horizontal-stack, vertical-stack, two-column grid and
vertical-stack-in-card) and for a few built cases (a grid with the clock and weather cards, a
two-deep stack, a hidden child). Child heights come from `content_height`, so the clock and the
weather card take FALLBACK_HEIGHT. The values were reviewed by hand against the rules in
`layout.place_children`; the browser dump is the acceptance test.
"""

import argparse
import dataclasses
import json
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from hapanel.engine.fake import read_scenario  # noqa: E402
from hapanel.engine.ha.registries import Registries  # noqa: E402
from hapanel.engine.importer.model import (  # noqa: E402
    CardNode,
    PolicyInputs,
    Section,
    View,
    build_model,
)
from hapanel.engine.importer.pipeline import import_dashboard  # noqa: E402
from hapanel.engine.layout import (  # noqa: E402
    Placement,
    content_height,
    place_descendants,
    place_sections,
)

GOLDEN = REPO / "tests" / "fixtures" / "geometry.golden.json"
SCENARIO = REPO / "tests" / "fixtures" / "scenarios" / "overview-synthetic"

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


@dataclasses.dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def _walk(nodes: Any) -> Any:
    for node in nodes:
        yield node
        yield from _walk(node.children)


def _tile(entity: str) -> dict[str, Any]:
    return {"type": "tile", "entity": entity}


# The clock and weather cards are those of overview.yaml (the first section of the scenario).
_CLOCK = {"type": "clock", "clock_style": "digital", "show_seconds": False}
_WEATHER = {"type": "weather-forecast", "entity": "weather.fx_home", "show_forecast": True}

# name -> (card config, container width, paths hidden by a condition, as child indexes)
BUILT: dict[str, tuple[dict[str, Any], float, tuple[int, ...]]] = {
    "grid_clock_weather": (
        {"type": "grid", "columns": 2, "square": False, "cards": [_CLOCK, _WEATHER]}, 477.5, (),
    ),
    "two_deep_stack": (
        {"type": "vertical-stack", "cards": [
            {"type": "horizontal-stack", "cards": [_tile("light.a"), _tile("light.b")]},
            {"type": "grid", "columns": 2, "square": False,
             "cards": [_tile("light.c"), _tile("light.d"), _tile("light.e")]},
            _tile("light.f"),
        ]}, 477.5, (),
    ),
    "hidden_child_closes_gap": (
        {"type": "vertical-stack", "cards": [
            _tile("light.a"), _tile("light.b"), _tile("light.c"),
        ]}, 477.5, (1,),
    ),
}


def _nested(container: CardNode, width: float, hidden: frozenset[str]) -> dict[str, Any]:
    def visible(node: CardNode) -> bool:
        return node.path not in hidden

    def height(node: CardNode, w: float) -> float:
        return content_height(node, w, visible=visible)

    total = content_height(container, width, visible=visible)
    rect = Placement(container.path, 0.0, 0.0, width, total, 0, 0, 1, None)
    return {
        "type": container.type,
        "width": width,
        "height": total,
        "children": [
            dataclasses.asdict(p) for p in place_descendants(container, rect, height, visible)
        ],
    }


def nested_cases() -> dict[str, Any]:
    scenario = read_scenario(SCENARIO)
    result = import_dashboard(
        scenario.dashboard, scenario.registries, scenario.states, PolicyInputs(_Actions())
    )
    if result.model is None:
        raise RuntimeError("the synthetic scenario did not import")
    cards = [c for v in result.model.views for s in v.sections for c in s.cards]
    out: dict[str, Any] = {}
    for kind, name in (
        ("horizontal-stack", "scenario_horizontal_stack"),
        ("vertical-stack", "scenario_vertical_stack"),
        ("custom:vertical-stack-in-card", "scenario_vertical_stack_in_card"),
    ):
        node = next(n for n in _walk(cards) if n.type == kind)
        out[name] = _nested(node, 477.5, frozenset())
    grid = next(n for n in _walk(cards) if n.type == "grid" and n.fields.get("columns") == 2)
    out["scenario_grid_two_columns_square"] = _nested(grid, 477.5, frozenset())
    for name, (config, width, hidden_indexes) in BUILT.items():
        view = {"path": "home", "type": "sections",
                "sections": [{"cards": [config]}]}
        model = build_model({"views": [view]}, Registries.from_payloads(), {},
                            PolicyInputs(_Actions()))
        node = model.views[0].sections[0].cards[0]
        hidden = frozenset(node.children[i].path for i in hidden_indexes)
        out[name] = _nested(node, width, hidden)
    return out


def render() -> str:
    golden: dict[str, Any] = {name: compute(case) for name, case in CASES.items()}
    golden["nested"] = nested_cases()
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
