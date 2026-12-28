"""CardProxy: one QObject per live card, with one Property and notify Signal per field.

`CardProxy.apply(changes)` sets a field and fires its notify signal only when the value really
differs, so a delta the engine sent for one field wakes only the bindings that read that field
(GUI-DESIGN.md 3.2). Values come from the engine's frozen `CardView`: plain strings, numbers and
flags, and the card rectangle as a `QRectF`. A field name the proxy does not know is ignored.
A card nested in a container knows its container's path (`parentPath`, constant; "" for a
top-level card, whose parent is a section) and a container lists its children in `childPaths`;
the property is not named `children`, which every QObject already has.
"""

from collections.abc import Callable, Iterable
from dataclasses import asdict
from typing import Any

from PySide6.QtCore import Property, QObject, QPointF, QRectF, Signal

from hapanel.engine.markdown import MdBlock
from hapanel.engine.present.charts import Bar, Polyline
from hapanel.engine.present.controls import ControlView
from hapanel.engine.present.flow import FlowEdge, FlowNode
from hapanel.engine.present.items import ItemView
from hapanel.engine.present.receiver import DigitBar, Readout
from hapanel.engine.present.remote import RemoteKey
from hapanel.engine.present.rose import RoseBar, RoseLabel, RoseRing, RoseSegment
from hapanel.engine.present.sky import SkyCell, SkyDisc, SkyShape
from hapanel.engine.present.views import (
    CalendarRow,
    CardView,
    EnergyLegendEntry,
    ForecastSlot,
    GaugeLevel,
    GraphSeries,
    GraphTick,
    HomeBox,
    HomeRoom,
    Rect,
    SubButtonView,
)

# CardView field name -> (property name, notify signal name). The order is the property order.
FIELDS: dict[str, tuple[str, str]] = {
    "rect": ("rect", "rectChanged"),
    "visible": ("visible", "visibleChanged"),
    "interactive": ("interactive", "interactiveChanged"),
    "background": ("background", "backgroundChanged"),
    "icon_color": ("iconColor", "iconColorChanged"),
    "name_color": ("nameColor", "nameColorChanged"),
    "state_color": ("stateColor", "stateColorChanged"),
    "icon": ("icon", "iconChanged"),
    "icon_glyph": ("iconGlyph", "iconGlyphChanged"),
    "name": ("name", "nameChanged"),
    "state_text": ("stateText", "stateTextChanged"),
    "controls": ("controls", "controlsChanged"),
    "type_name": ("typeName", "typeNameChanged"),
    "reason": ("reason", "reasonChanged"),
    "heading": ("heading", "headingChanged"),
    "heading_style": ("headingStyle", "headingStyleChanged"),
    "title": ("title", "titleChanged"),
    "columns": ("columns", "columnsChanged"),
    "items": ("items", "itemsChanged"),
    "child_paths": ("childPaths", "childPathsChanged"),
    "sub_buttons": ("subButtons", "subButtonsChanged"),
    "time_text": ("timeText", "timeTextChanged"),
    "date_text": ("dateText", "dateTextChanged"),
    "show_seconds": ("showSeconds", "showSecondsChanged"),
    "temperature_text": ("temperatureText", "temperatureTextChanged"),
    "humidity_text": ("humidityText", "humidityTextChanged"),
    "blocks": ("blocks", "blocksChanged"),
    "template_stale": ("templateStale", "templateStaleChanged"),
    "error_text": ("errorText", "errorTextChanged"),
    "slot": ("stillSlot", "stillSlotChanged"),
    "generation": ("engineGeneration", "engineGenerationChanged"),
    "has_still": ("hasStill", "hasStillChanged"),
    "fit_mode": ("fitMode", "fitModeChanged"),
    "vertical": ("isVertical", "isVerticalChanged"),
    "age_text": ("ageText", "ageTextChanged"),
    "show_name": ("showName", "showNameChanged"),
    "show_state": ("showState", "showStateChanged"),
    "allowlisted": ("allowlisted", "allowlistedChanged"),
    "value_text": ("valueText", "valueTextChanged"),
    "fraction": ("fraction", "fractionChanged"),
    "needle": ("needle", "needleChanged"),
    "value_color": ("valueColor", "valueColorChanged"),
    "levels": ("levels", "levelsChanged"),
    "available": ("available", "availableChanged"),
    "plot": ("plot", "plotChanged"),
    "series": ("series", "seriesChanged"),
    "y_labels": ("yLabels", "yLabelsChanged"),
    "y_labels_right": ("yLabelsRight", "yLabelsRightChanged"),
    "y_color": ("yColor", "yColorChanged"),
    "y_color_right": ("yColorRight", "yColorRightChanged"),
    "x_ticks": ("xTicks", "xTicksChanged"),
    "show_legend": ("showLegend", "showLegendChanged"),
    "has_data": ("hasData", "hasDataChanged"),
    "bars": ("energyBars", "energyBarsChanged"),
    "legend": ("legendItems", "legendItemsChanged"),
    "rows": ("calendarRows", "calendarRowsChanged"),
    "error": ("calendarError", "calendarErrorChanged"),
    "empty_text": ("emptyText", "emptyTextChanged"),
    "cx": ("roseCx", "roseCxChanged"),
    "cy": ("roseCy", "roseCyChanged"),
    "radius": ("roseRadius", "roseRadiusChanged"),
    "hole": ("roseHole", "roseHoleChanged"),
    "rings": ("roseRings", "roseRingsChanged"),
    "segments": ("roseSegments", "roseSegmentsChanged"),
    "labels": ("roseLabels", "roseLabelsChanged"),
    "calm_text": ("calmText", "calmTextChanged"),
    "ring_labels": ("roseRingLabels", "roseRingLabelsChanged"),
    "calm_color": ("calmColor", "calmColorChanged"),
    "calm_text_color": ("calmTextColor", "calmTextColorChanged"),
    "speed_bars": ("speedBars", "speedBarsChanged"),
    "bar_level": ("barLevel", "barLevelChanged"),
    "bar_color": ("barColor", "barColorChanged"),
    "bar_inline": ("barInline", "barInlineChanged"),
    "time_size": ("timeSize", "timeSizeChanged"),
    "date_size": ("dateSize", "dateSizeChanged"),
    "note": ("noteText", "noteTextChanged"),
    "source_text": ("sourceText", "sourceTextChanged"),
    "sunrise_text": ("sunriseText", "sunriseTextChanged"),
    "sunset_text": ("sunsetText", "sunsetTextChanged"),
    "next_text": ("nextText", "nextTextChanged"),
    "horizon": ("arcHorizon", "arcHorizonChanged"),
    "day": ("arcDay", "arcDayChanged"),
    "night": ("arcNight", "arcNightChanged"),
    "has_marker": ("hasMarker", "hasMarkerChanged"),
    "marker_x": ("sunX", "sunXChanged"),
    "marker_y": ("sunY", "sunYChanged"),
    "sky_shapes": ("skyShapes", "skyShapesChanged"),
    "sky_discs": ("skyDiscs", "skyDiscsChanged"),
    "sky_lit": ("skyLit", "skyLitChanged"),
    "sky_cells": ("skyCells", "skyCellsChanged"),
    "keys": ("remoteKeys", "remoteKeysChanged"),
    "readouts": ("receiverReadouts", "receiverReadoutsChanged"),
    "digits": ("receiverDigits", "receiverDigitsChanged"),
    "text_width": ("textWidth", "textWidthChanged"),
    "nodes": ("flowNodes", "flowNodesChanged"),
    "edges": ("flowEdges", "flowEdgesChanged"),
    "message": ("radarMessage", "radarMessageChanged"),
    "strip_label": ("stripLabel", "stripLabelChanged"),
    "slots": ("forecastSlots", "forecastSlotsChanged"),
    "pin_x": ("pinX", "pinXChanged"),
    "pin_y": ("pinY", "pinYChanged"),
    "pin_radius": ("pinRadius", "pinRadiusChanged"),
    "distance_text": ("distanceText", "distanceTextChanged"),
    "changed_text": ("changedText", "changedTextChanged"),
    "home_boxes": ("homeBoxes", "homeBoxesChanged"),
    "home_rooms": ("homeRooms", "homeRoomsChanged"),
    "home_lamps": ("homeLamps", "homeLampsChanged"),
    "home_glows": ("homeGlows", "homeGlowsChanged"),
    "home_screens": ("homeScreens", "homeScreensChanged"),
    "home_marks": ("homeMarks", "homeMarksChanged"),
    "home_labels": ("homeLabels", "homeLabelsChanged"),
    "home_scale": ("homeScale", "homeScaleChanged"),
    "home_x": ("homeX", "homeXChanged"),
    "home_z": ("homeZ", "homeZChanged"),
    "home_yaw": ("homeYaw", "homeYawChanged"),
    "home_pitch": ("homePitch", "homePitchChanged"),
}
_DEFAULTS: dict[str, Any] = {
    "rect": Rect(0.0, 0.0, 0.0, 0.0),
    "visible": False,
    "interactive": False,
    "background": "",
    "icon_color": "",
    "name_color": "",
    "state_color": "",
    "icon": "",
    "icon_glyph": "",
    "name": "",
    "state_text": "",
    "controls": (),
    "type_name": "",
    "reason": "",
    "heading": "",
    "heading_style": "title",
    "title": "",
    "columns": 1,
    "items": (),
    "child_paths": (),
    "sub_buttons": (),
    "time_text": "",
    "date_text": "",
    "show_seconds": False,
    "temperature_text": "",
    "humidity_text": "",
    "blocks": (),
    "template_stale": False,
    "error_text": "",
    "slot": 0,
    "generation": 0,
    "has_still": False,
    "fit_mode": "cover",
    "vertical": False,
    "age_text": "",
    "show_name": True,
    "show_state": True,
    "allowlisted": False,
    "value_text": "",
    "fraction": 0.0,
    "needle": False,
    "value_color": "",
    "levels": (),
    "available": False,
    "plot": Rect(0.0, 0.0, 0.0, 0.0),
    "series": (),
    "y_labels": (),
    "y_labels_right": (),
    "y_color": "",
    "y_color_right": "",
    "x_ticks": (),
    "show_legend": True,
    "has_data": False,
    "bars": (),
    "legend": (),
    "rows": (),
    "error": "",
    "empty_text": "",
    "cx": 0.0,
    "cy": 0.0,
    "radius": 0.0,
    "hole": 0.0,
    "rings": (),
    "segments": (),
    "labels": (),
    "calm_text": "",
    "ring_labels": (),
    "calm_color": "transparent",
    "calm_text_color": "transparent",
    "speed_bars": (),
    "note": "",
    "source_text": "",
    "bar_level": -1.0,
    "bar_color": "",
    "bar_inline": False,
    "time_size": 40.0,
    "date_size": 14.0,
    "readouts": (),
    "digits": (),
    "text_width": 0.0,
    "sunrise_text": "",
    "sunset_text": "",
    "next_text": "",
    "horizon": Polyline(()),
    "day": (),
    "night": (),
    "has_marker": False,
    "marker_x": 0.0,
    "marker_y": 0.0,
    "sky_shapes": (),
    "sky_discs": (),
    "sky_lit": (),
    "sky_cells": (),
    "keys": (),
    "nodes": (),
    "edges": (),
    "message": "",
    "strip_label": "",
    "slots": (),
    "pin_x": 0.0,
    "pin_y": 0.0,
    "pin_radius": 0.0,
    "distance_text": "",
    "changed_text": "",
    "home_boxes": (),
    "home_rooms": (),
    "home_lamps": (),
    "home_glows": (),
    "home_screens": (),
    "home_marks": (),
    "home_labels": (),
    "home_scale": 0.0,
    "home_x": 0.0,
    "home_z": 0.0,
    "home_yaw": 0.0,
    "home_pitch": 0.0,
}


def _item_map(item: ItemView) -> dict[str, Any]:
    """One heading badge or glance cell as the plain map QML reads."""
    return {
        "kind": item.kind,
        "name": item.name,
        "stateText": item.state_text,
        "icon": item.icon,
        "iconGlyph": item.icon_glyph,
        "iconColor": item.icon_color,
        "nameColor": item.name_color,
        "stateColor": item.state_color,
        "active": item.active,
        "controls": [control_map(control) for control in item.controls],
        "secondary": item.secondary,
        "index": item.index,
        "key": item.key,
    }


def _item_keys(items: Iterable[ItemView]) -> list[str]:
    """What makes each item and its controls the same ones as before; a value does not count."""
    return [
        "|".join((item.key, *(f"{c.index}:{c.kind}:{c.label}" for c in item.controls)))
        for item in items
    ]


def _sub_button_map(sub: SubButtonView) -> dict[str, Any]:
    """One bubble sub-button as the plain map QML reads."""
    return {
        "icon": sub.icon,
        "iconGlyph": sub.icon_glyph,
        "stateText": sub.state_text,
        "shown": sub.shown,
        "color": sub.color,
    }


def control_map(control: ControlView) -> dict[str, Any]:
    """One control as the plain map `ControlStrip.qml` reads."""
    return {
        "kind": control.kind, "label": control.label, "row": control.row,
        "column": control.column, "columns": control.columns, "active": control.active,
        "value": control.value, "low": control.low, "high": control.high, "step": control.step,
        "text": control.text, "index": control.index, "glyph": control.glyph,
    }


def _block_map(block: MdBlock) -> dict[str, Any]:
    """One markdown block as the plain map QML reads: plain strings and flags only."""
    return {
        "kind": block.kind,
        "align": block.align,
        "depth": block.depth,
        "marker": block.marker,
        "words": [
            {"text": w.text, "bold": w.bold, "italic": w.italic, "code": w.code}
            for w in block.words
        ],
    }


def _level_map(level: GaugeLevel) -> dict[str, Any]:
    """One gauge level band as the plain map QML reads."""
    return {
        "start": level.start,
        "end": level.end,
        "color": level.color,
        "label": level.label,
    }


def _series_map(series: GraphSeries) -> dict[str, Any]:
    """One graph series as the plain map QML reads: each polyline is a list of QPointF."""
    return {
        "name": series.name,
        "color": series.color,
        "polylines": [
            [QPointF(line[i], line[i + 1]) for i in range(0, len(line) - 1, 2)]
            for line in series.polylines
        ],
    }


def _bar_map(bar: Bar) -> dict[str, Any]:
    """One energy bar as the plain map QML reads: its x and width and its stacked segments."""
    return {
        "x": bar.x,
        "width": bar.width,
        "segments": [
            {"y": seg.y, "height": seg.height, "color": seg.color} for seg in bar.segments
        ],
    }


def _legend_map(entry: EnergyLegendEntry) -> dict[str, Any]:
    """One energy legend entry (a fixed English word and its colour) as a plain map."""
    return {"name": entry.name, "color": entry.color}


def _calendar_row_map(row: CalendarRow) -> dict[str, Any]:
    """One calendar row (a day heading or an event) as the plain map QML reads."""
    return {
        "kind": row.kind,
        "text": row.text,
        "timeText": row.time_text,
        "location": row.location,
        "color": row.color,
        "when": row.when,
    }


def _rose_ring_map(ring: RoseRing) -> dict[str, Any]:
    """One windrose ring as the plain map QML reads."""
    return {"radius": ring.radius, "percent": ring.percent}


def _rose_segment_map(seg: RoseSegment) -> dict[str, Any]:
    """One windrose arc (centre, mid radius, stroke width, angles in degrees, colour)."""
    return {
        "cx": seg.cx,
        "cy": seg.cy,
        "radius": seg.radius,
        "width": seg.width,
        "start": seg.start,
        "sweep": seg.sweep,
        "color": seg.color,
    }


def _rose_bar_map(bar: RoseBar) -> dict[str, Any]:
    """One windrose speed bar with its Beaufort classes."""
    return {
        "name": bar.name, "unit": bar.unit, "x": bar.x, "y": bar.y, "width": bar.width,
        "cells": [
            {
                "x": cell.x, "width": cell.width, "color": cell.color,
                "textColor": cell.text_color, "label": cell.label, "percent": cell.percent,
            }
            for cell in bar.cells
        ],
    }


def _rose_label_map(label: RoseLabel) -> dict[str, Any]:
    """One windrose compass label as the plain map QML reads."""
    return {"text": label.text, "x": label.x, "y": label.y}


def _forecast_slot_map(slot: ForecastSlot) -> dict[str, Any]:
    """One forecast strip slot as the plain map QML reads."""
    return {
        "time": slot.time_text,
        "glyph": slot.icon_glyph,
        "temperature": slot.temperature_text,
        "low": slot.low_text,
        "precipitation": slot.precipitation_text,
    }


def _points(line: Polyline) -> list[QPointF]:
    """One arc polyline as the list of QPointF that `PathPolyline` reads."""
    pts = line.points
    return [QPointF(pts[i], pts[i + 1]) for i in range(0, len(pts) - 1, 2)]


def _flow_node_map(node: FlowNode) -> dict[str, Any]:
    """One power flow node (its rectangle in card pixels, texts, colours and glyph)."""
    return {
        "key": node.key, "name": node.name, "value": node.value_text, "extra": node.extra_text,
        "available": node.available, "x": node.x, "y": node.y, "width": node.width,
        "height": node.height, "nameColor": node.name_color, "valueColor": node.value_color,
        "iconColor": node.icon_color, "glyph": node.icon_glyph, "color": node.color,
    }


def _flow_edge_map(edge: FlowEdge) -> dict[str, Any]:
    """One power flow line: its two ends in card pixels, along the flow, and the dot's pace."""
    x1, y1, x2, y2 = edge.points
    return {
        "x1": x1, "y1": y1, "x2": x2, "y2": y2, "color": edge.color, "active": edge.active,
        "seconds": edge.seconds,
    }


def _sky_shape_map(shape: SkyShape) -> dict[str, Any]:
    """One line or filled area of the horizon card, in card pixels."""
    return {
        "points": _points(shape.points), "fill": shape.fill or "transparent",
        "stroke": shape.stroke or "transparent",
    }


def _sky_disc_map(disc: SkyDisc) -> dict[str, Any]:
    """The sun or the moon's disc."""
    return {
        "x": disc.x, "y": disc.y, "radius": disc.radius, "color": disc.color,
        "border": disc.border or "transparent",
    }


def _sky_cell_map(cell: SkyCell) -> dict[str, Any]:
    """One label (or glyph) with its one or two values."""
    return {
        "x": cell.x, "y": cell.y, "width": cell.width, "height": cell.height,
        "label": cell.label, "value": cell.value, "second": cell.second, "glyph": cell.icon,
    }


def _readout_map(item: Readout) -> dict[str, Any]:
    return {
        "label": item.label, "value": item.value, "x": item.x, "y": item.y, "width": item.width,
    }  # fmt: skip


def _digit_map(bar: DigitBar) -> dict[str, Any]:
    return {"x": bar.x, "y": bar.y, "width": bar.width, "height": bar.height, "lit": bar.lit}


def _remote_key_map(key: RemoteKey) -> dict[str, Any]:
    """One key, pad or slider of a remote, in card pixels."""
    return {
        "kind": key.kind, "x": key.x, "y": key.y, "width": key.width, "height": key.height,
        "glyph": key.glyph, "label": key.label, "round": key.round,
    }


def _tick_map(tick: GraphTick) -> dict[str, Any]:
    """One graph label or tick as the plain map QML reads."""
    return {"pos": tick.pos, "text": tick.text}


def _home_box_map(box: HomeBox) -> dict[str, Any]:
    """One box of the home card as the plain map QML reads: centre and size in metres."""
    return {
        "x": box.x, "y": box.y, "z": box.z, "sx": box.sx, "sy": box.sy, "sz": box.sz,
        "color": box.color,
    }


# What the states show in the home card: flat records whose fields QML reads by their own names.
_HOME_LIVE = ("home_lamps", "home_glows", "home_screens", "home_marks", "home_labels")


def _home_room_map(room: HomeRoom) -> dict[str, Any]:
    """One room rectangle of the home card as the plain map QML reads."""
    return {
        "x": room.x, "z": room.z, "w": room.w, "d": room.d, "index": room.index,
        "key": room.key,
    }


def _getter(field: str) -> Callable[["CardProxy"], Any]:
    if field == "rect":
        return lambda self: QRectF(
            self._values["rect"].x,
            self._values["rect"].y,
            self._values["rect"].width,
            self._values["rect"].height,
        )
    if field == "items":
        return lambda self: [_item_map(item) for item in self._values["items"]]
    if field == "plot":
        return lambda self: QRectF(
            self._values["plot"].x,
            self._values["plot"].y,
            self._values["plot"].width,
            self._values["plot"].height,
        )
    if field == "series":
        return lambda self: [_series_map(item) for item in self._values["series"]]
    if field in ("y_labels", "y_labels_right", "x_ticks"):
        return lambda self: [_tick_map(tick) for tick in self._values[field]]
    if field == "bars":
        return lambda self: [_bar_map(bar) for bar in self._values["bars"]]
    if field == "legend":
        return lambda self: [_legend_map(entry) for entry in self._values["legend"]]
    if field == "rows":
        return lambda self: [_calendar_row_map(row) for row in self._values["rows"]]
    if field == "rings":
        return lambda self: [_rose_ring_map(ring) for ring in self._values["rings"]]
    if field == "segments":
        return lambda self: [_rose_segment_map(seg) for seg in self._values["segments"]]
    if field == "labels":
        return lambda self: [_rose_label_map(label) for label in self._values["labels"]]
    if field == "ring_labels":
        return lambda self: [_rose_label_map(label) for label in self._values["ring_labels"]]
    if field == "speed_bars":
        return lambda self: [_rose_bar_map(bar) for bar in self._values["speed_bars"]]
    if field == "horizon":
        return lambda self: (
            [_points(self._values["horizon"])] if self._values["horizon"].points else []
        )
    if field in ("day", "night"):
        return lambda self: [_points(line) for line in self._values[field]]
    if field in ("sky_shapes", "sky_lit"):
        return lambda self: [_sky_shape_map(shape) for shape in self._values[field]]
    if field == "sky_discs":
        return lambda self: [_sky_disc_map(disc) for disc in self._values["sky_discs"]]
    if field == "keys":
        return lambda self: [_remote_key_map(key) for key in self._values["keys"]]
    if field == "readouts":
        return lambda self: [_readout_map(item) for item in self._values["readouts"]]
    if field == "digits":
        return lambda self: [_digit_map(bar) for bar in self._values["digits"]]
    if field == "sky_cells":
        return lambda self: [_sky_cell_map(cell) for cell in self._values["sky_cells"]]
    if field == "nodes":
        return lambda self: [_flow_node_map(node) for node in self._values["nodes"]]
    if field == "edges":
        return lambda self: [_flow_edge_map(edge) for edge in self._values["edges"]]
    if field == "slots":
        return lambda self: [_forecast_slot_map(slot) for slot in self._values["slots"]]
    if field == "home_boxes":
        return lambda self: [_home_box_map(box) for box in self._values["home_boxes"]]
    if field == "home_rooms":
        return lambda self: [_home_room_map(room) for room in self._values["home_rooms"]]
    if field in _HOME_LIVE:
        return lambda self: [asdict(entry) for entry in self._values[field]]
    if field == "child_paths":
        return lambda self: list(self._values["child_paths"])
    if field == "controls":
        return lambda self: [control_map(control) for control in self._values["controls"]]
    if field == "sub_buttons":
        return lambda self: [_sub_button_map(sub) for sub in self._values["sub_buttons"]]
    if field == "levels":
        return lambda self: [_level_map(level) for level in self._values["levels"]]
    if field == "blocks":
        return lambda self: [_block_map(block) for block in self._values["blocks"]]
    return lambda self: self._values[field]


class CardProxy(QObject):
    rectChanged = Signal()  # noqa: N815
    visibleChanged = Signal()  # noqa: N815
    interactiveChanged = Signal()  # noqa: N815
    backgroundChanged = Signal()  # noqa: N815
    iconColorChanged = Signal()  # noqa: N815
    nameColorChanged = Signal()  # noqa: N815
    stateColorChanged = Signal()  # noqa: N815
    iconChanged = Signal()  # noqa: N815
    iconGlyphChanged = Signal()  # noqa: N815
    nameChanged = Signal()  # noqa: N815
    stateTextChanged = Signal()  # noqa: N815
    controlsChanged = Signal()  # noqa: N815
    typeNameChanged = Signal()  # noqa: N815
    reasonChanged = Signal()  # noqa: N815
    headingChanged = Signal()  # noqa: N815
    headingStyleChanged = Signal()  # noqa: N815
    titleChanged = Signal()  # noqa: N815
    columnsChanged = Signal()  # noqa: N815
    itemsChanged = Signal()  # noqa: N815
    itemKeysChanged = Signal()  # noqa: N815
    childPathsChanged = Signal()  # noqa: N815
    subButtonsChanged = Signal()  # noqa: N815
    timeTextChanged = Signal()  # noqa: N815
    dateTextChanged = Signal()  # noqa: N815
    showSecondsChanged = Signal()  # noqa: N815
    temperatureTextChanged = Signal()  # noqa: N815
    humidityTextChanged = Signal()  # noqa: N815
    blocksChanged = Signal()  # noqa: N815
    templateStaleChanged = Signal()  # noqa: N815
    errorTextChanged = Signal()  # noqa: N815
    stillSlotChanged = Signal()  # noqa: N815
    engineGenerationChanged = Signal()  # noqa: N815
    hasStillChanged = Signal()  # noqa: N815
    fitModeChanged = Signal()  # noqa: N815
    isVerticalChanged = Signal()  # noqa: N815
    ageTextChanged = Signal()  # noqa: N815
    showNameChanged = Signal()  # noqa: N815
    showStateChanged = Signal()  # noqa: N815
    allowlistedChanged = Signal()  # noqa: N815
    valueTextChanged = Signal()  # noqa: N815
    fractionChanged = Signal()  # noqa: N815
    needleChanged = Signal()  # noqa: N815
    valueColorChanged = Signal()  # noqa: N815
    levelsChanged = Signal()  # noqa: N815
    availableChanged = Signal()  # noqa: N815
    stillGenerationChanged = Signal()  # noqa: N815
    plotChanged = Signal()  # noqa: N815
    seriesChanged = Signal()  # noqa: N815
    yLabelsChanged = Signal()  # noqa: N815
    yLabelsRightChanged = Signal()  # noqa: N815
    yColorChanged = Signal()  # noqa: N815
    yColorRightChanged = Signal()  # noqa: N815
    xTicksChanged = Signal()  # noqa: N815
    showLegendChanged = Signal()  # noqa: N815
    hasDataChanged = Signal()  # noqa: N815
    energyBarsChanged = Signal()  # noqa: N815
    legendItemsChanged = Signal()  # noqa: N815
    calendarRowsChanged = Signal()  # noqa: N815
    calendarErrorChanged = Signal()  # noqa: N815
    emptyTextChanged = Signal()  # noqa: N815
    roseCxChanged = Signal()  # noqa: N815
    roseCyChanged = Signal()  # noqa: N815
    roseRadiusChanged = Signal()  # noqa: N815
    roseHoleChanged = Signal()  # noqa: N815
    roseRingsChanged = Signal()  # noqa: N815
    roseSegmentsChanged = Signal()  # noqa: N815
    barLevelChanged = Signal()  # noqa: N815
    barColorChanged = Signal()  # noqa: N815
    barInlineChanged = Signal()  # noqa: N815
    timeSizeChanged = Signal()  # noqa: N815
    dateSizeChanged = Signal()  # noqa: N815
    roseLabelsChanged = Signal()  # noqa: N815
    calmTextChanged = Signal()  # noqa: N815
    roseRingLabelsChanged = Signal()  # noqa: N815
    calmColorChanged = Signal()  # noqa: N815
    calmTextColorChanged = Signal()  # noqa: N815
    speedBarsChanged = Signal()  # noqa: N815
    noteTextChanged = Signal()  # noqa: N815
    sourceTextChanged = Signal()  # noqa: N815
    sunriseTextChanged = Signal()  # noqa: N815
    sunsetTextChanged = Signal()  # noqa: N815
    nextTextChanged = Signal()  # noqa: N815
    arcHorizonChanged = Signal()  # noqa: N815
    arcDayChanged = Signal()  # noqa: N815
    arcNightChanged = Signal()  # noqa: N815
    hasMarkerChanged = Signal()  # noqa: N815
    sunXChanged = Signal()  # noqa: N815
    sunYChanged = Signal()  # noqa: N815
    skyShapesChanged = Signal()  # noqa: N815
    skyDiscsChanged = Signal()  # noqa: N815
    skyLitChanged = Signal()  # noqa: N815
    skyCellsChanged = Signal()  # noqa: N815
    remoteKeysChanged = Signal()  # noqa: N815
    receiverReadoutsChanged = Signal()  # noqa: N815
    receiverDigitsChanged = Signal()  # noqa: N815
    textWidthChanged = Signal()  # noqa: N815
    flowNodesChanged = Signal()  # noqa: N815
    flowEdgesChanged = Signal()  # noqa: N815
    radarMessageChanged = Signal()  # noqa: N815
    stripLabelChanged = Signal()  # noqa: N815
    forecastSlotsChanged = Signal()  # noqa: N815
    pinXChanged = Signal()  # noqa: N815
    pinYChanged = Signal()  # noqa: N815
    pinRadiusChanged = Signal()  # noqa: N815
    distanceTextChanged = Signal()  # noqa: N815
    changedTextChanged = Signal()  # noqa: N815
    homeBoxesChanged = Signal()  # noqa: N815
    homeRoomsChanged = Signal()  # noqa: N815
    homeLampsChanged = Signal()  # noqa: N815
    homeGlowsChanged = Signal()  # noqa: N815
    homeScreensChanged = Signal()  # noqa: N815
    homeMarksChanged = Signal()  # noqa: N815
    homeLabelsChanged = Signal()  # noqa: N815
    homeScaleChanged = Signal()  # noqa: N815
    homeXChanged = Signal()  # noqa: N815
    homeZChanged = Signal()  # noqa: N815
    homeYawChanged = Signal()  # noqa: N815
    homePitchChanged = Signal()  # noqa: N815

    def __init__(
        self, view: CardView, parent: QObject | None = None, parent_path: str = ""
    ) -> None:
        super().__init__(parent)
        self._path = view.path
        self._card_type = view.type
        self._parent_path = parent_path
        self._values: dict[str, Any] = dict(_DEFAULTS)
        self._values.update(view.fields())
        self._still_generation = 0

    def _get_path(self) -> str:
        return self._path

    def _get_card_type(self) -> str:
        return self._card_type

    def _get_parent_path(self) -> str:
        return self._parent_path

    path = Property(str, _get_path, constant=True)
    cardType = Property(str, _get_card_type, constant=True)  # noqa: N815
    parentPath = Property(str, _get_parent_path, constant=True)  # noqa: N815
    rect = Property(QRectF, _getter("rect"), notify=rectChanged)
    visible = Property(bool, _getter("visible"), notify=visibleChanged)
    interactive = Property(bool, _getter("interactive"), notify=interactiveChanged)
    background = Property(str, _getter("background"), notify=backgroundChanged)
    iconColor = Property(str, _getter("icon_color"), notify=iconColorChanged)  # noqa: N815
    nameColor = Property(str, _getter("name_color"), notify=nameColorChanged)  # noqa: N815
    stateColor = Property(str, _getter("state_color"), notify=stateColorChanged)  # noqa: N815
    icon = Property(str, _getter("icon"), notify=iconChanged)
    iconGlyph = Property(str, _getter("icon_glyph"), notify=iconGlyphChanged)  # noqa: N815
    name = Property(str, _getter("name"), notify=nameChanged)
    stateText = Property(str, _getter("state_text"), notify=stateTextChanged)  # noqa: N815
    controls = Property(list, _getter("controls"), notify=controlsChanged)
    typeName = Property(str, _getter("type_name"), notify=typeNameChanged)  # noqa: N815
    reason = Property(str, _getter("reason"), notify=reasonChanged)
    heading = Property(str, _getter("heading"), notify=headingChanged)
    headingStyle = Property(  # noqa: N815
        str, _getter("heading_style"), notify=headingStyleChanged
    )
    title = Property(str, _getter("title"), notify=titleChanged)
    columns = Property(int, _getter("columns"), notify=columnsChanged)
    items = Property(list, _getter("items"), notify=itemsChanged)
    childPaths = Property(  # noqa: N815
        list, _getter("child_paths"), notify=childPathsChanged
    )

    subButtons = Property(  # noqa: N815
        list, _getter("sub_buttons"), notify=subButtonsChanged
    )

    timeText = Property(str, _getter("time_text"), notify=timeTextChanged)  # noqa: N815
    dateText = Property(str, _getter("date_text"), notify=dateTextChanged)  # noqa: N815
    showSeconds = Property(bool, _getter("show_seconds"), notify=showSecondsChanged)  # noqa: N815
    temperatureText = Property(  # noqa: N815
        str, _getter("temperature_text"), notify=temperatureTextChanged
    )
    humidityText = Property(str, _getter("humidity_text"), notify=humidityTextChanged)  # noqa: N815

    blocks = Property(list, _getter("blocks"), notify=blocksChanged)
    templateStale = Property(  # noqa: N815
        bool, _getter("template_stale"), notify=templateStaleChanged
    )
    errorText = Property(str, _getter("error_text"), notify=errorTextChanged)  # noqa: N815
    stillSlot = Property(int, _getter("slot"), notify=stillSlotChanged)  # noqa: N815
    engineGeneration = Property(  # noqa: N815
        int, _getter("generation"), notify=engineGenerationChanged
    )
    hasStill = Property(bool, _getter("has_still"), notify=hasStillChanged)  # noqa: N815
    fitMode = Property(str, _getter("fit_mode"), notify=fitModeChanged)  # noqa: N815
    isVertical = Property(bool, _getter("vertical"), notify=isVerticalChanged)  # noqa: N815
    ageText = Property(str, _getter("age_text"), notify=ageTextChanged)  # noqa: N815
    showName = Property(bool, _getter("show_name"), notify=showNameChanged)  # noqa: N815
    showState = Property(bool, _getter("show_state"), notify=showStateChanged)  # noqa: N815
    allowlisted = Property(bool, _getter("allowlisted"), notify=allowlistedChanged)
    valueText = Property(str, _getter("value_text"), notify=valueTextChanged)  # noqa: N815
    fraction = Property(float, _getter("fraction"), notify=fractionChanged)
    needle = Property(bool, _getter("needle"), notify=needleChanged)
    valueColor = Property(str, _getter("value_color"), notify=valueColorChanged)  # noqa: N815
    levels = Property(list, _getter("levels"), notify=levelsChanged)
    available = Property(bool, _getter("available"), notify=availableChanged)
    plot = Property(QRectF, _getter("plot"), notify=plotChanged)
    series = Property(list, _getter("series"), notify=seriesChanged)
    yLabels = Property(list, _getter("y_labels"), notify=yLabelsChanged)  # noqa: N815
    yLabelsRight = Property(  # noqa: N815
        list, _getter("y_labels_right"), notify=yLabelsRightChanged
    )
    yColor = Property(str, _getter("y_color"), notify=yColorChanged)  # noqa: N815
    yColorRight = Property(  # noqa: N815
        str, _getter("y_color_right"), notify=yColorRightChanged
    )
    xTicks = Property(list, _getter("x_ticks"), notify=xTicksChanged)  # noqa: N815
    showLegend = Property(bool, _getter("show_legend"), notify=showLegendChanged)  # noqa: N815
    hasData = Property(bool, _getter("has_data"), notify=hasDataChanged)  # noqa: N815
    energyBars = Property(list, _getter("bars"), notify=energyBarsChanged)  # noqa: N815
    legendItems = Property(list, _getter("legend"), notify=legendItemsChanged)  # noqa: N815
    calendarRows = Property(list, _getter("rows"), notify=calendarRowsChanged)  # noqa: N815
    calendarError = Property(str, _getter("error"), notify=calendarErrorChanged)  # noqa: N815
    emptyText = Property(str, _getter("empty_text"), notify=emptyTextChanged)  # noqa: N815
    roseCx = Property(float, _getter("cx"), notify=roseCxChanged)  # noqa: N815
    roseCy = Property(float, _getter("cy"), notify=roseCyChanged)  # noqa: N815
    roseRadius = Property(float, _getter("radius"), notify=roseRadiusChanged)  # noqa: N815
    roseHole = Property(float, _getter("hole"), notify=roseHoleChanged)  # noqa: N815
    roseRings = Property(list, _getter("rings"), notify=roseRingsChanged)  # noqa: N815
    roseSegments = Property(list, _getter("segments"), notify=roseSegmentsChanged)  # noqa: N815
    roseLabels = Property(list, _getter("labels"), notify=roseLabelsChanged)  # noqa: N815
    calmText = Property(str, _getter("calm_text"), notify=calmTextChanged)  # noqa: N815
    roseRingLabels = Property(  # noqa: N815
        list, _getter("ring_labels"), notify=roseRingLabelsChanged
    )
    calmColor = Property(str, _getter("calm_color"), notify=calmColorChanged)  # noqa: N815
    calmTextColor = Property(  # noqa: N815
        str, _getter("calm_text_color"), notify=calmTextColorChanged
    )
    speedBars = Property(list, _getter("speed_bars"), notify=speedBarsChanged)  # noqa: N815
    barLevel = Property(float, _getter("bar_level"), notify=barLevelChanged)  # noqa: N815
    barColor = Property(str, _getter("bar_color"), notify=barColorChanged)  # noqa: N815
    barInline = Property(bool, _getter("bar_inline"), notify=barInlineChanged)  # noqa: N815
    timeSize = Property(float, _getter("time_size"), notify=timeSizeChanged)  # noqa: N815
    dateSize = Property(float, _getter("date_size"), notify=dateSizeChanged)  # noqa: N815
    noteText = Property(str, _getter("note"), notify=noteTextChanged)  # noqa: N815
    sourceText = Property(str, _getter("source_text"), notify=sourceTextChanged)  # noqa: N815
    sunriseText = Property(str, _getter("sunrise_text"), notify=sunriseTextChanged)  # noqa: N815
    sunsetText = Property(str, _getter("sunset_text"), notify=sunsetTextChanged)  # noqa: N815
    nextText = Property(str, _getter("next_text"), notify=nextTextChanged)  # noqa: N815
    arcHorizon = Property(list, _getter("horizon"), notify=arcHorizonChanged)  # noqa: N815
    arcDay = Property(list, _getter("day"), notify=arcDayChanged)  # noqa: N815
    arcNight = Property(list, _getter("night"), notify=arcNightChanged)  # noqa: N815
    hasMarker = Property(bool, _getter("has_marker"), notify=hasMarkerChanged)  # noqa: N815
    sunX = Property(float, _getter("marker_x"), notify=sunXChanged)  # noqa: N815
    sunY = Property(float, _getter("marker_y"), notify=sunYChanged)  # noqa: N815
    skyShapes = Property(list, _getter("sky_shapes"), notify=skyShapesChanged)  # noqa: N815
    skyDiscs = Property(list, _getter("sky_discs"), notify=skyDiscsChanged)  # noqa: N815
    skyLit = Property(list, _getter("sky_lit"), notify=skyLitChanged)  # noqa: N815
    skyCells = Property(list, _getter("sky_cells"), notify=skyCellsChanged)  # noqa: N815
    remoteKeys = Property(list, _getter("keys"), notify=remoteKeysChanged)  # noqa: N815
    receiverReadouts = Property(  # noqa: N815
        list, _getter("readouts"), notify=receiverReadoutsChanged
    )
    receiverDigits = Property(  # noqa: N815
        list, _getter("digits"), notify=receiverDigitsChanged
    )
    textWidth = Property(float, _getter("text_width"), notify=textWidthChanged)  # noqa: N815
    flowNodes = Property(list, _getter("nodes"), notify=flowNodesChanged)  # noqa: N815
    flowEdges = Property(list, _getter("edges"), notify=flowEdgesChanged)  # noqa: N815
    radarMessage = Property(str, _getter("message"), notify=radarMessageChanged)  # noqa: N815
    stripLabel = Property(str, _getter("strip_label"), notify=stripLabelChanged)  # noqa: N815
    forecastSlots = Property(list, _getter("slots"), notify=forecastSlotsChanged)  # noqa: N815
    pinX = Property(float, _getter("pin_x"), notify=pinXChanged)  # noqa: N815
    pinY = Property(float, _getter("pin_y"), notify=pinYChanged)  # noqa: N815
    pinRadius = Property(float, _getter("pin_radius"), notify=pinRadiusChanged)  # noqa: N815
    distanceText = Property(  # noqa: N815
        str, _getter("distance_text"), notify=distanceTextChanged
    )
    changedText = Property(str, _getter("changed_text"), notify=changedTextChanged)  # noqa: N815
    homeBoxes = Property(list, _getter("home_boxes"), notify=homeBoxesChanged)  # noqa: N815
    homeRooms = Property(list, _getter("home_rooms"), notify=homeRoomsChanged)  # noqa: N815
    homeLamps = Property(list, _getter("home_lamps"), notify=homeLampsChanged)  # noqa: N815
    homeGlows = Property(list, _getter("home_glows"), notify=homeGlowsChanged)  # noqa: N815
    homeScreens = Property(list, _getter("home_screens"), notify=homeScreensChanged)  # noqa: N815
    homeMarks = Property(list, _getter("home_marks"), notify=homeMarksChanged)  # noqa: N815
    homeLabels = Property(list, _getter("home_labels"), notify=homeLabelsChanged)  # noqa: N815
    homeScale = Property(float, _getter("home_scale"), notify=homeScaleChanged)  # noqa: N815
    homeX = Property(float, _getter("home_x"), notify=homeXChanged)  # noqa: N815
    homeZ = Property(float, _getter("home_z"), notify=homeZChanged)  # noqa: N815
    homeYaw = Property(float, _getter("home_yaw"), notify=homeYawChanged)  # noqa: N815
    homePitch = Property(float, _getter("home_pitch"), notify=homePitchChanged)  # noqa: N815

    def _get_still_generation(self) -> int:
        return self._still_generation

    # The generation whose image the stills provider already holds (0 until the first decode).
    # It is set by the GUI, not by the engine: the engine's `engineGeneration` moves as soon as
    # the bytes are fetched, before the worker has decoded them, and an `Image` that asked the
    # provider too early would stay empty.
    stillGeneration = Property(  # noqa: N815
        int, _get_still_generation, notify=stillGenerationChanged
    )

    def _get_item_keys(self) -> list[str]:
        return _item_keys(self._values["items"])

    # The model of a card's items. It changes only when they are other items, so a new value
    # updates an item in place and a press on it goes on; a list that changed is drawn anew, and
    # a finger never ends up on another item than it went down on.
    itemKeys = Property(list, _get_item_keys, notify=itemKeysChanged)  # noqa: N815

    def set_still_generation(self, generation: int) -> bool:
        """Show a newer decoded image; an equal or older generation changes nothing."""
        if generation <= self._still_generation:
            return False
        self._still_generation = generation
        self.stillGenerationChanged.emit()
        return True

    def apply(self, changes: Iterable[tuple[str, Any]]) -> list[str]:
        """Set the changed fields and notify each once; return the property names that fired."""
        fired: list[str] = []
        for field, value in changes:
            names = FIELDS.get(field)
            if names is None or self._values.get(field) == value:
                continue
            others = field == "items" and _item_keys(value) != self._get_item_keys()
            self._values[field] = value
            if field == "slot" and self._still_generation:  # that picture was another slot's
                self._still_generation = 0
                self.stillGenerationChanged.emit()
            getattr(self, names[1]).emit()
            if others:
                self.itemKeysChanged.emit()
            fired.append(names[0])
        return fired
