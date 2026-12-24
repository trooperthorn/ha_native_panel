"""The picture-glance card: view, image slot rule, wanted window and caps (M3.11)."""

from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityState, EntityStore
from hapanel.engine.layout import content_height
from hapanel.engine.present.presenter import (
    MAX_IMAGE_SLOTS,
    MAX_STILL_SLOTS,
    Presenter,
    PresenterUpdate,
)
from hapanel.engine.present.views import (
    MAX_PICTURE_GLANCE_ITEMS,
    NO_SLOT,
    PICTURE_GLANCE_TYPE,
    PictureGlanceView,
    TileView,
    picture_glance_image,
)
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

TOKENS = ThemeTokens()
IMAGE = "/api/image/serve/" + "ab" * 16 + "/512x512"


def _image(n: int) -> str:
    return f"/api/image/serve/{n:032x}/original"


def _glance(*entities: Any, **fields: Any) -> dict[str, Any]:
    return {"type": "picture-glance", "entities": list(entities), **fields}


def _store(**states: str) -> EntityStore:
    store = EntityStore()
    for entity, state in states.items():
        domain, _, name = entity.partition("__")
        store._set(EntityState(f"{domain}.{name}", state, {"friendly_name": name.title()}))
    return store


class Rig:
    def __init__(
        self,
        cards: list[dict[str, Any]],
        store: EntityStore | None = None,
        allow: tuple[str, ...] = (),
        codepoints: dict[str, int] | None = None,
        states: dict[str, Any] | None = None,
    ) -> None:
        raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
            {"type": "grid", "cards": cards}]}]}
        self.model, self.digest = _import(raw, Registries(), states or {})
        self.store = store if store is not None else EntityStore()
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            self.store, Registries(), TOKENS, 1000.0, self.updates.append,
            camera_allowlist=allow, codepoints=codepoints,
        )
        self.presenter.on_model(self.model, self.digest)
        self.full = self.updates.pop()

    def views(self) -> list[PictureGlanceView]:
        return [v for v in self.full.views if isinstance(v, PictureGlanceView)]

    def node(self, index: int = 0) -> Any:
        return self.model.views[0].sections[0].cards[index]


# --- the view ----------------------------------------------------------------------------------


def test_title_items_and_type() -> None:
    store = _store(light__porch="on", switch__fan="off")
    rig = Rig([_glance("light.porch", {"entity": "switch.fan", "name": "Fan"}, title=" Porch ",
                       show_state=True)],
              store, codepoints={"image-off-outline": 0xF11D1})
    (view,) = rig.views()
    assert view.type == PICTURE_GLANCE_TYPE == "picture_glance"
    assert view.title == "Porch"
    assert [(i.name, i.state_text) for i in view.items] == [("Porch", "On"), ("Fan", "Off")]
    assert view.interactive is False
    assert (view.slot, view.generation, view.has_still) == (NO_SLOT, 0, False)
    assert view.icon_glyph == chr(0xF11D1)
    assert rig.full.tree.types == ("picture_glance",)


def test_off_and_unavailable_use_the_disabled_colours_never_red() -> None:
    store = _store(switch__fan="off", switch__gone="unavailable")
    rig = Rig([_glance("switch.fan", "switch.gone", "switch.missing", show_state=True)], store)
    (view,) = rig.views()
    off, gone, missing = view.items
    assert (off.icon_color, off.state_color) == (TOKENS.state_icon, TOKENS.disabled_text)
    assert missing.state_text == "Unavailable"
    for item in (gone, missing):
        assert item.state_color == TOKENS.disabled_text
        assert item.icon_color == TOKENS.state_icon
    assert "#f44336" not in repr(view).lower()


@pytest.mark.parametrize(
    ("card", "entity", "shown"),
    [(None, None, False), (False, None, False), (True, None, True),
     (None, True, True), (None, 1, False), (True, False, True)],
)
def test_a_state_text_needs_show_state_true_on_the_card_or_the_entity(
    card: Any, entity: Any, shown: bool
) -> None:
    element: dict[str, Any] = {"entity": "light.porch"}
    if entity is not None:
        element["show_state"] = entity
    fields = {} if card is None else {"show_state": card}
    (view,) = Rig([_glance(element, **fields)], _store(light__porch="on")).views()
    assert view.items[0].state_text == ("On" if shown else "")
    assert view.items[0].icon


def test_the_item_count_is_capped_and_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    from hapanel.engine.present import views as views_module

    views_module._logged.discard("picture_glance_cut")  # noqa: SLF001
    entities = [f"light.l{i}" for i in range(MAX_PICTURE_GLANCE_ITEMS + 5)]
    with caplog.at_level("WARNING"):
        rig = Rig([_glance(*entities)])
        rig.presenter.relayout()
    (view,) = rig.views()
    assert len(view.items) == MAX_PICTURE_GLANCE_ITEMS
    cut = [r for r in caplog.records if "picture-glance entities cut" in r.getMessage()]
    assert len(cut) == 1
    assert "light.l" not in cut[0].getMessage()


def test_hostile_names_stay_literal() -> None:
    hostile = "<b>x</b>{{ 1 }}\u0007"
    store = EntityStore()
    store._set(EntityState("light.a", "on", {"friendly_name": hostile}))
    rig = Rig([_glance("light.a", title="<i>t</i>")], store)
    (view,) = rig.views()
    assert view.title == "<i>t</i>"
    assert view.items[0].name.startswith("<b>x</b>{{ 1 }}")
    assert "\u0007" not in view.items[0].name


# --- the image rule ----------------------------------------------------------------------------


def _node(**fields: Any) -> Any:
    return Rig([_glance("light.a", **fields)]).node()


def test_a_valid_path_is_the_image() -> None:
    assert picture_glance_image(_node(image=IMAGE)) == IMAGE


@pytest.mark.parametrize(
    "image",
    [
        "/local/car.jpg",
        "media-source://media_source/local/car.jpg",
        "https://example.com" + IMAGE,
        IMAGE + "?x=1",
        IMAGE + "\n",
        "/api/image/serve/../../x/original",
        "/api/image/serve/" + "AB" * 16 + "/512x512",
        "/api/image/serve/" + "ab" * 16 + "/1024x1024",
        "/api/camera_proxy/camera.porch",
    ],
)
def test_each_refused_image_form_gives_no_slot(image: str) -> None:
    rig = Rig([_glance("light.a", image=image)])
    (view,) = rig.views()
    assert view.slot == NO_SLOT
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ()
    assert rig.presenter.set_still(0, 1, 0.0) is False


def test_no_image_gives_no_slot() -> None:
    rig = Rig([_glance("light.a")])
    assert rig.views()[0].slot == NO_SLOT


@pytest.mark.parametrize(
    "extra",
    [{"camera_image": "camera.porch"}, {"image_entity": "image.car"},
     {"state_image": {"on": "/local/a.jpg"}}],
)
def test_camera_image_image_entity_and_state_image_take_precedence(extra: dict[str, Any]) -> None:
    rig = Rig([_glance("light.a", image=IMAGE, **extra)])
    assert picture_glance_image(rig.node()) is None
    assert rig.views()[0].slot == NO_SLOT
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ()


def test_the_image_path_may_come_as_a_media_content_id_map() -> None:
    rig = Rig([_glance("light.a", image={"media_content_id": IMAGE})])
    assert picture_glance_image(rig.node()) == IMAGE


# --- still arrival -----------------------------------------------------------------------------


def test_a_still_arrival_emits_only_has_still_and_generation() -> None:
    rig = Rig([_glance("light.a", image=IMAGE)])
    path = rig.full.tree.paths[0]
    assert rig.views()[0].slot == 0
    assert rig.presenter.set_still(0, 3, 1.0)
    (update,) = rig.updates
    assert update.tree is None and not update.views
    (delta,) = update.deltas
    assert delta.path == path
    assert dict(delta.changes) == {"generation": 3, "has_still": True}


def test_a_pure_age_update_sends_no_delta() -> None:
    rig = Rig([_glance("light.a", image=IMAGE)])
    assert rig.presenter.set_still(0, 3, 1.0)
    rig.updates.clear()
    assert rig.presenter.set_still(0, 3, 4000.0) is False
    assert rig.updates == []


def test_a_rebuilt_view_keeps_the_generation() -> None:
    rig = Rig([_glance("light.a", image=IMAGE)])
    rig.presenter.set_still(0, 5, 0.0)
    update = rig.presenter.snapshot()
    assert update is not None
    (view,) = [v for v in update.views if isinstance(v, PictureGlanceView)]
    assert (view.generation, view.has_still) == (5, True)


# --- wanted ------------------------------------------------------------------------------------


def test_the_image_is_wanted_while_shown_and_independent_of_the_camera_allowlist() -> None:
    rig = Rig([_glance("light.a", image=IMAGE)], allow=())
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ((0, IMAGE),)
    assert rig.presenter.wanted_stills(50000.0, 100.0) == ()  # outside the window
    assert rig.presenter.wanted_stills(0.0, 0.0) == ()


def test_a_disabled_card_is_not_wanted() -> None:
    rig = Rig([_glance("light.a", image=IMAGE, disabled=True)])
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ()


def test_images_follow_the_cameras_and_are_capped() -> None:
    cameras = [f"camera.c{i}" for i in range(MAX_STILL_SLOTS)]
    cards: list[dict[str, Any]] = [_glance("light.a", image=_image(i)) for i in range(8)]
    cards += [{"type": "picture-entity", "entity": c} for c in cameras]
    rig = Rig(cards, allow=tuple(cameras))
    wanted = rig.presenter.wanted_stills(0.0, 1000000.0)
    assert MAX_IMAGE_SLOTS == 6
    assert [src for _slot, src in wanted[:MAX_STILL_SLOTS]] == cameras  # all eight cameras
    assert [src for _slot, src in wanted[MAX_STILL_SLOTS:]] == [_image(i) for i in range(6)]
    assert len(wanted) == MAX_STILL_SLOTS + MAX_IMAGE_SLOTS
    assert [slot for slot, _ in wanted[MAX_STILL_SLOTS:]] == [0, 1, 2, 3, 4, 5]


def test_an_auto_row_picture_glance_is_sixteen_by_nine() -> None:
    rig = Rig([_glance("light.a")])
    rect = rig.views()[0].rect
    assert rect.height == pytest.approx(rect.width * 9 / 16, abs=0.01)


# --- aspect_ratio and fit_mode -----------------------------------------------------------------


def test_the_height_follows_aspect_ratio() -> None:
    card = _glance("light.a", image=IMAGE, aspect_ratio="43%", fit_mode="contain")
    rig = Rig([card])
    assert content_height(rig.node(), 375.0) == 161.25
    rect = rig.views()[0].rect
    assert rect.height == pytest.approx(rect.width * 0.43, abs=0.01)


@pytest.mark.parametrize(
    ("ratio", "height"),
    [
        ("16x9", 210.94),
        ("16:9", 210.94),
        (" 16 x 9 ", 210.94),
        ("16:9:4", 210.94),
        ("16x9x4", 210.94),
        ("43%", 161.25),
        ("1.78", 210.67),
        ("1.78x1", 210.67),
        ("1.78:1", 210.67),
        ("4x3", 281.25),
        ("1x1", 375.0),
    ],
)
def test_aspect_ratio_takes_the_frontend_grammar(ratio: str, height: float) -> None:
    assert content_height(_node(aspect_ratio=ratio), 375.0) == height


@pytest.mark.parametrize(
    "ratio",
    ["", "wide", "x9", "16x", "0%", "-43%", "16x0", "0x9", "nan", "inf", "Infinity%", "1e999",
     "1_6x9", "1" * 33, "1e-308x1e308"],
)
def test_an_invalid_aspect_ratio_keeps_sixteen_by_nine(ratio: str) -> None:
    assert content_height(_node(aspect_ratio=ratio), 375.0) == 210.94


@pytest.mark.parametrize(
    ("ratio", "height"),
    [
        ("100000%", 1500.0),  # at most four times the width
        ("1x1e308", 1500.0),
        ("0.0001%", 48.0),  # at least the frontend card's own min-height
        ("1e308x1e-308", 48.0),  # the quotient underflows to 0
    ],
)
def test_an_absurd_aspect_ratio_stays_within_the_bounds(ratio: str, height: float) -> None:
    assert content_height(_node(aspect_ratio=ratio), 375.0) == height


def test_the_bounds_apply_only_to_a_parsed_aspect_ratio() -> None:
    assert content_height(_node(), 40.0) == 22.5
    assert content_height(_node(aspect_ratio="wide"), 40.0) == 22.5
    assert content_height(_node(aspect_ratio="16x9"), 40.0) == 48.0
    assert content_height(_node(aspect_ratio="16x9"), 0.0) == 48.0  # never zero


def test_grid_rows_in_a_section_ignore_aspect_ratio() -> None:
    card = _glance("light.a", aspect_ratio="43%", grid_options={"rows": 4})
    assert Rig([card]).views()[0].rect.height == 230.0


def test_a_picture_glance_in_a_stack_follows_aspect_ratio_even_with_grid_rows() -> None:
    card = _glance("light.a", aspect_ratio="43%", grid_options={"rows": 4})
    rig = Rig([{"type": "vertical-stack", "cards": [card]}])
    (view,) = rig.views()
    assert view.rect.height == pytest.approx(view.rect.width * 0.43, abs=0.01)


@pytest.mark.parametrize(
    ("fields", "fit_mode"),
    [
        ({"fit_mode": "contain"}, "contain"),
        ({"fit_mode": "fill"}, "fill"),
        ({"fit_mode": "cover"}, "cover"),
        ({}, "cover"),
        ({"fit_mode": "Contain"}, "cover"),
        ({"fit_mode": "stretch"}, "cover"),
    ],
)
def test_the_view_carries_the_fit_mode(fields: dict[str, Any], fit_mode: str) -> None:
    (view,) = Rig([_glance("light.a", **fields)]).views()
    assert view.fit_mode == fit_mode


# --- a person's photo on a tile ------------------------------------------------------------------


def _person(picture: object, **fields: Any) -> Rig:
    store = EntityStore()
    store._set(EntityState("person.a", "home", {"entity_picture": picture}))
    config = {"type": "tile", "entity": "person.a", "show_entity_picture": True, **fields}
    return Rig([config], store)


def test_a_tile_shows_its_persons_photo_once_it_is_there() -> None:
    rig = _person(IMAGE)
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ((0, IMAGE),)
    (tile,) = [v for v in rig.full.views if isinstance(v, TileView)]
    assert (tile.slot, tile.has_still) == (0, False)
    assert rig.presenter.set_still(0, 3, 0.0)
    assert dict(rig.updates[-1].deltas[0].changes) == {"has_still": True}
    rig.store._set(EntityState("person.a", "home", {}))  # the photo was removed
    rig.presenter.on_changes([Change("person.a", ChangeKind.CHANGED)])
    assert dict(rig.updates[-1].deltas[0].changes) == {"has_still": False, "slot": NO_SLOT}
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ()


@pytest.mark.parametrize(
    "rig",
    [
        _person(IMAGE, show_entity_picture=False),
        _person("/local/a.png"),
        _person("https://example.com/a.png"),
        _person({"media_content_id": IMAGE}),
        _person(None),
    ],
)
def test_any_other_picture_is_not_fetched(rig: Rig) -> None:
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ()


def test_a_new_photo_never_starts_with_the_old_one() -> None:
    rig = _person(IMAGE)
    assert rig.presenter.set_still(0, 3, 0.0)
    rig.store._set(EntityState("person.a", "home", {"entity_picture": _image(7)}))
    rig.presenter.on_changes([Change("person.a", ChangeKind.CHANGED)])
    assert dict(rig.updates[-1].deltas[0].changes) == {"has_still": False, "slot": 1}
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ((1, _image(7)),)
    assert not rig.presenter.set_still(0, 4, 0.0)  # the old photo's slot is nobody's now
    assert rig.presenter.set_still(1, 5, 0.0)


def test_a_list_that_moves_up_does_not_show_the_leavers_face_beside_the_next_name() -> None:
    store = EntityStore()
    for name, picture in (("a", _image(1)), ("b", _image(2))):
        attributes = {"entity_picture": picture, "friendly_name": name}
        store._set(EntityState(f"person.{name}", "home", attributes))
    rig = Rig([{
        "type": "custom:auto-entities", "card": {"type": "grid"}, "card_param": "cards",
        "filter": {"include": [{"domain": "person", "state": "home", "options": {
            "type": "tile", "show_entity_picture": True}}]},
    }], store, states={f"person.{n}": store.get(f"person.{n}") for n in "ab"})
    wanted = dict(rig.presenter.wanted_stills(0.0, 100000.0))
    assert sorted(wanted.values()) == [_image(1), _image(2)]
    for slot in wanted:
        assert rig.presenter.set_still(slot, slot + 1, 0.0)
    store._set(EntityState("person.a", "not_home", {"entity_picture": _image(1)}))
    rig.presenter.on_changes([Change("person.a", ChangeKind.CHANGED)])
    ((slot, source),) = rig.presenter.wanted_stills(0.0, 100000.0)
    assert source == _image(2) and slot not in wanted
    (moved,) = [dict(d.changes) for d in rig.updates[-1].deltas if "name" in dict(d.changes)]
    assert moved["has_still"] is False and moved["slot"] == slot


# --- album art on a media player -----------------------------------------------------------------

PLAYER = {"type": "custom:mini-media-player", "entity": "media_player.den"}


def _playing(store: EntityStore, song: str | None, state: str = "playing") -> None:
    url = f"/api/media_player_proxy/media_player.den?token=secret&cache={song}"
    store.apply({"a": {"media_player.den": {
        "s": state, "a": {} if song is None else {"entity_picture": url}, "lc": 1.0}}})


def _changed(rig: Rig) -> dict[str, Any]:
    rig.updates.clear()
    rig.presenter.on_changes([Change("media_player.den", ChangeKind.CHANGED)])
    return dict(rig.updates[-1].deltas[0].changes) if rig.updates else {}


def test_a_player_wants_its_art_and_a_new_song_never_keeps_the_old_one() -> None:
    store = EntityStore()
    _playing(store, "1")
    rig = Rig([PLAYER], store)
    ((slot, first),) = rig.presenter.wanted_stills(0.0, 100000.0)
    assert first.startswith("media_player.den#") and "secret" not in first
    assert rig.presenter.set_still(slot, 3, 0.0)
    assert dict(rig.updates[-1].deltas[0].changes) == {"has_still": True, "generation": 3}
    assert _changed(rig) == {}  # the same picture

    _playing(store, "2")
    assert _changed(rig) == {"has_still": False, "generation": 0}
    ((same, second),) = rig.presenter.wanted_stills(0.0, 100000.0)
    assert same == slot and second != first  # a long evening uses one slot
    assert rig.presenter.set_still(slot, 4, 0.0)
    assert dict(rig.updates[-1].deltas[0].changes) == {"has_still": True, "generation": 4}

    _playing(store, "2", "off")
    assert _changed(rig)["has_still"] is False
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ()
    _playing(store, None)
    _changed(rig)
    assert rig.presenter.wanted_stills(0.0, 100000.0) == ()


def test_only_a_shown_player_wants_its_art() -> None:
    store = EntityStore()
    _playing(store, "1")
    hidden = {**PLAYER, "visibility": [
        {"condition": "state", "entity": "media_player.den", "state": "off"}]}
    assert Rig([hidden], store).presenter.wanted_stills(0.0, 100000.0) == ()
    assert Rig([PLAYER], store).presenter.wanted_stills(5000.0, 100.0) == ()
