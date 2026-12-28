"""What the home view shows of the states: lamps, screens, room labels and device marks. Pure
functions, no Qt.

`home_state(fields, ...)` reads the `devices` and `rooms` of the home card (`present.home`
wrote them) and the store. Every device is an item of the Homescape plan that is linked to an
entity. The geometry comes from the plan, so between two states only colours, levels and flags
differ and the GUI keeps its 3D objects; marks and labels are the exception, see below, and
glows over `MAX_GLOWS`, of which the lit ones come first.

- A lamp (`LAMPS`, and `BUILT_IN` for any other item with a `light` entity but a screen) is a
  small shape at its place, grey while off. While on it has the light's
  own colour (`rgb_color`, else `WARM`) and lights the floor around it: one `HomeGlow` for
  each floor rectangle of its room that its reach touches, so no light passes a wall. The
  first linked `light` decides, else the first entity of a domain that is on or off
  (`_SWITCHED`); a sensor or a scene lights nothing.
- A screen (`SCREENS`) is dark while off and lit while its main entity is on or another
  linked player plays, with a cold light on the floor in front of it. A streaming box that
  idles behind a television that is off does not light it, and neither does its plug.
- A label is a room's area name with its temperature and humidity: the area's own sensor of
  each, else the mean over the items in the room that measure its air (`_AIR_KINDS`, so not a
  refrigerator), of each the first such sensor (a weather station's next one is a dew point).
  `lit` says that a lamp of the room is on.
- A mark is an icon on the floor at a device. The whole house shows the ones that say
  something (`notable`: an open door, motion, a device that runs), without touch. A focused
  room shows all of its devices, each by the entity whose more-info a tap opens
  (`present.taps`).

Labels go from the largest room to the smallest and one that would cover another is left out.
A mark that would cover a label or another mark moves to the nearest free place beside it and
is left where it was when there is none. Whether an entity is active is the rule of the
frontend's colours (`items.state_active`). Nothing here is logged.
"""

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from hapanel.engine.format import clean_text
from hapanel.engine.ha.plan import MAX_ITEM_ENTITIES, MAX_LINKED, MAX_RECTS
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.present.home import blend, metres, project
from hapanel.engine.present.items import MAX_PLAIN_NUMBER, entity_item, state_active
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations

WARM: Final = "#ffd29a"  # a lamp without a colour of its own (the fork, src/ha/derive.ts)
SCREEN_LIGHT: Final = "#7fa8ff"
MIN_LEVEL: Final = 0.12  # the dimmest lamp that is on (the fork, derive.ts lightLevel)
MAX_GLOWS: Final = 256  # the rest is left out (default, open to change)
MAX_LABEL: Final = 24  # characters
MARK_SIZE: Final = 22.0  # pixels, in the whole house
MARK_TOUCH: Final = 44.0  # pixels, in a focused room, where a mark takes a tap


@dataclass(frozen=True, slots=True)
class Lamp:
    """How a kind of lamp is drawn: a sphere or a box, its size and the height of its middle in
    metres, and how far it lights the floor. With `along` the plan's length is its width.
    Ceiling lamps hang at `CEILING`, not under the ceiling: the walls are cut low, so a lamp
    at its real height would stand over the room behind it."""

    round: bool
    sx: float
    sy: float
    sz: float
    y: float
    reach: float
    along: bool = False


CEILING: Final = 1.2
LAMPS: Final[Mapping[str, Lamp]] = {
    "pendant": Lamp(True, 0.4, 0.4, 0.4, CEILING, 2.6),
    "ceilingLight": Lamp(True, 0.5, 0.12, 0.5, CEILING, 3.2),
    "downlight": Lamp(True, 0.24, 0.08, 0.24, CEILING, 1.5),
    "ceilingStrip": Lamp(True, 0.5, 0.08, 0.5, CEILING, 3.5),
    "utilityLight": Lamp(False, 1.2, 0.1, 0.3, CEILING, 3.2, True),
    "trackLight": Lamp(False, 1.2, 0.1, 0.12, CEILING, 2.4, True),
    "stringLights": Lamp(False, 3.0, 0.08, 0.08, CEILING, 2.4, True),
    "floorLamp": Lamp(True, 0.4, 0.4, 0.4, 1.3, 2.2),
    "tableLamp": Lamp(True, 0.3, 0.3, 0.3, 0.5, 1.6),
    "deskLamp": Lamp(True, 0.25, 0.25, 0.25, 0.5, 1.4),
    "wallLight": Lamp(True, 0.3, 0.3, 0.3, 1.3, 1.8),
    "mirrorLight": Lamp(False, 0.8, 0.12, 0.12, 1.3, 1.6),
    "ledStrip": Lamp(False, 2.0, 0.08, 0.08, 1.2, 1.8, True),
    "gardenLight": Lamp(True, 0.2, 0.6, 0.2, 0.3, 2.0),
    "streetLamp": Lamp(True, 0.4, 0.4, 0.4, 1.8, 3.5),
    "christmasTree": Lamp(True, 0.9, 1.5, 0.9, 0.75, 1.8),
    "fireplace": Lamp(False, 1.0, 0.5, 0.2, 0.4, 1.8),
}
# The lamp of any other item with a `light` entity: a ceiling fan's, a garage door opener's.
BUILT_IN: Final = Lamp(True, 0.25, 0.25, 0.25, CEILING, 2.4)


@dataclass(frozen=True, slots=True)
class Screen:
    w: float  # of the picture, metres
    h: float
    y: float  # its middle, on a stand
    wall_y: float  # its middle, on a wall


# The fork, src/scene/kit/devices.tsx (Tv and Monitor).
SCREENS: Final[Mapping[str, Screen]] = {
    "tv": Screen(1.34, 0.74, 0.56, 1.3), "monitor": Screen(0.6, 0.36, 0.36, 0.36),
}
_SCREEN_REACH = 1.8
_SCREEN_AHEAD = 0.8  # how far in front of a screen its light falls
_SWITCHED = ("switch", "input_boolean", "group", "fan", "climate")
_SCREEN_DOMAINS = ("media_player", "remote", "switch")
_PLAYS = frozenset({"on", "playing", "paused", "buffering"})  # a player that idles is silent
_READINGS = (("temperature", "\u00b0"), ("humidity", "%"))
_AIR_KINDS = frozenset({
    "acUnit", "airPurifier", "airQuality", "dehumidifier", "humidifier", "tempSensor",
    "thermostat", "weatherStation",
})
# A binary sensor of another class (connectivity, plug, power) is on all day.
_EVENT_CLASSES = frozenset({
    "carbon_monoxide", "door", "garage_door", "gas", "heat", "moisture", "motion", "moving",
    "occupancy", "opening", "presence", "problem", "safety", "smoke", "sound", "tamper",
    "vibration", "window",
})
_DOOR_COVERS = frozenset({"door", "garage", "gate", "window"})  # an open shade says nothing
_RUNNING = frozenset({
    "alarm_control_panel", "fan", "humidifier", "input_boolean", "lawn_mower", "lock", "siren",
    "switch", "vacuum",
})


@dataclass(frozen=True, slots=True)
class HomeLamp:
    round: bool  # a sphere stretched to the size, else a box
    x: float  # the centre, metres
    y: float
    z: float
    sx: float
    sy: float
    sz: float
    yaw: float  # degrees
    color: str  # of the bulb: the light's colour halfway to white
    level: float  # 0 is off


@dataclass(frozen=True, slots=True)
class HomeGlow:
    """The part of a round light on the floor that falls on one rectangle: the rectangle, and
    where it lies in the square around the light (0 to 1 from its left and its front edge)."""

    x: float  # the centre, metres
    z: float
    w: float
    d: float
    u: float
    v: float
    su: float
    sv: float
    color: str
    level: float


@dataclass(frozen=True, slots=True)
class HomeScreen:
    x: float
    y: float
    z: float
    w: float
    h: float
    yaw: float
    on: bool


@dataclass(frozen=True, slots=True)
class HomeMark:
    x: float  # the centre, pixels right of and below the card's centre
    y: float
    size: float
    glyph: str
    color: str
    active: bool
    index: int  # what the GUI reports for a tap (see present.taps); -1 takes no touch
    key: str


@dataclass(frozen=True, slots=True)
class HomeLabel:
    x: float  # as in `HomeMark`
    y: float
    name: str
    detail: str
    lit: bool


@dataclass(frozen=True, slots=True)
class HomeState:
    lamps: tuple[HomeLamp, ...] = ()
    glows: tuple[HomeGlow, ...] = ()
    screens: tuple[HomeScreen, ...] = ()
    marks: tuple[HomeMark, ...] = ()
    labels: tuple[HomeLabel, ...] = ()


@dataclass(frozen=True, slots=True)
class Camera:
    """What `home.fit` found for the card, and the card's size in pixels."""

    scale: float
    x: float
    z: float
    width: float
    height: float

    def spot(self, x: float, z: float) -> tuple[float, float]:
        """Where a point of the floor lands on the card."""
        return project(x, 0.0, z, self.scale, self.x, self.z)


@dataclass(slots=True)
class _Taken:
    """The rectangles that labels and marks cover, as (left, top, right, bottom)."""

    camera: Camera
    boxes: list[tuple[float, float, float, float]] = field(default_factory=list)

    def free(self, x: float, y: float, w: float, h: float) -> bool:
        left, top, right, bottom = x - w / 2, y - h / 2, x + w / 2, y + h / 2
        return (
            -self.camera.width / 2 <= left and right <= self.camera.width / 2
            and -self.camera.height / 2 <= top and bottom <= self.camera.height / 2
            and all(
                right <= x0 or left >= x1 or bottom <= y0 or top >= y1
                for x0, y0, x1, y1 in self.boxes
            )
        )

    def take(self, x: float, y: float, w: float, h: float) -> None:
        self.boxes.append((x - w / 2, y - h / 2, x + w / 2, y + h / 2))


def device_entity(entry: Mapping[str, Any], store: EntityStore) -> str | None:
    """The entity a tap on this device opens: the first linked one Home Assistant has."""
    entities = entry.get("entities")
    return next((
        e for e in (entities if isinstance(entities, list | tuple) else ())
        if isinstance(e, str) and store.get(e) is not None
    ), None)


def _device(entry: Mapping[str, Any]) -> dict[str, Any] | None:
    """One device of the card; None for one that lacks a place, a room or an entity."""
    found = metres(entry, ("x", "y", "z", "rot"))
    kind, room, entities = entry.get("kind"), entry.get("room"), entry.get("entities")
    if (
        found is None or not isinstance(kind, str) or not isinstance(room, str)
        or not isinstance(entities, list | tuple) or not entities
        or not all(isinstance(e, str) for e in entities)
    ):
        return None
    return {
        **found, **(metres(entry, ("len",)) or {}), "kind": kind, "room": room,
        "wall": entry.get("wall") is True, "entities": tuple(entities[:MAX_ITEM_ENTITIES]),
    }


def _active(state: EntityState | None) -> bool:
    return state is not None and state_active(state)


def notable(state: EntityState | None) -> bool:
    """Whether the state is worth a mark in the whole house: something is open, detected or
    running."""
    if state is None or not state_active(state):
        return False
    domain, device_class = state.entity_id.partition(".")[0], state.attributes.get("device_class")
    if domain == "binary_sensor":
        return device_class in _EVENT_CLASSES
    if domain == "cover":
        return device_class in _DOOR_COVERS
    if domain == "media_player":
        return state.state in _PLAYS
    return domain in _RUNNING


def light_of(state: EntityState | None) -> tuple[str, float]:
    """The colour and the level (0 is off) of what a lamp is linked to."""
    if state is None or not state_active(state):
        return WARM, 0.0
    rgb, brightness = state.attributes.get("rgb_color"), state.attributes.get("brightness")
    color = WARM
    if isinstance(rgb, list | tuple) and len(rgb) == 3 and all(
        isinstance(c, int | float) and 0 <= c <= 255 for c in rgb
    ):
        color = "#" + "".join(f"{round(c):02x}" for c in rgb)
    level = 1.0
    if isinstance(brightness, int | float) and 0 <= brightness <= 255:
        level = max(MIN_LEVEL, brightness / 255)
    return color, level


def _glows(
    rects: Sequence[Mapping[str, Any]], x: float, z: float, reach: float, color: str,
    level: float,
) -> Iterator[HomeGlow]:
    for r in rects:
        x0, x1 = max(r["x"], x - reach), min(r["x"] + r["w"], x + reach)
        z0, z1 = max(r["z"], z - reach), min(r["z"] + r["d"], z + reach)
        if x1 > x0 and z1 > z0:
            yield HomeGlow(
                (x0 + x1) / 2, (z0 + z1) / 2, x1 - x0, z1 - z0,
                (x0 - x + reach) / (2 * reach), (z + reach - z1) / (2 * reach),
                (x1 - x0) / (2 * reach), (z1 - z0) / (2 * reach), color, level,
            )


def _reading(
    kind: str, unit: str, own: Sequence[str], items: Sequence[Sequence[str]],
    store: EntityStore,
) -> str:
    """The room's reading of one kind. `items` has the entities of each item that measures the
    air, and of each only the first sensor of the kind counts."""
    found = [
        [s for e in entities if (s := store.get(e)) is not None
         and s.attributes.get("device_class") == kind][:1]
        for entities in (own, *items)
    ]
    values: list[float] = []
    for state in found[0] or [state for first in found[1:] for state in first]:
        try:
            value = float(state.state)
        except ValueError:
            continue
        if abs(value) < MAX_PLAIN_NUMBER:  # not for nan either
            values.append(value)
    return f"{round(sum(values) / len(values))}{unit}" if values else ""


def _free_place(taken: _Taken, x: float, y: float, size: float) -> tuple[float, float]:
    """The nearest place for a mark of this size that covers nothing, up to two sizes away;
    its own place when there is none."""
    for ring in (0.0, 0.55, 1.1, 1.6, 2.1):
        for step in range(8 if ring else 1):
            angle = math.pi / 2 + step * math.pi / 4  # below its place first
            px, py = x + ring * size * math.cos(angle), y + ring * size * math.sin(angle)
            if taken.free(px, py, size, size):
                return px, py
    return x, y


def _labels(
    rooms: Mapping[str, Sequence[Mapping[str, Any]]],
    devices: Mapping[str, Sequence[Mapping[str, Any]]],
    lit: frozenset[str], store: EntityStore, taken: _Taken,
) -> Iterator[HomeLabel]:
    named = [(max(rects, key=lambda r: r["w"] * r["d"]), room) for room, rects in rooms.items()]
    for big, room in sorted(named, key=lambda pair: -pair[0]["w"] * pair[0]["d"]):
        first = rooms[room][0]
        name = clean_text(str(first.get("name") or ""), MAX_LABEL)
        if not name:
            continue
        own = first.get("climate") or ()
        items = [
            [e for e in entry["entities"] if e.startswith("sensor.")]
            for entry in devices.get(room, ()) if entry["kind"] in _AIR_KINDS
        ]
        detail = "  ".join(filter(None, (
            _reading(kind, unit, own, items, store) for kind, unit in _READINGS
        )))
        x, y = taken.camera.spot(big["x"] + big["w"] / 2, big["z"] + big["d"] / 2)
        # The width is a guess at 13 pixel letters; the GUI centres the text on the place.
        size = max(7.4 * len(name) + (14 if room in lit else 0), 7 * len(detail)) + 6
        height = 34.0 if detail else 18.0
        if taken.free(x, y, size, height):
            taken.take(x, y, size, height)
            yield HomeLabel(x, y, name, detail, room in lit)


def home_state(
    fields: Mapping[str, Any], camera: Camera, store: EntityStore, registries: Registries,
    tokens: ThemeTokens, translations: Translations | None,
    codepoints: Mapping[str, int] | None, taps: Mapping[int, Any],
) -> HomeState:
    """The states of the home card's devices. `taps` is `item_taps(node, store)`, which gives
    each device after the room rectangles."""
    if camera.scale <= 0:
        return HomeState()
    rooms: dict[str, list[Mapping[str, Any]]] = {}
    for raw in (fields.get("rooms") or ())[:MAX_RECTS]:
        spot = metres(raw, ("x", "z", "w", "d"))
        if spot is not None:
            rooms.setdefault(str(raw.get("id")), []).append({**raw, **spot})
    focus = fields.get("focus") or None
    near = {room for room, rects in rooms.items() if focus and rects[0].get("area") == focus}
    by_room: dict[str, list[Mapping[str, Any]]] = {}
    lamps: list[HomeLamp] = []
    glows: list[HomeGlow] = []
    screens: list[HomeScreen] = []
    marked: list[tuple[int, Mapping[str, Any], str]] = []
    lit: set[str] = set()
    for index, raw in enumerate((fields.get("devices") or ())[:MAX_LINKED]):
        entry = _device(raw)
        if entry is None:
            continue
        kind, room, ids = entry["kind"], entry["room"], entry["entities"]
        x, y, z, rot = entry["x"], entry["y"], entry["z"], entry["rot"]
        states = [store.get(e) for e in ids]
        rects = rooms.get(room, ())
        by_room.setdefault(room, []).append(entry)
        yaw = math.degrees(rot)
        lamp, screen = LAMPS.get(kind), SCREENS.get(kind)
        main = next((i for i, e in enumerate(ids) if e.startswith("light.")), None)
        if lamp is None and screen is None and main is not None:
            lamp = BUILT_IN
        if lamp is not None:
            if main is None:
                main = next(
                    (i for i, e in enumerate(ids) if e.partition(".")[0] in _SWITCHED), None
                )
            color, level = light_of(states[main] if main is not None else None)
            if level:
                lit.add(room)
            width = entry.get("len") if lamp.along else None
            lamps.append(HomeLamp(
                lamp.round, x, lamp.y + y, z, width or lamp.sx, lamp.sy, lamp.sz, yaw,
                blend(color, "#ffffff"), level,
            ))
            glows.extend(_glows(rects, x, z, lamp.reach, color, level))
        elif screen is not None:
            on = any(
                state is not None and state_active(state)
                and (nth == 0 or (e.startswith("media_player.") and state.state in _PLAYS))
                for nth, (e, state) in enumerate(zip(ids, states, strict=True))
                if e.partition(".")[0] in _SCREEN_DOMAINS
            )
            height = screen.wall_y if entry.get("wall") else screen.y
            screens.append(HomeScreen(x, height + y, z, screen.w, screen.h, yaw, on))
            glows.extend(_glows(
                rects, x + _SCREEN_AHEAD * math.sin(rot), z + _SCREEN_AHEAD * math.cos(rot),
                _SCREEN_REACH, SCREEN_LIGHT, 0.5 if on else 0.0,
            ))
        shown = next(
            (e for e, state in zip(ids, states, strict=True) if notable(state)), None
        )
        if room in near:
            marked.append((index, entry, device_entity(entry, store) or ids[0]))
        elif shown is not None and kind not in LAMPS:
            marked.append((index, entry, shown))
    if len(glows) > MAX_GLOWS:
        glows.sort(key=lambda glow: glow.level == 0)  # the lit ones first
    taken = _Taken(camera)
    labels = tuple(_labels(rooms, by_room, frozenset(lit), store, taken))
    marks: list[HomeMark] = []
    seen: set[tuple[str, str]] = set()
    for index, place, entity_id in marked:
        if (place["room"], entity_id) in seen:  # several windows on one sensor
            continue
        seen.add((place["room"], entity_id))
        inside = place["room"] in near
        size = MARK_TOUCH if inside else MARK_SIZE
        px, py = camera.spot(place["x"], place["z"])
        if abs(px) > (camera.width - size) / 2 or abs(py) > (camera.height - size) / 2:
            continue
        px, py = _free_place(taken, px, py, size)
        taken.take(px, py, size, size)
        item = entity_item(entity_id, store, registries, tokens, translations, codepoints)
        active = _active(store.get(entity_id))
        tap = taps.get(MAX_RECTS + index)
        marks.append(HomeMark(
            px, py, size, item.icon_glyph,
            tokens.primary_color if active else tokens.secondary_text, active,
            MAX_RECTS + index if inside and tap is not None and tap.spec is not None else -1,
            tap.key if tap is not None else "",
        ))
    return HomeState(tuple(lamps), tuple(glows[:MAX_GLOWS]), tuple(screens), tuple(marks), labels)
