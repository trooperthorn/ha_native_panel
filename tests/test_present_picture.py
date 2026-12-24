"""The picture-entity card of a camera: view, age text, slots, wanted set (M3.7 picture-view)."""

from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.fake import read_scenario
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.layout import content_height
from hapanel.engine.present.presenter import (
    MAX_STILL_SLOTS,
    Presenter,
    PresenterUpdate,
)
from hapanel.engine.present.views import (
    NO_RECT,
    PICTURE_TYPE,
    PictureView,
    picture_view,
    still_age_text,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

TOKENS = ThemeTokens()
GLYPHS = {"video": 0xF0567}  # synthetic
SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
WIDTH = 160.0  # one 160 px column at max_columns 1: a rows-auto picture is 90 px tall


def _raw(cards: list[dict[str, Any]], sections: int = 1) -> dict[str, Any]:
    return {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": cards} for _ in range(sections)]}]}


def _pic(entity: str, **fields: Any) -> dict[str, Any]:
    return {"type": "picture-entity", "entity": entity, **fields}


def _store(*entities: str, state: str = "idle") -> EntityStore:
    store = EntityStore()
    for entity in entities:
        store._set(EntityState(entity, state, {"friendly_name": entity.split(".")[1].title()}))
    return store


def _node(**fields: Any) -> CardNode:
    model, _digest = _import(_raw([_pic("camera.porch", **fields)]), Registries(), {})
    return model.views[0].sections[0].cards[0]


class Rig:
    def __init__(
        self,
        cards: list[dict[str, Any]],
        allow: tuple[str, ...],
        store: EntityStore,
        sections: int = 1,
    ) -> None:
        self.model, self.digest = _import(_raw(cards, sections), Registries(), {})
        self.store = store
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            store, Registries(), TOKENS, 1000.0, self.updates.append, camera_allowlist=allow
        )
        self.presenter.on_model(self.model, self.digest)
        self.full = self.updates.pop()

    def views(self) -> list[PictureView]:
        return [v for v in self.full.views if isinstance(v, PictureView)]

    def pictures(self) -> list[PictureView]:
        update = self.presenter.snapshot()
        assert update is not None
        return [v for v in update.views if isinstance(v, PictureView)]


# --- age text ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("age", "text"),
    [
        (0, ""), (29.9, ""), (-5, ""), (float("nan"), ""), (30, "30 s"), (59.9, "59 s"),
        (60, "1 min"), (119, "1 min"), (3599, "59 min"), (3600, "1 h"), (7300, "2 h"),
        (1e12, "2777 h"),
    ],
)
def test_still_age_text_table(age: float, text: str) -> None:
    assert still_age_text(age) == text


# --- the view ----------------------------------------------------------------------------------


def test_view_golden_without_a_still() -> None:
    state = EntityState("camera.porch", "idle", {"friendly_name": "Porch"})
    view = picture_view(
        _node(), NO_RECT, True, state, Registries(), TOKENS, codepoints=GLYPHS,
        slot=3, allowlisted=True,
    )
    assert view.type == PICTURE_TYPE
    assert (view.slot, view.generation, view.has_still, view.age_text) == (3, 0, False, "")
    assert (view.name, view.state_text, view.show_name, view.show_state) == (
        "Porch", "idle", True, True
    )
    assert view.allowlisted is True
    assert view.interactive is True  # a tap opens the camera
    assert view.icon_glyph == chr(GLYPHS["video"])


def test_view_golden_with_a_still_and_the_show_flags() -> None:
    state = EntityState("camera.porch", "idle", {})
    view = picture_view(
        _node(name="Front", show_name=False, show_state=False), NO_RECT, True, state,
        Registries(), TOKENS, slot=0, generation=7, age_seconds=75,
    )
    assert (view.generation, view.has_still, view.age_text) == (7, True, "1 min")
    assert (view.name, view.show_name, view.show_state, view.allowlisted) == (
        "Front", False, False, False
    )


def test_a_missing_entity_reads_unavailable_and_off_uses_disabled_colours() -> None:
    missing = picture_view(_node(), NO_RECT, True, None, Registries(), TOKENS)
    assert missing.state_text == "Unavailable"
    assert missing.style.name_color == TOKENS.disabled_text
    off = picture_view(
        _node(), NO_RECT, True, EntityState("camera.porch", "off", {}), Registries(), TOKENS
    )
    assert off.style.state_color == TOKENS.disabled_text
    assert off.style.icon_color == TOKENS.state_icon


def test_a_young_age_gives_no_text_and_no_still_gives_no_age() -> None:
    state = EntityState("camera.porch", "idle", {})
    young = picture_view(_node(), NO_RECT, True, state, Registries(), TOKENS, generation=1,
                         age_seconds=5)
    assert (young.has_still, young.age_text) == (True, "")
    none = picture_view(_node(), NO_RECT, True, state, Registries(), TOKENS, generation=0,
                        age_seconds=500)
    assert (none.has_still, none.age_text) == (False, "")


# --- the type ----------------------------------------------------------------------------------


def test_only_a_camera_entity_is_drawn_as_a_picture() -> None:
    cards = [_pic("camera.porch"), _pic("image.photo"), _pic("person.sean")]
    rig = Rig(cards, ("camera.porch",), _store("camera.porch"))
    types = dict(zip(rig.full.tree.paths, rig.full.tree.types, strict=True))
    paths = [f"views[0].sections[0].cards[{i}]" for i in range(3)]
    assert [types[p] for p in paths] == ["picture", "placeholder", "placeholder"]


# --- slots -------------------------------------------------------------------------------------


def test_slots_follow_model_order_and_hold_for_the_same_hash() -> None:
    cards = [_pic("camera.b"), {"type": "tile", "entity": "light.x"}, _pic("camera.a")]
    rig = Rig(cards, ("camera.a", "camera.b"), _store("camera.a", "camera.b"))
    assert [(v.slot, v.name) for v in rig.views()] == [(0, "B"), (1, "A")]
    rig.presenter.on_model(rig.model, rig.digest)
    rig.presenter.set_viewport(900.0)
    rig.presenter.relayout()
    assert [(v.slot, v.name) for v in rig.pictures()] == [(0, "B"), (1, "A")]
    assert all(isinstance(v.slot, int) for v in rig.pictures())


def test_a_new_hash_starts_the_slots_and_the_still_state_again() -> None:
    rig = Rig([_pic("camera.a"), _pic("camera.b")], ("camera.a", "camera.b"),
              _store("camera.a", "camera.b"))
    assert rig.presenter.set_still(1, 4, 40.0)
    rig.presenter.on_model(rig.model, "another-hash")
    assert [(v.slot, v.generation, v.has_still) for v in rig.pictures()] == [
        (0, 0, False), (1, 0, False)
    ]


# --- set_still ---------------------------------------------------------------------------------


def test_set_still_sends_only_the_changed_still_fields() -> None:
    rig = Rig([_pic("camera.a")], ("camera.a",), _store("camera.a"))
    path = rig.full.tree.paths[0]
    assert rig.presenter.set_still(0, 1, 2.0)
    (update,) = rig.updates
    assert update.tree is None and not update.views
    (delta,) = update.deltas
    assert delta.path == path
    assert dict(delta.changes) == {"generation": 1, "has_still": True}
    rig.updates.clear()
    assert rig.presenter.set_still(0, 2, 61.0)
    assert dict(rig.updates[0].deltas[0].changes) == {"generation": 2, "age_text": "1 min"}
    rig.updates.clear()
    assert not rig.presenter.set_still(0, 2, 62.0)  # same text: nothing to send
    assert rig.updates == []
    assert rig.presenter.set_still(0, 0, 0.0)
    assert dict(rig.updates[0].deltas[0].changes) == {
        "generation": 0, "has_still": False, "age_text": ""
    }


def test_set_still_ignores_an_unknown_slot_and_bad_numbers() -> None:
    rig = Rig([_pic("camera.a")], ("camera.a",), _store("camera.a"))
    assert not rig.presenter.set_still(5, 1, 1.0)
    assert not rig.presenter.set_still(-1, 1, 1.0)
    assert not rig.presenter.set_still(0, -1, 1.0)
    assert not rig.presenter.set_still(0, True, 1.0)
    assert not rig.presenter.set_still(0, 1, "x")  # type: ignore[arg-type]
    assert rig.updates == []


def test_a_state_change_keeps_the_still_fields() -> None:
    store = _store("camera.a")
    rig = Rig([_pic("camera.a")], ("camera.a",), store)
    rig.presenter.set_still(0, 3, 90.0)
    rig.updates.clear()
    store._set(EntityState("camera.a", "recording", {"friendly_name": "A"}))
    from hapanel.engine.ha.store import Change

    rig.presenter.on_changes([Change("camera.a", None, store.get("camera.a"))])
    names = {name for u in rig.updates for d in u.deltas for name, _ in d.changes}
    assert names == {"state_text"}
    assert rig.pictures()[0].generation == 3


# --- wanted_stills -----------------------------------------------------------------------------


def _wanted_rig(extra: list[dict[str, Any]] | None = None) -> Rig:
    cameras = [f"camera.c{i}" for i in range(4)]
    cards = [_pic(c) for c in cameras] + (extra or [])
    return Rig(cards, tuple(cameras), _store(*cameras))


def test_wanted_is_every_visible_allowlisted_camera_in_slot_order() -> None:
    rig = _wanted_rig()
    assert rig.presenter.wanted_stills(0.0, 10000.0) == tuple(
        (i, f"camera.c{i}") for i in range(4)
    )


def test_wanted_excludes_cards_off_the_window() -> None:
    rig = _wanted_rig()
    rects = {v.slot: v.rect for v in rig.views()}
    first = rects[0]
    inside = rig.presenter.wanted_stills(first.y, first.height / 2)
    assert inside == ((0, "camera.c0"),)
    below = rects[3]
    assert rig.presenter.wanted_stills(below.y + below.height, 500.0) == ()
    assert rig.presenter.wanted_stills(0.0, 0.0) == ()
    assert rig.presenter.wanted_stills(float("nan"), 100.0) == ()
    # touching the window edge is not intersecting
    assert (0, "camera.c0") not in rig.presenter.wanted_stills(first.y + first.height, 1000.0)


def test_wanted_excludes_non_allowlisted_cameras() -> None:
    cards = [_pic("camera.a"), _pic("camera.b")]
    rig = Rig(cards, ("camera.b",), _store("camera.a", "camera.b"))
    assert [v.allowlisted for v in rig.views()] == [False, True]
    assert rig.presenter.wanted_stills(0.0, 10000.0) == ((1, "camera.b"),)


def test_wanted_excludes_disabled_and_hidden_cards() -> None:
    visibility = [{"condition": "state", "entity": "input_boolean.show", "state": "on"}]
    cards = [
        _pic("camera.a", disabled=True),
        _pic("camera.b", visibility=visibility),
        _pic("camera.c"),
    ]
    store = _store("camera.a", "camera.b", "camera.c")
    store._set(EntityState("input_boolean.show", "off", {}))
    rig = Rig(cards, ("camera.a", "camera.b", "camera.c"), store)
    assert rig.presenter.wanted_stills(0.0, 10000.0) == ((2, "camera.c"),)
    store._set(EntityState("input_boolean.show", "on", {}))
    from hapanel.engine.ha.store import Change

    rig.presenter.on_changes([Change("input_boolean.show", None, store.get("input_boolean.show"))])
    assert {e for _s, e in rig.presenter.wanted_stills(0.0, 10000.0)} == {"camera.b", "camera.c"}


def test_wanted_is_capped_at_the_slot_limit() -> None:
    cameras = [f"camera.c{i}" for i in range(MAX_STILL_SLOTS + 4)]
    rig = Rig([_pic(c) for c in cameras], tuple(cameras), _store(*cameras))
    wanted = rig.presenter.wanted_stills(0.0, 100000.0)
    assert MAX_STILL_SLOTS == 8
    assert wanted == tuple((i, f"camera.c{i}") for i in range(MAX_STILL_SLOTS))


def test_a_picture_with_auto_rows_is_sixteen_by_nine() -> None:
    rig = Rig([_pic("camera.a")], ("camera.a",), _store("camera.a"))
    rect = rig.views()[0].rect
    assert rect.height == pytest.approx(rect.width * 9 / 16, abs=0.01)


def test_a_camera_picture_ignores_aspect_ratio_and_fit_mode() -> None:
    card = _pic("camera.a", aspect_ratio="43%", fit_mode="contain")
    rig = Rig([card], ("camera.a",), _store("camera.a"))
    assert content_height(rig.model.views[0].sections[0].cards[0], 375.0) == 210.94
    (view,) = rig.views()
    assert not hasattr(view, "fit_mode")
    assert view.rect.height == pytest.approx(view.rect.width * 9 / 16, abs=0.01)


# --- the scenario ------------------------------------------------------------------------------


SCENARIO_HASH = "05f0718b5323e59bb94527c6495024c90963dca7e06c021b0561cd63551b411a"


def test_the_scenarios_model_hash_is_unchanged_and_its_picture_is_drawn() -> None:
    scenario = read_scenario(SCENARIO)
    model, digest = _import(scenario.dashboard, scenario.registries, scenario.states)
    assert digest == SCENARIO_HASH
    store = EntityStore()
    store.replace(scenario.snapshot())
    updates: list[PresenterUpdate] = []
    presenter = Presenter(store, scenario.registries, TOKENS, 1920.0, updates.append)
    presenter.on_model(model, digest)
    pictures = [v for v in updates[0].views if isinstance(v, PictureView)]
    assert [(v.slot, v.name, v.allowlisted) for v in pictures] == [(0, "Fixture porch", False)]
    assert presenter.wanted_stills(0.0, 100000.0) == ()  # not on the allowlist
