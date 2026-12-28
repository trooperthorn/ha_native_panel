"""What a tap on one drawn item does: a view or heading badge, a glance cell, a picture-glance
icon, an entities row.

`item_taps(node, store)` is the one place that says what an item's index means. The
views put that index and the item's key into each `ItemView` (-1: it takes no touch), and the
action session looks a reported index up in the same map, so the GUI names no entity. The index is
the item's place in the card's config: an item that is hidden, unsupported or a divider keeps its
place. A generated list (auto-entities) can change under a finger, so the session also compares the
key, a digest of the item's config: two items with one name still have two keys.

An item runs its own `tap_action`, else more-info of its entity (handle-action.ts:50-54, which
hui-glance-card, hui-entity-badge, hui-generic-entity-row and hui-attribute-row all use). Two
differ: a heading badge without one does nothing (hui-entity-heading-badge.ts:30-35; its actions
are the importer's, in `node.actions`), and a picture-glance icon of a toggle domain would toggle.
Here it opens more-info, as with `force_dialog`, because the panel is read only. An entity Home
Assistant does not have takes no touch: the frontend draws a warning without an action.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from hapanel.engine.ha.digest import is_entity_id
from hapanel.engine.ha.plan import MAX_LINKED, MAX_RECTS
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.importer.actions import ActionSpec, item_tap
from hapanel.engine.importer.cards import HOME_CARD, CardClass
from hapanel.engine.importer.model import CardNode
from hapanel.engine.importer.room import room_link
from hapanel.engine.layout import glance_elements
from hapanel.engine.present.home_live import device_entity
from hapanel.engine.present.items import MAX_ITEMS
from hapanel.engine.present.rows import MAX_DEPTH

# The cards whose items' actions the importer does not extract.
ITEM_CARDS = ("glance", "picture-glance", "entities")
HEADING_LISTS = ("badges", "entities")  # in the order they are drawn


@dataclass(frozen=True, slots=True)
class ItemTap:
    key: str
    spec: ActionSpec | None  # None: it takes no touch


def item_key(config: Mapping[str, object]) -> str:
    """What tells one item from another; it says nothing about the entity."""
    text = json.dumps(config, default=dict)  # a frozen map is no dict
    return hashlib.blake2b(text.encode(), digest_size=8).hexdigest()


def heading_badges(fields: Mapping[str, object]) -> list[tuple[str, object]]:
    """Every badge of a heading with its key path (`badges[2]`); its place here is its index."""
    found: list[tuple[str, object]] = []
    for key in HEADING_LISTS:
        raw = fields.get(key)
        if isinstance(raw, list | tuple):
            found += [(f"{key}[{i}]", badge) for i, badge in enumerate(raw[:MAX_ITEMS])]
    return found


def _row(config: object) -> object:
    """The entity or attribute row an `entities` element draws; None for any other row."""
    for _ in range(MAX_DEPTH):
        if not isinstance(config, Mapping) or config.get("type") != "conditional":
            break
        config = config.get("row")
    if isinstance(config, Mapping) and config.get("type") not in (None, "entity", "attribute"):
        return None
    return config


def _configs(node: CardNode) -> list[object]:
    if node.type == "badges":
        return [
            None if badge.card_class is CardClass.PLACEHOLDER else badge.fields
            for badge in node.children[:MAX_ITEMS]
        ]
    if node.type in ("glance", "picture-glance"):
        return list(glance_elements(node.fields))
    if node.type == "heading":
        return [badge for _name, badge in heading_badges(node.fields)]
    rows = node.fields.get("entities") if node.type == "entities" else None
    return [_row(row) for row in rows[:MAX_ITEMS]] if isinstance(rows, list | tuple) else []


def _option_configs(node: CardNode) -> list[object]:
    """The `options` an auto-entities card adds to the items it generates."""
    card = None if node.auto_template is None else node.auto_template.get("type", "entities")
    filters = node.fields.get("filter")
    if card not in ITEM_CARDS or not isinstance(filters, Mapping):
        return []
    options = [entry.get("options") for entry in filters.get("include") or ()]
    return [_row(o) for o in options] if card == "entities" else options


def named_entities(node: CardNode) -> tuple[str, ...]:
    """The other entities whose more-info an item of this card opens (`tap_action.entity`). An
    auto-entities card names those of its filter options, also while no item matches them."""
    if node.card_class is CardClass.PLACEHOLDER:
        return ()
    if node.type == "custom:auto-entities":
        configs = _option_configs(node)
    else:
        configs = _configs(node) if node.type in ITEM_CARDS else []
    found: list[str] = []
    for config in configs:
        if isinstance(config, Mapping):
            entity = item_tap(config).entity_id
            if entity is not None and entity != config.get("entity"):
                found.append(entity)
    return tuple(found)


def _home_taps(fields: Mapping[str, object], store: EntityStore) -> Mapping[int, ItemTap]:
    """The key and the tap of every room rectangle of the home card, the first `MAX_RECTS`
    as in `views.home_view`: a room with an `area` opens that area's room pop-up, any other
    takes no touch. Then, from `MAX_RECTS` on, those of the devices in the rooms of the area
    that has the `focus`: more-info."""
    rooms = fields.get("rooms")
    taps: dict[int, ItemTap] = {}
    near: set[object] = set()
    for index, entry in enumerate(
        rooms[:MAX_RECTS] if isinstance(rooms, list | tuple) else ()
    ):
        area = entry.get("area")
        path = f"/homescape?room={area}"
        linked = area is not None and room_link(path) == area
        taps[index] = ItemTap(
            item_key(entry), ActionSpec("navigate", navigation_path=path) if linked else None
        )
        if linked and area == fields.get("focus"):
            near.add(entry.get("id"))
    devices = fields.get("devices")
    for index, entry in enumerate(
        devices[:MAX_LINKED] if isinstance(devices, list | tuple) else ()
    ):
        if entry.get("room") not in near:
            continue
        entity = device_entity(entry, store)
        taps[MAX_RECTS + index] = ItemTap(
            item_key(entry), ActionSpec("more_info", entity) if entity is not None else None
        )
    return taps


def item_taps(node: CardNode, store: EntityStore) -> Mapping[int, ItemTap]:
    """The key and the tap of every item of a card that names an entity, by index; of the home
    card, of every room rectangle and every device."""
    if node.card_class is CardClass.PLACEHOLDER:
        return {}
    if node.type == HOME_CARD:
        return _home_taps(node.fields, store)
    own: dict[int, ActionSpec] | None = None
    if node.type == "heading":
        by_path = {entry.path: entry.spec for entry in node.actions}
        own = {
            index: by_path[f"{name}.tap_action"]
            for index, (name, _badge) in enumerate(heading_badges(node.fields))
            if f"{name}.tap_action" in by_path
        }
    taps: dict[int, ItemTap] = {}
    for index, config in enumerate(_configs(node)):
        if isinstance(config, str):
            config = {"entity": config}
        entity = config.get("entity") if isinstance(config, Mapping) else None
        if not isinstance(config, Mapping) or not isinstance(entity, str):
            continue
        state = store.get(entity) if is_entity_id(entity) else None
        spec = item_tap(config) if own is None else own.get(index)
        if state is None or (spec is not None and spec.kind == "none"):
            spec = None
        taps[index] = ItemTap(item_key(config), spec)
    return taps
