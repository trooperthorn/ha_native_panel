"""The entity subscription set (PLAN.md 4.2 step 8, 7.2, 9.1).

`subscription_ids(model, config)` is the union of the entity refs of every live node, the matched
ids of every auto-entities and for_each CandidateSet on those nodes, the control set and the
`[cameras]` allowlist. The live panel also adds what the room pop-ups of the model's room links
show. The refs of a node already hold the extractor ids and every action's
entity and target ids, so a perform-action target used nowhere else is subscribed and the gate's
bounds can read it from the store. The nodes of a DROPPED pop-up, its header included, are not
live and add nothing. `model` may be None: the set is then the control set plus the allowlist.

An id that fails `validate_entity_ids` is dropped and a note names the path it came from, never
the value. An empty set is refused with SubscriptionError, because an empty filter would subscribe
to every entity. Nothing here raises ValueError, so the supervisor never sees one (protocol P4).
"""

import logging
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass

from hapanel.engine.config import Config
from hapanel.engine.ha.forecast import forecast_entity
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.session import SubscriptionError, validate_entity_ids
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import CardNode, Dashboard
from hapanel.engine.importer.room import Room, area_rooms, room_link
from hapanel.engine.layout import is_radar_card, radar_has_strip
from hapanel.engine.present.taps import named_entities

log = logging.getLogger(__name__)

# input_select console state, the override timer, the ELK alarm area and the threat test switch.
CONTROL_IDS: tuple[str, ...] = (
    "input_select.console_state",
    "timer.console_override",
    "alarm_control_panel.elk_m1_area_1",
    "input_boolean.console_threat_test",
)


HORIZON_TYPE = "custom:horizon-card"
SUN_ENTITY = "sun.sun"


def implicit_entity_ids(node: CardNode, forecast: str | None = None) -> tuple[str, ...]:
    """Entities a live card reads that its config does not name (E11).

    A non-placeholder horizon card reads `sun.sun`. A radar card (weatherwise placeholder) with
    an hourly strip reads `forecast`: `[weather] forecast_entity`, else the entity of the first
    live weather-forecast card. That does not depend on the node, so the caller computes it once
    with `forecast_entity(model, configured)`. The card's own `entity` key is ignored. A card
    with items reads the entities their `tap_action.entity` names, an auto-entities card those
    of its `options`. None of these ids is in `entity_refs`, so the model and its hash do not
    change."""
    if node.type == HORIZON_TYPE and node.card_class in (CardClass.NATIVE, CardClass.DEGRADED):
        return (SUN_ENTITY,)
    if forecast is not None and is_radar_card(node) and radar_has_strip(node):
        return (forecast,)
    return named_entities(node)


def _room_areas(node: CardNode) -> Iterator[str]:
    """The areas this card's kept room links name."""
    for entry in node.actions:
        area_id = room_link(entry.spec.navigation_path or "")
        if entry.spec.kind == "navigate" and area_id:
            yield area_id


def room_entity_ids(node: CardNode, rooms: Mapping[str, Room]) -> tuple[str, ...]:
    """The entities the room pop-ups show that this card's kept room links open, read from
    `rooms` (`room.area_rooms`, so at most its bound for a link). Like the implicit ids they
    are not in `entity_refs`."""
    return tuple(
        entity_id
        for area_id in _room_areas(node)
        for entity_id in (*rooms[area_id].climate, *rooms[area_id].entities)
    )


@dataclass(frozen=True)
class SubscriptionSet:
    ids: tuple[str, ...]
    notes: tuple[str, ...] = ()  # one per dropped id: the path, never the value


def subscription_ids(
    model: Dashboard | None,
    config: Config,
    *,
    section_visibility: bool = False,
    implicit_entities: bool = False,
    registries: Registries | None = None,
    home_areas: Iterable[str] = (),
    home_entities: Iterable[str] = (),
) -> SubscriptionSet:
    """Build the set for `EntitySession.set_entity_ids`.

    `section_visibility` also adds the entity refs of every non-disabled section of a view, the
    entities its visibility conditions name. Only the live panel passes it; the shadow does not,
    so its subscription set and wire traffic stay as they were. `implicit_entities` adds the
    entities a live card reads without naming them (`implicit_entity_ids`), likewise opt-in,
    and with `registries` those of the room pop-ups its room links open (`room_entity_ids`).
    `home_areas` are the areas the rooms of the home view open: with `registries` their room
    pop-ups' entities are added too. `home_entities` are the ones its devices show.
    """
    ids: dict[str, None] = {}
    notes: list[str] = []

    def add(raw: object, path: str) -> None:
        try:
            (entity_id,) = validate_entity_ids([raw])  # type: ignore[list-item]
        except ValueError:
            notes.append(f"dropped an invalid entity id at {path}")
            return
        ids.setdefault(entity_id)

    rooms: dict[str, Room] = {}
    if registries is not None:  # one pass over the registry for every room this call names
        home_areas = tuple(home_areas)
        links = model.live_nodes() if model is not None and implicit_entities else ()
        rooms = area_rooms(
            (*(area_id for node in links for area_id in _room_areas(node)), *home_areas),
            registries,
        )
    for index, raw in enumerate(CONTROL_IDS):
        add(raw, f"control[{index}]")
    for index, raw in enumerate(config.camera_allowlist):
        add(raw, f"cameras.allowlist[{index}]")
    if model is not None:
        forecast = (
            forecast_entity(model, config.forecast_entity) if implicit_entities else None
        )
        for node in model.live_nodes():
            for index, raw in enumerate(node.entity_refs):
                add(raw, f"{node.path}.entity_refs[{index}]")
            for set_index, candidates in enumerate(node.candidate_sets):
                for index, raw in enumerate(candidates.matched):
                    add(raw, f"{node.path}.candidate_sets[{set_index}].matched[{index}]")
            if implicit_entities:
                for index, raw in enumerate(implicit_entity_ids(node, forecast)):
                    add(raw, f"{node.path}.implicit[{index}]")
                if registries is not None:
                    for index, raw in enumerate(room_entity_ids(node, rooms)):
                        add(raw, f"{node.path}.room[{index}]")
        if section_visibility:
            for view in model.views:
                for section in view.sections:
                    if section.disabled:
                        continue
                    for index, raw in enumerate(section.entity_refs):
                        add(raw, f"{section.path}.entity_refs[{index}]")
    if registries is not None:
        for index, area_id in enumerate(home_areas):
            for raw in (*rooms[area_id].climate, *rooms[area_id].entities):
                add(raw, f"home[{index}]")
    for index, raw in enumerate(home_entities):
        add(raw, f"home.entities[{index}]")
    for note in notes:
        log.warning("%s", note)
    if not ids:
        raise SubscriptionError("the subscription set is empty; refusing to subscribe to all")
    return SubscriptionSet(tuple(ids), tuple(notes))
