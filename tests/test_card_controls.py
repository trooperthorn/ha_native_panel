"""The controls a card offers (engine/present/controls.py)."""

from typing import Any

import pytest

from hapanel.engine.config import Config
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import CardNode, PolicyInputs, build_model
from hapanel.engine.present.controls import (
    build_controls,
    card_controls,
    control_rows,
    is_control_card,
    row_controls,
)
from hapanel.engine.present.rows import build_rows
from hapanel.engine.present.views import Rect, tile_view
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.visibility import EvalContext


def card(entity: str, *features: str, **fields: Any) -> CardNode:
    config = {
        "type": "tile", "entity": entity, "features": [{"type": f} for f in features], **fields
    }
    raw = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [config]}]}]}
    model = build_model(raw, Registries(), {}, PolicyInputs(Config()))
    return model.views[0].sections[0].cards[0]


def controls(node: CardNode, value: str, **attributes: Any) -> list[tuple[Any, ...]]:
    entity = str(node.fields["entity"])
    made = build_controls(node, EntityState(entity, value, attributes))
    return [(c.view.kind, c.view.label, c.view.row, c.view.column, c.view.columns) for c in made]


def test_buttons_of_a_cover_share_a_row_above_its_position() -> None:
    node = card("cover.shade", "cover-open-close", "cover-position")
    assert controls(node, "open", current_position=40) == [
        ("button", "Open", 0, 0, 3), ("button", "Close", 0, 1, 3), ("button", "Stop", 0, 2, 3),
        ("slider", "Position", 1, 0, 1),
    ]
    made = build_controls(node, EntityState("cover.shade", "open", {"current_position": 40}))
    slider = made[3].view
    assert (slider.value, slider.low, slider.high, slider.step) == (40, 0, 100, 1)
    assert slider.text == "40%"


@pytest.mark.parametrize(
    ("value", "attributes", "shown", "text"),
    [("on", {"brightness": 128}, 50, "50%"), ("off", {}, 1, "0%")],
)
def test_a_light_reads_its_brightness_and_zero_when_off(
    value: str, attributes: dict[str, Any], shown: float, text: str
) -> None:
    node = card("light.lamp", "light-brightness")
    (made,) = build_controls(node, EntityState("light.lamp", value, attributes))
    assert (made.view.value, made.view.low, made.view.text) == (shown, 1, text)


def test_no_slider_without_a_value_or_without_limits() -> None:
    assert controls(card("light.lamp", "light-brightness"), "on") == []
    number = card("input_number.bed", "numeric-input")
    assert controls(number, "35", min=0, max=100) == []  # the gate needs the step
    assert controls(number, "35", min=0, max=100, step=5) == [("slider", "Value", 0, 0, 1)]
    assert controls(number, "35", min=5, max=5, step=5) == []


@pytest.mark.parametrize("value", ["unavailable"])
def test_an_unavailable_or_missing_entity_has_no_controls(value: str) -> None:
    node = card("cover.shade", "cover-open-close")
    assert controls(node, value) == []
    assert build_controls(node, None) == ()


def test_options_are_the_entitys_own_and_the_current_one_is_marked() -> None:
    node = card("climate.hall", "climate-hvac-modes")
    state = EntityState("climate.hall", "heat_cool", {"hvac_modes": ["off", "heat_cool", 7]})
    made = build_controls(node, state)
    assert [(c.view.label, c.view.active, c.option) for c in made] == [
        ("Off", False, "off"), ("Heat cool", True, "heat_cool"),
    ]


def test_a_climate_entity_shows_the_set_points_it_has() -> None:
    node = card("climate.hall", "target-temperature")
    limits = {"min_temp": 45, "max_temp": 95, "target_temp_step": 1}
    one = controls(node, "heat", temperature=70, target_temp_low=None, **limits)
    assert [c[1] for c in one] == ["Temperature"]
    two = controls(node, "heat_cool", target_temp_low=68, target_temp_high=74, **limits)
    assert [c[1] for c in two] == ["Heat to", "Cool to"]


def test_a_lock_offers_plain_buttons() -> None:
    assert [c[1] for c in controls(card("lock.front", "lock-commands"), "locked")] == [
        "Lock", "Unlock",
    ]


def any_card(config: dict[str, Any]) -> CardNode:
    raw = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [config]}]}]}
    return build_model(raw, Registries(), {}, PolicyInputs(Config())).views[0].sections[0].cards[0]


def store_of(*states: tuple[str, str, dict[str, Any]]) -> EntityStore:
    store = EntityStore()
    store.apply({"a": {e: {"s": s, "a": a, "lc": 1.0} for e, s, a in states}})
    return store


ROWS = any_card({"type": "entities", "entities": [
    "sensor.temp", "switch.fan", "lock.door", "script.movies", "input_number.bed",
    "cover.shade", "switch.gone", "valve.water",
]})


def rows_store(lock: str = "locked") -> EntityStore:
    return store_of(
        ("sensor.temp", "20", {}), ("switch.fan", "on", {}), ("lock.door", lock, {}),
        ("script.movies", "off", {}), ("cover.shade", "open", {}), ("valve.water", "open", {}),
        ("input_number.bed", "35", {"min": 0, "max": 100, "step": 5}),
        ("switch.gone", "unavailable", {}),
    )


def test_each_entity_row_has_the_controls_of_its_domain() -> None:
    made = row_controls(ROWS, rows_store())
    assert {e: [c.view.label for c in row] for e, row in made.items()} == {
        "switch.fan": ["Toggle"], "lock.door": ["Unlock"], "script.movies": ["Run"],
        "input_number.bed": ["Value"], "cover.shade": ["Open", "Stop", "Close"],
        "valve.water": ["Toggle"],
    }
    assert [(c.view.column, c.view.columns) for c in made["cover.shade"]] == [
        (0, 3), (1, 3), (2, 3)
    ]


def test_a_rows_index_does_not_move_with_the_state_of_another_row() -> None:
    before, after = card_controls(ROWS, rows_store()), card_controls(ROWS, rows_store("unlocked"))
    assert len(before) == len(after) == 8
    changed = set(before) ^ set(after)
    assert {before.get(i, after.get(i)).view.label for i in changed} == {"Lock", "Unlock"}
    assert all(before[i].spec == after[i].spec for i in set(before) & set(after))


def test_the_rows_of_an_entities_card_show_their_controls() -> None:
    rows = build_rows(
        ROWS.fields["entities"], rows_store(), Registries(), ThemeTokens(), EvalContext(1000.0),
        controls=row_controls(ROWS, rows_store()),
    )
    assert [(r.kind, len(r.controls)) for r in rows] == [
        ("entity", 0), ("toggle", 1), ("entity", 1), ("entity", 1), ("entity", 1), ("entity", 3),
        ("toggle", 0), ("toggle", 1),
    ]


@pytest.mark.parametrize(
    ("config", "state", "attributes", "labels", "rows"),
    [
        ({"type": "thermostat", "entity": "climate.hall",
          "features": [{"type": "climate-hvac-modes"}]},
         "heat", {"temperature": 70, "min_temp": 50, "max_temp": 90, "hvac_modes": ["off", "heat"]},
         ["Off", "Heat", "Temperature"], 2),
        ({"type": "humidifier", "entity": "humidifier.den"},
         "on", {"humidity": 45, "min_humidity": 20, "max_humidity": 80}, ["Humidity"], 1),
        ({"type": "alarm-panel", "entity": "alarm_control_panel.elk"},
         "armed_away", {}, ["Disarm"], 1),
        ({"type": "custom:mini-media-player", "entity": "media_player.den"},
         "playing", {"volume_level": 0.4, "source_list": ["Radio", "TV"], "source": "TV"},
         ["Pause", "Volume"], 2),
        ({"type": "custom:bubble-card", "card_type": "media-player", "entity": "media_player.den"},
         "off", {}, ["Play"], 1),
        ({"type": "custom:bubble-card", "card_type": "button", "button_type": "slider",
          "entity": "input_number.bed"},
         "35", {"min": 0, "max": 100, "step": 5}, ["Value"], 0),
        ({"type": "thermostat", "entity": "climate.hall"}, "unavailable", {}, [], 0),
    ],
)
def test_control_cards(
    config: dict[str, Any], state: str, attributes: dict[str, Any], labels: list[str], rows: int
) -> None:
    node = any_card(config)
    entity = EntityState(config["entity"], state, attributes)
    assert is_control_card(node)
    assert [c.view.label for c in build_controls(node, entity)] == labels
    assert control_rows(node, entity) == rows


MINI = {"type": "custom:mini-media-player", "entity": "media_player.den"}
BUBBLE = {"type": "custom:bubble-card", "card_type": "media-player", "entity": "media_player.den"}


@pytest.mark.parametrize(("state", "label"), [
    ("playing", "Pause"), ("buffering", "Pause"), ("paused", "Play"), ("idle", "Play"),
    ("on", "Play"), ("standby", "Play"), ("off", "Play"),
])
def test_a_player_has_the_one_key_its_state_calls_for(state: str, label: str) -> None:
    for config in (MINI, BUBBLE):
        made = build_controls(any_card(config), EntityState("media_player.den", state, {}))
        assert [c.view.label for c in made] == [label]


@pytest.mark.parametrize(("config", "labels"), [
    ({**MINI, "hide": {"controls": True}}, ["Volume"]),
    ({**MINI, "hide": {"play_pause": True}}, ["Volume"]),
    ({**MINI, "hide": {"volume": True}}, ["Pause"]),
    ({**MINI, "hide": {"volume": False, "power": True}}, ["Pause", "Volume"]),
    ({**BUBBLE, "hide": {"play_pause_button": True}}, ["Volume"]),
    ({**BUBBLE, "hide": {"volume_button": True, "power_button": True}}, ["Pause"]),
])
def test_a_player_leaves_out_the_controls_its_card_hides(
    config: dict[str, Any], labels: list[str]
) -> None:
    state = EntityState("media_player.den", "playing", {"volume_level": 0.4})
    assert [c.view.label for c in build_controls(any_card(config), state)] == labels


@pytest.mark.parametrize(("limits", "level", "shown"), [
    ({}, 0.4, (0.4, 0.0, 1.0, "40%")),
    ({"max_volume": 50}, 0.4, (0.4, 0.0, 0.5, "40%")),
    ({"min_volume": 10, "max_volume": 50}, 0.7, (0.5, 0.1, 0.5, "70%")),  # louder than the limit
    ({"min_volume": 50, "max_volume": 10}, 0.4, (0.4, 0.0, 1.0, "40%")),  # no usable range
    ({"max_volume": 500}, 0.4, (0.4, 0.0, 1.0, "40%")),
])
def test_the_volume_runs_between_the_cards_own_limits(
    limits: dict[str, Any], level: float, shown: tuple[float, float, float, str]
) -> None:
    for config in (MINI, BUBBLE):
        state = EntityState("media_player.den", "on", {"volume_level": level})
        view = build_controls(any_card({**config, **limits}), state)[1].view
        assert (view.value, view.low, view.high, view.text) == shown
    hidden = any_card({**MINI, "hide": {"volume_level": True}})
    assert build_controls(hidden, state)[1].view.text == ""


def test_a_set_point_named_twice_is_one_slider() -> None:
    node = any_card({"type": "thermostat", "entity": "climate.hall",
                     "features": [{"type": "target-temperature"}]})
    state = EntityState("climate.hall", "heat", {"temperature": 70, "min_temp": 50, "max_temp": 90})
    assert [c.view.label for c in build_controls(node, state)] == ["Temperature"]


def test_a_plain_bubble_button_and_a_tile_are_no_control_cards() -> None:
    bubble = {"type": "custom:bubble-card", "card_type": "button", "entity": "light.a"}
    assert not is_control_card(any_card(bubble))
    assert not is_control_card(card("light.a"))


def test_an_alarm_panel_is_drawn_as_a_tile_with_its_controls() -> None:
    node = any_card({"type": "alarm-panel", "entity": "alarm_control_panel.elk", "name": "Elk"})
    state = EntityState("alarm_control_panel.elk", "disarmed", {})
    view = tile_view(node, Rect(0, 0, 400, 110), True, state, Registries(), ThemeTokens())
    assert view.type == "tile" and not view.interactive and view.name == "Elk"
    assert view.state_text == "disarmed"
    assert [c.label for c in view.controls] == ["Arm home", "Arm away"]


@pytest.mark.parametrize("state", ["armed_home", "armed_away", "arming", "pending", "triggered"])
def test_an_alarm_that_is_not_disarmed_offers_only_disarm(state: str) -> None:
    for kind in ("alarm-panel", "custom:alarmo-card"):
        node = any_card({"type": kind, "entity": "alarm_control_panel.elk"})
        entity = EntityState("alarm_control_panel.elk", state, {})
        (only,) = build_controls(node, entity)
        assert only.view.label == "Disarm" and only.spec.services == (
            "alarm_control_panel.alarm_disarm",
        )


def test_an_arm_mode_has_its_word_and_an_icon() -> None:
    node = any_card({"type": "alarm-panel", "entity": "alarm_control_panel.elk"})
    state = EntityState("alarm_control_panel.elk", "disarmed", {})
    view = tile_view(
        node, Rect(0, 0, 400, 110), True, state, Registries(), ThemeTokens(),
        codepoints={"shield-home": 0xF068A, "shield-lock": 0xF099D},
    )
    assert [(c.kind, c.glyph) for c in view.controls] == [
        ("option", chr(0xF068A)), ("option", chr(0xF099D)),
    ]


@pytest.mark.parametrize(("features", "labels"), [
    (1 | 2 | 8, ["Arm home", "Arm away"]),
    (2, ["Arm away"]),
    (32 | 16, ["Arm vacation", "Arm bypass"]),
    (None, ["Arm home", "Arm away", "Arm vacation", "Arm bypass"]),
    (0, ["Arm home", "Arm away", "Arm vacation", "Arm bypass"]),
    (8, ["Arm home", "Arm away", "Arm vacation", "Arm bypass"]),
])
def test_only_the_arm_modes_the_alarm_supports_are_drawn(
    features: int | None, labels: list[str]
) -> None:
    node = any_card({"type": "custom:alarmo-card", "entity": "alarm_control_panel.a",
                     "states": {"armed_night": {"hide": True}}})
    given = {} if features is None else {"supported_features": features}
    state = EntityState("alarm_control_panel.a", "disarmed", given)
    assert [c.view.label for c in build_controls(node, state)] == labels
    armed = EntityState("alarm_control_panel.a", "armed_away", given)
    assert [c.view.label for c in build_controls(node, armed)] == ["Disarm"]
