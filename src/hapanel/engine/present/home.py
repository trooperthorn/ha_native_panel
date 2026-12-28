"""The house as boxes for the home view, and where a point of it lands on the card. Pure
functions, no network, no Qt.

`build_scene(plan)` turns one level of a Homescape plan into boxes in metres: x to the right,
z toward the viewer, y up, the floor's top at y = 0. The level is the one at elevation 0, else
the lowest above it, else the first. Every rectangle of a room is one floor box in the colour
of its floor. Walls follow the fork's `wallRuns` (src/model/geometry.ts:201-250): each edge of
an indoor room is cut at the corners of the rectangles that lie outside it, a point 0.05 m
outside each piece says what is there, and pieces of one kind on one line are joined. There is
no wall where the outside is the room itself, where either room lists the other in `open` and
where a room lists the side of an edge that faces nothing. Outdoor rooms have no walls.

Deviations from the fork, because the camera is fixed (`HOME_YAW`, `HOME_PITCH`):
- a wall between two indoor rooms is one box `WALL_LOW` high, not a half from each room: the
  later room leaves it out where an edge of the earlier one lies along it;
- an outer wall is `WALL_CUT` high on the two sides that face the camera (`front`, `right`) and
  `WALL_H` high on the other two; a wall that faces a balcony, terrace or garden is an outer
  wall;
- a door or garage door leaves a gap as wide as the door from the floor to the top of the wall
  (the line and the match follow geometry.ts:420-492); windows cut nothing;
- room heights, half walls, wall thickness, vaults, railings and the roof are not drawn.

The build runs on the engine's loop, so its work is bounded whatever the plan holds: at most
`MAX_RUNS` wall runs are read and at most `MAX_BOXES` boxes are made.

`rooms` of the scene are the rectangles a touch can pick: every rectangle of every room but a
street surface (geometry.ts:70). `devices` are the items of the level that are linked to an
entity, each with the room it stands in; what they show is `present.home_live`.
`home_fields` is the scene as the config of the home card; with a `focus`, an area id, the
floors of that area's rooms are tinted and the card is told the area, which `views.home_view`
centres on.
`project` and `fit` give the place of a point on the card, in pixels from its centre, for the
orthographic camera of the card. Nothing here is logged.
"""

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import asdict, dataclass
from heapq import heappop, heappush
from itertools import chain, islice, pairwise
from typing import Any, Final

from hapanel.engine.ha.plan import (
    MAX_METRES,
    Plan,
    PlanDoor,
    PlanItem,
    PlanLevel,
    PlanRoom,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.importer.room import valid_ids

HOME_YAW: Final = 39.0  # degrees; with the pitch, the fork's direction (0.55, 0.72, 0.68)
HOME_PITCH: Final = 39.5
WALL_T: Final = 0.1  # metres, centred on the edge of the room
WALL_H: Final = 2.6
WALL_LOW: Final = 0.38  # the fork's WALL_INNER_H
WALL_CUT: Final = 0.16  # the fork's WALL_CUT_H
FLOOR_T: Final = 0.12
MAX_BOXES: Final = 1024  # floors first; the rest is left out (default, open to change)
MAX_RUNS: Final = 4096  # wall runs read; the rest is left out (default, open to change)
HOME_MARGIN: Final = 0.96  # the share of the card the house fills
HOME_FOCUS_METRES: Final = 2.0  # shown around a focused room (default, open to change)
FOCUS_COLOR: Final = "#64b5f6"  # a focused room's floor is halfway to this; no lamp's colour
HOME_NO_PLAN: Final = "No Homescape plan that this panel can read"
HOME_UNREAD: Final = "The Homescape plan has not been read yet"
HOME_NO_ROOM: Final = "This room is not in the part of the Homescape plan shown here"
WALL_COLOR: Final = "#f7f7fd"
# The fork, src/scene/kit/palette.ts; water is the middle of its two blues
# (src/scene/kit/textures.ts:160-161).
FLOOR_COLORS: Final[Mapping[str, str]] = {
    "wood": "#ecdcc4", "tile": "#f4f5fb", "carpet": "#e4e2f4", "concrete": "#e6e7ee",
    "grass": "#93c46f", "deck": "#b98a5c", "paving": "#c9c4ba", "road": "#6d7286",
    "sidewalk": "#b4b8c5", "crosswalk": "#6d7286", "parking": "#757a8d", "gravel": "#cdc3b1",
    "water": "#5caae2",
}
_OUTDOOR = ("balcony", "terrace", "garden")
_STREET = ("road", "crosswalk", "sidewalk", "parking")
_FACING = ("front", "right")  # the sides whose outer wall faces the camera
_EPS = 1e-6
_PROBE = 0.05
_DOOR_INSET = 0.21  # a door stands this far inside the edge it cuts (the fork's APERTURE_INSET)
_DOOR_MATCH = 0.08
_REACH = 0.5  # metres; a device farther than this from every room has none
_Span = tuple[float, float, float, float, int]


@dataclass(frozen=True, slots=True)
class Box:
    x: float  # the centre, metres
    y: float
    z: float
    sx: float  # the size
    sy: float
    sz: float
    color: str


@dataclass(frozen=True, slots=True)
class RoomSpot:
    """One floor rectangle of a room, the corner with the smallest x and z and its size."""

    id: str
    area_id: str | None
    x: float
    z: float
    w: float
    d: float
    box: int  # the index of its floor among the scene's boxes


@dataclass(frozen=True, slots=True)
class Device:
    item: PlanItem
    room: str  # the id of its room; "" when it stands in none


@dataclass(frozen=True, slots=True)
class Scene:
    boxes: tuple[Box, ...]
    rooms: tuple[RoomSpot, ...]
    devices: tuple[Device, ...] = ()


@dataclass(slots=True)
class _Run:
    side: str
    horizontal: bool
    line: float  # z of a horizontal run, x of a vertical one
    a0: float  # along the wall
    a1: float
    neighbor: int | None  # the index of the room on the other side


def _level(plan: Plan) -> PlanLevel | None:
    above = [level for level in plan.levels if level.elevation >= 0]
    if above:
        return min(above, key=lambda level: level.elevation)
    return plan.levels[0] if plan.levels else None


def _wall_runs(
    index: int, rooms: Sequence[PlanRoom], spans: Mapping[bool, Sequence[_Span]]
) -> list[_Run]:
    """The walls of one indoor room, each run facing one neighbour or none. `spans` are the
    rectangles of the level by the direction of an edge (`_spans`). An edge is cut only where
    what lies outside it can change, and the pieces are read in one sweep, so the work stays
    near the number of rectangles per edge whatever the plan holds."""
    room = rooms[index]
    runs: list[_Run] = []
    edges: list[tuple[str, float, float, float]] = []  # (side, line, lo, hi) read so far
    for p in room.rects:
        for side, horizontal, out, line, lo, hi in (
            ("back", True, -1.0, p.z, p.x, p.x + p.w),
            ("front", True, 1.0, p.z + p.d, p.x, p.x + p.w),
            ("left", False, -1.0, p.x, p.z, p.z + p.d),
            ("right", False, 1.0, p.x + p.w, p.z, p.z + p.d),
        ):
            probe = line + out * _PROBE
            # The rectangles that lie outside this edge; another room with this room's id is
            # no neighbour.
            outside = sorted(
                (s0, s1, i) for s0, s1, p0, p1, i in spans[horizontal]
                if p0 <= probe <= p1 and s0 < hi and s1 > lo
                and (i == index or rooms[i].id != room.id)
            )
            # An earlier edge of the room on the same line has read its part of it.
            read = [
                (e0, e1) for name, at, e0, e1 in edges
                if name == side and abs(at - line) < _EPS
            ]
            edges.append((side, line, lo, hi))
            ends = (c for span in (*outside, *read) for c in span[:2])
            cuts = sorted({lo, hi, *(c for c in ends if lo + _EPS < c < hi - _EPS)})
            own_end = -math.inf  # how far the room itself reaches outside the edge
            others: list[tuple[int, float]] = []  # heap: (room index, end) of the neighbours
            taken = 0
            for a0, a1 in pairwise(cuts):
                m = (a0 + a1) / 2
                while taken < len(outside) and outside[taken][0] <= m:
                    _, s1, i = outside[taken]
                    taken += 1
                    if i == index:
                        own_end = max(own_end, s1)
                    else:
                        heappush(others, (i, s1))
                while others and others[0][1] < m:
                    heappop(others)
                if own_end >= m or any(e0 < m < e1 for e0, e1 in read):
                    continue
                neighbor = others[0][0] if others else None
                if neighbor is None:
                    is_open = side in room.open
                else:
                    other = rooms[neighbor]
                    is_open = other.id in room.open or room.id in other.open
                if is_open:
                    continue
                prev = runs[-1] if runs else None
                if (
                    prev is not None and prev.side == side and abs(prev.line - line) < _EPS
                    and abs(prev.a1 - a0) < _EPS and prev.neighbor == neighbor
                ):
                    prev.a1 = a1
                else:
                    runs.append(_Run(side, horizontal, line, a0, a1, neighbor))
    return runs


def _spans(rooms: Sequence[PlanRoom]) -> Mapping[bool, Sequence[_Span]]:
    """Every rectangle of the level as (start, end, low, high, room index): along x and across
    z under True, for a horizontal edge, and the other way round under False."""
    rects = [(i, r) for i, room in enumerate(rooms) for r in room.rects]
    return {
        True: [(r.x, r.x + r.w, r.z, r.z + r.d, i) for i, r in rects],
        False: [(r.z, r.z + r.d, r.x, r.x + r.w, i) for i, r in rects],
    }


def _has_edge(room: PlanRoom, run: _Run) -> bool:
    """True when an edge of the room lies along the middle of the run, so the room has a wall
    there itself."""
    m = (run.a0 + run.a1) / 2
    for r in room.rects:
        lo, hi, p0, p1 = (
            (r.x, r.x + r.w, r.z, r.z + r.d) if run.horizontal
            else (r.z, r.z + r.d, r.x, r.x + r.w)
        )
        if lo <= m <= hi and min(abs(p0 - run.line), abs(p1 - run.line)) <= _PROBE:
            return True
    return False


def _door_lines(doors: Sequence[PlanDoor]) -> list[tuple[bool, float, float, float]]:
    """(horizontal, line, along, half width) of every door that stands along a wall: the wall
    line it cuts and its place on it (the fork, geometry.ts:420-492)."""
    lines: list[tuple[bool, float, float, float]] = []
    for door in doors:
        fx, fz = math.sin(door.rot), math.cos(door.rot)
        if abs(abs(fz) - 1) < 0.01:
            lines.append(
                (True, door.z - math.copysign(_DOOR_INSET, fz), door.x, door.half_width)
            )
        elif abs(abs(fx) - 1) < 0.01:
            lines.append(
                (False, door.x - math.copysign(_DOOR_INSET, fx), door.z, door.half_width)
            )
    return lines


def _door_gaps(
    run: _Run, doors: Sequence[tuple[bool, float, float, float]]
) -> list[tuple[float, float]]:
    """The spans along the run that its doors (`_door_lines`) leave open."""
    return [
        (along - half, along + half)
        for horizontal, line, along, half in doors
        if horizontal == run.horizontal and abs(line - run.line) <= _DOOR_MATCH
        and run.a0 <= along <= run.a1
    ]


def _pieces(run: _Run, gaps: Sequence[tuple[float, float]]) -> Iterator[tuple[float, float]]:
    """What stands of the run between its gaps (the fork, src/scene/RoomMesh.tsx:48-65). The
    ends reach half a wall past the corners, which closes them."""
    start, end = run.a0 - WALL_T / 2, run.a1 + WALL_T / 2
    cursor = start
    for gap in sorted(gaps):
        g0, g1 = max(gap[0], start), min(gap[1], end)
        if g1 - g0 < 0.01:
            continue
        if g0 > cursor:
            yield cursor, g0
        cursor = max(cursor, g1)
    if end - cursor > 0.001:
        yield cursor, end


def _runs(level: PlanLevel) -> Iterator[tuple[int, _Run]]:
    """Every wall run of the level with the index of its room, room by room."""
    spans = _spans(level.rooms)
    for index, room in enumerate(level.rooms):
        if room.kind not in _OUTDOOR:
            for run in _wall_runs(index, level.rooms, spans):
                yield index, run


def _walls(level: PlanLevel) -> Iterator[Box]:
    rooms, doors = level.rooms, _door_lines(level.doors)
    for index, run in islice(_runs(level), MAX_RUNS):
        other = None if run.neighbor is None else rooms[run.neighbor]
        interior = other is not None and other.kind not in _OUTDOOR
        if (
            interior and other is not None and run.neighbor is not None
            and run.neighbor < index and _has_edge(other, run)
        ):
            continue  # the room on the other side has drawn this wall
        height = WALL_LOW if interior else WALL_CUT if run.side in _FACING else WALL_H
        for a0, a1 in _pieces(run, _door_gaps(run, doors)):
            mid, length = (a0 + a1) / 2, a1 - a0
            if run.horizontal:
                yield Box(mid, height / 2, run.line, length, height, WALL_T, WALL_COLOR)
            else:
                yield Box(run.line, height / 2, mid, WALL_T, height, length, WALL_COLOR)


def _room_at(spots: Sequence[RoomSpot], x: float, z: float) -> str:
    """The id of the room whose floor this point is on, or is nearest to within `_REACH`: a
    device on an outer wall can stand just outside. "" for none."""
    best, found = _REACH, ""
    for s in spots:
        away = max(s.x - x, x - s.x - s.w, s.z - z, z - s.z - s.d, 0.0)
        if away < best:
            best, found = away, s.id
    return found


def build_scene(plan: Plan) -> Scene | None:
    """The boxes and the rooms of the level that is shown; None when there is nothing to draw.
    At most `MAX_BOXES` boxes, the floors first."""
    level = _level(plan)
    if level is None or not level.rooms:
        return None
    rects = [(room, r) for room in level.rooms for r in room.rects]
    floors = [
        Box(r.x + r.w / 2, -FLOOR_T / 2, r.z + r.d / 2, r.w, FLOOR_T, r.d,
            FLOOR_COLORS[room.floor])
        for room, r in rects
    ]
    spots = tuple(
        RoomSpot(room.id, room.area_id, r.x, r.z, r.w, r.d, index)
        for index, (room, r) in enumerate(rects)
        if not (room.kind in _OUTDOOR and room.floor in _STREET)
    )
    devices = tuple(Device(item, _room_at(spots, item.x, item.z)) for item in level.items)
    return Scene(tuple(islice(chain(floors, _walls(level)), MAX_BOXES)), spots, devices)


def blend(color: str, other: str) -> str:
    """The colour halfway between two `#rrggbb` colours."""
    return "#" + "".join(
        f"{(int(color[i:i + 2], 16) + int(other[i:i + 2], 16)) // 2:02x}"
        for i in (1, 3, 5)
    )


def missing_note(scene: Scene | None, read: bool) -> str:
    """Why the home view cannot show a room: no plan or a refused one, no answer `read` yet, or
    a scene without the room (it is one level of one home of the plan)."""
    if scene is not None:
        return HOME_NO_ROOM
    return HOME_NO_PLAN if read else HOME_UNREAD


def _area_fields(area_id: str | None, registries: Registries) -> dict[str, Any]:
    area = registries.area(area_id) if area_id else None
    if area is None:
        return {}
    climate = [*valid_ids(area.temperature_entity_id), *valid_ids(area.humidity_entity_id)]
    return {
        "area": area.area_id, "name": area.name or area.area_id,
        **({"climate": climate} if climate else {}),
    }


def home_fields(
    scene: Scene | None, registries: Registries, read: bool = True, focus: str = ""
) -> dict[str, Any]:
    """The `boxes`, `rooms`, `devices` and `note` of the home card's config. A room carries its
    `area`, with the area's `name` and `climate` sensors, only when the registries hold it;
    without a scene the note says there is no plan, or, while no answer has been `read`, that
    the plan is not read yet. With a `focus` the floors of the rooms of that area are tinted
    and the config carries it as `focus`."""
    if scene is None:
        return {"boxes": [], "rooms": [], "devices": [], "note": missing_note(scene, read)}
    rooms = [
        {
            "id": spot.id, "x": spot.x, "z": spot.z, "w": spot.w, "d": spot.d,
            **_area_fields(spot.area_id, registries),
        }
        for spot in scene.rooms
    ]
    devices = [
        {
            "kind": item.kind, "x": item.x, "y": item.y, "z": item.z, "rot": item.rot,
            **({} if item.length is None else {"len": item.length}),
            **({"wall": True} if item.wall else {}),
            "room": device.room, "entities": list(item.entities),
        }
        for device in scene.devices for item in (device.item,)
    ]
    boxes = [asdict(box) for box in scene.boxes]
    if not focus:
        return {"boxes": boxes, "rooms": rooms, "devices": devices, "note": ""}
    for spot in scene.rooms:
        if spot.area_id == focus and spot.box < len(boxes):
            boxes[spot.box]["color"] = blend(boxes[spot.box]["color"], FOCUS_COLOR)
    return {"boxes": boxes, "rooms": rooms, "devices": devices, "note": "", "focus": focus}


def metres(entry: Mapping[str, Any], keys: tuple[str, ...]) -> dict[str, float] | None:
    """The numbers of one entry of the home card under `keys`, clamped to `MAX_METRES`; None
    when one of them is missing."""
    found: dict[str, float] = {}
    for key in keys:
        value = entry.get(key)
        if not isinstance(value, int | float):
            return None
        found[key] = max(-MAX_METRES, min(MAX_METRES, float(value)))
    return found


def project(
    x: float, y: float, z: float, ppm: float, cx: float, cz: float
) -> tuple[float, float]:
    """Where a point lands on the card, in pixels right of and below its centre: the plan is
    turned by `HOME_YAW` about (cx, cz), then squashed by the sine of `HOME_PITCH`; a height
    lifts the point by its cosine. `ppm` is pixels per metre."""
    yaw, pitch = math.radians(HOME_YAW), math.radians(HOME_PITCH)
    dx, dz = x - cx, z - cz
    across = dx * math.cos(yaw) - dz * math.sin(yaw)
    down = (dx * math.sin(yaw) + dz * math.cos(yaw)) * math.sin(pitch) - y * math.cos(pitch)
    return across * ppm, down * ppm


def fit(
    boxes: Sequence[Mapping[str, Any]], width: float, height: float
) -> tuple[float, float, float]:
    """(ppm, cx, cz) that shows every box on a card of this size: the centre is the middle of
    the boxes on the floor plane, and `ppm` is `HOME_MARGIN` of the largest scale that keeps
    every corner of every box on the card. A scale of 0 when there is nothing to fit."""
    corners = [
        (b["x"] + i * b["sx"] / 2, b["y"] + j * b["sy"] / 2, b["z"] + k * b["sz"] / 2)
        for b in boxes
        for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)
    ]
    if not corners or width <= 0 or height <= 0:
        return 0.0, 0.0, 0.0
    cx = (min(c[0] for c in corners) + max(c[0] for c in corners)) / 2
    cz = (min(c[2] for c in corners) + max(c[2] for c in corners)) / 2
    spots = [project(x, y, z, 1.0, cx, cz) for x, y, z in corners]
    across = max(abs(spot[0]) for spot in spots)
    down = max(abs(spot[1]) for spot in spots)
    if across <= 0 or down <= 0:
        return 0.0, cx, cz
    return min(width / (2 * across), height / (2 * down)) * HOME_MARGIN, cx, cz
