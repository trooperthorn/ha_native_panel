"""The controls a card offers (engine/present/controls.py)."""

from typing import Any

import pytest

from hapanel.engine.config import Config
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState
from hapanel.engine.importer.model import CardNode, PolicyInputs, build_model
from hapanel.engine.present.controls import build_controls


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
