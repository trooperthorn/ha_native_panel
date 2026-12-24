"""Taps on one item of a card (present/taps.py, ActionSession.on_item).

Every index comes from the view the GUI draws, so these tests hold the views and the session to
one meaning of it."""

import dataclasses
from typing import Any

import pytest

from hapanel.engine.actions.gate import Allowlist
from hapanel.engine.actions.session import CONFIRM, INFO, NOTICE, CardAction, CardItem
from hapanel.engine.config import Config
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.subscriptions import subscription_ids
from hapanel.engine.importer.model import CardNode, PolicyInputs, build_model
from hapanel.engine.present.items import ItemView
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.taps import item_key
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations
from test_action_session import Rig, state

CARD = "views[0].sections[0].cards[0]"
BADGES = "views[0].badges"
NEVER = [{"condition": "state", "entity": "sensor.temp", "state": "no such state"}]
TOGGLE = {"action": "toggle"}
GO = {"action": "navigate", "navigation_path": "/lovelace/attic"}
IMAGE = "/api/image/serve/0123456789abcdef0123456789abcdef/original"


class Items:
    """A one-card dashboard, its presenter and a session that share one store."""

    def __init__(
        self, card: dict[str, Any] | None = None, badges: list[Any] | None = None, **switches: Any
    ) -> None:
        self.rig = Rig(**switches)
        view: dict[str, Any] = {
            "path": "home", "type": "sections",
            "sections": [{"cards": [card or {"type": "clock"}]}],
        }
        if badges is not None:
            view["badges"] = badges
        attic = {"path": "attic", "type": "sections", "sections": []}
        self.model = build_model(
            {"views": [view, attic]}, Registries(), self.rig.states, PolicyInputs(Config())
        )
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            self.rig.store, Registries(), ThemeTokens(), 800.0, self.updates.append
        )
        self.presenter.on_model(self.model, "h")
        self.went: list[str] = []
        self.session = self.rig.session
        self.session._node = self.presenter.node
        self.session._navigate = self.go
        self.session.set_model(self.model, Registries(), Translations())

    def go(self, path: str) -> bool:
        self.went.append(path)
        return True

    def items(self, path: str = CARD) -> tuple[ItemView, ...]:
        update = self.presenter.snapshot()
        assert update is not None
        (view,) = (v for v in update.views if v.path == path)
        items: tuple[ItemView, ...] = view.items  # type: ignore[attr-defined]
        return items

    async def tap(self, drawn: int, path: str = CARD) -> None:
        item = self.items(path)[drawn]
        self.session.on_item(CardItem(path, item.index, item.key))
        await self.rig.drain()

    @property
    def shown(self) -> tuple[str, str] | None:
        dialog = self.rig.dialog
        return None if dialog is None else (dialog.kind, dialog.title)


def _glance(*entities: Any, **extra: Any) -> dict[str, Any]:
    return {"type": "glance", "entities": list(entities), **extra}


def _picture(*entities: Any) -> dict[str, Any]:
    return {"type": "picture-glance", "image": IMAGE, "entities": list(entities)}


def _rows(*entities: Any) -> dict[str, Any]:
    return {"type": "entities", "entities": list(entities)}


ITEM_CARDS = pytest.mark.parametrize("card", [_glance, _picture, _rows])


@ITEM_CARDS
async def test_an_item_without_an_action_opens_its_more_info(card: Any) -> None:
    made = Items(card("sensor.temp", {"entity": "light.lamp", "name": "Desk"}))
    await made.tap(0)
    assert made.shown == (INFO, "Temp")
    made.session.close()
    await made.tap(1)  # a toggle domain too, also on a picture-glance
    assert made.shown == (INFO, "Lamp")
    assert made.rig.dialog is not None and made.rig.dialog.controls == ()
    assert made.rig.sent == []


@ITEM_CARDS
async def test_an_items_own_action_runs_instead(card: Any) -> None:
    made = Items(card(
        {"entity": "sensor.temp", "tap_action": GO},
        {"entity": "light.lamp", "tap_action": TOGGLE},
        {"entity": "light.lamp", "tap_action": {
            "action": "perform-action", "perform_action": "light.turn_on",
            "target": {"entity_id": "light.lamp"}, "data": {"brightness_pct": 5}}},
        {"entity": "light.lamp", "tap_action": {"action": "none"}},
        {"entity": "light.lamp", "tap_action": {"action": "url", "url_path": "https://x.test"}},
        {"entity": "light.lamp", "tap_action": {"action": "more-info", "entity": "sensor.temp"}},
    ))
    await made.tap(0)
    assert made.went == ["/lovelace/attic"] and made.shown is None
    for index in (1, 2, 4):
        await made.tap(index)
        assert made.shown == (NOTICE, "Not allowed on this panel"), index
        made.session.close()
    assert made.items()[3].index == -1
    await made.tap(3)
    assert made.shown is None
    await made.tap(5)
    assert made.shown == (INFO, "Temp")
    assert made.rig.sent == []


@pytest.mark.parametrize("path", ["/energy/attic", "/lovelace/x/attic", "/attic", "/lovelace"])
async def test_a_page_of_another_dashboard_is_not_a_view_of_this_one(path: str) -> None:
    made = Items(_glance({
        "entity": "sensor.temp", "tap_action": {"action": "navigate", "navigation_path": path},
    }))
    await made.tap(0)
    assert made.went == [] and made.shown == (NOTICE, "That page is not available on this panel")


@pytest.mark.parametrize("path", ["#den", "attic", "/lovelace/attic"])
async def test_a_popup_and_a_view_of_this_dashboard_are_reached(path: str) -> None:
    made = Items(_glance({
        "entity": "sensor.temp", "tap_action": {"action": "navigate", "navigation_path": path},
    }))
    await made.tap(0)
    assert made.went == [path]


async def test_a_view_badge_opens_more_info_and_keeps_its_place_behind_a_hidden_one() -> None:
    made = Items(badges=[
        {"type": "entity", "entity": "light.lamp", "visibility": NEVER},
        {"type": "custom:other", "entity": "light.lamp"},
        "sensor.temp",
        {"type": "entity", "entity": "cover.shade", "tap_action": GO},
        {"type": "entity", "entity": "light.lamp", "tap_action": TOGGLE},
        {"type": "entity", "entity": "light.lamp", "tap_action": {"action": "none"}},
    ])
    drawn = made.items(BADGES)
    assert [item.index for item in drawn] == [2, 3, 4, -1]
    assert drawn[0].name == ""
    await made.tap(0, BADGES)
    assert made.shown == (INFO, "Temp")
    made.session.close()
    await made.tap(1, BADGES)
    assert made.went == ["/lovelace/attic"]
    await made.tap(2, BADGES)
    assert made.shown == (NOTICE, "Not allowed on this panel") and made.rig.sent == []


async def test_a_heading_badge_acts_only_when_it_is_told_to() -> None:
    made = Items({"type": "heading", "heading": "Room", "badges": [
        "sensor.temp",
        {"type": "entity", "entity": "sensor.temp"},
        {"type": "button", "icon": "mdi:x", "tap_action": GO},
        {"type": "entity", "entity": "light.lamp", "visibility": NEVER, "tap_action": GO},
        {"type": "entity", "entity": "cover.shade", "tap_action": {"action": "more-info"}},
    ], "entities": [{"type": "entity", "entity": "sensor.temp", "tap_action": GO}]})
    assert [item.index for item in made.items()] == [-1, -1, 4, 5]
    await made.tap(2)
    assert made.shown == (INFO, "Shade")
    made.session.close()
    await made.tap(3)
    assert made.went == ["/lovelace/attic"]


async def test_a_heading_badges_service_goes_through_the_gate() -> None:
    card = {"type": "heading", "heading": "Room", "badges": [
        {"type": "entity", "entity": "light.lamp", "tap_action": TOGGLE}]}
    made = Items(card, readonly=True, actions_off=True)
    await made.tap(0)
    assert made.shown == (NOTICE, "This panel is read-only") and made.rig.sent == []
    made = Items(card)
    await made.tap(0)
    assert made.rig.calls() == ["light.turn_off"]
    card["badges"][0]["tap_action"] = {**TOGGLE, "confirmation": True}  # type: ignore[index]
    made = Items(card)
    await made.tap(0)
    assert made.shown == (CONFIRM, "Turn off Lamp?") and made.rig.sent == []


async def test_rows_that_draw_nothing_or_take_nothing_do_not_shift_the_others() -> None:
    made = Items(_rows(
        {"type": "conditional", "conditions": NEVER, "row": {"entity": "light.lamp"}},
        {"type": "divider"},
        {"type": "section", "label": "Up"},
        {"type": "button", "entity": "light.lamp", "tap_action": GO},
        {"type": "attribute", "entity": "sensor.temp", "attribute": "battery_level"},
        {"type": "conditional", "conditions": [], "row": {
            "type": "conditional", "conditions": [], "row": "cover.shade"}},
        "not an entity",
        "light.lamp",
    ))
    drawn = made.items()
    assert [(item.kind, item.index) for item in drawn] == [
        ("divider", -1), ("section", -1), ("unsupported", -1), ("attribute", 4), ("entity", 5),
        ("unsupported", -1), ("toggle", 7),
    ]
    for at, title in ((3, "Temp"), (4, "Shade"), (6, "Lamp")):
        await made.tap(at)
        assert made.shown == (INFO, title)
        made.session.close()


async def test_a_row_past_the_nesting_bound_is_unsupported_and_takes_no_touch() -> None:
    row: Any = "light.lamp"
    for _ in range(5):
        row = {"type": "conditional", "conditions": [], "row": row}
    (deep,) = Items(_rows(row)).items()
    assert (deep.kind, deep.index) == ("unsupported", -1)
    (allowed,) = Items(_rows(row["row"])).items()
    assert (allowed.kind, allowed.index) == ("toggle", 0)


async def test_a_malformed_element_before_the_item_does_not_shift_it() -> None:
    for card in (_glance, _picture):
        made = Items(card("light.lamp", "sensor.temp"))
        node = made.presenter.node(CARD)
        assert node is not None
        broken = dataclasses.replace(
            node, fields={**node.fields, "entities": (7, {"name": "x"}, "sensor.temp")}
        )
        made.presenter._nodes[CARD] = broken
        made.presenter._refresh((CARD,), "h")
        await made.tap(0)
        assert made.shown == (INFO, "Temp")


@ITEM_CARDS
def test_the_entity_a_tap_names_is_subscribed_without_changing_the_model(card: Any) -> None:
    other = {"action": "more-info", "entity": "sensor.temp"}
    made = Items(card({"entity": "light.lamp", "tap_action": other}, "cover.shade"))
    ids = subscription_ids(made.model, Config(), implicit_entities=True).ids
    assert {"light.lamp", "cover.shade", "sensor.temp"} <= set(ids)
    node = made.presenter.node(CARD)
    assert node is not None and "sensor.temp" not in node.entity_refs


@pytest.mark.parametrize("card", [{"type": "glance"}, {"type": "entities"}, None])
async def test_the_entity_an_option_names_is_subscribed_while_no_item_matches(card: Any) -> None:
    config: dict[str, Any] = {
        "type": "custom:auto-entities", "filter": {"include": [
            {"domain": "cover"},
            {"domain": "light", "state": "no such state", "options": {
                "tap_action": {"action": "more-info", "entity": "sensor.temp"}}},
        ]},
    }
    if card is not None:
        config["card"] = card
    made = Items(config)
    assert "sensor.temp" in subscription_ids(made.model, Config(), implicit_entities=True).ids
    assert all("sensor.temp" not in node.entity_refs for node in made.model.live_nodes())
    config["card"] = {"type": "tile"}  # its items' options are no taps of this panel
    ids = subscription_ids(Items(config).model, Config(), implicit_entities=True).ids
    assert "sensor.temp" not in ids


def test_a_value_changes_no_key() -> None:
    made = Items(_glance("sensor.temp", "light.lamp"))
    before = made.items()
    made.rig.set("sensor.temp", "unavailable")
    made.presenter._refresh((CARD,), "h")
    after = made.items()
    assert before[0] != after[0] and [i.key for i in before] == [i.key for i in after]


@ITEM_CARDS
async def test_an_unavailable_entity_opens_and_a_missing_one_takes_no_touch(card: Any) -> None:
    made = Items(card("sensor.temp", "sensor.gone"))
    made.rig.set("sensor.temp", "unavailable")
    assert [item.index for item in made.items()] == [0, -1]
    await made.tap(0)
    assert made.rig.dialog is not None and made.rig.dialog.state == "Unavailable"
    made.session.close()
    made.session.on_item(CardItem(CARD, 1, made.items()[1].key))
    assert made.shown is None


async def test_a_list_that_changed_under_the_finger_opens_nothing() -> None:
    made = Items({
        "type": "custom:auto-entities", "show_empty": True,
        "filter": {"include": [
            {"domain": "cover", "options": {"name": "Door"}}, {"domain": "light"}]},
        "card": {"type": "glance"},
    })
    path = f"{CARD}.card"
    garage, seen, _lamp = made.items(path)
    assert len({garage.key, seen.key}) == 2 and garage.name == seen.name == "Door"
    node = made.presenter.node(path)
    assert node is not None
    entities = node.fields["entities"]
    made.presenter._nodes[path] = dataclasses.replace(
        node, fields={**node.fields, "entities": entities[1:]}
    )
    made.session.on_item(CardItem(path, seen.index, seen.key))
    made.session.on_item(CardItem(path, 0, garage.key))  # the same name, another door
    made.session.on_item(CardItem(path, 9, seen.key))
    assert made.shown is None
    made.session.on_item(CardItem(path, 0, seen.key))
    assert made.shown == (INFO, "Shade")


async def test_a_generated_row_takes_a_tap() -> None:
    made = Items({
        "type": "custom:auto-entities", "filter": {"include": [{"domain": "sensor"}]},
        "card": {"type": "entities"},
    })
    await made.tap(0, f"{CARD}.card")
    assert made.shown == (INFO, "Temp")


async def test_nothing_opens_on_the_locked_screen_or_over_a_dialog() -> None:
    made = Items(_glance("sensor.temp", "light.lamp"))
    made.rig.is_ready = False
    await made.tap(0)
    assert made.shown is None
    made.rig.is_ready = True
    await made.tap(0)
    first = made.rig.dialog
    await made.tap(1)
    assert made.rig.dialog == first and made.shown == (INFO, "Temp")
    made.session.close()
    made.session.toast("Hello", 5.0)
    await made.tap(1)  # a notice blocks nothing
    assert made.shown == (INFO, "Lamp")


@pytest.mark.parametrize("path", ["", "nowhere", "views[0].sections[0].cards[9]"])
async def test_an_unknown_card_or_one_without_items_does_nothing(path: str) -> None:
    made = Items({"type": "tile", "entity": "sensor.temp"})
    for where in (path, CARD):
        made.session.on_item(CardItem(where, 0, item_key({"entity": "sensor.temp"})))
    assert made.shown is None


def test_items_add_nothing_to_the_allowlist() -> None:
    lamp = {"entity": "light.lamp"}
    plain = Items(_glance(lamp))
    acting = Items(_glance({**lamp, "tap_action": TOGGLE}))
    assert Allowlist.from_model(acting.model).pairs == Allowlist.from_model(plain.model).pairs


async def test_a_camera_card_still_opens_its_information_when_it_cannot_be_shown() -> None:
    made = Items({"type": "picture-entity", "entity": "camera.porch"})
    made.rig.states["camera.porch"] = state("camera.porch", "idle", friendly_name="Porch")
    made.rig.load()
    alone: list[CardNode] = []

    def show(node: CardNode) -> bool:
        alone.append(node)
        return len(alone) > 1

    made.session._show_camera = show
    made.session.on_action(CardAction(CARD, "tap", 0.1))
    assert made.shown == (INFO, "Porch")
    made.session.close()
    made.session.on_action(CardAction(CARD, "tap", 0.1))
    assert made.shown is None and len(alone) == 2
