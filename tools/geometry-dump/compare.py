"""Compare the panel's card rectangles with the browser's (PLAN.md 14.2, GUI-DESIGN.md 6.4).

    python tools/geometry-dump/compare.py PANEL.json BROWSER.json [--tolerance 4]

PANEL.json comes from `hapanel panel --geometry-out FILE`, BROWSER.json from dump.js. Cards are
matched by path. A panel card at `X.card` (the child of a conditional or auto-entities card)
that the browser did not list is compared with the browser's `X`, which has the same rectangle.

Each bad card is one line. `size` means its own width or height is off: fix those first, because
every card below one is then `moved`. A card visible on one side only is `panel only` or
`browser only`; a panel card with no browser entry is `unmatched`.

Exit codes: 0 every card within the tolerance, 1 at least one bad or unmatched card, 2 the files
cannot be compared (unreadable, wrong kind, or view widths that differ by more than 1 px).
"""

import argparse
import json
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

WIDTH_TOLERANCE = 1.0
SIDES = ("x", "y", "width", "height")


class DumpError(Exception):
    pass


@dataclass(frozen=True)
class Card:
    type: str
    visible: bool
    rect: tuple[float, float, float, float]


@dataclass(frozen=True)
class Problem:
    kind: str
    path: str
    type: str
    delta: tuple[float, float, float, float] | None = None

    def line(self) -> str:
        text = f"{self.kind:<12} {self.path} ({self.type})"
        if self.delta is None:
            return text
        parts = (f"{side} {value:+.1f}" for side, value in zip(SIDES, self.delta, strict=True))
        return f"{text}: {', '.join(parts)}"


def _number(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise DumpError("a width or rectangle value is not a number")
    return float(value)


def read_dump(path: Path, source: str) -> tuple[float, dict[str, Card]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise DumpError(f"{path.name}: {type(error).__name__}") from None
    if not isinstance(data, dict) or data.get("source") != source or data.get("version") != 1:
        raise DumpError(f"{path.name}: not a version 1 {source} dump")
    if not isinstance(data.get("cards"), list) or not data["cards"]:
        raise DumpError(f"{path.name}: no cards")
    cards: dict[str, Card] = {}
    for item in data["cards"]:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            raise DumpError(f"{path.name}: a card has no path")
        x, y, width, height = (_number(item.get(side)) for side in SIDES)
        cards[item["path"]] = Card(
            str(item.get("type")), item.get("visible") is True, (x, y, width, height)
        )
    return _number(data.get("viewport_width")), cards


def compare(
    panel: dict[str, Card], browser: dict[str, Card], tolerance: float
) -> tuple[int, list[Problem]]:
    """The number of cards compared (visible on both sides) and every problem, panel order."""
    compared = 0
    problems: list[Problem] = []
    used: set[str] = set()
    for path, mine in panel.items():
        key = path
        if key not in browser and key.endswith(".card"):
            key = key.removesuffix(".card")
        theirs = browser.get(key)
        if theirs is None:
            if mine.visible:
                problems.append(Problem("unmatched", path, mine.type))
            continue
        used.add(key)
        if mine.visible != theirs.visible:
            kind = "panel only" if mine.visible else "browser only"
            problems.append(Problem(kind, path, mine.type))
            continue
        if not mine.visible:
            continue
        compared += 1
        dx, dy, dw, dh = (a - b for a, b in zip(mine.rect, theirs.rect, strict=True))
        if max(abs(dw), abs(dh)) > tolerance:
            problems.append(Problem("size", path, mine.type, (dx, dy, dw, dh)))
        elif max(abs(dx), abs(dy)) > tolerance:
            problems.append(Problem("moved", path, mine.type, (dx, dy, dw, dh)))
    for path, theirs in browser.items():
        # A wrapper the panel replaced by its child is in `used`; so is a child it draws itself.
        wraps = any(name.startswith((f"{path}.card", f"{path}.cards[")) for name in panel)
        if theirs.visible and path not in used and not wraps:
            problems.append(Problem("browser only", path, theirs.type))
    return compared, problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="compare panel and browser card rectangles")
    parser.add_argument("panel", type=Path)
    parser.add_argument("browser", type=Path)
    parser.add_argument("--tolerance", type=float, default=4.0, help="pixels (default 4)")
    args = parser.parse_args(argv)
    try:
        panel_width, panel = read_dump(args.panel, "panel")
        browser_width, browser = read_dump(args.browser, "browser")
        if abs(panel_width - browser_width) > WIDTH_TOLERANCE:
            raise DumpError(
                f"the view widths differ: panel {panel_width:g}, browser {browser_width:g}"
            )
    except DumpError as error:
        print(f"cannot compare: {error}", file=sys.stderr)
        return 2
    compared, problems = compare(panel, browser, args.tolerance)
    for problem in problems:
        print(problem.line())
    print(f"{compared} cards compared, {len(problems)} problems, tolerance {args.tolerance:g} px")
    return 1 if problems or not compared else 0


if __name__ == "__main__":
    sys.exit(main())
