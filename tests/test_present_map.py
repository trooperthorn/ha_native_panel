"""The map card: its view, its tile slot and the still that belongs to the tile shown.

Invented coordinates only.
"""

import math
from datetime import UTC, datetime
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityState, EntityStore
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.layout import MAP_TEXT_HEIGHT
from hapanel.engine.present.astro import Place
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    MAP_NOTE_NONE,
    MAP_NOTE_OFF,
    MAP_NOTE_WAITING,
    MAP_TYPE,
    NO_SLOT,
    MapView,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
WHO = "person.a"
TILE = "/api/map_tiles/raster/16/1000/28000.png"
NEXT = "/api/map_tiles/raster/16/1001/28000.png"
WINDOW = (0.0, 100000.0)


def _at(x: float, y: float, zoom: int = 16) -> dict[str, float]:
    """The coordinates of a spot given in tile units."""
    n = 2**zoom
    latitude = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return {"latitude": latitude, "longitude": x / n * 360 - 180}


HERE = _at(1000.5, 28000.25)


class Rig:
    def __init__(
        self, attributes: dict[str, Any] | None = None, *, tiles: bool = True,
        state: str = "Work", entity: str = WHO, home: Place | None = None,
        miles: bool = False, cards: list[dict[str, Any]] | None = None,
    ) -> None:
        raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
            {"type": "grid", "cards": cards or [{"type": "map", "entities": [entity]}]}]}]}
        self.entity = entity
        self.store = EntityStore()
        if attributes is not None:
            self.set(attributes, state)
        self.model, self.digest = _import(raw, Registries(), {})
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            self.store, Registries(), ThemeTokens(), 500.0, self.updates.append,
            now=lambda: NOW, place=home, map_tiles=tiles, miles=miles,
        )
        self.presenter.on_model(self.model, self.digest)
        self.full = self.updates.pop()

    def set(self, attributes: dict[str, Any], state: str = "Work") -> None:
        changed = NOW.timestamp() - 300.0
        self.store._set(EntityState(self.entity, state, attributes, last_changed=changed))

    def move(self, attributes: dict[str, Any]) -> dict[str, Any]:
        self.set(attributes)
        self.presenter.on_changes([Change(self.entity, ChangeKind.CHANGED)])
        return dict(self.updates[-1].deltas[0].changes)

    @property
    def view(self) -> MapView:
        (view,) = [v for v in self.full.views if isinstance(v, MapView)]
        return view


def test_a_map_card_is_drawn_degraded_as_a_square_with_text_below() -> None:
    rig = Rig({**HERE, "friendly_name": "Ann"})
    (node,) = rig.model.views[0].sections[0].cards
    assert node.card_class is CardClass.DEGRADED and node.entity_refs == (WHO,)
    assert rig.full.tree is not None and rig.full.tree.types == (MAP_TYPE,) == ("map",)
    view = rig.view
    assert view.rect.height == pytest.approx(view.rect.width + MAP_TEXT_HEIGHT, abs=1.0)
    assert view.interactive is False


def test_the_view_places_the_pin_inside_the_tile_and_gives_the_text_lines() -> None:
    rig = Rig({**HERE, "gps_accuracy": 30}, home=Place(HERE["latitude"], HERE["longitude"] + 0.1))
    view = rig.view
    assert (view.slot, view.generation, view.has_still) == (0, 0, False)
    assert view.pin_x == pytest.approx(0.5, abs=1e-6)
    assert view.pin_y == pytest.approx(0.25, abs=1e-6)
    assert 0.0 < view.pin_radius < 0.2  # 30 m on a tile a few hundred metres wide
    assert view.state_text == "Work" and view.changed_text == "5 minutes ago"
    assert view.distance_text.endswith(" km") and view.note == MAP_NOTE_WAITING


def test_the_distance_is_empty_without_a_home_and_in_miles_when_asked() -> None:
    assert Rig(HERE).view.distance_text == ""
    home = Place(HERE["latitude"], HERE["longitude"])
    assert Rig(HERE, home=home).view.distance_text == "At home"
    away = Place(HERE["latitude"], HERE["longitude"] + 0.1)
    assert Rig(HERE, home=away, miles=True).view.distance_text.endswith(" mi")


def test_a_zone_shows_its_radius_and_the_first_entity_counts() -> None:
    cards = [{"type": "map", "entities": [{"entity": "zone.work"}, WHO]}]
    rig = Rig({**HERE, "radius": 100}, entity="zone.work", state="0", cards=cards)
    assert 0.1 < rig.view.pin_radius < 0.5
    assert rig.presenter.wanted_stills(*WINDOW) == ((0, TILE),)
    assert Rig({**HERE, "radius": 1e9}, entity="zone.work").view.pin_radius == 1.0
    assert Rig({**HERE, "gps_accuracy": "x"}).view.pin_radius == 0.0


@pytest.mark.parametrize("attributes", [
    None, {}, {"latitude": 1.0}, {"latitude": "1", "longitude": "2"},
    {"latitude": 91.0, "longitude": 0.0}, {"latitude": float("nan"), "longitude": 0.0},
    {"latitude": True, "longitude": 0.0}, {"latitude": 10**400, "longitude": 1},
    {"latitude": 1, "longitude": 10**400},
])
def test_an_entity_without_a_usable_location_has_no_tile(
    attributes: dict[str, Any] | None
) -> None:
    rig = Rig(attributes)
    view = rig.view
    assert (view.slot, view.has_still, view.note) == (NO_SLOT, False, MAP_NOTE_NONE)
    assert view.distance_text == "" and rig.presenter.wanted_stills(*WINDOW) == ()


def test_no_tile_is_wanted_while_map_tiles_are_off() -> None:
    rig = Rig({**HERE, "gps_accuracy": 30}, tiles=False,
              home=Place(HERE["latitude"], HERE["longitude"]))
    view = rig.view
    assert rig.presenter.wanted_stills(*WINDOW) == ()
    assert (view.slot, view.has_still, view.note) == (NO_SLOT, False, MAP_NOTE_OFF)
    assert view.state_text == "Work" and view.distance_text == "At home"
    assert not rig.presenter.set_still(0, 3, 0.0)


def test_the_tile_is_wanted_as_an_image_and_shown_once_it_is_there() -> None:
    rig = Rig(HERE)
    assert rig.presenter.wanted_stills(*WINDOW) == ((0, TILE),)
    assert rig.presenter.wanted_stills(1.0e6, 10.0) == ()  # scrolled away
    assert rig.presenter.set_still(0, 3, 0.0)
    assert dict(rig.updates[-1].deltas[0].changes) == {"generation": 3, "has_still": True}


def test_a_move_inside_the_tile_moves_the_pin_and_keeps_the_picture() -> None:
    rig = Rig(HERE)
    assert rig.presenter.set_still(0, 3, 0.0)
    changes = rig.move(_at(1000.5, 28000.5))
    assert set(changes) == {"pin_y"} and changes["pin_y"] == pytest.approx(0.5, abs=1e-6)


def test_a_move_to_another_tile_hides_the_picture_until_its_own_tile_arrives() -> None:
    rig = Rig(HERE)
    assert rig.presenter.set_still(0, 3, 0.0)
    changes = rig.move(_at(1001.5, 28000.25))
    assert (changes["has_still"], changes["generation"]) == (False, 0)
    assert rig.presenter.wanted_stills(*WINDOW) == ((0, NEXT),)  # the same slot, the next tile
    assert rig.presenter.set_still(0, 4, 0.0)
    assert dict(rig.updates[-1].deltas[0].changes) == {"generation": 4, "has_still": True}
    back = rig.move(HERE)  # and back: the picture held is the other tile's
    assert (back["has_still"], back["generation"]) == (False, 0)


def test_the_age_of_the_last_change_grows_with_the_clock() -> None:
    rig = Rig(HERE)
    now = [NOW]
    rig.presenter._now = lambda: now[0]  # noqa: SLF001
    assert not rig.presenter.tick_clock()
    now[0] = NOW.replace(minute=10)
    assert rig.presenter.tick_clock()
    assert dict(rig.updates[-1].deltas[0].changes) == {"changed_text": "15 minutes ago"}


def test_nothing_of_a_location_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(0)
    rig = Rig(HERE)
    rig.presenter.wanted_stills(*WINDOW)
    rig.move(_at(1001.5, 28000.5))
    for word in ("map_tiles", "1000", "1001", str(HERE["latitude"])[:6]):
        assert word not in caplog.text
