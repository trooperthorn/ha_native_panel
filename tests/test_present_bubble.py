"""The bubble-card room button: its view, sub-buttons, height and the no-send rule (M3.5 part 3)."""

import dataclasses
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from hapanel.engine.actions.gate import Gate
from hapanel.engine.config import Config
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, EntityState, EntityStore
from hapanel.engine.importer.cards import validate_card
from hapanel.engine.importer.model import CardNode, PolicyInputs, build_model
from hapanel.engine.layer import Content
from hapanel.engine.layout import (
    BUBBLE_AUTO_HEIGHT,
    ROW_HEIGHT,
    content_height,
    is_bubble_button,
)
from hapanel.engine.present import items, views
from hapanel.engine.present.presenter import DependencyIndex, Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    NO_RECT,
    BubbleButtonView,
    SubButtonView,
    bubble_button_view,
)
from hapanel.engine.runtime import MeasuredHeight, PanelRuntime, UiInput, Viewport
from hapanel.engine.theme import ThemeTokens, flat_cards
from hapanel.engine.translations import Translations
from hapanel.engine.visibility import EvalContext
from test_presenter import _import
from test_runtime_fake import SCENARIO, ManualClock, Recorder, _scenario, _switches

TOKENS = ThemeTokens()
CTX = EvalContext(viewport_width=800)
GLYPHS = {"lightbulb": 0xF0335, "home": 0xF02DC, "fan": 0xF0210}  # synthetic
CARD = "views[0].sections[0].cards[0]"
NAVIGATE = {"action": "more-info"}  # a navigate to an unknown path is refused by the model
SERVICE = {"action": "perform-action", "perform_action": "light.turn_on",
           "target": {"entity_id": "light.lamp"}}


@dataclass(frozen=True)
class _Actions:
    confirm_entities: tuple[str, ...] = ()
    pin_entities: tuple[str, ...] = ()


def make_store(**overrides: str) -> EntityStore:
    store = EntityStore()
    states = {"light.lamp": "on", "light.off": "off", "light.gone": "unavailable",
              "fan.vent": "on", "sensor.temp": "21"}
    states.update(overrides)
    for entity_id, state in states.items():
        attrs: dict[str, Any] = {"friendly_name": entity_id.split(".")[1].title()}
        if entity_id == "light.lamp":
            attrs["brightness"] = 200
            attrs["modes"] = ["a"]
        store._set(EntityState(entity_id, state, attrs))
    return store


def node(card: dict[str, Any]) -> CardNode:
    config = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [card]}]}]}
    model = build_model(config, Registries.from_payloads(), {}, PolicyInputs(_Actions()))
    return model.views[0].sections[0].cards[0]


def button(card: dict[str, Any], store: EntityStore | None = None) -> BubbleButtonView:
    full = {"type": "custom:bubble-card", "card_type": "button", **card}
    return bubble_button_view(
        node(full), NO_RECT, True, store or make_store(), Registries.from_payloads(), TOKENS,
        CTX, None, GLYPHS,
    )


def raw_button(fields: dict[str, Any], store: EntityStore | None = None) -> BubbleButtonView:
    """A view from fields the importer's schema would not keep (`state_content`, groups, junk):
    the view reads defensively, whatever a model holds."""
    base = node({"type": "custom:bubble-card", "card_type": "button", "entity": "light.lamp"})
    swapped = dataclasses.replace(base, fields={**base.fields, **fields})
    return bubble_button_view(
        swapped, NO_RECT, True, store or make_store(), Registries.from_payloads(), TOKENS, CTX,
        None, GLYPHS,
    )


@pytest.fixture(autouse=True)
def _reset_log_once() -> None:
    views._logged.clear()
    items._logged.clear()


# --- the field table ----------------------------------------------------------------------------


def test_a_room_button_has_icon_name_and_no_state_line_by_default() -> None:
    view = button({
        "entity": "light.lamp", "name": "Room 1", "button_type": "name", "tap_action": NAVIGATE,
    })
    assert (view.type, view.path) == ("bubble", "views[0].sections[0].cards[0]")
    assert (view.icon, view.icon_glyph) == ("mdi:lightbulb", chr(0xF0335))
    assert (view.name, view.state_text, view.sub_buttons) == ("Room 1", "", ())
    assert view.interactive is True and view.visible is True
    # The tile's card-mod colours for an on entity (D40).
    assert view.style.name_color == TOKENS.primary_text
    assert view.style.state_color == TOKENS.secondary_text
    assert view.style.icon_color == TOKENS.primary_color


@pytest.mark.parametrize(
    ("config", "name", "text", "icon"),
    [
        ({}, "Lamp", "", "mdi:lightbulb"),  # friendly_name when there is no name
        ({"show_name": False}, "", "", "mdi:lightbulb"),  # base-card/changes.js:64
        ({"show_icon": False}, "Lamp", "", ""),  # base-card/changes.js:65
        ({"icon": "mdi:home"}, "Lamp", "", "mdi:home"),
        ({"show_state": True}, "Lamp", "On", "mdi:lightbulb"),
        ({"button_type": "state"}, "Lamp", "78%", "mdi:lightbulb"),  # state-content.js:112-117
        ({"button_type": "state", "show_state": False}, "Lamp", "", "mdi:lightbulb"),
        ({"show_last_changed": True}, "Lamp", "On", "mdi:lightbulb"),  # a time is not formatted
    ],
)
def test_the_card_fields_follow_the_fork_defaults(
    config: dict[str, Any], name: str, text: str, icon: str
) -> None:
    view = button({"entity": "light.lamp", **config})
    assert (view.name, view.state_text, view.icon) == (name, text, icon)
    assert view.icon_glyph == (chr(GLYPHS[icon[4:]]) if icon[4:] in GLYPHS else "")


@pytest.mark.parametrize(
    ("config", "text"),
    [
        ({"state_content": "brightness"}, "78%"),
        ({"state_content": ["name", "state"]}, "Lamp \u00b7 On"),
        ({"state_content": ["last-changed", "state"]}, "On"),
        ({"show_state": True, "show_attribute": True, "attribute": "brightness"},
         "On \u00b7 78%"),
        ({"show_attribute": True, "attribute": "brightness"}, "78%"),
        ({"button_type": "state", "attribute": "brightness", "show_attribute": True},
         "On \u00b7 78%"),
        ({"state_content": 5}, ""),
    ],
)
def test_state_content_and_attribute_keys_are_read_when_the_model_holds_them(
    config: dict[str, Any], text: str
) -> None:
    assert raw_button(config).state_text == text


@pytest.mark.parametrize(("entity_id", "state", "attributes", "config", "text"), [
    ("climate.a", "heat", {"current_temperature": 20.5}, {}, "Heat \u00b7 20.5\u00b0"),
    ("climate.a", "heat", {"hvac_action": "heating"},
     {"show_attribute": True, "attribute": "hvac_action"}, "Heat \u00b7 Heating"),
    ("cover.a", "open", {"current_position": 40}, {}, "Open \u00b7 40%"),
    ("cover.a", "closed", {"current_position": 0}, {}, "Closed"),
    ("fan.a", "off", {"percentage": 0}, {}, "Off"),
    ("light.a", "on", {}, {}, "On"),
    ("sensor.a", "Idle", {}, {}, "Idle"),
    ("switch.a", "on", {"status": "Charging"},
     {"show_state": False, "show_attribute": True, "attribute": "status"}, "Charging"),
    ("switch.a", "on", {"status": "Charging"}, {"state_content": ["status"]}, "Charging"),
])
def test_a_header_reads_as_in_the_browser(
    entity_id: str, state: str, attributes: dict[str, Any], config: dict[str, Any], text: str
) -> None:
    raw = {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#a",
           "button_type": "state", "entity": entity_id, **config}
    kept = validate_card(raw)
    assert not kept.errors and set(kept.unknown_key_paths) == set()
    store = EntityStore()
    store._set(EntityState(entity_id, state, attributes))
    words = {"heat": "Heat", "open": "Open", "closed": "Closed", "off": "Off", "on": "On"}
    domain = entity_id.partition(".")[0]
    base = f"component.{domain}.entity_component._"
    translations = Translations.from_resources(entity_component={
        **{f"{base}.state.{k}": v for k, v in words.items()},
        f"{base}.state_attributes.hvac_action.state.heating": "Heating",
    })
    assert views._line(
        kept.fields, entity_id, store, Registries.from_payloads(), translations, "A",
        card=True, now=None,
    ) == text


def test_off_and_unavailable_use_the_disabled_colours_never_red() -> None:
    off = button({"entity": "light.off", "show_state": True, "tap_action": NAVIGATE})
    gone = button({"entity": "light.gone", "show_state": True, "tap_action": NAVIGATE})
    for view in (off, gone):
        assert view.style.name_color == TOKENS.disabled_text
        assert view.style.state_color == TOKENS.disabled_text
        assert view.style.icon_color == TOKENS.state_icon
    assert off.state_text == "Off" and off.interactive is True
    assert gone.interactive is False  # unavailable: no press feedback


def test_only_a_room_that_is_off_is_grey() -> None:
    def room(entity: str, tokens: ThemeTokens) -> str:
        full = {"type": "custom:bubble-card", "card_type": "button", "button_type": "state",
                "entity": entity}
        return bubble_button_view(
            node(full), NO_RECT, True, make_store(), Registries.from_payloads(), tokens, CTX,
            None, GLYPHS,
        ).style.background

    assert room("light.off", TOKENS) == TOKENS.card_off
    assert room("light.lamp", TOKENS) == TOKENS.card_on
    assert room("light.gone", TOKENS) == TOKENS.card_unavailable
    # With the runtime's flat tokens a lit room is the page colour and an off one stays grey.
    flat = flat_cards(ThemeTokens(page_background="#102030"))
    assert room("light.off", flat) == "#121212"
    assert room("light.lamp", flat) == "#102030"
    assert room("light.gone", flat) == "#330000"


def test_a_missing_entity_reads_unavailable_and_inert() -> None:
    view = button({"entity": "light.nowhere", "show_state": True, "tap_action": NAVIGATE})
    assert (view.state_text, view.interactive) == ("Unavailable", False)
    assert view.name == "light.nowhere"


def test_a_button_with_no_entity_is_name_only() -> None:
    view = button({"name": "Hello", "show_state": True, "tap_action": SERVICE})
    assert (view.name, view.state_text, view.icon, view.interactive) == ("Hello", "", "", True)


def test_html_in_the_name_is_carried_as_text_and_capped() -> None:
    view = button({"entity": "light.lamp", "name": "<b>" + "x" * 200})
    assert view.name.startswith("<b>") and len(view.name) <= 64


@pytest.mark.parametrize(
    ("actions", "expected"),
    [
        ({"tap_action": NAVIGATE}, True),
        ({"tap_action": {"action": "none"}, "button_type": "name"}, False),
        ({"tap_action": {"action": "none"}, "double_tap_action": NAVIGATE}, True),
        ({"tap_action": {"action": "navigate", "navigation_path": "/nowhere"},
          "button_type": "name"}, False),  # refused
        ({"tap_action": {"action": "url", "url_path": "http://example.invalid"},
          "button_type": "name"}, False),
        ({"tap_action": {"action": "none"}, "button_action": {"tap_action": SERVICE}}, True),
        ({}, True),  # the implicit tap is more-info
    ],
)
def test_interactive_needs_an_action_that_is_not_none_or_refused(
    actions: dict[str, Any], expected: bool
) -> None:
    view = button({"entity": "light.lamp", **actions})
    nodes = node({"type": "custom:bubble-card", "card_type": "button", "entity": "light.lamp",
                  **actions})
    kinds = {e.spec.kind for e in nodes.actions}
    assert view.interactive is expected, kinds


def test_a_slider_or_pop_up_is_not_a_room_button() -> None:
    kinds = ({"card_type": "slider"}, {"button_type": "slider"}, {"card_type": "media-player"})
    for extra in kinds:
        card = node({"type": "custom:bubble-card", "card_type": "button", "entity": "light.lamp",
                     **{"entity": "media_player.x", **extra}})
        assert not is_bubble_button(card), extra
    assert not is_bubble_button(node({"type": "tile", "entity": "light.lamp"}))


# --- the sub-buttons ----------------------------------------------------------------------------


def _subs(card: dict[str, Any], store: EntityStore | None = None) -> tuple[SubButtonView, ...]:
    return button({"entity": "light.lamp", **card}, store).sub_buttons


def test_a_sub_button_has_icon_glyph_state_and_shown() -> None:
    subs = _subs({"sub_button": [
        {"entity": "fan.vent", "show_state": True},
        {"icon": "mdi:home"},
        {"entity": "sensor.temp", "show_icon": False, "show_state": True},
    ]})
    fan, own, temp = subs
    assert fan == SubButtonView("mdi:fan", chr(0xF0210), "On", True)
    assert own == SubButtonView("mdi:home", chr(0xF02DC), "", True)  # the card's entity, no state
    assert temp.icon == "" and temp.icon_glyph == "" and temp.state_text == "21"


def test_a_sectioned_map_gives_main_then_bottom() -> None:
    subs = _subs({"sub_button": {"bottom": [{"icon": "mdi:fan"}], "main": [{"icon": "mdi:home"}]}})
    assert [s.icon for s in subs] == ["mdi:home", "mdi:fan"]


def test_groups_and_non_maps_a_model_might_hold_are_skipped() -> None:
    view = raw_button({"sub_button": {
        "bottom": [{"icon": "mdi:fan"}],
        "main": [{"icon": "mdi:home"}, "junk", {"group": [{"icon": "mdi:fan"}]}, 3],
    }})
    assert [s.icon for s in view.sub_buttons] == ["mdi:home", "mdi:fan"]
    assert raw_button({"sub_button": "junk"}).sub_buttons == ()
    assert raw_button({"sub_button": 7}).sub_buttons == ()


def test_the_sub_button_count_is_bounded() -> None:
    many = [{"icon": "mdi:home"} for _ in range(views.MAX_SUB_BUTTONS + 20)]
    assert len(_subs({"sub_button": many})) == views.MAX_SUB_BUTTONS
    split = {"main": many[:10], "bottom": many[:10]}
    assert len(_subs({"sub_button": split})) == views.MAX_SUB_BUTTONS


def test_a_sub_button_keeps_its_own_entity_state_text_and_content() -> None:
    subs = _subs({"sub_button": [
        {"entity": "light.gone", "show_state": True},
        {"entity": "light.nowhere", "show_state": True},
        {"entity": "light.lamp", "show_state": True, "show_attribute": True,
         "attribute": "brightness"},
        {"entity": "light.lamp", "show_last_changed": True},  # a time is not formatted
    ]})
    assert [s.state_text for s in subs] == ["Unavailable", "Unavailable", "On \u00b7 78%", "On"]
    assert raw_button({"sub_button": [{"state_content": "brightness"}]}).sub_buttons[0].state_text \
        == "78%"


def test_sub_button_visibility_is_evaluated_with_its_own_entity_as_host() -> None:
    card = {"sub_button": [
        {"entity": "light.off", "visibility": [{"condition": "state", "state": "on"}]},
        {"entity": "light.lamp", "visibility": [{"condition": "state", "state": "on"}]},
        {"icon": "mdi:home",
         "visibility": [{"condition": "state", "entity": "sensor.temp", "state": "21"}]},
        {"icon": "mdi:home", "visibility": [{"condition": "numeric_state", "entity": "sensor.temp",
                                             "above": 30}]},
    ]}
    assert [s.shown for s in _subs(card)] == [False, True, True, False]


def test_a_condition_that_cannot_be_evaluated_keeps_the_sub_button_shown() -> None:
    card = {"sub_button": [{"icon": "mdi:home", "visibility": [{"condition": "bogus"}]}]}
    assert [s.shown for s in _subs(card)] == [True]


# --- the presenter: one delta per flip, the dependency index, the geometry -----------------------


GATE = "input_boolean.gate"


class BubbleRig:
    def __init__(self, card: dict[str, Any] | None = None, **extra: Any) -> None:
        config = {"type": "custom:bubble-card", "card_type": "button", "entity": "light.lamp",
                  "tap_action": NAVIGATE, "sub_button": [
                      {"icon": "mdi:fan", "entity": "fan.vent", "show_state": True,
                       "visibility": [{"condition": "state", "entity": GATE, "state": "on"}]},
                      {"icon": "mdi:home"},
                  ], **(card or {})}
        raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [
            {"type": "grid", "cards": [config, {"type": "tile", "entity": "light.off"}]}]}]}
        self.model, self.model_hash = _import(raw, Registries(), {})
        self.store = make_store()
        self.store._set(EntityState(GATE, extra.get("gate", "off"), {}))
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(self.store, Registries(), TOKENS, 1000.0, self.updates.append)
        self.presenter.on_model(self.model, self.model_hash)
        self.full = self.updates.pop()

    def event(self, entity_id: str, state: str) -> list[Change]:
        changes = self.store.apply({"c": {entity_id: {"+": {"s": state, "lu": 5.0}}}})
        self.presenter.on_changes(changes)
        return changes

    def deltas(self) -> dict[str, dict[str, Any]]:
        return {d.path: dict(d.changes) for u in self.updates for d in u.deltas}


def test_the_card_is_drawn_as_a_bubble_view_and_so_is_a_slider() -> None:
    rig = BubbleRig()
    view = next(v for v in rig.full.views if v.path == CARD)
    assert isinstance(view, BubbleButtonView)
    assert [s.shown for s in view.sub_buttons] == [False, True]
    assert rig.full.tree is not None and rig.full.tree.types[0] == "bubble"
    slider = BubbleRig({"card_type": "slider"})
    assert next(v for v in slider.full.views if v.path == CARD).type == "bubble"


def test_a_slider_fills_the_button_and_shows_its_value_and_sub_buttons() -> None:
    store = EntityStore()
    store._set(EntityState("input_number.rate", "24", {
        "min": 0, "max": 48, "step": 1, "unit_of_measurement": "A",
    }))
    view = button({
        "button_type": "slider", "entity": "input_number.rate", "name": "Rate",
        "sub_button": [{"icon": "mdi:home"}],
    }, store)
    assert (view.name, view.state_text, view.interactive) == ("Rate", "24 A", False)
    (control,) = view.controls
    assert (control.kind, control.value, control.low, control.high) == ("slider", 24, 0, 48)
    assert [s.icon for s in view.sub_buttons] == ["mdi:home"]
    assert view.style.background == TOKENS.card_on
    assert button({"entity": "light.lamp"}).controls == ()


def test_a_sub_button_visibility_flip_is_one_delta_of_one_field() -> None:
    rig = BubbleRig()
    rig.event(GATE, "on")
    assert len(rig.updates) == 1
    assert list(rig.deltas()) == [CARD]
    assert list(rig.deltas()[CARD]) == ["sub_buttons"]
    shown = [s.shown for s in rig.deltas()[CARD]["sub_buttons"]]
    assert shown == [True, True]
    rig.updates.clear()
    rig.event(GATE, "on")  # no change, no delta
    assert rig.updates == []
    rig.event(GATE, "off")
    assert [s.shown for s in rig.deltas()[CARD]["sub_buttons"]] == [False, True]


def test_the_sub_button_entity_moves_only_the_sub_button_text() -> None:
    rig = BubbleRig(gate="on")
    rig.event("fan.vent", "off")
    changes = rig.deltas()[CARD]
    assert list(changes) == ["sub_buttons"]
    assert changes["sub_buttons"][0].state_text == "Off"


def test_the_dependency_index_names_the_sub_button_entities_and_their_visibility() -> None:
    rig = BubbleRig()
    index: DependencyIndex = rig.presenter.index
    for entity_id in ("light.lamp", "fan.vent", GATE):
        assert CARD in index.paths_for(entity_id), entity_id
    assert CARD not in index.paths_for("sensor.temp")


def test_a_sectioned_sub_button_visibility_entity_is_indexed_too() -> None:
    rig = BubbleRig({"sub_button": {"main": [], "bottom": [
        {"icon": "mdi:home",
         "visibility": [{"condition": "numeric_state", "entity": "sensor.temp", "above": 1}]},
    ]}})
    assert CARD in rig.presenter.index.paths_for("sensor.temp")


def test_a_cut_short_sub_button_visibility_stays_shown() -> None:
    rig = BubbleRig(
        {"sub_button": [{"icon": "mdi:home", "visibility": [
            {"condition": "state", "entity": GATE, "state": "on", "surprise": True}]}]}
    )
    side = [e for e in rig.model.side_table if "sub_button" in e]
    assert side, rig.model.side_table  # the importer cut the conditions short
    view = next(v for v in rig.full.views if v.path == CARD)
    assert [s.shown for s in view.sub_buttons] == [True]


def _bubble_node(card: dict[str, Any]) -> CardNode:
    return node({"type": "custom:bubble-card", "card_type": "button", **card})


def test_the_height_follows_rows_or_the_fixed_auto_height() -> None:
    assert content_height(_bubble_node({}), 300.0) == BUBBLE_AUTO_HEIGHT == 50.0
    assert content_height(_bubble_node({"rows": 1}), 300.0) == ROW_HEIGHT
    assert content_height(_bubble_node({"rows": 2}), 300.0) == 2 * ROW_HEIGHT + 2.0
    assert content_height(_bubble_node({"rows": 1.5}), 300.0) == 1.5 * (ROW_HEIGHT + 2.0) - 2.0
    # A measured height does not apply to a drawn room button.
    assert content_height(_bubble_node({}), 300.0, 400.0) == BUBBLE_AUTO_HEIGHT
    # A slider is not drawn here and keeps the measured or fallback height.
    assert content_height(_bubble_node({"button_type": "slider"}), 300.0, 90.0) == 90.0


def test_a_room_button_in_a_stack_takes_its_height() -> None:
    raw = {"views": [{"type": "sections", "max_columns": 1, "sections": [{"type": "grid", "cards": [
        {"type": "vertical-stack", "cards": [
            {"type": "custom:bubble-card", "card_type": "button", "entity": "light.lamp"},
            {"type": "tile", "entity": "light.off"},
        ]}]}]}]}
    model, digest = _import(raw, Registries(), {})
    updates: list[PresenterUpdate] = []
    presenter = Presenter(make_store(), Registries(), TOKENS, 1000.0, updates.append)
    presenter.on_model(model, digest)
    full = updates.pop()
    heights = {v.path: v.rect.height for v in full.views}
    assert heights[f"{CARD}.cards[0]"] == BUBBLE_AUTO_HEIGHT
    assert heights[CARD] == 2 * ROW_HEIGHT + 2.0  # a track is at least ROW_HEIGHT tall


def test_the_fixed_log_line_for_a_bad_key_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING)
    raw_button({"sub_button": [{"state_content": ["modes"]}, {"state_content": ["modes"]}]})
    assert len([r for r in caplog.records if "structure" in r.getMessage()]) == 1
    assert "light.lamp" not in caplog.text


# --- no call reaches any sender -----------------------------------------------------------------


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    """Every send the engine could make: the connection's commands and the gate's submit."""
    calls: list[tuple[str, Any]] = []

    async def send_command(self: Any, type_: str, **fields: Any) -> Any:
        calls.append((type_, fields))

    async def submit(self: Any, call: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append(("gate.submit", call))

    monkeypatch.setattr(HAConnection, "send_command", send_command)
    monkeypatch.setattr(Gate, "submit", submit)
    return calls


@pytest.fixture
def made() -> Iterator[list[PanelRuntime]]:
    runtimes: list[PanelRuntime] = []
    yield runtimes
    for runtime in runtimes:
        runtime.stop()


def test_ui_input_for_a_room_button_sends_no_call_service_or_execute_script(
    tmp_path: Path, made: list[PanelRuntime], sent: list[tuple[str, Any]]
) -> None:
    scenario = _scenario(tmp_path, [{"at": 1.0, "conn": "CONNECTED"}])
    clock = ManualClock()
    sink = Recorder()
    runtime = PanelRuntime(Config(), _switches(scenario), tmp_path / "state", sink, clock,
                           sleep=clock.sleep)
    made.append(runtime)
    runtime.start()
    assert sink.wait_for(Content.FULL)
    (full,) = [f for f in sink.frames if f.tree is not None]
    rooms = [v for v in full.views if isinstance(v, BubbleButtonView)]
    assert len(rooms) >= 4 and all(v.interactive for v in rooms)  # presses have feedback
    messages = [UiInput(kind) for kind in ("tap", "long_press", "double_tap", "press", "release")]
    messages += [Viewport(1920.0, 1080.0)]
    messages += [MeasuredHeight(v.path, 249.0, 50.0) for v in rooms]
    assert all(runtime.ui_input(m) for m in messages)
    runtime.stop()  # the callbacks run in order, so all were handled once the loop has joined
    assert [r.message for r in runtime.inputs] == messages
    assert sent == []
    assert SCENARIO.is_dir()


@pytest.mark.parametrize(("entity_id", "state", "config", "fill"), [
    ("switch.a", "on", {}, TOKENS.accent_color),
    ("light.a", "on", {"button_type": "switch"}, TOKENS.accent_color),
    ("lock.a", "unlocked", {}, TOKENS.error),
    ("sensor.a", "12.5", {}, TOKENS.accent_color),
    ("sensor.a", "0", {}, None),
    ("switch.a", "off", {}, None),
    ("switch.a", "unavailable", {}, None),
    ("switch.a", "on", {"button_type": "state"}, None),
])
def test_a_switch_button_is_filled_while_it_is_on(
    entity_id: str, state: str, config: dict[str, Any], fill: str | None
) -> None:
    store = EntityStore()
    store._set(EntityState(entity_id, state, {}))
    style = raw_button({"entity": entity_id, **config}, store).style
    if fill is None:
        assert style.background not in (TOKENS.accent_color, TOKENS.error)
    else:
        assert style.background == fill
        assert {style.icon_color, style.name_color, style.state_color} == {TOKENS.primary_text}


@pytest.mark.parametrize(("entity_id", "state", "unit", "filled"), [
    ("water_heater.a", "eco", None, True), ("water_heater.a", "off", None, False),
    ("sensor.a", "0", "\u00b0C", True), ("sensor.a", "unavailable", "\u00b0C", False),
])
def test_water_heaters_and_temperatures_count_as_on(
    entity_id: str, state: str, unit: str | None, filled: bool
) -> None:
    store = EntityStore()
    store._set(EntityState(entity_id, state, {"unit_of_measurement": unit}))
    style = raw_button({"entity": entity_id}, store).style
    assert (style.background == TOKENS.accent_color) is filled


def test_a_climate_slider_is_its_temperature_and_a_lit_one_has_a_readable_icon() -> None:
    store = EntityStore()
    store._set(EntityState("climate.a", "heat", {
        "temperature": 21, "min_temp": 7, "max_temp": 35, "supported_features": 385,
    }))
    view = button({"button_type": "slider", "entity": "climate.a"}, store)
    assert [c.kind for c in view.controls] == ["slider"]
    lit = button({"button_type": "slider", "entity": "light.lamp"})
    assert lit.style.icon_color == TOKENS.primary_text
