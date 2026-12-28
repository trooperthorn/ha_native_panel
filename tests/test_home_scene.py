"""The house as boxes: floors, the walls of the fork's wall runs, door gaps, the rooms a touch
can pick, and the place of a point on the card. Invented plans."""

import math
import time
from typing import Any

import pytest

from hapanel.engine.ha.plan import (
    MAX_DOORS,
    MAX_PARTS,
    MAX_RECTS,
    Plan,
    PlanDoor,
    PlanLevel,
    PlanRect,
    PlanRoom,
    parse_plan,
)
from hapanel.engine.ha.registries import Registries
from hapanel.engine.present.home import (
    FLOOR_COLORS,
    FLOOR_T,
    FOCUS_COLOR,
    HOME_MARGIN,
    HOME_NO_PLAN,
    HOME_PITCH,
    HOME_YAW,
    MAX_BOXES,
    WALL_COLOR,
    WALL_CUT,
    WALL_H,
    WALL_LOW,
    WALL_T,
    Box,
    RoomSpot,
    Scene,
    build_scene,
    fit,
    home_fields,
    project,
)
from test_home_plan import EXAMPLE

Rect = tuple[float, float, float, float]


def room(
    room_id: str, *rects: Rect, kind: str = "room", floor: str = "wood",
    area: str | None = None, is_open: tuple[str, ...] = (),
) -> PlanRoom:
    return PlanRoom(room_id, area, kind, floor, tuple(PlanRect(*r) for r in rects), is_open)


def scene(*rooms: PlanRoom, doors: tuple[PlanDoor, ...] = ()) -> Scene:
    built = build_scene(Plan((PlanLevel(0, rooms, doors),)))
    assert built is not None
    return built


def walls(built: Scene) -> list[Box]:
    return [box for box in built.boxes if box.color == WALL_COLOR]


def along_x(built: Scene, z: float) -> list[Box]:
    """The walls on the line z, by x."""
    found = [b for b in walls(built) if b.sz == WALL_T and b.z == pytest.approx(z)]
    return sorted(found, key=lambda b: b.x)


def along_z(built: Scene, x: float) -> list[Box]:
    """The walls on the line x, by z."""
    found = [b for b in walls(built) if b.sx == WALL_T and b.x == pytest.approx(x)]
    return sorted(found, key=lambda b: b.z)


A = (0.0, 0.0, 4.0, 3.0)
B = (4.0, 0.0, 4.0, 3.0)


def test_a_floor_box_for_every_rectangle_with_its_top_at_zero() -> None:
    built = scene(room("a", A, (4.0, 0.0, 2.0, 1.5), floor="tile"), room("w", B, floor="water"))
    floors = [box for box in built.boxes if box.color != WALL_COLOR]
    assert floors == list(built.boxes[:3])  # the floors come first
    assert floors[0] == Box(2.0, -FLOOR_T / 2, 1.5, 4.0, FLOOR_T, 3.0, "#f4f5fb")
    assert floors[1] == Box(5.0, -FLOOR_T / 2, 0.75, 2.0, FLOOR_T, 1.5, "#f4f5fb")
    assert floors[2].color == FLOOR_COLORS["water"] == "#5caae2"  # a pond is blue
    assert all(box.y + box.sy / 2 == 0 for box in floors)
    assert all(box.y - box.sy / 2 == 0 for box in walls(built))


def test_shared_wall_is_one_low_box() -> None:
    built = scene(room("a", A), room("b", B))
    (shared,) = [box for box in walls(built) if box.sy == WALL_LOW]
    assert (shared.x, shared.y, shared.z, shared.sx) == (4.0, WALL_LOW / 2, 1.5, WALL_T)
    assert shared.sz == pytest.approx(3.0 + WALL_T)  # half a wall past each corner
    assert along_z(built, 4.0) == [shared]
    assert len(walls(built)) == 7  # three outer walls for each room and the one between them


def test_a_wall_is_cut_where_the_neighbour_changes() -> None:
    # c is beside the lower half of a's right edge only: a low piece, then an outer piece
    built = scene(room("a", A), room("c", (4.0, 1.0, 2.0, 2.0)))
    outer, low = along_z(built, 4.0)
    assert (outer.sy, outer.z, outer.sz) == (WALL_CUT, 0.5, pytest.approx(1.0 + WALL_T))
    assert (low.sy, low.z, low.sz) == (WALL_LOW, 2.0, pytest.approx(2.0 + WALL_T))


def test_a_room_inside_or_across_another_keeps_its_walls() -> None:
    # No edge of the outer room lies along the closet's walls, so the closet draws them itself,
    # whichever of the two comes first in the plan.
    outer, closet = room("a", (0.0, 0.0, 10.0, 10.0)), room("b", (3.0, 3.0, 2.0, 2.0))
    for built in (scene(outer, closet), scene(closet, outer)):
        low = [box for box in walls(built) if box.sy == WALL_LOW]
        assert len(low) == 4 and len(walls(built)) == 8
        assert [box.sz == WALL_T for box in low].count(True) == 2
    across = scene(room("a", (0.0, 0.0, 4.0, 4.0)), room("b", (3.0, 0.0, 4.0, 4.0)))
    assert [box.sy for box in along_z(across, 3.0)] == [WALL_LOW]  # b's left wall, inside a
    assert [box.sy for box in along_z(across, 4.0)] == [WALL_LOW]  # a's right wall, inside b


def test_the_largest_plan_is_built_at_once() -> None:
    """The plans the parser lets through that made the wall split slowest: bars that cross
    each other with a door on every one, and staggered strips. The build runs on the engine's
    loop, which the watchdog gives 30 s; it took about a minute before."""
    bars = MAX_PARTS + 1
    comb = tuple(
        room(f"r{i}", *(
            (-225.0 + n * 0.001, (i * bars + k) * 1.5, 450.0, 0.5) if i % 2 == 0
            else ((i * bars + k) * 1.5 + n * 0.001, -225.0, 0.5, 450.0)
            for k in range(bars) for n in (i * bars + k,)
        ))
        for i in range(MAX_RECTS // bars)
    )
    doors = tuple(PlanDoor(i * 1.5, i * 1.5 + 0.21, 0.0, 250.0) for i in range(MAX_DOORS))
    strips = tuple(
        room(f"s{i}", (i * 0.37, i * 1.0, 60.0, 1.0), (i * 0.37 + 0.11, i * 1.0 + 0.2, 61.0, 0.5))
        for i in range(MAX_RECTS // 2)
    )
    for rooms, cut in ((comb, doors), (strips, ())):
        assert sum(len(r.rects) for r in rooms) <= MAX_RECTS
        started = time.perf_counter()
        built = scene(*rooms, doors=cut)
        assert time.perf_counter() - started < 3.0
        assert len(built.boxes) <= MAX_BOXES


def test_open_removes_the_run() -> None:
    for first, second in ((("b",), ()), ((), ("a",))):  # either room names the other
        built = scene(room("a", A, is_open=first), room("b", B, is_open=second))
        assert along_z(built, 4.0) == []
        assert len(walls(built)) == 6
    built = scene(room("a", A, is_open=("front", "left")))
    assert along_x(built, 3.0) == along_z(built, 0.0) == []
    assert len(walls(built)) == 2
    # a side opens only an edge that faces nothing
    built = scene(room("a", A, is_open=("right",)), room("b", B))
    assert len(along_z(built, 4.0)) == 1


def test_exterior_heights() -> None:
    built = scene(room("a", A))
    (back,), (front,) = along_x(built, 0.0), along_x(built, 3.0)
    (left,), (right,) = along_z(built, 0.0), along_z(built, 4.0)
    assert (back.sy, left.sy, front.sy, right.sy) == (WALL_H, WALL_H, WALL_CUT, WALL_CUT)
    assert (back.x, back.sx) == (2.0, pytest.approx(4.0 + WALL_T))  # past each corner
    for kind in ("terrace", "balcony", "garden"):
        built = scene(room("a", A), room("t", (0.0, -2.0, 4.0, 2.0), kind=kind))
        (back,) = along_x(built, 0.0)
        assert back.sy == WALL_H  # an outer wall, not a low one
        assert len(walls(built)) == 4  # and the outdoor room has no walls of its own


def test_door_leaves_a_gap() -> None:
    door = PlanDoor(2.0, 0.21, 0.0, 0.5)  # 0.21 m inside the back wall, facing the room
    left, right = along_x(scene(room("a", A), doors=(door,)), 0.0)
    assert (left.x - left.sx / 2, left.x + left.sx / 2) == pytest.approx((-WALL_T / 2, 1.5))
    assert (right.x - right.sx / 2, right.x + right.sx / 2) == pytest.approx(
        (2.5, 4.0 + WALL_T / 2)
    )
    assert (right.x - right.sx / 2) - (left.x + left.sx / 2) == pytest.approx(2 * 0.5)
    assert left.sy == right.sy == WALL_H  # no piece above the door


@pytest.mark.parametrize(("door", "line", "pieces"), [
    (PlanDoor(3.79, 1.5, -math.pi / 2, 0.4), "x4", 2),  # in a, its back to the wall at x = 4
    (PlanDoor(4.21, 1.5, math.pi / 2, 0.4), "x4", 2),  # the same wall from the other room
    (PlanDoor(4.21, 1.5, 7.854, 0.4), "x4", 2),  # a turn more: the same direction
    (PlanDoor(3.79, 1.5, math.pi / 2, 0.4), "x4", 1),  # facing the wall: its line is elsewhere
    (PlanDoor(2.0, 2.79, math.pi, 0.4), "z3", 2),
    (PlanDoor(2.0, 2.79, math.pi + 0.3, 0.4), "z3", 1),  # not along a wall
    (PlanDoor(2.0, 2.6, math.pi, 0.4), "z3", 1),  # too far from the wall
    (PlanDoor(4.5, 2.79, math.pi, 0.4), "z3", 1),  # beyond the end of the run
    (PlanDoor(2.0, 2.79, math.pi, 0.001), "z3", 1),  # too narrow to cut
    (PlanDoor(0.1, 2.79, math.pi, 0.4), "z3", 1),  # reaches the corner: nothing left there
    (PlanDoor(2.0, 2.79, math.pi, 9.0), "z3", 0),  # wider than the wall
])
def test_a_door_cuts_the_wall_it_stands_in(door: PlanDoor, line: str, pieces: int) -> None:
    built = scene(room("a", A), room("b", B), doors=(door,))
    found = along_z(built, 4.0) if line == "x4" else [
        box for box in along_x(built, 3.0) if box.x < 4.0
    ]
    assert len(found) == pieces


def test_l_shape_has_no_inner_wall() -> None:
    built = scene(room("a", A, (4.0, 0.0, 2.0, 1.5)))
    (stub,) = along_z(built, 4.0)  # only where the part ends
    assert (stub.z - stub.sz / 2, stub.z + stub.sz / 2) == pytest.approx(
        (1.5 - WALL_T / 2, 3.0 + WALL_T / 2)
    )
    main, part = along_x(built, 0.0)  # a run for each rectangle, as in the fork; they overlap
    assert main.x - main.sx / 2 == pytest.approx(-WALL_T / 2)
    assert part.x - part.sx / 2 < main.x + main.sx / 2
    assert part.x + part.sx / 2 == pytest.approx(6.0 + WALL_T / 2)
    assert len(walls(built)) == 7


def test_street_floors_take_no_touch() -> None:
    built = scene(
        room("a", A, area="kitchen"),
        room("road", (0.0, 5.0, 8.0, 3.0), kind="garden", floor="road"),
        room("park", (0.0, 8.0, 3.0, 2.0), kind="terrace", floor="parking"),
        room("walk", (3.0, 8.0, 3.0, 1.0), kind="garden", floor="sidewalk"),
        room("zebra", (6.0, 8.0, 1.0, 1.0), kind="balcony", floor="crosswalk"),
        room("lawn", (9.0, 0.0, 2.0, 2.0), (9.0, 2.0, 1.0, 1.0), kind="garden", floor="grass"),
        room("garage", (12.0, 0.0, 3.0, 3.0), kind="garage", floor="parking"),
    )
    assert built.rooms == (
        RoomSpot("a", "kitchen", 0.0, 0.0, 4.0, 3.0, 0),
        RoomSpot("lawn", None, 9.0, 0.0, 2.0, 2.0, 5),
        RoomSpot("lawn", None, 9.0, 2.0, 1.0, 1.0, 6),
        RoomSpot("garage", None, 12.0, 0.0, 3.0, 3.0, 7),  # indoors: a room whatever its floor
    )
    for spot in built.rooms:  # `box` is the floor box of the rectangle
        floor = built.boxes[spot.box]
        assert (floor.x - floor.sx / 2, floor.z - floor.sz / 2) == (spot.x, spot.z)
    assert len([box for box in built.boxes if box.color != WALL_COLOR]) == 8


def test_box_cap() -> None:
    rooms = tuple(
        room(f"r{i}", (float(i % 20) * 2, float(i // 20) * 2, 1.0, 1.0)) for i in range(300)
    )
    built = scene(*rooms)
    assert len(built.boxes) == MAX_BOXES
    assert all(box.color != WALL_COLOR for box in built.boxes[:300])
    assert len(built.rooms) == 300


def test_the_level_shown_is_the_ground_floor_or_the_lowest_above_it() -> None:
    def level(elevation: int, room_id: str) -> PlanLevel:
        return PlanLevel(elevation, (room(room_id, A),), ())

    def shown(*levels: PlanLevel) -> str | None:
        built = build_scene(Plan(levels))
        return None if built is None else built.rooms[0].id

    assert shown(level(1, "up"), level(0, "ground"), level(-1, "cellar")) == "ground"
    assert shown(level(-1, "cellar"), level(2, "top"), level(1, "up")) == "up"
    assert shown(level(-2, "deep"), level(-1, "cellar")) == "deep"
    assert shown() is None
    assert shown(PlanLevel(0, (), ())) is None


def test_the_example_plan_builds() -> None:
    plan = parse_plan(EXAMPLE)
    assert plan is not None
    built = build_scene(plan)
    assert built is not None
    assert [spot.id for spot in built.rooms] == [
        "rm-mj1abd-1", "rm-mj1abd-1", "rm-mj1abe-2", "rm-mj1abf-3",
    ]
    (patio,) = along_x(built, 4.0)  # the living room is open to the kitchen
    assert (patio.x, patio.sy) == (6.0, WALL_CUT)  # its part faces the patio: an outer wall
    back = along_x(built, 0.0)
    assert len(back) == 2  # the front door
    # the sliding door, 1.8 m wide, in the kitchen's wall to the patio
    low, high = along_z(built, 5.0)[-2:]
    assert (high.z - high.sz / 2) - (low.z + low.sz / 2) == pytest.approx(1.8)


def test_the_card_fields_carry_an_area_only_when_the_registries_hold_it() -> None:
    registries = Registries.from_payloads(areas=[{"area_id": "kitchen", "name": "Kitchen"}])
    built = scene(room("a", A, area="kitchen"), room("b", B, area="attic"), room("c", (0, 5, 1, 1)))
    fields = home_fields(built, registries)
    assert fields["note"] == ""
    assert fields["rooms"] == [
        {"id": "a", "area": "kitchen", "name": "Kitchen", "x": 0.0, "z": 0.0, "w": 4.0,
         "d": 3.0},
        {"id": "b", "x": 4.0, "z": 0.0, "w": 4.0, "d": 3.0},
        {"id": "c", "x": 0.0, "z": 5.0, "w": 1.0, "d": 1.0},
    ]
    assert len(fields["boxes"]) == len(built.boxes)
    assert fields["boxes"][0] == {
        "x": 2.0, "y": -FLOOR_T / 2, "z": 1.5, "sx": 4.0, "sy": FLOOR_T, "sz": 3.0,
        "color": "#ecdcc4",
    }
    assert fields["devices"] == []
    assert home_fields(None, registries) == {
        "boxes": [], "rooms": [], "devices": [], "note": HOME_NO_PLAN,
    }


def test_a_focus_tints_the_floors_of_its_area_and_nothing_else() -> None:
    registries = Registries.from_payloads(areas=[{"area_id": "kitchen", "name": "Kitchen"}])
    built = scene(
        room("road", (0.0, 5.0, 8.0, 3.0), kind="garden", floor="road"),
        room("a", A, (0.0, 3.0, 2.0, 1.0), area="kitchen"), room("b", B, area="attic"),
    )
    plain, focused = home_fields(built, registries), home_fields(built, registries, focus="kitchen")
    assert "focus" not in plain and focused["focus"] == "kitchen"
    assert focused["rooms"] == plain["rooms"] and focused["note"] == ""
    changed = [i for i, (old, new) in enumerate(zip(plain["boxes"], focused["boxes"], strict=True))
               if old != new]
    assert changed == [1, 2]  # the two rectangles of the kitchen, after the road's floor
    for index in changed:
        old, new = plain["boxes"][index], focused["boxes"][index]
        assert {**new, "color": old["color"]} == old
        assert (old["color"], new["color"]) == ("#ecdcc4", "#a8c8dd")
    assert FOCUS_COLOR == "#64b5f6"
    # An area with no room in the scene tints nothing; the scene itself is never changed.
    assert home_fields(built, registries, focus="cellar")["boxes"] == plain["boxes"]
    assert home_fields(built, registries) == plain
    assert home_fields(None, registries, focus="kitchen") == {
        "boxes": [], "rooms": [], "devices": [], "note": HOME_NO_PLAN,
    }


def test_project_matches_rotate_then_squash() -> None:
    assert (HOME_YAW, HOME_PITCH) == (39.0, 39.5)
    # cos 39 = 0.777146, sin 39 = 0.629320, sin 39.5 = 0.636078, cos 39.5 = 0.771625
    assert project(1.0, 0.0, 0.0, 10.0, 0.0, 0.0) == pytest.approx((7.77146, 4.00297), abs=1e-4)
    assert project(0.0, 0.0, 1.0, 10.0, 0.0, 0.0) == pytest.approx((-6.29320, 4.94326), abs=1e-4)
    assert project(0.0, 1.0, 0.0, 10.0, 0.0, 0.0) == pytest.approx((0.0, -7.71625), abs=1e-4)
    assert project(3.0, 0.0, 5.0, 10.0, 2.0, 5.0) == pytest.approx((7.77146, 4.00297), abs=1e-4)
    assert project(2.0, 0.0, 5.0, 10.0, 2.0, 5.0) == (0.0, 0.0)


@pytest.mark.parametrize(("width", "height"), [(800.0, 400.0), (300.0, 900.0), (1920.0, 960.0)])
def test_fit_keeps_every_corner_inside(width: float, height: float) -> None:
    boxes: list[dict[str, Any]] = home_fields(
        scene(room("a", A), room("b", B, (8.0, 0.0, 2.0, 9.0))), Registries()
    )["boxes"]
    ppm, cx, cz = fit(boxes, width, height)
    assert (cx, cz) == (pytest.approx(5.0), pytest.approx(4.5))
    spots = [
        project(b["x"] + i * b["sx"] / 2, b["y"] + j * b["sy"] / 2, b["z"] + k * b["sz"] / 2,
                ppm, cx, cz)
        for b in boxes for i in (-1, 1) for j in (-1, 1) for k in (-1, 1)
    ]
    across = max(abs(x) for x, _ in spots) / (width / 2)
    down = max(abs(y) for _, y in spots) / (height / 2)
    assert max(across, down) == pytest.approx(HOME_MARGIN)
    assert ppm > 0


def test_fit_of_nothing_is_no_scale() -> None:
    box = {"x": 1.0, "y": 0.0, "z": 2.0, "sx": 1.0, "sy": 1.0, "sz": 1.0}
    assert fit([], 800.0, 400.0) == (0.0, 0.0, 0.0)
    assert fit([box], 0.0, 400.0) == (0.0, 0.0, 0.0)
    assert fit([{**box, "sx": 0.0, "sy": 0.0, "sz": 0.0}], 800.0, 400.0) == (0.0, 1.0, 2.0)
