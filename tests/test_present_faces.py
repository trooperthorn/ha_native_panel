"""The dial of a thermostat or humidifier and the face of a media player."""

import math
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.layout import CONTROL_ROW_HEIGHT, DIAL_FACE_HEIGHT, MEDIA_FACE_HEIGHT
from hapanel.engine.present.controls import build_controls, control_rows
from hapanel.engine.present.faces import (
    ARC_START,
    ARC_SWEEP,
    COOL,
    HEAT,
    IDLE,
    ClimateView,
    MediaView,
    climate_view,
    media_view,
)
from hapanel.engine.present.views import Rect
from hapanel.engine.theme import ThemeTokens
from test_card_controls import any_card

GLYPHS = {"play": 0xF040A, "pause": 0xF03E4, "fire": 0xF0238}
RANGE = {"min_temp": 50, "max_temp": 90}


def dial(
    state: str | None, attributes: dict[str, Any], entity: str = "climate.hall",
    width: float = 500.0, height: float = DIAL_FACE_HEIGHT + CONTROL_ROW_HEIGHT, **config: Any,
) -> ClimateView:
    kind = "humidifier" if entity.startswith("humidifier") else "thermostat"
    node = any_card({"type": kind, "entity": entity, "name": "Hall", **config})
    held = None if state is None else EntityState(entity, state, attributes)
    return climate_view(
        node, Rect(0.0, 0.0, width, height), True, held, Registries(), ThemeTokens(), None, GLYPHS
    )


def player(state: str | None, attributes: dict[str, Any], **config: Any) -> MediaView:
    entity = "media_player.den"
    node = any_card({"type": "custom:mini-media-player", "entity": entity, "name": "Den", **config})
    held = None if state is None else EntityState(entity, state, attributes)
    return media_view(
        node, Rect(0.0, 0.0, 500.0, 200.0), True, held, Registries(), ThemeTokens(), None, GLYPHS
    )


def arcs(view: ClimateView) -> list[tuple[str, float, float]]:
    """Each coloured arc as its colour and its start and end, as parts of the dial."""
    return [
        (s.color, (s.start - ARC_START) / ARC_SWEEP, (s.start + s.sweep - ARC_START) / ARC_SWEEP)
        for s in view.segments[1:]
    ]


@pytest.mark.parametrize(
    ("state", "attributes", "entity", "expected"),
    [
        ("heat", {**RANGE, "temperature": 70}, "climate.hall", [(HEAT, 0.0, 0.5)]),
        ("cool", {**RANGE, "temperature": 80}, "climate.hall", [(COOL, 0.75, 1.0)]),
        ("heat_cool", {**RANGE, "target_temp_low": 60, "target_temp_high": 80}, "climate.hall",
         [(HEAT, 0.0, 0.25), (COOL, 0.75, 1.0)]),
        ("off", {**RANGE, "temperature": 70}, "climate.hall", [(IDLE, 0.0, 0.5)]),
        ("heat", {**RANGE, "temperature": 200}, "climate.hall", [(HEAT, 0.0, 1.0)]),
        ("heat", {"temperature": 70}, "climate.hall", []),  # no range
        ("heat", {"min_temp": 90, "max_temp": 50, "temperature": 70}, "climate.hall", []),
        ("unavailable", {**RANGE, "temperature": 70}, "climate.hall", []),
        (None, {}, "climate.hall", []),
        ("on", {"min_humidity": 0, "max_humidity": 100, "humidity": 40}, "humidifier.a",
         [(COOL, 0.0, 0.4)]),
        ("on", {"min_humidity": 0, "max_humidity": 100, "humidity": 40,
                "device_class": "dehumidifier"}, "humidifier.a", [(COOL, 0.4, 1.0)]),
    ],
)
def test_the_coloured_arcs_lie_on_the_side_the_device_works_towards(
    state: str | None, attributes: dict[str, Any], entity: str,
    expected: list[tuple[str, float, float]],
) -> None:
    got = arcs(dial(state, attributes, entity))
    assert [a[0] for a in got] == [e[0] for e in expected]
    for mine, wanted in zip(got, expected, strict=True):
        assert mine[1:] == pytest.approx(wanted[1:], abs=1e-3)


def test_the_discs_sit_on_the_arc_and_the_set_point_is_the_larger() -> None:
    view = dial("heat", {**RANGE, "temperature": 70, "current_temperature": 60})
    now, target = view.sky_discs
    assert now.radius < target.radius
    for disc in (now, target):
        reach = math.hypot(disc.x - view.cx, disc.y - view.cy)
        assert reach == pytest.approx(view.radius, abs=0.02)
    assert (target.x, target.y) == pytest.approx((view.cx, view.cy - view.radius), abs=0.02)
    assert now.x < view.cx


@pytest.mark.parametrize(
    ("attributes", "config", "value", "note"),
    [
        ({"temperature": 70, "current_temperature": 68.5}, {}, "70\u00b0", "Now 68.5\u00b0"),
        ({"temperature": 70, "current_temperature": 68.5}, {"show_current_as_primary": True},
         "68.5\u00b0", "Set to 70\u00b0"),
        ({"target_temp_low": 65, "target_temp_high": 75, "current_temperature": 68}, {},
         "65 - 75\u00b0", "Now 68\u00b0"),
        ({"temperature": None, "current_temperature": 68}, {}, "68\u00b0", ""),
        ({"temperature": 70}, {"show_current_as_primary": True}, "70\u00b0", ""),
        ({}, {}, "", ""),
    ],
)
def test_the_large_number_and_the_note(
    attributes: dict[str, Any], config: dict[str, Any], value: str, note: str
) -> None:
    view = dial("heat", {**RANGE, **attributes}, **config)
    assert (view.value_text, view.note) == (value, note)


def test_the_words_say_what_it_does_and_else_its_mode() -> None:
    assert dial("heat", {**RANGE, "hvac_action": "heating"}).state_text == "Heating"
    assert dial("heat", RANGE).state_text == "heat"  # untranslated
    assert dial("unavailable", {"hvac_action": "heating"}).state_text == "Unavailable"
    assert dial(None, {}).state_text == "Unavailable"
    on = {"min_humidity": 0, "max_humidity": 100, "humidity": 45, "action": "drying"}
    view = dial("on", on, "humidifier.a")
    assert (view.state_text, view.value_text) == ("Drying", "45%")


@pytest.mark.parametrize(("width", "height"), [(500.0, 418.0), (180.0, 418.0), (500.0, 288.0)])
def test_the_dial_stays_between_the_name_and_the_controls(width: float, height: float) -> None:
    attributes = {**RANGE, "temperature": 70, "hvac_modes": ["off", "heat"]}
    view = dial("heat", attributes, width=width, height=height,
                features=[{"type": "climate-hvac-modes"}])
    rows = view.controls[-1].row + 1
    reach = view.radius + view.segments[0].width / 2
    assert view.cx - reach >= 0 and view.cx + reach <= width
    assert view.cy - reach >= 40
    assert view.cy + view.radius * math.sin(math.pi / 4) + 7 <= height - rows * CONTROL_ROW_HEIGHT


def test_a_card_too_low_for_a_dial_has_no_negative_radius() -> None:
    assert dial("heat", {**RANGE, "temperature": 70}, height=60.0).radius == 0.0


def test_many_modes_wrap_into_rows_of_one_grid_and_keep_their_order() -> None:
    modes = ["off", "heat", "cool", "heat_cool", "auto", "dry", "fan_only"]
    view = dial("heat", {**RANGE, "temperature": 70, "hvac_modes": modes}, height=600.0,
                features=[{"type": "climate-hvac-modes"}])
    options = [c for c in view.controls if c.kind == "option"]
    assert [(c.row, c.column, c.columns) for c in options] == [
        (0, 0, 4), (0, 1, 4), (0, 2, 4), (0, 3, 4), (1, 0, 4), (1, 1, 4), (1, 2, 4),
    ]
    node = any_card({"type": "thermostat", "entity": "climate.hall",
                     "features": [{"type": "climate-hvac-modes"}]})
    state = EntityState("climate.hall", "heat", {**RANGE, "temperature": 70, "hvac_modes": modes})
    assert control_rows(node, state) == 3
    assert [c.option for c in build_controls(node, state)][:7] == modes
    assert next(c for c in options if c.active).glyph == chr(GLYPHS["fire"])


def test_a_tile_keeps_its_modes_on_one_row() -> None:
    modes = ["off", "heat", "cool", "heat_cool", "auto", "dry"]
    node = any_card({"type": "tile", "entity": "climate.hall",
                     "features": [{"type": "climate-hvac-modes"}]})
    state = EntityState("climate.hall", "heat", {"hvac_modes": modes})
    assert {c.view.row for c in build_controls(node, state)} == {0}


@pytest.mark.parametrize(
    ("state", "attributes", "title", "note", "text"),
    [  # a state word is Home Assistant's own; without its translations most are raw
        ("playing", {"media_title": "Song", "media_artist": "Band", "source": "Net"},
         "Song", "Band \u00b7 Net", "playing"),
        ("playing", {"media_title": "Song", "is_volume_muted": True}, "Song", "Muted", "playing"),
        ("playing", {"media_title": "TV", "source": "TV"}, "TV", "", "playing"),
        ("on", {"source": "HDMI 1"}, "On", "HDMI 1", ""),
        ("off", {"media_title": "Old", "source": "TV"}, "Off", "", ""),
        ("paused", {"media_title": 7, "app_name": "Radio"}, "paused", "Radio", ""),
        ("unavailable", {}, "Unavailable", "", ""),
        (None, {}, "Unavailable", "", ""),
    ],
)
def test_what_a_player_says(
    state: str | None, attributes: dict[str, Any], title: str, note: str, text: str
) -> None:
    view = player(state, attributes)
    assert (view.name, view.title, view.note, view.state_text) == ("Den", title, note, text)


def test_a_player_has_glyphs_on_its_keys_and_the_accent_only_while_it_plays() -> None:
    playing = player("playing", {"volume_level": 0.4})
    assert [c.glyph for c in playing.controls][:2] == [chr(GLYPHS["play"]), chr(GLYPHS["pause"])]
    assert playing.value_color == ThemeTokens().primary_color
    assert player("paused", {}).value_color != playing.value_color
    assert MEDIA_FACE_HEIGHT > 76  # the icon and its margin
