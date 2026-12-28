"""`present.home_live`: what the home view shows of the states of the plan's devices. Pure, no
network; every room, device and entity is invented."""

import math
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.ha.plan import MAX_RECTS, Plan, PlanItem, PlanLevel, PlanRect, PlanRoom
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.importer.cards import HOME_CARD
from hapanel.engine.importer.entities import extract_entities
from hapanel.engine.present.home import build_scene, home_fields
from hapanel.engine.present.home_live import (
    CEILING,
    MARK_SIZE,
    MARK_TOUCH,
    MAX_GLOWS,
    MIN_LEVEL,
    SCREEN_LIGHT,
    WARM,
)
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.taps import item_taps
from hapanel.engine.present.views import HomeView
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

REGISTRIES = Registries.from_payloads(areas=[
    {"area_id": "den", "name": "Den", "temperature_entity_id": "sensor.den_heat"},
    {"area_id": "loft", "name": "Loft"},
])
# The den is 6 by 4 metres, the loft beside it is an L.
ROOMS = (
    PlanRoom("r1", "den", "room", "wood", (PlanRect(0, 0, 6, 4),), ()),
    PlanRoom("r2", "loft", "room", "tile", (PlanRect(6, 0, 4, 4), PlanRect(6, 4, 2, 2)), ()),
)


def item(
    kind: str, x: float, z: float, *entities: str, y: float = 0.0, rot: float = 0.0,
    length: float | None = None, wall: bool = False,
) -> PlanItem:
    return PlanItem(kind, x, y, z, rot, length, wall, entities)


class Rig:
    """The home card of one plan in a presenter of its own."""

    def __init__(
        self, *items: PlanItem, states: dict[str, Any], focus: str = "",
        rooms: tuple[PlanRoom, ...] = ROOMS, registries: Registries = REGISTRIES,
    ) -> None:
        self.store = EntityStore()
        self.apply({"a": {e: self.record(v) for e, v in states.items()}})
        fields = home_fields(
            build_scene(Plan((PlanLevel(0, rooms, (), items),))), registries, True, focus
        )
        raw = {"views": [{"type": "sections", "sections": [
            {"type": "grid", "cards": [{"type": HOME_CARD, **fields}]},
        ]}]}
        model, digest = _import(raw, registries, {})
        (self.node,) = list(model.live_nodes())
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            self.store, registries, ThemeTokens(), 900.0, self.updates.append
        )
        self.presenter.on_model(model, digest)

    @staticmethod
    def record(value: Any) -> dict[str, Any]:
        state, attributes = value if isinstance(value, tuple) else (value, {})
        return {"s": state, "a": attributes, "c": "ctx", "lc": 1.0}

    def apply(self, event: dict[str, Any]) -> Any:
        return self.store.apply(event)

    @property
    def view(self) -> HomeView:
        (view,) = self.updates[0].views
        assert isinstance(view, HomeView)
        return view

    def change(self, entity_id: str, state: str, **attributes: Any) -> dict[str, Any]:
        """The fields that one new state changes."""
        before = len(self.updates)
        self.presenter.on_changes(self.apply(
            {"c": {entity_id: {"+": {"s": state, "a": attributes, "lc": 2.0}}}}
        ))
        changes: dict[str, Any] = {}
        for update in self.updates[before:]:
            assert update.tree is None
            for delta in update.deltas:
                changes.update(delta.changes)
        return changes


def test_a_lamp_glows_in_its_own_colour_and_lights_the_floor_of_its_room_only() -> None:
    rig = Rig(
        item("pendant", 5, 2, "light.den"), item("downlight", 9, 2, "switch.loft"),
        states={
            "light.den": ("on", {"rgb_color": (255, 0, 0), "brightness": 51}),
            "switch.loft": "off",
        },
    )
    on, off = rig.view.home_lamps
    assert (on.x, on.y, on.z, on.color, on.level) == (5, CEILING, 2, "#ff7f7f", 0.2)
    assert off.level == 0
    lit, dark = rig.view.home_glows
    assert (lit.color, lit.level, dark.level) == ("#ff0000", 0.2, 0)
    # The light reaches 2.6 m, and the wall of the den is 1 m to the right of the lamp.
    assert (lit.x - lit.w / 2, lit.x + lit.w / 2) == pytest.approx((2.4, 6.0))
    assert (lit.z - lit.d / 2, lit.z + lit.d / 2) == pytest.approx((0.0, 4.0))
    # The lamp is where the middle of the round light falls on the rectangle.
    assert lit.u + lit.su * (5 - 2.4) / lit.w == pytest.approx(0.5)
    assert lit.v + lit.sv * (4 - 2) / lit.d == pytest.approx(0.5)


def test_a_lamp_in_an_l_shaped_room_lights_both_parts() -> None:
    rig = Rig(item("ceilingLight", 7, 3.5, "light.loft"), states={"light.loft": "on"})
    main, part = rig.view.home_glows
    assert (main.z + main.d / 2, part.z - part.d / 2) == pytest.approx((4.0, 4.0))
    assert (main.color, main.level) == (WARM, 1.0) == (part.color, part.level)


@pytest.mark.parametrize(("state", "level", "color"), [
    ("off", 0.0, WARM), ("unavailable", 0.0, WARM), ("unknown", 0.0, WARM), ("on", 1.0, WARM),
    (("on", {"brightness": 1}), MIN_LEVEL, WARM),
    (("on", {"brightness": None, "rgb_color": None}), 1.0, WARM),
    (("on", {"brightness": "x", "rgb_color": [1, 2]}), 1.0, WARM),
    (("on", {"brightness": 9999, "rgb_color": [1, 2, 300]}), 1.0, WARM),
    (("on", {"brightness": 255, "rgb_color": [0, 128, 255]}), 1.0, "#0080ff"),
])
def test_what_a_lamp_reads_of_its_light(state: Any, level: float, color: str) -> None:
    rig = Rig(item("floorLamp", 2, 2, "light.den"), states={"light.den": state})
    (glow,) = rig.view.home_glows
    assert (glow.level, glow.color) == (level, color)


def test_the_light_of_another_device_is_a_lamp_and_its_length_is_drawn() -> None:
    rig = Rig(
        item("ceilingFan", 2, 2, "fan.den", "light.den_fan"),
        item("ledStrip", 3, 0.2, "light.strip", y=0.5, length=4.0, rot=math.pi / 2),
        item("trackLight", 3, 3, "light.gone"),
        states={"fan.den": "off", "light.den_fan": "on", "light.strip": "on"},
    )
    fan, strip, gone = rig.view.home_lamps
    assert (fan.level, strip.level, gone.level) == (1.0, 1.0, 0.0)
    assert (strip.sx, strip.y, strip.yaw) == (4.0, 1.7, pytest.approx(90.0))


@pytest.mark.parametrize(("tv", "box", "on"), [
    ("off", "idle", False),  # the streaming box idles, the television is off
    ("off", "playing", True), ("on", "off", True), ("idle", "off", True),
    ("standby", "standby", False), ("unavailable", "off", False),
])
def test_a_television_is_lit_while_it_is_on_or_something_plays(
    tv: str, box: str, on: bool
) -> None:
    rig = Rig(
        item("tv", 3, 0.1, "media_player.tv", "media_player.box", wall=True),
        states={"media_player.tv": tv, "media_player.box": box},
    )
    (screen,), (glow,) = rig.view.home_screens, rig.view.home_glows
    assert (screen.on, screen.y) == (on, 1.3)
    assert (glow.color, glow.level > 0) == (SCREEN_LIGHT, on)
    assert glow.z > screen.z  # on the floor in front of it


@pytest.mark.parametrize("extra", ["switch.plug", "remote.box", "light.behind"])
def test_the_plug_or_remote_of_a_television_does_not_light_it(extra: str) -> None:
    rig = Rig(
        item("tv", 3, 0.1, "media_player.tv", extra),
        states={"media_player.tv": "off", extra: "on"},
    )
    (screen,) = rig.view.home_screens
    assert not screen.on and rig.view.home_lamps == ()


@pytest.mark.parametrize(("entities", "states", "on"), [
    (("sensor.power", "switch.lamp"), {"sensor.power": "0.0", "switch.lamp": "off"}, False),
    (("sensor.power", "switch.lamp"), {"sensor.power": "9.0", "switch.lamp": "on"}, True),
    (("binary_sensor.motion", "switch.lamp"),
     {"binary_sensor.motion": "on", "switch.lamp": "off"}, False),
    (("scene.evening",), {"scene.evening": "unknown"}, False),
    (("climate.fire",), {"climate.fire": "heat"}, True),
])
def test_a_lamp_without_a_light_follows_what_can_be_switched(
    entities: tuple[str, ...], states: dict[str, Any], on: bool
) -> None:
    (lamp,) = Rig(item("fireplace", 2, 2, *entities), states=states).view.home_lamps
    assert (lamp.level > 0) == on


def test_the_light_of_the_last_lamp_is_drawn_when_there_are_too_many() -> None:
    items = [item("ceilingLight", 7, 3.5, "light.off") for _ in range(MAX_GLOWS - 1)]
    rig = Rig(*items, item("ceilingLight", 7, 3.5, "light.on"),
              states={"light.off": "off", "light.on": "on"})
    glows = rig.view.home_glows
    assert len(glows) == MAX_GLOWS and sum(glow.level > 0 for glow in glows) == 2


def test_a_new_state_changes_only_what_it_shows() -> None:
    rig = Rig(
        item("pendant", 2, 2, "light.den"), item("tv", 4, 0.1, "media_player.tv"),
        states={"light.den": "off", "media_player.tv": "off", "sensor.den_heat": (
            "20.6", {"device_class": "temperature"})},
    )
    assert rig.change("light.den", "on").keys() == {"home_lamps", "home_glows", "home_labels"}
    assert rig.change("light.den", "on", brightness=128).keys() == {"home_lamps", "home_glows"}
    assert rig.change("media_player.tv", "playing").keys() == {
        "home_glows", "home_screens", "home_marks",
    }
    assert rig.change("sensor.den_heat", "20.8", device_class="temperature") == {}
    changed = rig.change("sensor.den_heat", "25", device_class="temperature")
    assert [label.detail for label in changed.pop("home_labels")][0] == "25\u00b0"
    assert not changed


def test_labels_name_the_linked_rooms_with_their_air() -> None:
    heat, damp = {"device_class": "temperature"}, {"device_class": "humidity"}
    rig = Rig(
        item("pendant", 2, 2, "light.den"),
        item("tempSensor", 7, 1, "sensor.loft_a", "sensor.loft_damp"),
        item("airQuality", 8, 1, "sensor.loft_b"),
        item("fridge", 8, 2, "switch.fridge", "sensor.fridge_heat"),
        states={
            "light.den": "on", "sensor.den_heat": ("21.4", heat), "sensor.loft_a": ("19", heat),
            "sensor.loft_b": ("22", heat), "sensor.loft_damp": ("44.6", damp),
            "sensor.fridge_heat": ("4", heat), "switch.fridge": "off",
        },
        rooms=(*ROOMS, PlanRoom("r3", None, "room", "wood", (PlanRect(0, 4, 6, 4),), ())),
    )
    den, loft = rig.view.home_labels
    assert (den.name, den.detail, den.lit) == ("Den", "21\u00b0", True)
    assert (loft.name, loft.detail, loft.lit) == ("Loft", "20\u00b0  45%", False)


def test_each_reading_falls_back_alone_and_an_item_counts_once() -> None:
    heat, damp = {"device_class": "temperature"}, {"device_class": "humidity"}
    rig = Rig(
        item("thermostat", 2, 2, "sensor.den_wall", "sensor.den_damp"),
        item("weatherStation", 8, 2, "sensor.air", "sensor.dew_point", "sensor.chill"),
        states={
            "sensor.den_heat": ("21", heat), "sensor.den_wall": ("30", heat),
            "sensor.den_damp": ("45", damp), "sensor.air": ("80", heat),
            "sensor.dew_point": ("50", heat), "sensor.chill": ("70", heat),
        },
    )
    assert [label.detail for label in rig.view.home_labels] == ["21\u00b0  45%", "80\u00b0"]


@pytest.mark.parametrize("state", ["unavailable", "unknown", "nan", "inf", "1e308", ""])
def test_a_sensor_without_a_number_shows_nothing(state: str) -> None:
    rig = Rig(states={"sensor.den_heat": (state, {"device_class": "temperature"})})
    assert [label.detail for label in rig.view.home_labels] == ["", ""]


def _overlap(a: tuple[float, float, float], b: tuple[float, float, float]) -> bool:
    return abs(a[0] - b[0]) < (a[2] + b[2]) / 2 and abs(a[1] - b[1]) < (a[2] + b[2]) / 2


def test_the_whole_house_marks_what_is_open_detected_or_running() -> None:
    door, motion = {"device_class": "door"}, {"device_class": "motion"}
    rig = Rig(
        item("door", 1, 0.2, "binary_sensor.front"), item("door", 3, 0.2, "binary_sensor.back"),
        item("motionSensor", 5, 1, "binary_sensor.motion"),
        item("plug", 5, 3, "binary_sensor.plug"), item("window", 0.2, 2, "cover.shade"),
        item("garageDoor", 9, 0.2, "cover.garage"), item("speaker", 8, 2, "media_player.box"),
        item("camera", 8, 3, "camera.yard"), item("tempSensor", 7, 1, "sensor.loft"),
        item("pendant", 3, 2, "light.den"), item("doorLock", 1, 3, "lock.front"),
        states={
            "binary_sensor.front": ("on", door), "binary_sensor.back": ("off", door),
            "binary_sensor.motion": ("on", motion),
            "binary_sensor.plug": ("on", {"device_class": "plug"}),
            "cover.shade": ("open", {"device_class": "shade"}),
            "cover.garage": ("open", {"device_class": "garage"}), "media_player.box": "idle",
            "camera.yard": "streaming", "sensor.loft": "20", "light.den": "on",
            "lock.front": "unlocked",
        },
    )
    marks = rig.view.home_marks
    assert len(marks) == 4  # the front door, motion, the garage door and the lock
    assert all(m.active and m.index == -1 and m.size == MARK_SIZE for m in marks)
    assert set(item_taps(rig.node, rig.store)) == set(range(3))  # the rooms' rectangles only
    assert len(rig.change("media_player.box", "playing")["home_marks"]) == 5


def test_a_focused_room_shows_all_its_devices_and_each_takes_a_tap() -> None:
    items = [
        item("wallSwitch", 2, 2, f"switch.s{n}", f"sensor.s{n}") for n in range(4)  # one place
    ]
    rig = Rig(
        *items, item("plug", 5, 3, "switch.gone"), item("wallSwitch", 8, 2, "switch.loft"),
        item("window", 1, 0.2, "switch.s0"),  # the same entity again: one mark
        states={f"switch.s{n}": "off" for n in range(4)} | {"switch.loft": "off"}, focus="den",
    )
    marks = rig.view.home_marks
    assert [m.index for m in marks] == [*range(MAX_RECTS, MAX_RECTS + 4), -1]
    assert all(m.size == MARK_TOUCH and not m.active for m in marks)
    spots = [(m.x, m.y, m.size) for m in marks]
    assert not any(_overlap(a, b) for i, a in enumerate(spots) for b in spots[:i])
    taps = item_taps(rig.node, rig.store)
    tap = taps[marks[1].index]
    assert tap.spec is not None and tap.key == marks[1].key
    assert (tap.spec.kind, tap.spec.entity_id) == ("more_info", "switch.s1")
    assert taps[MAX_RECTS + 4].spec is None and MAX_RECTS + 5 not in taps


def test_the_icon_of_a_focused_room_is_of_the_entity_its_tap_opens() -> None:
    motion = {"device_class": "motion"}
    rig = Rig(
        item("wallSwitch", 2, 2, "switch.a", "binary_sensor.m"),
        item("stove", 4, 2, "switch.b", "binary_sensor.m"),
        states={"switch.a": "off", "switch.b": "off", "binary_sensor.m": ("off", motion)},
        focus="den",
    )
    before = rig.view.home_marks
    assert [m.index for m in before] == [MAX_RECTS, MAX_RECTS + 1]
    # The motion that both are linked to takes neither icon away nor shows as theirs.
    assert "home_marks" not in rig.change("binary_sensor.m", "on", **motion)
    (first, second) = rig.change("switch.b", "on")["home_marks"]
    assert (first.active, second.active) == (False, True)
    spec = item_taps(rig.node, rig.store)[second.index].spec
    assert spec is not None and spec.entity_id == "switch.b"


def test_labels_and_marks_stay_on_the_card_and_never_cover_a_label() -> None:
    small = tuple(
        PlanRoom(f"s{n}", f"a{n}", "room", "wood", (PlanRect(n * 0.8, 0, 0.8, 0.8),), ())
        for n in range(20)
    )
    registries = Registries.from_payloads(
        areas=[{"area_id": f"a{n}", "name": f"A long room name {n}"} for n in range(20)]
    )
    rig = Rig(
        *(item("fan", n * 0.8 + 0.4, 0.4, f"fan.f{n}") for n in range(20)),
        states={f"fan.f{n}": "on" for n in range(20)}, rooms=small, registries=registries,
    )
    view = rig.view
    assert 0 < len(view.home_labels) < 20 and len(view.home_marks) == 20
    for spot in (*view.home_labels, *view.home_marks):
        assert abs(spot.x) < view.rect.width / 2 and abs(spot.y) < view.rect.height / 2


def test_a_device_outside_every_room_and_one_on_its_edge() -> None:
    rig = Rig(
        item("gardenLight", 30, 30, "light.far"), item("wallLight", -0.3, 2, "light.edge"),
        states={"light.far": "on", "light.edge": "on"},
    )
    assert len(rig.view.home_lamps) == 2 and len(rig.view.home_glows) == 1
    assert rig.node.fields["devices"][0]["room"] == ""
    assert rig.node.fields["devices"][1]["room"] == "r1"


def test_every_device_and_climate_entity_is_a_reference_of_the_card() -> None:
    rig = Rig(item("tv", 3, 0.1, "media_player.tv", "remote.tv"), states={})
    assert set(rig.node.entity_refs) == {"media_player.tv", "remote.tv", "sensor.den_heat"}
    refs = extract_entities(HOME_CARD, {"devices": [{"entities": ["no id", 7]}, 3], "rooms": 5})
    assert not refs.ids


def test_a_card_written_in_a_dashboard_is_cleaned() -> None:
    room = {"id": "a", "area": "den", "name": 5 * "Long name ", "x": 0, "z": 0, "w": 9, "d": 9}
    good = {"kind": "pendant", "room": "a", "entities": ["light.den"], "x": 1, "y": 0, "z": 1,
            "rot": 0}
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [{
        "type": HOME_CARD, "boxes": [{"x": 4, "y": 0, "z": 4, "sx": 9, "sy": 1, "sz": 9}],
        "rooms": [room, {"id": "b"}],
        "devices": [good, {**good, "entities": []}, {**good, "entities": [3]}, {"kind": "tv"},
                    {**good, "x": 1e12, "len": 1e12, "kind": "ledStrip"}],
    }]}]}]}
    model, digest = _import(raw, REGISTRIES, {})
    updates: list[PresenterUpdate] = []
    Presenter(EntityStore(), REGISTRIES, ThemeTokens(), 500.0, updates.append).on_model(
        model, digest
    )
    (view,) = updates[-1].views
    assert isinstance(view, HomeView)
    assert [(lamp.x, lamp.sx) for lamp in view.home_lamps] == [(1, 0.4), (500.0, 500.0)]
    assert [label.name for label in view.home_labels] == ["Long name Long name L..."]


def test_the_glow_picture_is_shipped_and_ends_before_its_edge() -> None:
    """HomeScene.qml loads one picture: white, its alpha round and 0 at every edge."""
    import struct
    import zlib

    root = Path(__file__).parents[1]
    data = (root / "src/hapanel/ui/qml/cards/glow.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n" and '"qml/**/*.png"' in (
        root / "pyproject.toml").read_text(encoding="utf-8")
    width, height, depth, colour = struct.unpack(">IIBB", data[16:26])
    assert (width, height, depth, colour) == (64, 64, 8, 4)  # grey and alpha
    at = data.index(b"IDAT")
    raw = zlib.decompress(data[at + 4:at + 4 + struct.unpack(">I", data[at - 4:at])[0]])
    alpha = [raw[row * 129 + 1:(row + 1) * 129][1::2] for row in range(64)]
    assert alpha[32][32] > 250
    assert max(*alpha[0], *alpha[63], *(r[0] for r in alpha), *(r[63] for r in alpha)) <= 1
