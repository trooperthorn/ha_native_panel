"""Taps to gated calls, and the one dialog (engine/actions/session.py)."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

import pytest

from hapanel.engine.actions.pin import PinResult
from hapanel.engine.actions.session import (
    CONFIRM,
    INFO,
    NOTICE,
    PIN,
    ActionSession,
    AlarmCode,
    CardAction,
    CardControl,
    Dialog,
    DialogAnswer,
    find_action,
)
from hapanel.engine.config import Config
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityState, EntityStore
from hapanel.engine.importer.model import CardNode, PolicyInputs, build_model, iter_nodes
from hapanel.engine.switches import Switches
from hapanel.engine.translations import Translations


def _go(entity_id: str) -> dict[str, Any]:
    """A tile that only opens a pop-up, as the House Secure tiles do."""
    action = {"action": "navigate", "navigation_path": "#security"}
    return {"type": "tile", "entity": entity_id, "tap_action": action, "hold_action": action}


CARDS: list[dict[str, Any]] = [
    {"type": "tile", "entity": "light.lamp", "tap_action": {"action": "toggle"}},
    {"type": "tile", "entity": "cover.garage", "tap_action": {"action": "toggle"},
     "hold_action": {"action": "more-info"}},
    {"type": "tile", "entity": "sensor.temp"},
    {"type": "tile", "entity": "light.lamp", "tap_action": {
        "action": "perform-action", "perform_action": "light.turn_on",
        "target": {"entity_id": "light.lamp"}, "data": {"brightness_pct": 40},
        "confirmation": {"text": "Sure?"}}},
    {"type": "custom:bubble-card", "card_type": "button", "entity": "light.lamp",
     "tap_action": {"action": "navigate", "navigation_path": "/lovelace/0"}},
    {"type": "tile", "entity": "lock.front", "features": [{"type": "lock-commands"}]},
    {"type": "tile", "entity": "cover.shade", "hold_action": {"action": "more-info"},
     "features": [{"type": "cover-open-close"}, {"type": "cover-position"}]},
    {"type": "tile", "entity": "lock.side", "features": [{"type": "lock-commands"}]},
    _go("lock.side"), _go("cover.garage"), _go("cover.shade"), _go("lock.back"),
    _go("alarm_control_panel.home"), _go("binary_sensor.door"), _go("lock.front"),
    {"type": "custom:bubble-card", "card_type": "pop-up", "hash": "#security", "cards": []},
    {k: v for k, v in _go("lock.side").items() if k != "hold_action"},
    {**_go("cover.garage"), "hold_action": {"action": "none"}},
    {"type": "tile", "entity": "alarm_control_panel.home", "tap_action": {
        "action": "perform-action", "perform_action": "alarm_control_panel.alarm_disarm",
        "target": {"entity_id": "alarm_control_panel.home"}}},
    {"type": "custom:bubble-card", "card_type": "button", "button_type": "name",
     "name": "Secret room", "tap_action": {"action": "navigate", "navigation_path": "#security"}},
    {"type": "entities", "entities": ["cover.shade", "light.lamp", "sensor.temp"]},
]
GO_SIDE, GO_GARAGE, GO_SHADE, GO_BACK, GO_ALARM, GO_DOOR, GO_FRONT = range(8, 15)
TAP_SIDE, TAP_GARAGE, TAP_DISARM, ICON_ONLY = range(16, 20)  # none has a hold action


def state(entity_id: str, value: str, **attributes: Any) -> EntityState:
    return EntityState(entity_id, value, attributes)


class Rig:
    def __init__(self, *, readonly: bool = False, actions_off: bool = False,
                 config: Config | None = None, pin: Any = None, keypad: bool = False,
                 console: str = "normal") -> None:
        config = config or Config()
        self.store = EntityStore()
        self.states = {
            "light.lamp": state("light.lamp", "on", friendly_name="Lamp"),
            "cover.garage": state(
                "cover.garage", "open", friendly_name="Garage", device_class="garage"),
            "lock.front": state(
                "lock.front", "locked", friendly_name="Front", code_format="number"),
            "cover.shade": state(
                "cover.shade", "open", friendly_name="Shade", device_class="shade",
                current_position=40),
            "sensor.temp": state(
                "sensor.temp", "21", friendly_name="Temp", unit_of_measurement="C",
                access_token="hidden", entity_picture="/x", battery_level=90, charging=True),
            "lock.side": state("lock.side", "locked", friendly_name="Side"),
            "lock.back": state("lock.back", "locked", friendly_name="Back"),
            "alarm_control_panel.home": state(
                "alarm_control_panel.home", "disarmed", friendly_name="Alarm"),
            "binary_sensor.door": state("binary_sensor.door", "off", friendly_name="Door"),
        }
        self.load()
        raw = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": CARDS}]}]}
        self.model = build_model(raw, Registries(), self.states, PolicyInputs(config))
        self.nodes: dict[str, CardNode] = {
            n.path: n for s in self.model.views[0].sections for c in s.cards for n in iter_nodes(c)
        }
        self.now = 100.0
        self.sent: list[dict[str, Any]] = []
        self.went: list[str] = []
        self.shown: list[Dialog | None] = []
        self.is_ready = True
        self.is_locked = False
        self.fail = False
        self.session = ActionSession(
            store=self.store, config=config,
            switches=Switches(readonly, actions_off, True, True, None, None),
            sender=self._send, clock=lambda: self.now, sleep=self._sleep,
            show=self.shown.append, node=self.nodes.get, console_state=lambda: console,
            ready=lambda: self.is_ready, locked=lambda: self.is_locked, pin=pin, keypad=keypad,
            navigate=self._go_to,
        )
        self.sleeps: list[tuple[float, asyncio.Event]] = []
        self.session.set_model(self.model, Registries(), Translations())

    async def _send(self, message: dict[str, Any]) -> None:
        self.sent.append(message)
        if self.fail:
            raise RuntimeError("no")

    def _go_to(self, path: str) -> bool:
        if not path.startswith("#"):
            return False
        self.went.append(path)
        return True

    async def _sleep(self, seconds: float) -> None:
        event = asyncio.Event()
        self.sleeps.append((seconds, event))
        await event.wait()

    def load(self) -> None:
        self.store.replace({
            i: {"s": s.state, "a": dict(s.attributes), "lc": 1.0, "c": "x"}
            for i, s in self.states.items()
        })

    def set(self, entity_id: str, value: str) -> None:
        old = self.states[entity_id]
        self.states[entity_id] = EntityState(entity_id, value, old.attributes)
        self.load()

    async def act(self, index: int, gesture: str = "tap", seconds: float = 0.1) -> None:
        path = f"views[0].sections[0].cards[{index}]"
        self.session.on_action(CardAction(path, gesture, seconds))
        await self.drain()

    async def answer(self, accepted: bool, code: str = "", *, after: float = 1.0) -> None:
        dialog = self.dialog
        assert dialog is not None
        self.now += after
        self.session.on_answer(DialogAnswer(dialog.id, accepted, code))
        await self.drain()

    @staticmethod
    async def drain() -> None:
        for _ in range(10):
            await asyncio.sleep(0)

    @property
    def dialog(self) -> Dialog | None:
        return self.shown[-1] if self.shown else None

    def calls(self) -> list[str]:
        return [f"{m['domain']}.{m['service']}" for m in self.sent]


@pytest.mark.parametrize(
    ("value", "service"), [("on", "light.turn_off"), ("off", "light.turn_on")]
)
async def test_a_toggle_sends_the_service_for_the_current_state(value: str, service: str) -> None:
    rig = Rig()
    rig.set("light.lamp", value)
    await rig.act(0)
    assert rig.calls() == [service]
    assert rig.sent[0]["target"] == {"entity_id": ["light.lamp"]}
    assert rig.shown == []


@pytest.mark.parametrize("value", ["unavailable", "unknown"])
async def test_a_toggle_without_a_usable_state_sends_nothing(value: str) -> None:
    rig = Rig()
    rig.set("light.lamp", value)
    await rig.act(0)
    assert rig.sent == [] and rig.dialog is not None and rig.dialog.title == "Unavailable"


async def test_the_default_switches_send_nothing_and_say_so() -> None:
    rig = Rig(readonly=True, actions_off=True)
    await rig.act(0)
    assert rig.sent == []
    assert rig.dialog is not None and rig.dialog.title == "This panel is read-only"
    rig = Rig(actions_off=True)
    await rig.act(0)
    assert rig.sent == []
    assert rig.dialog is not None
    assert rig.dialog.title == "Actions are switched off on this panel"


async def test_a_confirmation_sends_the_service_it_asked_about() -> None:
    rig = Rig(config=Config(confirm_entities=("light.lamp",)))
    await rig.act(0)
    assert rig.sent == []
    assert rig.dialog is not None
    assert (rig.dialog.kind, rig.dialog.title) == (CONFIRM, "Turn off Lamp?")
    rig.set("light.lamp", "off")  # the state moved while the question was open
    await rig.answer(True)
    assert rig.calls() == ["light.turn_off"]
    assert rig.dialog is None


async def test_a_yaml_confirmation_asks_and_a_refusal_sends_nothing() -> None:
    rig = Rig()
    await rig.act(3)
    assert rig.dialog is not None and rig.dialog.title == "Turn on Lamp?"
    await rig.answer(False)
    assert rig.sent == [] and rig.dialog is None
    await rig.act(3)
    await rig.answer(True)
    assert rig.sent[0]["service_data"] == {"brightness_pct": 40}


async def test_a_double_tap_cannot_confirm_and_an_old_answer_is_dropped() -> None:
    rig = Rig()
    await rig.act(3)
    dialog = rig.dialog
    assert dialog is not None
    await rig.answer(True, after=0.2)
    assert rig.sent == [] and rig.dialog == dialog
    await rig.answer(False)
    await rig.act(3)
    rig.now += 1
    rig.session.on_answer(DialogAnswer(dialog.id, True))
    await rig.drain()
    assert rig.sent == []


async def test_a_question_dies_with_the_view_the_model_and_the_time() -> None:
    rig = Rig()
    await rig.act(3)
    rig.session.close()
    assert rig.dialog is None
    await rig.act(3)
    rig.session.set_model(rig.model, Registries(), Translations())
    assert rig.dialog is None
    await rig.act(3)
    assert rig.dialog is not None
    assert rig.sleeps[-1][0] == 30.0
    rig.sleeps[-1][1].set()
    await rig.drain()
    assert rig.dialog is None and rig.sent == []


async def test_a_registry_edit_closes_a_question_but_not_a_notice() -> None:
    rig = Rig()
    await rig.act(3)
    rig.session.set_model(rig.model, Registries(), Translations(), keep_info=True)
    assert rig.dialog is None  # what it asked may be judged differently now
    rig = Rig(readonly=True, actions_off=True)
    await rig.act(0)
    rig.session.set_model(rig.model, Registries(), Translations(), keep_info=True)
    assert rig.dialog is not None


async def test_nothing_runs_when_not_ready_or_while_a_dialog_is_open() -> None:
    rig = Rig()
    rig.is_ready = False
    await rig.act(0)
    assert rig.sent == [] and rig.shown == []
    rig.is_ready = True
    await rig.act(3)
    await rig.act(0)
    assert rig.sent == []
    rig.is_ready = False
    await rig.answer(True)
    assert rig.sent == []


async def test_a_guarded_entity_needs_a_pin_that_no_one_can_give_yet() -> None:
    rig = Rig()
    await rig.act(1)
    assert rig.sent == []
    assert rig.dialog is not None and rig.dialog.title == "This needs a panel PIN"


async def test_a_stuck_contact_is_refused() -> None:
    rig = Rig()
    await rig.act(0, seconds=31.0)
    assert rig.sent == []


async def test_a_failed_send_is_a_notice() -> None:
    rig = Rig()
    rig.fail = True
    await rig.act(0)
    assert rig.dialog is not None and rig.dialog.kind == NOTICE
    assert rig.dialog.title == "Home Assistant did not confirm this"


async def test_more_info_shows_plain_attributes_and_follows_the_state() -> None:
    rig = Rig()
    await rig.act(2)
    dialog = rig.dialog
    assert dialog is not None and dialog.kind == INFO and dialog.title == "Temp"
    assert dict(dialog.details) == {"Battery level": "90", "Charging": "Yes"}
    rig.set("sensor.temp", "25")
    rig.session.on_changes([Change("sensor.temp", ChangeKind.CHANGED)])
    assert rig.dialog is not None and "25" in rig.dialog.state and rig.dialog.id == dialog.id


async def test_more_info_asks_for_the_map_first_and_else_opens_the_information() -> None:
    rig = Rig()
    asked: list[str] = []

    def show_map(entity_id: str) -> bool:
        asked.append(entity_id)
        return len(asked) > 1

    rig.session._show_map = show_map  # noqa: SLF001
    await rig.act(2)
    assert asked == ["sensor.temp"]
    assert rig.dialog is not None and rig.dialog.kind == INFO
    rig.session.close()
    shown = len(rig.shown)
    await rig.act(2)  # the map took it: no dialog
    assert len(asked) == 2 and len(rig.shown) == shown
    rig.session.show_info("sensor.temp")  # a pushed more-info never asks for the map
    assert len(asked) == 2 and rig.dialog is not None and rig.dialog.kind == INFO


async def test_a_bubble_button_splits_icon_and_card() -> None:
    rig = Rig()
    await rig.act(4)  # the card: the fork's default toggle
    assert rig.calls() == ["light.turn_off"]
    await rig.act(4, "icon_tap")  # the icon: the top-level tap_action, a navigate
    assert rig.dialog is not None and rig.dialog.kind == NOTICE
    assert len(rig.sent) == 1
    await rig.act(4, "hold")
    assert rig.dialog.kind == INFO if rig.dialog else False


async def test_an_icon_gesture_without_its_own_action_runs_the_cards() -> None:
    rig = Rig()
    await rig.act(2, "icon_tap")
    assert rig.dialog is not None and rig.dialog.kind == INFO
    rig = Rig()
    await rig.act(1, "icon_hold")  # the card's hold, not its tap
    assert rig.dialog is not None and rig.dialog.kind == INFO and rig.sent == []


@pytest.mark.parametrize(
    ("index", "slow", "quick"),
    [
        *((i, "hold", "tap") for i in (0, 2, 3, 5, TAP_SIDE, TAP_GARAGE, TAP_DISARM)),
        *((i, "icon_hold", "tap") for i in (2, TAP_SIDE, TAP_GARAGE)),  # an icon without a tap
        (0, "icon_hold", "icon_tap"),
        (ICON_ONLY, "icon_hold", "icon_tap"),
    ],
)
async def test_a_slow_press_without_a_hold_action_does_what_a_tap_does(
    index: int, slow: str, quick: str
) -> None:
    """The same questions, notices, pages and calls, whatever the panel allows, and nothing is
    sent after a stuck contact."""

    async def outcome(gesture: str, seconds: float, options: dict[str, Any]) -> tuple[Any, ...]:
        pin = FakePin(PinResult.RIGHT) if "pin" in options else None
        rig = Rig(**{**options, "pin": pin})
        await rig.act(index, gesture, seconds)
        while rig.dialog is not None and rig.dialog.kind in (CONFIRM, PIN):
            await rig.answer(True, "1234")
        assert rig.shown or rig.went or rig.sent  # it did something
        assert seconds < 30 or rig.sent == []
        sent = [(m["domain"], m["service"], m["target"], m["service_data"]) for m in rig.sent]
        return sent, rig.went, rig.shown, pin and pin.seen

    for options in (
        {}, {"pin": True}, {"pin": True, "keypad": True}, {"readonly": True},
        {"actions_off": True}, {"config": Config(confirm_entities=("light.lamp",))},
    ):
        for seconds in (1.1, 31.0):
            assert await outcome(slow, seconds, options) == await outcome(quick, seconds, options)


def test_a_slow_press_on_an_icon_runs_the_hold_of_the_card_before_the_tap_of_the_icon() -> None:
    card = {"type": "tile", "entity": "light.lamp", "hold_action": {"action": "more-info"},
            "icon_tap_action": {"action": "toggle"}}
    raw = {"views": [{"path": "home", "type": "sections", "sections": [{"cards": [card]}]}]}
    model = build_model(raw, Registries(), {}, PolicyInputs(Config()))
    found = find_action(model.views[0].sections[0].cards[0], "icon_hold")
    assert found is not None and (found[0], found[1].kind) == ("hold", "more_info")


@pytest.mark.parametrize("gesture", ["hold", "icon_hold"])
async def test_a_slow_press_on_a_lock_or_garage_tile_brings_the_keypad(gesture: str) -> None:
    for index, title, call in (
        (TAP_SIDE, "Unlock Side?", "lock.unlock"),
        (TAP_GARAGE, "Close Garage?", "cover.close_cover"),
    ):
        rig = Rig(pin=FakePin(PinResult.WRONG, PinResult.RIGHT))
        await rig.act(index, gesture, 1.1)
        assert rig.dialog is not None
        assert (rig.dialog.kind, rig.dialog.title) == (PIN, title)
        await rig.answer(True, "1111")
        assert rig.sent == [] and rig.dialog is not None and rig.dialog.state == "Wrong PIN"
        await rig.answer(True, "2222")
        assert rig.calls() == [call] and rig.went == []


async def test_a_stuck_contact_operates_no_lock_even_with_the_right_pin() -> None:
    pin = FakePin(PinResult.RIGHT)
    rig = Rig(pin=pin)
    await rig.act(TAP_SIDE, "hold", 31.0)
    await rig.answer(True, "2222")
    assert pin.seen == ["2222"] and rig.sent == []


async def test_a_card_without_an_action_for_the_gesture_is_logged_once_per_model(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG, logger="hapanel")
    rig = Rig()
    await rig.act(99)  # no such card
    await rig.act(ICON_ONLY, "icon_tap")
    assert caplog.records == [] and rig.went == ["#security"]
    for gesture in ("tap", "tap", "hold"):
        await rig.act(ICON_ONLY, gesture)
    rig.session.set_model(rig.model, Registries(), Translations(), keep_info=True)
    await rig.act(ICON_ONLY)
    line = "a card has no action for this gesture"
    assert [r.getMessage() for r in caplog.records] == [line]
    rig.session.set_model(rig.model, Registries(), Translations())
    await rig.act(ICON_ONLY)
    assert [r.getMessage() for r in caplog.records] == [line, line]
    assert rig.went == ["#security"] and rig.sent == [] and rig.shown == []


@pytest.mark.parametrize("bad", ["double_tap", "", "tap_action"])
async def test_an_unknown_gesture_or_path_does_nothing(bad: str) -> None:
    rig = Rig()
    await rig.act(0, bad)
    await rig.act(99)
    assert rig.sent == [] and rig.shown == []


async def test_closing_cancels_a_call_in_flight() -> None:
    rig = Rig()
    started: list[Callable[[], None]] = []

    async def hang(_message: dict[str, Any]) -> None:
        started.append(lambda: None)
        await asyncio.Event().wait()

    rig.session._gate._sender = hang  # type: ignore[union-attr]  # noqa: SLF001
    await rig.act(0)
    assert started
    async with asyncio.timeout(5):
        await rig.session.aclose()


class FakePin:
    def __init__(self, *results: PinResult) -> None:
        self.results = list(results)
        self.wait = 0.0
        self.seen: list[str] = []

    def locked_for(self) -> float:
        return self.wait

    async def verify(self, pin: str) -> PinResult:
        self.seen.append(pin)
        result = self.results.pop(0)
        if result is PinResult.LOCKED:
            self.wait = 61.0
        return result


async def test_the_right_pin_sends_and_also_confirms() -> None:
    pin = FakePin(PinResult.WRONG, PinResult.RIGHT)
    rig = Rig(pin=pin)
    await rig.act(1)
    assert rig.dialog is not None
    assert (rig.dialog.kind, rig.dialog.title, rig.dialog.state) == (
        PIN, "Close Garage?", "Panel PIN"
    )
    await rig.answer(True, "1111")
    assert rig.sent == []
    assert rig.dialog is not None and rig.dialog.state == "Wrong PIN"
    await rig.answer(True, "2222")
    assert pin.seen == ["1111", "2222"]
    assert rig.calls() == ["cover.close_cover"]
    assert rig.dialog is None


async def test_a_locked_pin_says_when_and_a_cancel_checks_nothing() -> None:
    pin = FakePin(PinResult.LOCKED)
    rig = Rig(pin=pin)
    await rig.act(1)
    await rig.answer(False, "1111")
    assert pin.seen == []
    await rig.act(1)
    await rig.answer(True, "1111")
    assert rig.dialog is not None and rig.dialog.title == "PIN locked, try again in 2 min"
    assert rig.sent == []


async def test_a_pin_checked_while_the_view_goes_away_sends_nothing() -> None:
    rig = Rig(pin=FakePin(PinResult.RIGHT))
    await rig.act(1)
    assert rig.dialog is not None
    rig.now += 1
    rig.session.on_answer(DialogAnswer(rig.dialog.id, True, "1111"))
    rig.is_ready = False
    await rig.drain()
    assert rig.sent == []


async def test_the_keypad_sends_a_code_only_when_on_and_locked() -> None:
    for keypad, locked in ((False, True), (True, False)):
        rig = Rig(keypad=keypad, console="away_locked")
        rig.is_ready, rig.is_locked = False, locked
        rig.session.on_alarm_code(AlarmCode("1234"))
        await rig.drain()
        assert rig.sent == []
    rig = Rig(keypad=True, console="away_locked")
    rig.is_ready, rig.is_locked = False, True
    for bad in ("123", "123456789", "12a4", ""):
        rig.session.on_alarm_code(AlarmCode(bad))
    rig.session.on_alarm_code(AlarmCode("0123"))
    await rig.drain()
    assert rig.calls() == ["alarm_control_panel.alarm_disarm"]
    assert rig.sent[0]["service_data"] == {"code": "0123"}
    assert rig.dialog is not None and rig.dialog.title == "Code sent"


async def test_five_codes_a_minute() -> None:
    rig = Rig(keypad=True, console="away_locked")
    rig.is_ready, rig.is_locked = False, True
    for _ in range(6):
        rig.now += 1
        rig.session.on_alarm_code(AlarmCode("1234"))
        await rig.drain()
    assert len(rig.sent) == 5
    rig.now += 60
    rig.session.on_alarm_code(AlarmCode("1234"))
    await rig.drain()
    assert len(rig.sent) == 6


async def test_the_override_ends_after_a_question_and_only_in_owner_override() -> None:
    rig = Rig()
    rig.session.on_end_override()
    await rig.drain()
    assert rig.dialog is not None and rig.dialog.title == "Not allowed on this panel"
    rig = Rig(console="owner_override")
    rig.session.on_end_override()
    await rig.drain()
    assert rig.dialog is not None and rig.dialog.title == "End owner override?"
    await rig.answer(True)
    assert rig.sent[0]["target"] == {"entity_id": ["input_boolean.console_end_override"]}


def test_no_code_in_a_repr() -> None:
    assert "1234" not in repr(DialogAnswer(1, True, "1234")) + repr(AlarmCode("1234"))


LOCK, SHADE = 5, 6


async def test_an_entity_rows_control_runs_by_its_place_in_the_config() -> None:
    rig = Rig()
    path = f"views[0].sections[0].cards[{len(CARDS) - 1}]"
    rig.session.on_control(CardControl(path, 3, "Toggle"))
    await rig.drain()
    assert rig.calls() == ["light.turn_off"]
    assert rig.sent[0]["target"] == {"entity_id": ["light.lamp"]}
    rig.session.on_control(CardControl(path, 0, "Toggle"))
    await rig.drain()
    assert len(rig.sent) == 1


async def test_a_slider_value_reaches_the_gate_and_is_clamped() -> None:
    rig = Rig()
    path = f"views[0].sections[0].cards[{SHADE}]"
    rig.session.on_control(CardControl(path, 3, "Position", 140.0))
    await rig.drain()
    assert rig.calls() == ["cover.set_cover_position"]
    assert rig.sent[0]["service_data"] == {"position": 100}
    assert rig.sent[0]["target"] == {"entity_id": ["cover.shade"]}


@pytest.mark.parametrize(
    ("index", "label", "value"),
    [(3, "Open", 1.0), (9, "Position", 1.0), (-1, "Position", 1.0), (3, "Position", float("nan"))],
)
async def test_a_control_that_no_longer_matches_runs_nothing(
    index: int, label: str, value: float
) -> None:
    rig = Rig()
    path = f"views[0].sections[0].cards[{SHADE}]"
    rig.session.on_control(CardControl(path, index, label, value))
    await rig.drain()
    assert rig.sent == [] and rig.shown == []


async def test_the_information_panel_carries_the_cards_controls() -> None:
    rig = Rig()
    await rig.act(SHADE, "hold")
    assert rig.dialog is not None and rig.dialog.kind == INFO
    assert [c.label for c in rig.dialog.controls] == ["Open", "Close", "Stop", "Position"]
    rig.session.on_control(CardControl(rig.dialog.path, 1, "Close"))
    await rig.drain()
    assert rig.calls() == ["cover.close_cover"]
    assert rig.dialog.kind == INFO  # still open


async def test_a_code_is_refused_while_the_keypad_is_off() -> None:
    rig = Rig()
    rig.session.on_control(CardControl(f"views[0].sections[0].cards[{LOCK}]", 1, "Unlock"))
    await rig.drain()
    assert rig.sent == []
    assert rig.dialog is not None
    assert (rig.dialog.kind, rig.dialog.title) == (
        NOTICE, "This needs an alarm code, and the keypad is off"
    )


async def test_a_code_is_asked_for_before_the_pin_and_sent_with_the_call() -> None:
    pin = FakePin(PinResult.RIGHT)
    rig = Rig(keypad=True, pin=pin)
    lock = CardControl(f"views[0].sections[0].cards[{LOCK}]", 0, "Lock")
    rig.session.on_control(lock)
    await rig.drain()
    assert rig.dialog is not None
    assert (rig.dialog.kind, rig.dialog.state) == (PIN, "Alarm code")
    await rig.answer(True, "12x4")  # not a code
    assert rig.sent == [] and rig.dialog is None
    rig.session.on_control(lock)
    await rig.drain()
    await rig.answer(True, "1234")
    assert pin.seen == [] and rig.sent == []  # the code is not tried as a PIN
    assert rig.dialog is not None and (rig.dialog.kind, rig.dialog.state) == (PIN, "Panel PIN")
    await rig.answer(True, "9999")
    assert pin.seen == ["9999"]
    assert [m["service_data"] for m in rig.sent] == [{"code": "1234"}]
    assert "1234" not in repr(rig.shown)


async def test_a_lock_tile_that_only_navigates_asks_for_the_pin_and_operates_it() -> None:
    pin = FakePin(PinResult.WRONG, PinResult.RIGHT)
    rig = Rig(pin=pin)
    await rig.act(GO_SIDE)
    assert rig.dialog is not None
    assert (rig.dialog.kind, rig.dialog.title, rig.dialog.state) == (
        PIN, "Unlock Side?", "Panel PIN"
    )
    await rig.answer(True, "1111")
    assert rig.sent == []
    assert rig.dialog is not None and rig.dialog.state == "Wrong PIN"
    rig.set("lock.side", "unlocked")  # the service was fixed when the dialog opened
    await rig.answer(True, "2222")
    assert rig.calls() == ["lock.unlock"]
    assert rig.sent[0]["target"] == {"entity_id": ["lock.side"]}
    assert rig.dialog is None and rig.went == []


async def test_a_garage_door_tile_that_only_navigates_needs_one_keypad_and_no_question() -> None:
    rig = Rig(pin=FakePin(PinResult.RIGHT))
    rig.set("cover.garage", "closed")
    await rig.act(GO_GARAGE)
    assert rig.dialog is not None
    assert (rig.dialog.kind, rig.dialog.title) == (PIN, "Open Garage?")
    await rig.answer(True, "2222")
    assert rig.calls() == ["cover.open_cover"]
    assert rig.dialog is None and rig.went == []


@pytest.mark.parametrize(
    ("index", "gesture", "has_pin", "switches"),
    [
        (GO_SIDE, "tap", False, {}),  # no PIN installed
        (GO_SIDE, "tap", True, {"readonly": True, "actions_off": True}),
        (GO_SIDE, "tap", True, {"actions_off": True}),
        (GO_SIDE, "hold", True, {}),
        (GO_SIDE, "icon_tap", True, {}),
        (GO_SHADE, "tap", True, {}),  # a cover that needs no PIN
        (GO_BACK, "tap", True, {}),  # no card of the dashboard operates this lock
        (GO_ALARM, "tap", True, {}),
        (GO_DOOR, "tap", True, {}),
        (GO_FRONT, "tap", True, {}),  # wants a code, and the keypad for codes is off
    ],
)
async def test_every_other_navigate_tile_still_opens_its_pop_up(
    index: int, gesture: str, has_pin: bool, switches: dict[str, bool]
) -> None:
    pin = FakePin(PinResult.RIGHT) if has_pin else None
    rig = Rig(pin=pin, **switches)
    await rig.act(index, gesture)
    assert rig.went == ["#security"]
    assert rig.sent == [] and rig.shown == []


@pytest.mark.parametrize("value", ["unavailable", "unknown"])
async def test_a_lock_tile_of_a_lock_without_a_state_still_opens_its_pop_up(value: str) -> None:
    rig = Rig(pin=FakePin(PinResult.RIGHT))
    rig.set("lock.side", value)
    await rig.act(GO_SIDE)
    assert rig.went == ["#security"]
    assert rig.sent == [] and rig.shown == []


async def test_a_lock_tile_still_opens_its_pop_up_while_the_pin_is_locked_out() -> None:
    pin = FakePin(PinResult.RIGHT)
    pin.wait = 1800.0
    rig = Rig(pin=pin)
    await rig.act(GO_SIDE)
    assert rig.went == ["#security"]
    assert rig.sent == [] and rig.shown == []


async def test_a_lock_tile_of_a_lock_with_a_code_asks_for_the_code_then_the_pin() -> None:
    pin = FakePin(PinResult.RIGHT)
    rig = Rig(keypad=True, pin=pin)
    await rig.act(GO_FRONT)
    assert rig.dialog is not None
    assert (rig.dialog.kind, rig.dialog.title, rig.dialog.state) == (
        PIN, "Unlock Front?", "Alarm code"
    )
    await rig.answer(True, "1234")
    assert rig.dialog is not None and (rig.dialog.kind, rig.dialog.state) == (PIN, "Panel PIN")
    await rig.answer(True, "9999")
    assert pin.seen == ["9999"]
    assert rig.calls() == ["lock.unlock"]
    assert rig.sent[0]["service_data"] == {"code": "1234"}
    assert rig.went == []
