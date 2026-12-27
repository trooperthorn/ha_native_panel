"""Taps to gated service calls, and the one dialog on screen (M4, PLAN.md 7).

The GUI sends a card path and a gesture, never a service, an entity or data. `ActionSession`
finds the card's action in the model, resolves a toggle from the store and hands the call to
`Gate.submit`; a call that needs a confirmation waits for the answer to its dialog.

Gestures: `tap`, `hold`, `icon_tap` and `icon_hold`. An icon gesture whose own action is absent or
`none` falls through to the card's, as a click does in the browser. A hold that then has no action,
or `none`, runs what a tap at the same place runs, as Bubble Card (tools/tap-actions.js) and the
frontend (has-action.ts, action-handler-directive.ts) do. Double taps are not read.
A bubble-card's top-level `tap_action` belongs to its icon and `button_action.tap_action` to the
card (ha_card_bubble components/base-card/create.js).

A toggle sends the first service of its pair when the state is `off`, `closed` or `locked` and the
second otherwise (frontend STATES_OFF); it is refused when the state is missing, unavailable or
unknown, where the frontend would guess. A one-service pair (button, scene) needs no state.

A tap on a lock or garage-door tile whose `tap_action` only navigates runs that toggle instead,
when a panel PIN is installed and the gate would ask for it: the keypad comes up at once. Without
a PIN, with a switch off, or when another card of the dashboard does not operate the entity, the
navigate runs. A hold action and an icon tap always keep the YAML's action; a hold that runs the
`tap_action` for want of its own counts as the tap.

A tap on one item of a card (a badge, a glance cell, a row) arrives as the item's index and key
(`present.taps`). It opens more-info or navigates. An item that would call a service gets the
"not allowed" notice, since items are not in the allowlist, except a heading badge: the importer
extracts its actions like a card's, so they run through the gate.

The service is fixed when the dialog opens: confirming "Close" can never open, whatever the state
did meanwhile. One dialog exists at a time and it expires after `DIALOG_SECONDS`. An answer must
name its id, a yes within `ARM_SECONDS` of opening is ignored (a double tap must not confirm), and
leaving the main view or losing the connection drops the dialog unanswered.

`Dialog` texts are fixed words plus the entity name, its formatted state and plain attributes; the
GUI draws them as plain text. Log lines carry reasons only. A press on a card that has no action
for it, such as the name of a bubble button whose only action is its icon's, does nothing, as in the
browser, and is logged once per card and model.
"""

import asyncio
import logging
import math
import re
from collections import deque
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from hapanel.engine.actions.gate import (
    ACK_CONFIRM,
    ACK_PIN,
    END_OVERRIDE_ENTITY,
    Allowlist,
    CallRequest,
    Gate,
    GateResult,
    Reason,
    Sender,
)
from hapanel.engine.actions.pin import PinGuard, PinResult
from hapanel.engine.format import clean_text, state_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, EntityState, EntityStore
from hapanel.engine.importer.actions import ActionSpec, toggle_services
from hapanel.engine.importer.cards import HOME_CARD
from hapanel.engine.importer.model import DEFAULT_DASHBOARD, CardNode, Dashboard
from hapanel.engine.importer.room import room_link
from hapanel.engine.present.controls import VERBS, ControlView, build_controls, card_controls
from hapanel.engine.present.items import entity_name
from hapanel.engine.present.taps import item_taps
from hapanel.engine.switches import Switches
from hapanel.engine.translations import Translations

log = logging.getLogger(__name__)

TAP, HOLD, ICON_TAP, ICON_HOLD = "tap", "hold", "icon_tap", "icon_hold"
GESTURES = frozenset({TAP, HOLD, ICON_TAP, ICON_HOLD})
_SLOTS = {
    TAP: "tap_action", HOLD: "hold_action",
    ICON_TAP: "icon_tap_action", ICON_HOLD: "icon_hold_action",
}
_BUBBLE_SLOTS = {
    TAP: "button_action.tap_action", HOLD: "button_action.hold_action",
    ICON_TAP: "tap_action", ICON_HOLD: "hold_action",
}
_FALLBACK = {ICON_TAP: (TAP,), HOLD: (TAP,), ICON_HOLD: (HOLD, ICON_TAP, TAP)}
_STATES_OFF = frozenset({"off", "closed", "locked"})
_NO_STATE = frozenset({"unavailable", "unknown"})
# A pop-up or a view of this dashboard, the rule the importer checks a card's navigate with.
_OWN_PAGE = re.compile(rf"#.+|(/{DEFAULT_DASHBOARD}/)?[^/#]+")

DIALOG_SECONDS = 30.0
NOTICE_SECONDS = 5.0
ARM_SECONDS = 0.5  # a yes sooner than this is the second half of a double tap
MAX_DETAILS = 12
MAX_DETAIL_CHARS = 80

CONFIRM, INFO, NOTICE, PIN = "confirm", "info", "notice", "pin"

ALARM_ENTITY = "alarm_control_panel.elk_m1_area_1"  # the gate's fixed disarm pair
CODE_SHAPE = re.compile(r"[0-9]{4,8}")
CODES_PER_WINDOW = 5
CODE_WINDOW_SECONDS = 60.0

_NOTICES = {
    Reason.READONLY: "This panel is read-only",
    Reason.ACTIONS_OFF: "Actions are switched off on this panel",
    Reason.RATE_CARD: "Too many taps",
    Reason.RATE_TOTAL: "Too many taps",
    Reason.BUSY: "Busy, try again",
    Reason.SEND_FAILED: "Home Assistant did not confirm this",
    Reason.NEEDS_PIN: "This needs a panel PIN",
    Reason.NEEDS_CODE: "This needs an alarm code",
}
NOT_ALLOWED = "Not allowed on this panel"
NOT_CONNECTED = "Not connected"
UNAVAILABLE = "Unavailable"
KEYPAD_OFF = "This needs an alarm code, and the keypad is off"
NO_SUCH_PAGE = "That page is not available on this panel"

# Attributes that say nothing to a person, or that must not be shown.
_HIDDEN = frozenset({
    "friendly_name", "icon", "supported_features", "unit_of_measurement", "device_class",
    "state_class", "attribution", "assumed_state", "restored", "id", "entity_id", "editable",
})
_HIDDEN_PARTS = ("token", "url", "picture", "password", "code", "secret")


@dataclass(frozen=True, slots=True)
class Dialog:
    id: int
    kind: str  # confirm | info | notice | pin
    title: str
    state: str = ""
    details: tuple[tuple[str, str], ...] = ()
    controls: tuple[ControlView, ...] = ()  # of the card at `path`
    path: str = ""


@dataclass(frozen=True, slots=True)
class CardAction:
    """GUI to engine: a gesture on the card at `path`, held for `seconds`."""

    path: str
    gesture: str
    seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class CardControl:
    """GUI to engine: control `index` of the card at `path` was used. `label` must still be that
    control's, so a list that changed under the finger runs nothing. `value` is a slider's."""

    path: str
    index: int
    label: str
    value: float = 0.0


@dataclass(frozen=True, slots=True)
class CardItem:
    """GUI to engine: item `index` of the card at `path` was tapped. `key` must still be that
    item's (`ItemView.key`), so a list that changed under the finger opens nothing."""

    path: str
    index: int
    key: str


@dataclass(frozen=True, slots=True)
class DialogControl:
    """GUI to engine: a control of information dialog `id`; its card is the dialog's own."""

    id: int
    index: int
    label: str
    value: float = 0.0


@dataclass(frozen=True, slots=True)
class DialogAnswer:
    """GUI to engine: the answer to dialog `id`; closing it is `accepted=False`. `code` is the
    PIN of a `pin` dialog and never appears in a repr."""

    id: int
    accepted: bool
    code: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True)
class AlarmCode:
    """GUI to engine: a code from the keypad of the locked screen."""

    code: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class EndOverride:
    """GUI to engine: the end-override button."""


class _Policy(Protocol):
    @property
    def confirm_entities(self) -> tuple[str, ...]: ...

    @property
    def pin_entities(self) -> tuple[str, ...]: ...


def find_action(node: CardNode, gesture: str) -> tuple[str, ActionSpec] | None:
    """The action the gesture runs and the gesture it belongs to, or None when the card has none
    for it."""
    bubble = node.type == "custom:bubble-card"
    slots = _BUBBLE_SLOTS if bubble else _SLOTS
    by_slot = {entry.path: entry.spec for entry in node.actions}
    for name in (gesture, *_FALLBACK.get(gesture, ())):
        spec = by_slot.get(slots[name])
        if spec is not None and spec.kind != "none":
            return name, spec
    return None


def _wants_code(service: str, state: EntityState) -> bool:
    """Whether Home Assistant refuses this alarm or lock call without a code."""
    if state.attributes.get("code_format") is None:
        return False
    return "alarm_arm_" not in service or state.attributes.get("code_arm_required") is not False


class ActionSession:
    """Loop-thread only. `show` receives the dialog to draw, or None to close it."""

    def __init__(
        self,
        *,
        store: EntityStore,
        config: _Policy,
        switches: Switches,
        sender: Sender,
        clock: Callable[[], float],
        sleep: Callable[[float], Awaitable[None]],
        show: Callable[[Dialog | None], None],
        node: Callable[[str], CardNode | None],
        console_state: Callable[[], str],
        ready: Callable[[], bool],
        locked: Callable[[], bool] = lambda: False,
        pin: PinGuard | None = None,
        keypad: bool = False,
        navigate: Callable[[str], bool] = lambda _path: False,
        show_camera: Callable[[CardNode], bool] = lambda _node: False,
        show_map: Callable[[str], bool] = lambda _entity_id: False,
    ) -> None:
        self._show_camera = show_camera  # shows a camera card alone; False when it may not
        self._show_map = show_map  # shows where an entity is; False when it has no location
        self._navigate = navigate  # opens a pop-up or a view; False when there is none
        self._store = store
        self._config = config
        self._switches = switches
        self._sender = sender
        self._clock = clock
        self._sleep = sleep
        self._show = show
        self._node = node
        self._console_state = console_state
        self._ready = ready
        self._locked = locked  # LOCKED on fresh data: the keypad's screen
        self._pin = pin
        self._keypad = keypad
        self._codes: deque[float] = deque()
        self._registries = Registries()
        self._translations = Translations()
        self._gate: Gate | None = None
        self._dialog: Dialog | None = None
        self._entity = ""  # the entity an info dialog shows
        self._path = ""  # and the card it was opened from
        self._no_action: set[str] = set()  # cards of this model logged for having no action
        self._for_code = False  # the open pin dialog asks for an alarm or lock code
        self._pending: CallRequest | None = None
        self._last_id = 0
        self._opened = 0.0
        self._on_locked = False  # the open dialog was opened on the locked screen
        self._tasks: set[asyncio.Future[object]] = set()
        self._expiry: asyncio.Future[object] | None = None

    def set_model(
        self, model: Dashboard, registries: Registries, translations: Translations,
        *, keep_info: bool = False,
    ) -> None:
        """A new allowlist from a new model; an open question no longer applies. With `keep_info`
        (only the registries changed) a dialog that asks nothing stays open."""
        self._registries, self._translations = registries, translations
        if not keep_info:
            self._no_action.clear()
        allowlist = Allowlist.from_model(model)
        if self._gate is None:
            self._gate = Gate(
                allowlist=allowlist, registries=registries, states=self._store,
                actions_config=self._config, switches=self._switches, sender=self._sender,
                clock=self._clock, pin_enabled=True,  # no PIN set refuses, it never waves through
            )
        else:
            self._gate.adopt(allowlist, registries)
        if not (keep_info and self._pending is None and not self._for_code):
            self.close()

    def on_action(self, action: CardAction) -> None:
        if action.gesture not in GESTURES or not self._ready():
            return
        if self._dialog is not None and self._dialog.kind != NOTICE:
            return  # a dialog is modal, whatever the screen let through
        node = self._node(action.path)
        if node is None:
            return
        found = find_action(node, action.gesture)
        if found is None:
            if action.path not in self._no_action:
                self._no_action.add(action.path)
                log.info("a card has no action for this gesture")
            return
        gesture, spec = found
        if (
            spec.kind == "more_info" and spec.entity_id is not None
            and node.type == "picture-entity"
            and node.fields.get("entity") == spec.entity_id and self._show_camera(node)
        ):
            return
        direct = None
        if gesture == TAP and action.gesture != ICON_TAP:
            direct = self._guarded_toggle(node, spec)
        if direct is not None:
            state = self._store.get(direct.entity_id or "")
            self._call(
                direct, action.path, action.seconds,
                needs_code=state is not None and _wants_code(direct.services[0], state),
            )
            return
        self._run(spec, action.path, action.seconds)

    def _guarded_toggle(self, node: CardNode, spec: ActionSpec) -> ActionSpec | None:
        """The toggle a tap on a lock or garage-door tile runs in place of its navigate, so the
        PIN keypad comes up at once. None keeps the navigate: no PIN is installed or the PIN is
        locked out, the entity has no usable state, the gate refuses one of the two services or
        asks no PIN for it, or the lock wants a code and the keypad for codes is off."""
        entity = node.fields.get("entity")
        gate = self._gate
        if (
            spec.kind != "navigate" or node.type != "tile" or not isinstance(entity, str)
            or entity.partition(".")[0] not in ("lock", "cover")
            or self._pin is None or self._pin.locked_for() > 0 or gate is None
            or self._switches.readonly or self._switches.actions_off  # asked here: no log line
        ):
            return None
        toggle = ActionSpec("toggle", entity, toggle_services(entity))
        for service in toggle.services:
            domain, _, name = service.partition(".")
            checked = gate.check(
                CallRequest(domain, name, {"entity_id": [entity]}, {}), self._console_state()
            )
            if (
                not checked.allowed or checked.gate_class is None
                or not checked.gate_class.pin_required
            ):
                return None
        state = self._store.get(entity)
        if state is None or state.state in _NO_STATE:
            return None
        if _wants_code(toggle.services[0], state) and not self._keypad:
            return None
        return toggle

    def on_item(self, used: CardItem) -> None:
        if not self._ready() or (self._dialog is not None and self._dialog.kind != NOTICE):
            return
        node = self._node(used.path)
        if node is None:
            return
        tap = item_taps(node, self._store).get(used.index)
        spec = None if tap is None or tap.key != used.key else tap.spec
        if spec is None:
            return
        if node.type != "heading":  # the importer has not judged this action
            if spec.kind in ("toggle", "perform_action"):
                self._notice(NOT_ALLOWED)
                return
            path = spec.navigation_path or ""
            own = _OWN_PAGE.fullmatch(path) or (node.type == HOME_CARD and room_link(path))
            if spec.kind == "navigate" and not own:
                self._notice(NO_SUCH_PAGE)
                return
        self._run(spec, used.path, 0.0)

    def _run(self, spec: ActionSpec, path: str, seconds: float) -> None:
        if spec.kind == "more_info" and spec.entity_id is not None:
            if not self._show_map(spec.entity_id):
                self._open_info(spec.entity_id, path)
        elif spec.kind in ("toggle", "perform_action"):
            self._call(spec, path, seconds)
        elif spec.kind == "navigate":
            if not self._navigate(spec.navigation_path or ""):
                self._notice(NO_SUCH_PAGE)
        else:
            self._notice(NOT_ALLOWED)

    def on_control(self, used: CardControl) -> None:
        dialog = self._dialog
        if not self._ready() or (dialog is not None and dialog.kind not in (NOTICE, INFO)):
            return
        node = self._node(used.path)
        control = None if node is None else card_controls(node, self._store).get(used.index)
        state = None if control is None else self._store.get(control.spec.entity_id or "")
        if control is None or state is None:
            return
        if control.view.label != used.label or not math.isfinite(used.value):
            return
        if dialog is not None and dialog.kind == INFO:
            self._restart_expiry(dialog.id, DIALOG_SECONDS)
        spec = control.spec
        data: dict[str, Any] = {}
        if control.option:
            data = {str(spec.variable): control.option}
        elif spec.variable is not None and spec.variable_kind != "code":
            data = {spec.variable: used.value}
        self._call(
            spec, used.path, 0.0, data,
            needs_code=spec.variable_kind == "code" and _wants_code(spec.services[0], state),
        )

    def on_dialog_control(self, used: DialogControl) -> None:
        dialog = self._dialog
        if dialog is not None and dialog.kind == INFO and dialog.id == used.id:
            self.on_control(CardControl(dialog.path, used.index, used.label, used.value))

    def surface_changed(self) -> None:
        """A pop-up opened or closed: card paths now mean other cards, so an information dialog,
        whose controls name one, goes. A question keeps its fixed call."""
        if self._dialog is not None and self._dialog.kind == INFO:
            self.close()

    def on_answer(self, answer: DialogAnswer) -> None:
        dialog, pending = self._dialog, self._pending
        if dialog is None or answer.id != dialog.id:
            return  # an answer to a dialog that is gone
        if answer.accepted and self._clock() - self._opened < ARM_SECONDS:
            return
        for_code = self._for_code
        self.close()
        if not answer.accepted or pending is None or not self._ready():
            return
        if dialog.kind == CONFIRM:
            self._start(self._submit(pending, frozenset({ACK_CONFIRM})))
        elif dialog.kind == PIN and for_code:
            if CODE_SHAPE.fullmatch(answer.code) and self._code_allowed():
                data = {**(pending.service_data or {}), "code": answer.code}
                self._start(self._submit(replace(pending, service_data=data), frozenset()))
        elif dialog.kind == PIN:
            self._start(self._check_pin(pending, answer.code))

    def on_alarm_code(self, message: AlarmCode) -> None:
        """Send the code to the alarm; Home Assistant and the ELK decide, this panel does not."""
        if not self._keypad or not self._locked() or not CODE_SHAPE.fullmatch(message.code):
            return
        if self._code_allowed():
            self._start(self._send_code(message.code))

    def _code_allowed(self) -> bool:
        """Count one code against the limit; a notice when it is used up."""
        now = self._clock()
        while self._codes and now - self._codes[0] >= CODE_WINDOW_SECONDS:
            self._codes.popleft()
        if len(self._codes) >= CODES_PER_WINDOW:
            self._notice("Too many tries, wait a minute")
            return False
        self._codes.append(now)
        return True

    async def _send_code(self, code: str) -> None:
        call = CallRequest(
            "alarm_control_panel", "alarm_disarm", {"entity_id": [ALARM_ENTITY]}, {"code": code},
            card="keypad",
        )
        # The alarm code is the proof here: a panel PIN on top could not be asked for on LOCKED.
        if await self._submit(call, frozenset({ACK_CONFIRM, ACK_PIN})):
            self._notice("Code sent")

    def on_end_override(self) -> None:
        if not self._ready() or (self._dialog is not None and self._dialog.kind != NOTICE):
            return
        call = CallRequest(
            "input_boolean", "turn_on", {"entity_id": [END_OVERRIDE_ENTITY]}, {}, card="override"
        )
        self._ask(call, "End owner override?")

    def on_changes(self, changes: list[Change]) -> None:
        """Keep an open information dialog current."""
        dialog = self._dialog
        if (
            dialog is not None and dialog.kind == INFO
            and any(change.entity_id == self._entity for change in changes)
        ):
            self._put(self._info(self._entity, dialog.id, self._path))

    def close(self, *, keep_notice: bool = False) -> None:
        if (
            keep_notice and self._dialog is not None and self._dialog.kind == NOTICE
            and self._on_locked
        ):
            return  # the keypad's own notice; one from the main view stays off the lock screen
        self._pending = None
        self._for_code = False
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        if self._dialog is not None:
            self._put(None)

    async def aclose(self) -> None:
        self.close()
        tasks = tuple(self._tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # -- calls ---------------------------------------------------------------------------

    def _call(
        self, spec: ActionSpec, path: str, seconds: float,
        extra: Mapping[str, Any] | None = None, *, needs_code: bool = False,
    ) -> None:
        service = spec.services[0] if spec.services else ""
        targets = sorted(spec.target_entity_ids)
        if spec.kind == "toggle":
            if spec.entity_id is None:
                self._notice(NOT_ALLOWED)
                return
            targets = [spec.entity_id]
            state = self._store.get(spec.entity_id)
            if state is None or state.state == "unavailable" or (
                len(spec.services) > 1 and state.state in _NO_STATE
            ):
                self._notice(UNAVAILABLE)
                return
            if len(spec.services) > 1 and state.state not in _STATES_OFF:
                service = spec.services[1]
        domain, _, name = service.partition(".")
        data = {k: v for k, v in (spec.data or {}).items() if k != "entity_id"}
        data.update(extra or {})
        call = CallRequest(
            domain, name, {"entity_id": targets} if targets else None, data,
            card=path, contact_seconds=seconds,
        )
        if needs_code:
            self._ask_code(call)
            return
        if spec.confirmation:
            self._ask(call)
        else:
            self._start(self._submit(call, frozenset()))

    async def _submit(self, call: CallRequest, acknowledged: frozenset[str]) -> bool:
        """True when Home Assistant took the call."""
        gate = self._gate
        if gate is None:
            self._notice(NOT_CONNECTED)
            return False
        result: GateResult = await gate.submit(
            call, self._console_state(), acknowledged=acknowledged
        )
        if result.allowed:
            return True
        log.info("action refused: %s", result.reason.value)
        if result.reason is Reason.NEEDS_CONFIRM and self._ready():
            self._ask(call)
        elif result.reason is Reason.NEEDS_PIN and self._pin is not None and self._ready():
            self._ask_pin(call)
        else:
            self._notice(_NOTICES.get(result.reason, NOT_ALLOWED))
        return False

    def _ask_code(self, call: CallRequest) -> None:
        """Ask for the code Home Assistant wants with this call. Codes cross the LAN in clear
        text, so the keypad setting that guards the locked screen's keypad guards this too."""
        if not self._keypad:
            self._notice(KEYPAD_OFF)
            return
        self.close()
        self._open(Dialog(self._next_id(), PIN, self._title(call), "Alarm code"))
        self._pending, self._for_code = call, True

    def _ask_pin(self, call: CallRequest, state: str = "Panel PIN") -> None:
        """The PIN dialog; a right PIN also confirms the call its title names."""
        wait = 0.0 if self._pin is None else self._pin.locked_for()
        self.close()
        if wait > 0:
            self._notice(f"PIN locked, try again in {math.ceil(wait / 60)} min")
            return
        self._open(Dialog(self._next_id(), PIN, self._title(call), state))
        self._pending = call

    async def _check_pin(self, call: CallRequest, code: str) -> None:
        if self._pin is None:
            return
        result = await self._pin.verify(code)
        if not self._ready():
            return
        if result is PinResult.RIGHT:
            await self._submit(call, frozenset({ACK_CONFIRM, ACK_PIN}))
        elif result is PinResult.FAILED:
            self._notice("The PIN could not be checked")
        else:
            self._ask_pin(call, "Wrong PIN")

    def _title(self, call: CallRequest) -> str:
        targets = (call.target or {}).get("entity_id", [])
        verb = VERBS.get(str(call.service), "Run")
        names = ", ".join(self._name(entity_id) for entity_id in targets[:3])
        if len(targets) > 3:
            names += f" and {len(targets) - 3} more"
        return f"{verb} {names}?" if names else f"{verb}?"

    def _ask(self, call: CallRequest, title: str = "") -> None:
        # What the gate would refuse anyway is said at once, not after a question.
        if self._gate is not None:
            checked = self._gate.check(call, self._console_state())
            if not checked.allowed:
                log.info("action refused: %s", checked.reason.value)
                self._notice(_NOTICES.get(checked.reason, NOT_ALLOWED))
                return
        self.close()
        self._open(Dialog(self._next_id(), CONFIRM, title or self._title(call)))
        self._pending = call

    # -- dialogs -------------------------------------------------------------------------

    def _next_id(self) -> int:
        self._last_id += 1
        return self._last_id

    def _name(self, entity_id: str) -> str:
        return clean_text(
            entity_name(None, self._store.get(entity_id), entity_id), MAX_DETAIL_CHARS
        )

    def toast(self, text: str, seconds: float) -> None:
        """A pushed notification. Like every notice it never replaces a question."""
        before = self._last_id
        self._notice(text)
        if self._last_id != before:
            self._restart_expiry(self._last_id, seconds)

    def show_info(self, entity_id: str) -> None:
        """A pushed more-info: no controls, and never over a question."""
        if self._ready() and (self._dialog is None or self._dialog.kind in (NOTICE, INFO)):
            self._open_info(entity_id, "")

    def _notice(self, text: str) -> None:
        """A notice never replaces a question; it does replace an information dialog."""
        if self._dialog is not None and self._dialog.kind not in (NOTICE, INFO):
            return
        self._open(Dialog(self._next_id(), NOTICE, text))

    def _open_info(self, entity_id: str, path: str) -> None:
        self.close()
        self._entity, self._path = entity_id, path
        self._open(self._info(entity_id, self._next_id(), path))

    def _info(self, entity_id: str, dialog_id: int, path: str) -> Dialog:
        state = self._store.get(entity_id)
        node = self._node(path)
        controls = () if node is None or node.fields.get("entity") != entity_id else tuple(
            control.view for control in build_controls(node, state)
        )
        if state is None:
            return Dialog(dialog_id, INFO, self._name(entity_id), UNAVAILABLE)
        details: list[tuple[str, str]] = []
        for key, value in state.attributes.items():
            if len(details) >= MAX_DETAILS:
                break
            low = key.lower()
            if low in _HIDDEN or any(part in low for part in _HIDDEN_PARTS):
                continue
            if isinstance(value, bool):
                text = "Yes" if value else "No"
            elif isinstance(value, (int, float, str)) and value != "":
                text = str(value)
            else:
                continue
            details.append((
                clean_text(key.replace("_", " ").capitalize(), MAX_DETAIL_CHARS),
                clean_text(text, MAX_DETAIL_CHARS),
            ))
        shown = state_text(
            state, self._registries.entities.get(entity_id), self._translations
        )
        return Dialog(
            dialog_id, INFO, self._name(entity_id), shown, tuple(details), controls, path
        )

    def _open(self, dialog: Dialog) -> None:
        self._opened = self._clock()
        self._on_locked = self._locked()
        self._put(dialog)
        seconds = NOTICE_SECONDS if dialog.kind == NOTICE else DIALOG_SECONDS
        self._restart_expiry(dialog.id, seconds)

    def _restart_expiry(self, dialog_id: int, seconds: float) -> None:
        if self._expiry is not None:
            self._expiry.cancel()
        self._expiry = self._start(self._expire(dialog_id, seconds))

    async def _expire(self, dialog_id: int, seconds: float) -> None:
        await self._sleep(seconds)
        if self._dialog is not None and self._dialog.id == dialog_id:
            self._expiry = None  # this task: closing must not cancel it
            self.close()

    def _put(self, dialog: Dialog | None) -> None:
        if dialog != self._dialog:
            self._dialog = dialog
            self._show(dialog)

    def _start(self, work: Coroutine[Any, Any, object]) -> asyncio.Future[object]:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Future[object]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            log.error("an action task raised %s", type(error).__name__)
