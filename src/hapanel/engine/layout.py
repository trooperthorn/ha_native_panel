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
height of an auto card (UNVERIFIED against the browser). A tile feature counts as one row each
(UNVERIFIED: hui-tile-card.ts:136-158 was read through the cards review).
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from hapanel.engine.importer.model import CardNode, GridOptions, Section

ROW_HEIGHT = 56.0
GAP = 2.0
BASE_COLUMNS = 12
DEFAULT_COLUMNS = 12


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _whole(value: float) -> int | float:
    return int(value) if float(value).is_integer() else value


def default_grid_options(type: str, fields: Mapping[str, Any]) -> GridOptions:  # noqa: A002
    """The frontend's own grid options for a card type, before the config overlay."""
    if type == "tile":  # hui-tile-card.ts:136-158
        features = fields.get("features")
        rows = 1 + (len(features) if isinstance(features, list | tuple) else 0)
        if fields.get("vertical") is True:
            rows += 1
        return GridOptions(columns=6, rows=rows, min_rows=rows)
    if type == "heading":  # hui-heading-card.ts:89-95
        return GridOptions(columns="full", rows="auto")
    if type == "calendar":  # hui-calendar-card.ts:143-150
        return GridOptions(columns=12, rows=6, min_rows=4)
    if type == "clock":  # hui-clock-card.ts:43-95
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
        return GridOptions(
            columns=round(cfg_columns * 3) if cfg_columns is not None else 12,
            rows=_whole(cfg_rows) if cfg_rows is not None else "auto",
        )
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
