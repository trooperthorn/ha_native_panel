"""Room links and what the room pop-up shows.

A room link is a navigate action whose `navigation_path` is an absolute path, whose last path
segment contains "homescape" and which carries `room=<area_id>` in its query string or in its
hash, for example `/homescape?room=kitchen`. In a browser it opens Homescape at the room linked
to that area. The panel has no browser engine: it opens the home view focused on the room
(`runtime._show_home`), or, in the home view and when the plan has no such room, a pop-up with
the area's entities (`runtime._show_room`). The same path without `room=`, for example
`/homescape`, is the home link (`home_link`): it opens the house itself
(`runtime._show_home`).

`room_link(path)` reads the area id. `room_entities(area_id, registries)` is what the pop-up
shows and what the panel subscribes to for it: the area's temperature and humidity sensors (the
area registry's `temperature_entity_id` and `humidity_entity_id`), then its lights, switches,
fans, covers, climate, media players, locks and binary sensors, in that order and by entity id
inside a domain. An entity's area is its own, else its device's. A hidden or disabled entity and
one with an entity category is left out. The list stops at `ROOM_MAX_ENTITIES`; `cut` counts the
rest. `area_rooms(area_ids, registries)` is the same for several areas from one pass over the
entity registry. `room_config` is the Lovelace config of the pop-up: a heading with the floor's
name, a heading with the `note` when there is one (why a room link opened this pop-up and not
the home view), a tile for each entity, a binary sensor's only while it is `on`, and one line
when there is nothing: no other tile and no binary sensor that is `on`.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any
from urllib.parse import SplitResult, parse_qs, urlsplit

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.session import validate_entity_ids

ROOM_MAX_ENTITIES = 24  # default, open to change
ROOM_DOMAINS = (
    "light", "switch", "fan", "cover", "climate", "media_player", "lock", "binary_sensor",
)
ROOM_EMPTY = "Nothing to show for this room"
_AREA_ID = re.compile(r"[a-z0-9_]{1,255}")  # a Home Assistant slug


@dataclass(frozen=True)
class Room:
    climate: tuple[str, ...]  # the area's temperature and humidity sensors
    entities: tuple[str, ...]
    cut: int = 0  # how many more entities the area has than the bound lets through


def _homescape(path: str) -> SplitResult | None:
    """The parts of an absolute path whose last segment contains "homescape", else None. A path
    with a space or a control character is none: urlsplit drops some of them and can then
    raise."""
    if not path.startswith("/") or path.startswith("//") or any(c <= " " for c in path):
        return None
    parts = urlsplit(path)
    return parts if "homescape" in parts.path.rstrip("/").rpartition("/")[2] else None


def room_link(path: str) -> str | None:
    """The area id a room link names, "" when it has not the shape of an area id, and None for
    a path that is not a room link."""
    parts = _homescape(path)
    if parts is None:
        return None
    rooms = parse_qs(parts.query, keep_blank_values=True).get("room") or parse_qs(
        parts.fragment, keep_blank_values=True
    ).get("room")
    if rooms is None:
        return None
    return rooms[0] if len(rooms) == 1 and _AREA_ID.fullmatch(rooms[0]) else ""


def home_link(path: str) -> bool:
    """True for a Homescape path that names no room: the link to the house itself."""
    return _homescape(path) is not None and room_link(path) is None


def valid_ids(raw: str | None) -> list[str]:
    try:
        return validate_entity_ids([raw] if raw else [])
    except ValueError:
        return []


def area_rooms(area_ids: Iterable[str], registries: Registries) -> dict[str, Room]:
    """What the pop-up of each of these areas shows, from one pass over the entity registry; an
    unknown area has nothing."""
    rooms = {area_id: Room((), ()) for area_id in area_ids}
    found: dict[str, list[tuple[int, str]]] = {
        area_id: [] for area_id in rooms if registries.area(area_id) is not None
    }
    if not found:
        return rooms
    for entry in registries.entities.values():
        # The cheap tests first: validating every entry was most of the time.
        if not entry.shown or entry.entity_id.lower().partition(".")[0] not in ROOM_DOMAINS:
            continue
        own = registries.entity_area(entry.entity_id)
        if own is None or own not in found:
            continue
        for entity_id in valid_ids(entry.entity_id):
            if (domain := entity_id.partition(".")[0]) in ROOM_DOMAINS:
                found[own].append((ROOM_DOMAINS.index(domain), entity_id))
    for area_id, pairs in found.items():
        area = registries.areas[area_id]
        entities = tuple(entity_id for _, entity_id in sorted(pairs))
        rooms[area_id] = Room(
            (*valid_ids(area.temperature_entity_id), *valid_ids(area.humidity_entity_id)),
            entities[:ROOM_MAX_ENTITIES], max(0, len(entities) - ROOM_MAX_ENTITIES),
        )
    return rooms


def room_entities(area_id: str, registries: Registries) -> Room:
    """What the pop-up of this area shows; an unknown area has nothing."""
    return area_rooms((area_id,), registries)[area_id]


def room_config(
    area_id: str, registries: Registries, path: str = "room", note: str = ""
) -> dict[str, Any]:
    """The Lovelace config of the pop-up of this area: one sections view at `path`."""
    area, room = registries.area(area_id), room_entities(area_id, registries)
    floor = registries.floor(area.floor_id) if area is not None and area.floor_id else None
    cards: list[dict[str, Any]] = []
    if floor is not None and floor.name:
        cards.append({"type": "heading", "heading": floor.name, "heading_style": "subtitle"})
    if note:
        cards.append({"type": "heading", "heading": note, "heading_style": "subtitle"})
    for entity_id in (*room.climate, *room.entities):
        card: dict[str, Any] = {"type": "tile", "entity": entity_id}
        if entity_id.startswith("binary_sensor."):
            card["visibility"] = [{"condition": "state", "entity": entity_id, "state": "on"}]
        cards.append(card)
    if all("visibility" in card for card in cards if card["type"] == "tile"):
        empty: dict[str, Any] = {
            "type": "heading", "heading": ROOM_EMPTY, "heading_style": "subtitle",
        }
        if room.entities:  # binary sensors only: the line shows while none is on
            empty["visibility"] = [
                {"condition": "state", "entity": entity_id, "state_not": "on"}
                for entity_id in room.entities
            ]
        cards.append(empty)
    return {"views": [{"path": path, "type": "sections", "sections": [
        {"type": "grid", "cards": cards},
    ]}]}
