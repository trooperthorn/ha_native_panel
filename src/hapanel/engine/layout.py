"""Card grid sizes and the section grid (PLAN.md 5.6, cards review G2).

Pure functions: no I/O, no clock, the same input gives the same output. Computation uses floats
and results are rounded to 0.01 px.

`default_grid_options(type, fields)` is the per-type table of frontend 20261125.5 (the file and
line of each rule is in a comment at its entry). `effective_grid_options` overlays the card's
`grid_options` key by key (cards/hui-card.ts:87-128) and clamps to the min and max
(common/compute-card-grid-size.ts:55-77). A missing `columns` is 12, never "full".

`place_cards` places the cards of one section in a grid of 12 x `column_span` columns
(sections/hui-grid-section.ts:235-241) with row-major auto-placement and no dense packing. A card
with fixed rows spans N tracks and is N x (56 + gap) - gap tall (:256, :264-269); a card with rows
"auto" sits in one track and takes the height `content_height(node, width)` gives. A track is
56 px or the tallest auto card in it. Hidden and disabled cards take no cell (:127, :282-284).
Where a track holds both a fixed-row card and an auto card the rectangle is marked approximate
(M3 compares it with a browser dump, decision i). A fractional fixed row count spans
ceil(rows) tracks. `min_rows` and `max_rows` clamp a numeric `rows` only; they do not change the
height of an auto card (UNVERIFIED against the browser). A tile gets one row per feature
(below the name; inline keeps the first feature beside it) from hui-tile-card.ts getGridOptions,
read in the local frontend checkout at tag 20260826.7, not 20261125.5 (recheck against the newer
tag). The clock size default (small when `clock_size` is unset) is UNVERIFIED and listed for
the M3 browser dump.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from hapanel.engine.ha.history import rose_speeds
from hapanel.engine.importer.cards import HOME_CARD, CardClass
from hapanel.engine.importer.model import CardNode, GridOptions, Section, View
from hapanel.engine.present.sky import sky_height

ROW_HEIGHT = 56.0
GAP = 2.0
BASE_COLUMNS = 12
DEFAULT_COLUMNS = 12
MAX_ROWS = 100


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:  # an int too large for a float
        return None
    return number if math.isfinite(number) else None


def _whole(value: float) -> int | float:
    return int(value) if float(value).is_integer() else value


def default_grid_options(type: str, fields: Mapping[str, Any]) -> GridOptions:  # noqa: A002
    """The frontend's own grid options for a card type, before the config overlay."""
    if type == "tile":  # hui-tile-card.ts:118-141, card-features/common/feature-layout.ts:28-35
        features = fields.get("features")
        count = len(features) if isinstance(features, list | tuple) else 0
        vertical = bool(fields.get("vertical"))
        inline = not vertical and fields.get("features_position") == "inline"
        below = count
        if inline and count:
            below = count - 1  # the first feature sits beside the name
        columns_used = min(below, 2) if inline else 1
        feature_rows = math.ceil(below / max(columns_used, 1)) if count else 0
        rows = 1 + feature_rows + (1 if vertical else 0)
        min_columns = 3 if vertical else 12 if inline and count else 6
        return GridOptions(columns=6, rows=rows, min_columns=min_columns, min_rows=rows)
    if type == "heading":  # hui-heading-card.ts:89-95
        return GridOptions(columns="full", rows="auto")
    if type == "calendar":  # hui-calendar-card.ts:143-150
        return GridOptions(columns=12, rows=6, min_rows=4)
    if type == "clock":  # hui-clock-card.ts:43-95; default small when unset: UNVERIFIED
        size = fields.get("clock_size")
        rows = 2 if size in ("medium", "large") else 1
        return GridOptions(columns=6, rows=rows, max_rows=4)
    if type == "weather-forecast":  # hui-weather-forecast-card.ts:731-755
        only_current = (
            fields.get("show_current") is not False and fields.get("show_forecast") is False
        )
        return GridOptions(columns=12, rows=2 if only_current else "auto")
    if type in ("thermostat", "humidifier"):
        return GridOptions(columns=12, rows=5)
    if type == "entities":
        return GridOptions(columns=12, rows="auto")
    if type == "statistics-graph":
        return GridOptions(columns=12, rows="auto", min_rows=3)
    if type == "gauge":
        return GridOptions(min_rows=2)
    if type == "custom:bubble-card":  # ha_card_bubble src/index.js:564-577
        cfg_columns = _num(fields.get("columns"))
        cfg_rows = _num(fields.get("rows"))
        columns = 12
        # Range check on the raw value first, so the multiply and round cannot overflow.
        if cfg_columns is not None and 0 < cfg_columns <= BASE_COLUMNS:
            columns = round(cfg_columns * 3)
            if not 1 <= columns <= BASE_COLUMNS:
                columns = 12
        bubble_rows: int | float | str = "auto"
        if cfg_rows is not None and 1 <= cfg_rows <= MAX_ROWS:
            bubble_rows = _whole(cfg_rows)
        return GridOptions(columns=columns, rows=bubble_rows)
    return GridOptions(columns=12, rows="auto")


def for_each_grid_options() -> GridOptions:
    """The grid options of an expanded for_each card: columns 12, min_columns 1."""
    return GridOptions(columns=12, rows="auto", min_columns=1)


def _clamp(value: float, low: float | None, high: float | None) -> float:
    if high is not None:
        value = min(value, high)
    if low is not None:
        value = max(value, low)
    return value


def effective_grid_options(
    type: str,  # noqa: A002
    fields: Mapping[str, Any],
    config: GridOptions,
    *,
    for_each: bool = False,
) -> GridOptions:
    """Defaults, overlaid key by key with the config's options, then clamped to min and max."""
    base = for_each_grid_options() if for_each else default_grid_options(type, fields)
    merged: dict[str, Any] = {}
    for key in ("columns", "rows", "min_columns", "max_columns", "min_rows", "max_rows"):
        override = getattr(config, key)
        merged[key] = override if override is not None else getattr(base, key)
    if merged["columns"] is None:
        merged["columns"] = DEFAULT_COLUMNS
    if merged["rows"] is None:
        merged["rows"] = "auto"
    columns = merged["columns"]
    if isinstance(columns, int | float) and not isinstance(columns, bool):
        merged["columns"] = _whole(
            _clamp(float(columns), _num(merged["min_columns"]), _num(merged["max_columns"]))
        )
    rows = merged["rows"]
    if isinstance(rows, int | float) and not isinstance(rows, bool):
        merged["rows"] = _whole(
            _clamp(float(rows), _num(merged["min_rows"]), _num(merged["max_rows"]))
        )
    return GridOptions(**merged)


@dataclass(frozen=True)
class Placement:
    path: str
    x: float
    y: float
    width: float
    height: float
    column: int  # zero-based start column
    row: int  # zero-based start track
    columns: int
    rows: int | None  # tracks spanned; None for an auto card (one track)
    approximate: bool = False


def _r(value: float) -> float:
    return round(value + 0.0, 2)


def place_cards(
    section: Section,
    section_width: float,
    content_height: Callable[[CardNode, float], float],
    visible: Callable[[CardNode], bool],
    *,
    gap: float = GAP,
) -> tuple[Placement, ...]:
    total = BASE_COLUMNS * max(1, section.column_span)
    col_w = (section_width - gap * (total - 1)) / total

    items: list[tuple[CardNode, int, int | None]] = []  # node, column count, row span or None
    exact_rows: list[float | None] = []
    for node in section.cards:
        if node.disabled or not visible(node):
            continue
        eff = effective_grid_options(
            node.type, node.fields, node.grid_options,
            for_each=bool(node.provenance and node.provenance.for_each and node.for_each),
        )
        columns = eff.columns
        if columns == "full" or not isinstance(columns, int | float):
            span = total
        else:
            span = min(total, max(1, math.ceil(columns)))
        rows = eff.rows
        row_span = max(1, math.ceil(rows)) if isinstance(rows, int | float) else None
        items.append((node, span, row_span))
        exact_rows.append(float(rows) if isinstance(rows, int | float) else None)

    occupied: set[tuple[int, int]] = set()
    spots: list[tuple[int, int]] = []
    row = col = 0
    for _node, span, row_span in items:
        height = row_span or 1
        while True:
            if col + span > total:
                row, col = row + 1, 0
                continue
            cells = [(r, c) for r in range(row, row + height) for c in range(col, col + span)]
            if any(cell in occupied for cell in cells):
                col += 1
                continue
            break
        occupied.update(cells)
        spots.append((row, col))

    track_count = max((r + (rs or 1) for (r, _c), (_n, _s, rs) in zip(spots, items, strict=True)),
                      default=0)
    tracks = [ROW_HEIGHT] * track_count
    auto_heights: dict[int, float] = {}
    for (r, _c), (node, span, rs) in zip(spots, items, strict=True):
        if rs is None:
            width = span * col_w + (span - 1) * gap
            auto_heights[r] = max(auto_heights.get(r, 0.0), content_height(node, width))
    fixed_tracks: set[int] = set()
    for (start, _c), (_n, _s, rs) in zip(spots, items, strict=True):
        if rs is not None:
            fixed_tracks.update(range(start, start + rs))
    for track, h in auto_heights.items():
        tracks[track] = max(ROW_HEIGHT, h)
    mixed = fixed_tracks & set(auto_heights)

    tops: list[float] = []
    y: float = 0.0
    for h in tracks:
        tops.append(y)
        y += h + gap

    out: list[Placement] = []
    for (r, c), (node, span, rs), exact in zip(spots, items, exact_rows, strict=True):
        count = rs or 1
        card_h: float = sum(tracks[r:r + count]) + gap * (count - 1)
        if exact is not None and all(t == ROW_HEIGHT for t in tracks[r:r + count]):
            card_h = exact * (ROW_HEIGHT + gap) - gap
        approximate = (rs is None and r in mixed) or (
            rs is not None and any(t in mixed for t in range(r, r + count))
        )
        out.append(Placement(
            path=node.path,
            x=_r(c * (col_w + gap)),
            y=_r(tops[r]),
            width=_r(span * col_w + (span - 1) * gap),
            height=_r(card_h),
            column=c, row=r, columns=span, rows=rs, approximate=approximate,
        ))
    return tuple(out)


# ---------------------------------------------------------------------------------------------
# View columns and section placement (views/hui-sections-view.ts, cards review G1)
# ---------------------------------------------------------------------------------------------

COLUMN_MIN = 200.0  # PLAN.md 5.6, themes/optimized.yaml:21
COLUMN_MAX = 500.0  # :572-575, :596-601
DEFAULT_MAX_COLUMNS = 4  # :175-187
NARROW_BREAKPOINT = 600.0  # :553, :559-563; at this width or less the narrow gap applies
SECTION_GAP = 2.0  # theme ha-view-sections-column-gap and -row-gap (dashboard-inventory.md)
NARROW_COLUMN_GAP = 8.0  # frontend default; whether the theme overrides it is UNVERIFIED


@dataclass(frozen=True)
class SectionGaps:
    """Gaps between sections. `narrow_column_gap` replaces `column_gap` at 600 px or less."""

    column_gap: float = SECTION_GAP
    row_gap: float = SECTION_GAP
    narrow_column_gap: float = NARROW_COLUMN_GAP


@dataclass(frozen=True)
class ColumnLayout:
    columns: int
    column_width: float
    column_gap: float
    row_gap: float
    wrapper_x: float  # left edge of the centred column block
    wrapper_width: float  # columns x width + gaps; the wrapper's max-width is columns x 500 + gaps


@dataclass(frozen=True)
class SectionPlacement:
    path: str
    x: float
    y: float
    width: float
    height: float
    column: int  # zero-based start column
    row: int  # zero-based start row
    columns: int  # column span after the clamp to the column count
    rows: int


@dataclass(frozen=True)
class SectionGrid:
    layout: ColumnLayout
    sections: tuple[SectionPlacement, ...]
    height: float  # header, padding, rows and gaps
    unsupported: tuple[str, ...] = ()


def column_layout(
    viewport_width: float,
    view: View,
    visible_sections: Sequence[Section],
    gaps: SectionGaps = SectionGaps(),
) -> ColumnLayout:
    """Column count and width of a sections view (hui-sections-view.ts).

    The wrapper pads one gap on each side, so n = floor((W - 2 gap + gap) / (min + gap)), at least
    1, at most `view.max_columns` (4 when the view sets none), and at most the sum of the visible
    sections' `column_span`. The column is min(500, (W - 2 gap - (n - 1) gap) / n) wide and the
    block is centred."""
    gap = gaps.narrow_column_gap if viewport_width <= NARROW_BREAKPOINT else gaps.column_gap
    limit = view.max_columns if view.max_columns >= 1 else DEFAULT_MAX_COLUMNS
    fit = max(1, math.floor((viewport_width - 2 * gap + gap) / (COLUMN_MIN + gap)))
    wanted = sum(max(1, s.column_span) for s in visible_sections)
    n = max(1, min(fit, limit, wanted))
    width = min(COLUMN_MAX, (viewport_width - 2 * gap - (n - 1) * gap) / n)
    total = n * width + (n - 1) * gap
    return ColumnLayout(
        columns=n,
        column_width=_r(width),
        column_gap=gap,
        row_gap=gaps.row_gap,
        wrapper_x=_r((viewport_width - total) / 2),
        wrapper_width=_r(total),
    )


def place_sections(
    viewport_width: float,
    view: View,
    section_height: Callable[[Section, float], float],
    visible: Callable[[Section], bool],
    *,
    header_height: float = 0.0,
    gaps: SectionGaps = SectionGaps(),
) -> SectionGrid:
    """Place a view's sections on its columns: grid-auto-flow row, align-items start, non-dense.

    `section_height(section, width)` is the section's own height at its width. Hidden and
    disabled sections take no cell. A section spans min(column_span, n) columns and `row_span`
    rows. Each row is as tall as its tallest section; a section spanning several rows adds only
    what its rows lack, spread evenly (UNVERIFIED against a browser dump). The container pads
    the row gap above and below, under `header_height`. A view with `dense_section_placement`
    is reported in `unsupported` and still placed non-dense. Whether a pop-up-only section takes
    a cell is UNVERIFIED (U26) and not decided here."""
    shown = [s for s in view.sections if not s.disabled and visible(s)]
    layout = column_layout(viewport_width, view, shown, gaps)
    n = layout.columns
    unsupported = ("dense_section_placement",) if view.dense_section_placement else ()

    occupied: set[tuple[int, int]] = set()
    cells: list[tuple[Section, int, int, int, int, float, float]] = []
    row = col = 0
    for sec in shown:
        span = min(n, max(1, sec.column_span))
        rows = max(1, sec.row_span)
        while True:  # the cursor only moves forward; no dense back-filling
            if col + span > n:
                row, col = row + 1, 0
            if any((row + dr, col + dc) in occupied for dr in range(rows) for dc in range(span)):
                col += 1
                continue
            break
        for dr in range(rows):
            for dc in range(span):
                occupied.add((row + dr, col + dc))
        width = span * layout.column_width + (span - 1) * layout.column_gap
        cells.append((sec, row, col, span, rows, width, float(section_height(sec, width))))
        col += span

    row_count = max((c[1] + c[4] for c in cells), default=0)
    heights = [0.0] * row_count
    for _, r0, _, _, rows, _, h in cells:
        if rows == 1:
            heights[r0] = max(heights[r0], h)
    for _, r0, _, _, rows, _, h in cells:
        if rows > 1:
            have = sum(heights[r0:r0 + rows]) + (rows - 1) * layout.row_gap
            if h > have:
                for i in range(r0, r0 + rows):
                    heights[i] += (h - have) / rows
    tops: list[float] = []
    y = header_height + layout.row_gap
    for h in heights:
        tops.append(y)
        y += h + layout.row_gap

    placed = tuple(
        SectionPlacement(
            path=sec.path,
            x=_r(layout.wrapper_x + c0 * (layout.column_width + layout.column_gap)),
            y=_r(tops[r0]),
            width=_r(width),
            height=_r(h),
            column=c0,
            row=r0,
            columns=span,
            rows=rows,
        )
        for sec, r0, c0, span, rows, width, h in cells
    )
    total = y if row_count else header_height + 2 * layout.row_gap
    return SectionGrid(layout, placed, _r(total), unsupported)


# ---------------------------------------------------------------------------------------------
# Children of stacks, grid and vertical-stack-in-card
# ---------------------------------------------------------------------------------------------

CONTAINER_TYPES = frozenset(
    {"vertical-stack", "horizontal-stack", "grid", "custom:vertical-stack-in-card"}
)
# hui-vertical-stack-card, hui-horizontal-stack-card and hui-grid-card all style their #root with
# a gap of var(--vertical-stack-card-gap, var(--stack-card-gap, 8px)), the horizontal variant,
# and var(--grid-card-gap, 8px). Read in the minified hass_frontend 20260930.5, files
# frontend_latest/3489.e9d1f8ab2d1b9d81.js, 34515.07054f03314116bb.js and
# 32425.69983054c1ddb489.js (the pinned 20261125.5 was not available). Whether the Overview theme
# sets --stack-card-gap or --grid-card-gap is UNVERIFIED (the section gaps of 2 px come from it).
STACK_GAP = 8.0
GRID_GAP = 8.0
# hui-grid-card (32425.69983054c1ddb489.js): `get columns() { return config.columns || 3 }` and
# `get square() { return config.square !== false }`.
GRID_DEFAULT_COLUMNS = 3
# Bounds, ours: the frontend has none. Children past the cap and a column count past the cap are
# cut, a container nested this deep is not expanded (like presenter.MAX_CONDITIONAL_DEPTH).
MAX_CONTAINER_CHILDREN = 200
MAX_GRID_COLUMNS = 100
MAX_CONTAINER_DEPTH = 8
# custom:vertical-stack-in-card draws its children with no gap and no card frame (the README of
# ofekashery/vertical-stack-in-card; the source was not found locally): UNVERIFIED. The `horizontal`
# flag lays them out like horizontal-stack.
IN_CARD_GAP = 0.0
# The card header of a titled stack or grid, above its children: an h1 with 24 px above and 16 px
# below a 24 px line at height 1.2 (hui-stack-card.ts:102-127 at tag 20260826.7; hui-grid-card
# extends it). custom:vertical-stack-in-card takes the same height, but its header is an ha-card
# header whose metrics were not read (no local source): UNVERIFIED.
CONTAINER_TITLE_HEIGHT = 68.8

ChildHeight = Callable[[CardNode, float], float]

_Cell = tuple[CardNode, float, float, float, float, int, int]  # node, x, y, width, height, col, row


def _finite(value: float) -> float:
    return max(0.0, value) if math.isfinite(value) else 0.0


def grid_columns(fields: Mapping[str, Any]) -> int:
    """The grid card's column count: a whole number of at least 1 (cut to `MAX_GRID_COLUMNS`),
    else `GRID_DEFAULT_COLUMNS`."""
    value = _num(fields.get("columns"))
    if value is None or value < 1:
        return GRID_DEFAULT_COLUMNS
    return min(int(value), MAX_GRID_COLUMNS)


def _shown_children(node: CardNode, visible: Callable[[CardNode], bool] | None) -> list[CardNode]:
    shown = [
        child for child in node.children
        if not child.disabled and (visible is None or visible(child))
    ]
    return shown[:MAX_CONTAINER_CHILDREN]


def _arrange(
    node: CardNode,
    width: float,
    child_height: ChildHeight,
    visible: Callable[[CardNode], bool] | None,
    stretch_to: float | None,
) -> tuple[list[_Cell], float]:
    """Child cells (relative to the container) and the container's own content height. The
    header of a titled container is counted here and nowhere else: it is above the children, and
    part of the height even when no child shows."""
    width = _finite(width)
    title = node.fields.get("title")
    header = CONTAINER_TITLE_HEIGHT if isinstance(title, str) and title.strip() else 0.0
    children = _shown_children(node, visible)
    if not children:
        return [], header
    in_card = node.type == "custom:vertical-stack-in-card"
    horizontal = node.type == "horizontal-stack" or (
        in_card and node.fields.get("horizontal") is True
    )
    if node.type == "grid":
        columns = grid_columns(node.fields)
        gap = GRID_GAP
    else:
        columns = len(children) if horizontal else 1
        gap = IN_CARD_GAP if in_card else STACK_GAP
    cell_w = max(0.0, (width - gap * (columns - 1)) / columns)
    vertical = node.type != "grid" and not horizontal
    square = node.type == "grid" and node.fields.get("square") is not False

    cells: list[_Cell] = []
    y = header
    for start in range(0, len(children), columns):
        row_nodes = children[start:start + columns]
        if vertical:  # each child keeps its own height
            row_h = child_height(row_nodes[0], cell_w)
        elif square:  # every cell is as tall as it is wide; the child heights are not asked
            row_h = cell_w
        else:
            row_h = max((child_height(c, cell_w) for c in row_nodes), default=0.0)
            if horizontal and stretch_to is not None:
                row_h = max(row_h, stretch_to - header)  # flex children fill what is left
        for col, child in enumerate(row_nodes):
            cells.append((child, col * (cell_w + gap), y, cell_w, row_h, col, start // columns))
        y += row_h + gap
    return cells, max(0.0, y - gap)


def place_children(
    node: CardNode,
    rect: Placement,
    content_height: ChildHeight,
    visible: Callable[[CardNode], bool] | None = None,
    *,
    depth: int = 0,
) -> tuple[Placement, ...]:
    """Rectangles of a container's direct children inside `rect` (absolute, 0.01 px).

    vertical-stack: children at full width, one under the other, `STACK_GAP` between, each its
    own `content_height(child, width)`. horizontal-stack: equal-width columns with `STACK_GAP`,
    every child as tall as the tallest (or the container, when that is taller; flex stretch).
    grid: `columns` columns (default 3) of equal width with `GRID_GAP`, row-major; with `square`
    (the default) every row is as tall as a cell is wide, else as tall as its tallest cell.
    custom:vertical-stack-in-card: vertical, or horizontal with `horizontal: true`, with no gap.
    A non-blank string `title` puts every child `CONTAINER_TITLE_HEIGHT` lower, and a horizontal
    stack stretches its children to what is left below it.
    A hidden or disabled child takes no cell and closes the gap. A container at or beyond
    `MAX_CONTAINER_DEPTH`, a node that is not a container and a placeholder container give no
    rectangles. `visible=None` shows every enabled child."""
    if (
        node.type not in CONTAINER_TYPES
        or node.card_class is CardClass.PLACEHOLDER
        or depth >= MAX_CONTAINER_DEPTH
    ):
        return ()
    cells, _total = _arrange(node, rect.width, content_height, visible, rect.height)
    return tuple(
        Placement(
            path=child.path,
            x=_r(rect.x + x), y=_r(rect.y + y), width=_r(w), height=_r(h),
            column=col, row=row, columns=1, rows=None,
        )
        for child, x, y, w, h, col, row in cells
    )


def place_descendants(
    node: CardNode,
    rect: Placement,
    content_height: ChildHeight,
    visible: Callable[[CardNode], bool] | None = None,
    *,
    depth: int = 0,
) -> tuple[Placement, ...]:
    """`place_children` for the container and, recursively, for every container among them, in
    document order, down to `MAX_CONTAINER_DEPTH`."""
    out: list[Placement] = []
    by_path = {child.path: child for child in node.children}
    for placed in place_children(node, rect, content_height, visible, depth=depth):
        out.append(placed)
        child = by_path[placed.path]
        if child.type in CONTAINER_TYPES:
            out.extend(place_descendants(child, placed, content_height, visible, depth=depth + 1))
    return tuple(out)


# ---------------------------------------------------------------------------------------------
# Content height of an auto-row card (E21)
# ---------------------------------------------------------------------------------------------

FALLBACK_HEIGHT = ROW_HEIGHT  # an auto card nobody has measured yet
PICTURE_ASPECT = 9 / 16  # UNVERIFIED, default open to change: height over width of a camera
# picture-entity with auto rows (the frontend default 16:9; its `aspect_ratio` is a stated gap) and
# of a picture-glance without a valid `aspect_ratio`
# The bounds on a height from a picture-glance `aspect_ratio`: the panel's own.
MAX_ASPECT_TEXT = 32  # characters; a longer text is not parsed
MIN_RATIO_HEIGHT = 48.0  # the frontend card's own min-height; room for the 36 px strip
MAX_RATIO_HEIGHT_PER_WIDTH = 4.0  # beyond any real picture; keeps the cards below within reach
# A number as JavaScript's parseFloat reads the start of a text; group 2 catches a "_" after it.
_ASPECT_NUMBER = re.compile(
    r"\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)(_?)"
)
HEADING_HEIGHT = 32.0  # UNVERIFIED against a browser dump; a track is at least ROW_HEIGHT anyway
# The view badges row above the sections (hui-view-badges). Not checked against the frontend or a
# browser dump (the minified hass_frontend 20260930.5 was not read for it): UNVERIFIED until the
# M3.13 dump. Used as `place_sections(header_height=...)` when at least one badge shows, else 0.
BADGES_HEIGHT = 56.0

# Glance height. Checked against the minified hass_frontend 20260930.5 (older than the pinned
# 20261125.5), not against a browser dump: hui-glance-card styles (.entities padding 0 16px 4px,
# .no-header padding-top 16px, .entity margin-bottom 12px, state-badge margin 8px 0, .name
# min-height ha-line-height-normal 1.6), state-badge 40 x 40, card-header padding space-5 above
# and space-6 below (20 and 24 px) with a 24 px font at line height 1.2. The state line height and
# the font scale are NOT checked. Every number is UNVERIFIED until the M3.13 browser dump.
GAUGE_HEIGHT = 112.0  # UNVERIFIED against a browser dump: a gauge card's fixed height
GRAPH_HEIGHT = 240.0  # UNVERIFIED against a browser dump: a statistics-graph card's fixed height
ENERGY_HEIGHT = 300.0  # UNVERIFIED against a browser dump: an energy-usage-graph card's height
ROSE_TITLE_HEIGHT = 32.0
ROSE_BAR_HEIGHT = 54.0  # one speed bar with its name and numbers (UNVERIFIED)
FLOW_HEIGHT = 370.0  # UNVERIFIED against a browser dump: a power flow card's fixed height
HORIZON_PADDING = 8.0  # around the horizon card's texts and graph (UNVERIFIED)
HORIZON_TITLE_HEIGHT = 32.0
MAP_TEXT_HEIGHT = 96.0  # the text rows below the square of a map card (UNVERIFIED)
HOME_ASPECT = 0.5  # the home card's height per width (default, open to change)
RADAR_HEIGHT = 220.0  # UNVERIFIED against a browser dump: a radar card with its forecast strip
GLANCE_MAX_ENTITIES = 200  # equals present.items.MAX_ITEMS (a test keeps them equal)
GLANCE_MAX_COLUMNS = 5  # the default column count never exceeds this
GLANCE_TITLE_HEIGHT = 72.8  # card header: 20 above, 28.8 line (24 px x 1.2), 24 below (UNVERIFIED)
GLANCE_PAD_TOP = 16.0  # content padding above the first row when there is no title (UNVERIFIED)
GLANCE_PAD_BOTTOM = 4.0  # content padding below the last row (UNVERIFIED)
GLANCE_ROW_GAP = 12.0  # margin below each row of cells (UNVERIFIED)
GLANCE_NAME_HEIGHT = 22.4  # one name line: 14 px x line height 1.6 (UNVERIFIED)
GLANCE_ICON_HEIGHT = 56.0  # 40 px state badge plus 8 px margin above and below (UNVERIFIED)
GLANCE_STATE_HEIGHT = 20.0  # one state line (UNVERIFIED)


def glance_elements(fields: Mapping[str, Any]) -> tuple[Any, ...]:
    """The valid entity elements of a glance, in order, at most `GLANCE_MAX_ENTITIES`.

    `entities` has no item schema, so an element is valid only when it is a string or a map whose
    `entity` is a string; anything else is skipped, never raised."""
    raw = fields.get("entities")
    if not isinstance(raw, list | tuple):
        return ()
    out: list[Any] = []
    for element in raw[:GLANCE_MAX_ENTITIES]:
        if isinstance(element, str) or (
            isinstance(element, Mapping) and isinstance(element.get("entity"), str)
        ):
            out.append(element)
    return tuple(out)


def glance_columns(configured: Any, count: int) -> int:
    """The configured column count when it is a whole number of at least 1 (capped at
    `GLANCE_MAX_ENTITIES`), else min(count, 5), at least 1."""
    if isinstance(configured, int) and not isinstance(configured, bool) and configured >= 1:
        return min(configured, GLANCE_MAX_ENTITIES)
    return max(1, min(count, GLANCE_MAX_COLUMNS))


def _glance_height(fields: Mapping[str, Any]) -> float:
    count = len(glance_elements(fields))
    columns = glance_columns(fields.get("columns"), count)
    rows = math.ceil(count / columns)
    cell = 0.0
    if fields.get("show_name") is not False:
        cell += GLANCE_NAME_HEIGHT
    if fields.get("show_icon") is not False:
        cell += GLANCE_ICON_HEIGHT
    if fields.get("show_state") is not False:
        cell += GLANCE_STATE_HEIGHT
    title = fields.get("title")
    top = GLANCE_TITLE_HEIGHT if isinstance(title, str) and title.strip() else GLANCE_PAD_TOP
    return top + rows * (cell + GLANCE_ROW_GAP) + GLANCE_PAD_BOTTOM


# Entities card height from its drawn rows. Not checked against the frontend or a browser dump:
# every number is UNVERIFIED until the M3.13 dump. A card with a title takes the glance header
# height; without one it takes a top padding. A measured height is ignored for a drawn entities
# card: its QML rows have these fixed heights (6.3).
ENTITIES_TITLE_HEIGHT = 72.8  # UNVERIFIED: same card header as the glance
ENTITIES_PAD_TOP = 16.0  # UNVERIFIED: content padding above the first row without a title
ENTITIES_PAD_BOTTOM = 16.0  # UNVERIFIED: content padding below the last row
ENTITIES_ROW_HEIGHT = 40.0  # UNVERIFIED: an entity, toggle, attribute or unsupported row
ENTITIES_DIVIDER_HEIGHT = 17.0  # UNVERIFIED: a divider row
ENTITIES_SECTION_HEIGHT = 48.0  # UNVERIFIED: a section row with its label
CONTROL_ROW_HEIGHT = 54.0  # ControlStrip.qml rowHeight and rowGap
DIAL_FACE_HEIGHT = 256.0  # the name and the dial of a thermostat or humidifier
MEDIA_FACE_HEIGHT = 110.0  # the icon and the four lines of a media player
# The bubble-card room button. With `rows` auto the card is as tall as its container,
# `.bubble-container { height: 50px }` (ha_card_bubble src/components/base-card/styles.css:84);
# whether the frontend adds padding around it is UNVERIFIED until the M3.13 browser dump.
BUBBLE_AUTO_HEIGHT = 50.0


def is_bubble_button(node: CardNode) -> bool:
    """Whether `node` is drawn as the native bubble room button: `custom:bubble-card` with
    `card_type: button`, not a slider (`button_type: slider`), not a placeholder."""
    return (
        node.type == "custom:bubble-card"
        and node.card_class is not CardClass.PLACEHOLDER
        and node.fields.get("card_type") == "button"
        and node.fields.get("button_type") != "slider"
    )


def _bubble_height(node: CardNode) -> float:
    """A numeric `rows` (grid options, else the card's own `rows`) spans that many rows with the
    gaps between them; auto is `BUBBLE_AUTO_HEIGHT`."""
    rows = effective_grid_options(node.type, node.fields, node.grid_options).rows
    if isinstance(rows, int | float) and not isinstance(rows, bool):
        return _r(max(rows, 0.0) * (ROW_HEIGHT + GAP) - GAP)
    return BUBBLE_AUTO_HEIGHT
_ROW_KIND_HEIGHTS = {"divider": ENTITIES_DIVIDER_HEIGHT, "section": ENTITIES_SECTION_HEIGHT}


def rows_height(title: object, kinds: Iterable[str]) -> float:
    """The height of an entities card with this title and these row kinds (UNVERIFIED).

    A non-blank string `title` adds `ENTITIES_TITLE_HEIGHT`, else `ENTITIES_PAD_TOP`; each row adds
    its per-kind height (a divider and a section have their own, every other kind
    `ENTITIES_ROW_HEIGHT`); `ENTITIES_PAD_BOTTOM` closes the card."""
    top = ENTITIES_TITLE_HEIGHT if isinstance(title, str) and title.strip() else ENTITIES_PAD_TOP
    body = sum(_ROW_KIND_HEIGHTS.get(kind, ENTITIES_ROW_HEIGHT) for kind in kinds)
    return _r(top + body + ENTITIES_PAD_BOTTOM)


def control_card_height(rows: int, face: float = ROW_HEIGHT) -> float:
    """The face (a name line as tall as a tile, unless given), then the control rows."""
    return face + rows * CONTROL_ROW_HEIGHT


def is_camera_picture(node: CardNode) -> bool:
    """A drawn `picture-entity` whose entity is a camera (the only picture the panel draws)."""
    entity = node.fields.get("entity")
    return (
        node.type == "picture-entity"
        and node.card_class is not CardClass.PLACEHOLDER
        and isinstance(entity, str)
        and entity.startswith("camera.")
    )


def is_picture_glance(node: CardNode) -> bool:
    """A drawn `picture-glance` card (one that is not a placeholder)."""
    return node.type == "picture-glance" and node.card_class is not CardClass.PLACEHOLDER


def aspect_ratio(value: object) -> float | None:
    """Height over width of an `aspect_ratio` text, else None.

    The grammar of the frontend's parseAspectRatio (common/util/parse-aspect-ratio.ts, tag
    20260826.7): "43%", "16x9", "16:9", "1.78", each number read from the start of its part. Both
    sides must be finite and above 0 (hui-image.ts), and so must the quotient be finite. Unlike
    the frontend, a number followed by "_" and a text over `MAX_ASPECT_TEXT` are refused."""
    if not isinstance(value, str) or len(value) > MAX_ASPECT_TEXT:
        return None
    percent = value.endswith("%")
    parts = ["100", value[:-1]] if percent else value.replace(":", "x", 1).split("x")
    numbers: list[float] = []
    for part in parts[:2]:
        match = _ASPECT_NUMBER.match(part)
        if match is None or match[2]:
            return None
        numbers.append(float(match[1]))
    w, h = numbers if len(numbers) == 2 else (numbers[0], 1.0)
    if not (0 < w < math.inf and 0 < h < math.inf):
        return None
    ratio = h / w
    return ratio if math.isfinite(ratio) else None


RADAR_PICTURE_ASPECT = 5 / 6  # height over width of a radar picture (UNVERIFIED)
RADAR_TYPE = "custom:weatherwise-card"
RADAR_GAP = "radar not available on this display"  # the registry gap text of the radar card


def is_radar_card(node: CardNode) -> bool:
    """A weatherwise card the registry made a placeholder for the radar gap alone. An invalid
    config has another reason and stays a generic placeholder."""
    return (
        node.type == RADAR_TYPE
        and node.card_class is CardClass.PLACEHOLDER
        and node.reason == RADAR_GAP
    )


def radar_has_strip(node: CardNode) -> bool:
    """Whether the radar card shows the hourly strip: the metro view (or no `view`) and
    `show_hourly` not false."""
    view = node.fields.get("view")
    return (view is None or view == "metro") and node.fields.get("show_hourly") is not False


def content_height(
    node: CardNode,
    width: float,
    measured: float | None = None,
    *,
    visible: Callable[[CardNode], bool] | None = None,
    depth: int = 0,
    leaf_height: ChildHeight | None = None,
) -> float:
    """The height of an auto-row card at `width`.

    Structural cards have fixed heights and ignore `measured`: a gauge (`GAUGE_HEIGHT`), a
    statistics-graph (`GRAPH_HEIGHT`), an energy-usage-graph (`ENERGY_HEIGHT`), a windrose (its
    width and its bars), a horizon (`present.sky.sky_height`), a power flow (`FLOW_HEIGHT`), a
    tile, a placeholder (a card of class PLACEHOLDER; a radar card with a strip is `RADAR_HEIGHT`,
    one without it `ROW_HEIGHT`), a bubble room button (`_bubble_height`) and a glance. A heading
    is `HEADING_HEIGHT`, or its measured height when that is more. A glance's height comes from its
    title, its column count, its entity count and its three show flags (`GLANCE_*`, UNVERIFIED).
    Every other type takes the height the GUI measured for it (its `implicitHeight`) when one was
    reported, else `FALLBACK_HEIGHT`. A drawn entities card does not use this: the presenter takes
    `rows_height` of its rows and ignores a measurement. A measured value that is not a finite
    number of at least 0 is ignored. A camera `picture-entity` is `width * PICTURE_ASPECT` tall.
    A drawn `picture-glance` is `width` times the ratio `aspect_ratio()` reads from the card, at
    least `MIN_RATIO_HEIGHT` and at most `MAX_RATIO_HEIGHT_PER_WIDTH` widths, and without a valid
    one `width * PICTURE_ASPECT` (the browser then takes the loaded image's own shape); both
    ignore `measured`. `width` is part of the contract (the GUI measures for a width) and does not
    change a fixed height.

    A container (`CONTAINER_TYPES`) is the sum (vertical stack) or the tallest row (horizontal
    stack, grid) of its visible children's own heights, recursively, and ignores `measured`. A
    child that is a placeholder keeps `ROW_HEIGHT`. A container nested `MAX_CONTAINER_DEPTH`
    deep is not expanded and keeps `ROW_HEIGHT`. `visible` says whether a child shows; a
    disabled child never does. A non-blank string `title` adds `CONTAINER_TITLE_HEIGHT`, once per
    container. An empty container without one is 0 tall. `leaf_height(child, width)`, when
    given, is the height of every child that is not itself a drawn container (the presenter knows
    the row heights of an entities card); containers inside still follow this rule."""
    if is_radar_card(node) and radar_has_strip(node):
        return RADAR_HEIGHT
    if node.card_class is CardClass.PLACEHOLDER:
        return ROW_HEIGHT
    if node.type == "tile":  # as tall as in a section: its features and a stacked icon need rows
        rows = default_grid_options("tile", node.fields).rows
        count = rows if isinstance(rows, int) else 1
        return count * (ROW_HEIGHT + SECTION_GAP) - SECTION_GAP
    if node.type in CONTAINER_TYPES:
        if depth >= MAX_CONTAINER_DEPTH:
            return ROW_HEIGHT

        def child_height(child: CardNode, child_width: float) -> float:
            if (
                leaf_height is not None
                and (child.type not in CONTAINER_TYPES or child.card_class is CardClass.PLACEHOLDER)
            ):
                return leaf_height(child, child_width)
            return content_height(
                child, child_width, visible=visible, depth=depth + 1, leaf_height=leaf_height
            )

        return _r(_arrange(node, width, child_height, visible, None)[1])
    if node.type == "heading":  # taller only when its badges wrap below the text
        lines = measured if measured is not None and math.isfinite(measured) else 0.0
        return max(HEADING_HEIGHT, float(lines))
    if is_bubble_button(node):
        return _bubble_height(node)
    if node.type == "glance":
        return _r(_glance_height(node.fields))
    if is_camera_picture(node):
        return _r(width * PICTURE_ASPECT)
    if is_picture_glance(node):
        ratio = aspect_ratio(node.fields.get("aspect_ratio"))
        if ratio is None:
            return _r(width * PICTURE_ASPECT)
        height = min(width * ratio, width * MAX_RATIO_HEIGHT_PER_WIDTH)
        return _r(max(MIN_RATIO_HEIGHT, height))
    if node.type == "gauge":
        return GAUGE_HEIGHT
    if node.type == "map":
        return _r(width + MAP_TEXT_HEIGHT)
    if node.type == HOME_CARD:
        return _r(width * HOME_ASPECT)
    if node.type == "statistics-graph":
        return GRAPH_HEIGHT
    if node.type == "energy-usage-graph":
        return ENERGY_HEIGHT
    if node.type == "custom:windrose-card":
        # The fork's drawing scales with the card: a square rose and the bars below it.
        title = node.fields.get("title")
        above = ROSE_TITLE_HEIGHT if isinstance(title, str) and title.strip() else 0.0
        bars = len(rose_speeds(node.fields)) * ROSE_BAR_HEIGHT
        return _r(width + above + bars)
    if node.type == "custom:horizon-card":
        title = node.fields.get("title")
        above = HORIZON_TITLE_HEIGHT if isinstance(title, str) and title.strip() else 0.0
        inner = sky_height(node.fields.get("fields"), width - 2 * HORIZON_PADDING)
        return _r(2 * HORIZON_PADDING + above + inner)
    if node.type == "custom:power-flow-card-plus":
        return FLOW_HEIGHT
    if measured is not None and math.isfinite(measured) and measured >= 0:
        return float(measured)
    return FALLBACK_HEIGHT
