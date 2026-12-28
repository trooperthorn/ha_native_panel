"""The Homescape plan of the house: a bounded parser and its read-only fetcher. No Qt.

Homescape keeps its plan in Home Assistant's per-user frontend storage under the key
`homescape-plan` (the fork, src/ha/planSync.ts:40, :70-82). An administrator can share it with
every user: a copy in the same format is then in the frontend's system storage under
`homescape-shared-plan` (the fork, src/ha/sharedPlan.ts). `parse_plan(value)` turns that value
into a frozen `Plan` of levels, rooms as rectangles in metres and doors, or None. It never
raises. It refuses the whole plan, with one fixed log word, for an envelope version other than
1, a `schema` newer than `PLAN_SCHEMA` (a missing one counts as 5, planSync.ts:53), a home
without a layout, a layout version other than 1, a count over a bound, a number that is not
finite or lies beyond `MAX_METRES` (the far edge of a rectangle too), and a rectangle without
a size. Of a room it keeps the id, the area id when it has the shape of one, the type, the
floor, the rectangles and the open walls; of the items the doors and garage doors, as a place, a
direction and half a width, and every item that is linked to an entity (`PlanItem`): its kind,
place, direction, length and entity ids, so the home view can show their states. An item that
cannot be read is left out, and so are the linked ones after the first `MAX_LINKED`: neither
takes the house away. Only a door with a bad number still refuses the plan, linked or not,
because the walls need it.
Names and every other key are never stored and nothing of the plan is logged, entity ids included.

`needs_home(model)` says whether the imported dashboard links to the home view or to a room,
which opens the home view at that room; only then does
`PlanFetcher` send `frontend/get_user_data`, on each connection and every `PLAN_SECONDS`, or
`PLAN_RETRY_SECONDS` after a read that failed or found no plan that can be read, so a plan that is
shared for the first time shows soon. When the panel's user has no plan of their own it sends
`frontend/get_system_data` for the shared one. The plan is only ever read: no command here writes
user or system data.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from time import monotonic as monotonic_time
from typing import Any, Protocol

from hapanel.engine.ha.conn import CommandError, ConnectionClosed, HAConnection, HAConnectionError
from hapanel.engine.ha.digest import is_entity_id
from hapanel.engine.ha.history import _wait_any
from hapanel.engine.importer.model import Dashboard, home_path
from hapanel.engine.importer.room import _AREA_ID, room_link

log = logging.getLogger(__name__)

PLAN_COMMAND = "frontend/get_user_data"
PLAN_KEY = "homescape-plan"
SHARED_COMMAND = "frontend/get_system_data"
SHARED_KEY = "homescape-shared-plan"
PLAN_SECONDS = 900.0  # between two reads (default, open to change)
PLAN_RETRY_SECONDS = 60.0  # after a read that failed or found none (default, open to change)
PLAN_TIMEOUT_SECONDS = 60.0  # per read, the shared plan included (default, open to change)
PLAN_SCHEMA = 8  # the newest plan format read (the fork, src/model/layoutStore.ts:54)
MAX_LEVELS = 8  # (default, open to change)
MAX_ROOMS = 128  # per level (default, open to change)
MAX_PARTS = 16  # extra rectangles of one room (default, open to change)
MAX_RECTS = 256  # per level (default, open to change)
MAX_DOORS = 256  # per level (default, open to change)
MAX_ITEMS_SCANNED = 4000  # per level (default, open to change)
MAX_LINKED = 256  # items with an entity, per level (default, open to change)
MAX_ITEM_ENTITIES = 8  # entities of one item (default, open to change)
MAX_METRES = 500.0  # the largest coordinate and size (default, open to change)
MAX_ID_LENGTH = 64
MAX_LOGGED_CODES = 16
ROOM_KINDS = ("room", "garage", "balcony", "terrace", "garden")  # the fork, types.ts:18
FLOORS = (
    "wood", "tile", "carpet", "concrete", "grass", "deck", "paving", "road", "sidewalk",
    "crosswalk", "parking", "gravel", "water",
)
_CODE = re.compile(r"[a-z0-9_]{1,64}")
_KIND = re.compile(r"[A-Za-z0-9]{1,32}")
_LOGGED: set[str] = set()


def _log_once(kind: str) -> None:
    if kind not in _LOGGED:
        _LOGGED.add(kind)
        log.warning("plan: %s", kind)


@dataclass(frozen=True, slots=True)
class PlanRect:
    x: float  # the corner with the smallest x and z
    z: float
    w: float  # along x
    d: float  # along z


@dataclass(frozen=True, slots=True)
class PlanRoom:
    id: str
    area_id: str | None
    kind: str  # one of ROOM_KINDS
    floor: str  # one of FLOORS
    rects: tuple[PlanRect, ...]  # the main rectangle first
    open: tuple[str, ...]  # walls left out: a neighbour's room id or a side


@dataclass(frozen=True, slots=True)
class PlanDoor:
    x: float
    z: float
    rot: float  # radians around y; the door faces (sin rot, cos rot)
    half_width: float


@dataclass(frozen=True, slots=True)
class PlanItem:
    kind: str  # the fork's ItemKind, as written
    x: float
    y: float  # lifted this far from its own height (the fork's Item.y)
    z: float
    rot: float  # as for a door
    length: float | None  # the fork's Item.len
    wall: bool  # variant "wall": a TV on the wall, not on a stand
    entities: tuple[str, ...]  # the main one first; at least one


@dataclass(frozen=True, slots=True)
class PlanLevel:
    elevation: int
    rooms: tuple[PlanRoom, ...]
    doors: tuple[PlanDoor, ...]
    items: tuple[PlanItem, ...] = ()


@dataclass(frozen=True, slots=True)
class Plan:
    levels: tuple[PlanLevel, ...]


class _Refused(Exception):
    """The plan is not read; the argument is the fixed word that is logged."""


def _number(value: object) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not -MAX_METRES <= value <= MAX_METRES  # false for a NaN too
    ):
        raise _Refused("number refused")
    return float(value)


def _maps(value: object, bound: int, word: str) -> list[Mapping[str, Any]]:
    """The list as maps; refused when it is no list of maps or longer than the bound."""
    if not isinstance(value, list) or len(value) > bound:
        raise _Refused(word)
    if not all(isinstance(entry, Mapping) for entry in value):
        raise _Refused(word)
    return value


def _rect(raw: Mapping[str, Any]) -> PlanRect:
    rect = PlanRect(*(_number(raw.get(key)) for key in ("x", "z", "w", "d")))
    if rect.w <= 0 or rect.d <= 0:
        raise _Refused("rectangle without a size")
    if rect.x + rect.w > MAX_METRES or rect.z + rect.d > MAX_METRES:
        raise _Refused("number refused")  # the far edge is a coordinate too
    return rect


def _room(raw: Mapping[str, Any]) -> PlanRoom:
    room_id, area_id, kind, floor = (raw.get(key) for key in ("id", "areaId", "type", "floor"))
    if not isinstance(room_id, str) or not 0 < len(room_id) <= MAX_ID_LENGTH:
        raise _Refused("room id refused")
    parts = raw.get("parts")
    is_open = raw.get("open")
    if not isinstance(is_open, list):
        is_open = []
    if len(is_open) > MAX_ROOMS:
        raise _Refused("too many open walls")
    return PlanRoom(
        room_id,
        area_id if isinstance(area_id, str) and _AREA_ID.fullmatch(area_id) else None,
        kind if isinstance(kind, str) and kind in ROOM_KINDS else "room",
        floor if isinstance(floor, str) and floor in FLOORS else "concrete",
        (_rect(raw), *(_rect(p) for p in _maps(parts or [], MAX_PARTS, "too many parts"))),
        tuple(e for e in is_open if isinstance(e, str) and len(e) <= MAX_ID_LENGTH),
    )


def _door(raw: Mapping[str, Any]) -> PlanDoor | None:
    """The door or garage door of an item, with the fork's widths (geometry.ts:420-492,
    catalog.ts:1206-1232); None for every other item, whatever it holds."""
    kind, variant, length = raw.get("kind"), raw.get("variant"), raw.get("len")
    if kind != "door" and kind != "garageDoor":
        return None
    width = None if length is None else _number(length)
    if kind == "garageDoor":
        width = 2.4 if width is None else width
    elif variant == "sliding":
        width = 1.8 if width is None else width
    elif variant == "opening":
        width = 1.2 if width is None else width
    else:
        width = 1.0 if width is None else min(max(width, 0.6), 1.2)
    return PlanDoor(
        _number(raw.get("x")), _number(raw.get("z")), _number(raw.get("rot")), width / 2
    )


def _item(raw: Mapping[str, Any]) -> PlanItem | None:
    """An item that is linked to an entity; None for any other and for one that cannot be
    read."""
    kind, extras, length = raw.get("kind"), raw.get("extras"), raw.get("len")
    entities: list[str] = []
    for entity_id in (raw.get("entityId"), *(extras if isinstance(extras, list) else ())):
        if len(entities) == MAX_ITEM_ENTITIES:
            break
        if isinstance(entity_id, str) and is_entity_id(entity_id) and entity_id not in entities:
            entities.append(entity_id)
    if not entities or not isinstance(kind, str) or not _KIND.fullmatch(kind):
        return None
    try:
        return PlanItem(
            kind, _number(raw.get("x")), _number(raw.get("y") or 0), _number(raw.get("z")),
            _number(raw.get("rot") or 0), None if length is None else _number(length),
            raw.get("variant") == "wall", tuple(entities),
        )
    except _Refused:
        return None


def _level(raw: Mapping[str, Any]) -> PlanLevel:
    elevation = raw.get("elevation", 0)
    if isinstance(elevation, bool) or not isinstance(elevation, int):
        raise _Refused("elevation refused")
    rooms = tuple(_room(r) for r in _maps(raw.get("rooms"), MAX_ROOMS, "too many rooms"))
    if sum(len(room.rects) for room in rooms) > MAX_RECTS:
        raise _Refused("too many rectangles")
    items = raw.get("items")
    if not isinstance(items, list) or len(items) > MAX_ITEMS_SCANNED:
        raise _Refused("too many items")
    doors = tuple(
        door for item in items if isinstance(item, Mapping)
        if (door := _door(item)) is not None
    )
    if len(doors) > MAX_DOORS:
        raise _Refused("too many doors")
    linked = tuple(
        found for item in items if isinstance(item, Mapping)
        if (found := _item(item)) is not None
    )
    if len(linked) > MAX_LINKED:
        _log_once("too many linked items; the rest is not shown")
    return PlanLevel(elevation, rooms, doors, linked[:MAX_LINKED])


def _plan(value: Mapping[str, Any]) -> Plan:
    version, schema, homes = value.get("v"), value.get("schema", 5), value.get("homes")
    if isinstance(version, bool) or version != 1:
        raise _Refused("envelope version not read")
    if isinstance(schema, bool) or not isinstance(schema, int) or schema > PLAN_SCHEMA:
        raise _Refused("schema newer than this panel reads")
    if not isinstance(homes, list) or not homes:
        raise _Refused("no home")
    home = next(
        (h for h in homes if isinstance(h, Mapping) and h.get("id") == value.get("homeId")),
        homes[0],
    )
    layout = home.get("layout") if isinstance(home, Mapping) else None
    if not isinstance(layout, Mapping):
        raise _Refused("home without a layout")
    if isinstance(layout.get("version"), bool) or layout.get("version") != 1:
        raise _Refused("layout version not read")
    return Plan(tuple(
        _level(raw) for raw in _maps(layout.get("levels"), MAX_LEVELS, "too many levels")
    ))


def parse_plan(value: object) -> Plan | None:
    """The plan in the stored value of `homescape-plan`, or None. A null value, no plan saved,
    is None without a word; any other refusal logs its fixed word once. Never raises."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        _log_once("value is not a map")
        return None
    try:
        return _plan(value)
    except _Refused as refused:
        _log_once(str(refused))
        return None


def needs_home(model: Dashboard) -> bool:
    """True when a live node keeps a navigate to the home view (`model.home_path`) or to a
    room (`room.room_link`), which opens the home view at that room."""
    views = frozenset(view.path for view in model.views)
    return any(
        entry.spec.kind == "navigate" and (
            bool(room_link(entry.spec.navigation_path or ""))
            or home_path(entry.spec.navigation_path or "", views)
        )
        for node in model.live_nodes()
        for entry in node.actions
    )


class PlanSink(Protocol):
    """Receives the plan, or None when there is none, whenever it changes."""

    def on_plan(self, plan: Plan | None) -> None: ...


class FakePlan:
    """Answers the plan fetch from a scenario's `plan.json` (fake mode, no network). `data` is
    the stored value of `homescape-plan`; `fetch()` reads it through `parse_plan`."""

    def __init__(self, data: object, sink: PlanSink) -> None:
        self._data = data
        self._sink = sink

    def fetch(self) -> None:
        self._sink.on_plan(parse_plan(self._data))


class PlanFetcher:
    """Reads the Homescape plan over the live connection: the user's own with
    `frontend/get_user_data`, or, when that is null, the shared one with
    `frontend/get_system_data`. A plan of the user's own that is refused is not replaced.

    While enabled, each connection reads the plan, again every `PLAN_SECONDS`, or
    `PLAN_RETRY_SECONDS` after a read that failed or found no plan, and whenever `set_enabled`
    turns true. Each read runs under its own timeout. Two null values are no plan, logged as a
    fixed line once; a Home Assistant without the shared storage has nothing shared. Any other
    CommandError keeps the last plan and logs its code once per code; a timeout or a malformed
    result keeps it too and logs a fixed word once. Neither ends the session; only the socket
    closing does. The sink is told the first answer and then only a changed one. Nothing of the
    plan is logged.
    """

    def __init__(
        self,
        sink: PlanSink,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        timeout_factory: Callable[
            [float], AbstractAsyncContextManager[object]
        ] = asyncio.timeout,
        monotonic: Callable[[], float] = monotonic_time,
    ) -> None:
        self._sink = sink
        self._sleep = sleep
        self._timeout_factory = timeout_factory
        self._monotonic = monotonic
        self._enabled = False
        self._told = False
        self._published: Plan | None = None
        self._good: float | None = None  # monotonic time of the last good answer
        self._codes: set[str] = set()
        self._wake = asyncio.Event()
        self._connected = False

    def data_age(self) -> float | None:
        """Seconds since the last good answer; not moved by a change of the wall clock."""
        return None if self._good is None else self._monotonic() - self._good

    def set_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self._enabled:
            return
        self._enabled = enabled
        if self._connected:
            self._wake.set()

    async def on_connected(self, conn: HAConnection) -> None:
        """Supervisor-side task: fetch, wait for the next time, until the socket closes."""
        self._connected = True
        try:
            while True:
                self._wake.clear()
                delay = None
                if self._enabled:
                    try:
                        good = await self._fetch(conn)
                    except ConnectionClosed:
                        return
                    found = good and self._published is not None
                    delay = PLAN_SECONDS if found else PLAN_RETRY_SECONDS
                if not await _wait_any(conn, self._sleep, self._wake, delay):
                    return
        finally:
            self._connected = False

    async def _fetch(self, conn: HAConnection) -> bool:
        """Read the plan once; True for a good answer, with a plan or without."""
        try:
            async with self._timeout_factory(PLAN_TIMEOUT_SECONDS):
                value = await self._value(conn, PLAN_COMMAND, PLAN_KEY)
                if value is None:
                    value = await self._shared(conn)
        except TimeoutError:
            _log_once("request timed out")
            return False
        except CommandError as exc:
            self._log_code(exc.code)
            return False
        except ConnectionClosed:
            raise
        except HAConnectionError:
            _log_once("request failed")
            return False
        except _Refused as refused:
            _log_once(str(refused))
            return False
        if value is None:
            _log_once("none saved for this user and none shared")
        plan = parse_plan(value)
        self._good = self._monotonic()
        if self._told and plan == self._published:
            return True
        self._told, self._published = True, plan
        try:
            self._sink.on_plan(plan)
        except Exception as exc:  # must not end the hand-off with every other session
            log.error("plan sink raised %s", type(exc).__name__)
        return True

    async def _value(self, conn: HAConnection, command: str, key: str) -> object:
        """The stored value of a key, None for none; `_Refused` for a malformed result."""
        result = await conn.send_command(command, key=key)
        if not isinstance(result, Mapping) or "value" not in result:
            raise _Refused("result malformed")
        return result["value"]

    async def _shared(self, conn: HAConnection) -> object:
        try:
            return await self._value(conn, SHARED_COMMAND, SHARED_KEY)
        except CommandError as exc:
            if exc.code != "unknown_command":  # a Home Assistant without system data
                raise
            return None

    def _log_code(self, code: str) -> None:
        text = code if _CODE.fullmatch(code) else "unknown"
        if text not in self._codes and len(self._codes) < MAX_LOGGED_CODES:
            self._codes.add(text)
            log.warning("plan: request refused: %s", text)
