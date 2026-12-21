"""Taps to gated service calls, and the one dialog on screen (M4, PLAN.md 7).

The GUI sends a card path and a gesture, never a service, an entity or data. `ActionSession`
finds the card's action in the model, resolves a toggle from the store and hands the call to
`Gate.submit`; a call that needs a confirmation waits for the answer to its dialog.

Gestures: `tap`, `hold`, `icon_tap` and `icon_hold`. An icon gesture whose own action is absent or
`none` falls through to the card's, as a click does in the browser. Double taps are not read.
A bubble-card's top-level `tap_action` belongs to its icon and `button_action.tap_action` to the
card (ha_card_bubble components/base-card/create.js).

A toggle sends the first service of its pair when the state is `off`, `closed` or `locked` and the
second otherwise (frontend STATES_OFF); it is refused when the state is missing, unavailable or
unknown, where the frontend would guess. A one-service pair (button, scene) needs no state.

The service is fixed when the dialog opens: confirming "Close" can never open, whatever the state
did meanwhile. One dialog exists at a time and it expires after `DIALOG_SECONDS`. An answer must
name its id, a yes within `ARM_SECONDS` of opening is ignored (a double tap must not confirm), and
leaving the main view or losing the connection drops the dialog unanswered.

`Dialog` texts are fixed words plus the entity name, its formatted state and plain attributes; the
GUI draws them as plain text. Log lines carry reasons only.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any, Protocol

from hapanel.engine.actions.gate import (
    ACK_CONFIRM,
    Allowlist,
    CallRequest,
    Gate,
    GateResult,
    Reason,
    Sender,
)
from hapanel.engine.format import clean_text, state_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, EntityStore
from hapanel.engine.importer.actions import ActionSpec
from hapanel.engine.importer.model import CardNode, Dashboard
from hapanel.engine.present.items import entity_name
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
_FALLBACK = {ICON_TAP: TAP, ICON_HOLD: HOLD}
_STATES_OFF = frozenset({"off", "closed", "locked"})
_NO_STATE = frozenset({"unavailable", "unknown"})

DIALOG_SECONDS = 30.0
NOTICE_SECONDS = 5.0
ARM_SECONDS = 0.5  # a yes sooner than this is the second half of a double tap
MAX_DETAILS = 12
MAX_DETAIL_CHARS = 80

CONFIRM, INFO, NOTICE = "confirm", "info", "notice"

_VERBS = {
    "turn_on": "Turn on", "turn_off": "Turn off", "toggle": "Toggle", "press": "Press",
    "open_cover": "Open", "close_cover": "Close", "stop_cover": "Stop",
    "open_valve": "Open", "close_valve": "Close", "lock": "Lock", "unlock": "Unlock",
    "open": "Open", "alarm_arm_home": "Arm home", "alarm_arm_away": "Arm away",
    "alarm_arm_night": "Arm night",
}
_NOTICES = {
    Reason.READONLY: "This panel is read-only",
    Reason.ACTIONS_OFF: "Actions are switched off on this panel",
    Reason.RATE_CARD: "Too many taps",
    Reason.RATE_TOTAL: "Too many taps",
    Reason.BUSY: "Busy, try again",
    Reason.SEND_FAILED: "Home Assistant did not confirm this",
    Reason.NEEDS_PIN: "This needs a panel PIN",
}
NOT_ALLOWED = "Not allowed on this panel"
NOT_CONNECTED = "Not connected"
UNAVAILABLE = "Unavailable"
NOT_BUILT = "Pop-ups and other views are not available yet"

# Attributes that say nothing to a person, or that must not be shown.
_HIDDEN = frozenset({
    "friendly_name", "icon", "supported_features", "unit_of_measurement", "device_class",
    "state_class", "attribution", "assumed_state", "restored", "id", "entity_id", "editable",
})
_HIDDEN_PARTS = ("token", "url", "picture", "password", "code", "secret")


@dataclass(frozen=True, slots=True)
class Dialog:
    id: int
    kind: str  # confirm | info | notice
    title: str
    state: str = ""
    details: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, slots=True)
class CardAction:
    """GUI to engine: a gesture on the card at `path`, held for `seconds`."""

    path: str
    gesture: str
    seconds: float = 0.0


@dataclass(frozen=True, slots=True)
class DialogAnswer:
    """GUI to engine: the answer to dialog `id`; closing it is `accepted=False`."""

    id: int
    accepted: bool


class _Policy(Protocol):
    @property
    def confirm_entities(self) -> tuple[str, ...]: ...

    @property
    def pin_entities(self) -> tuple[str, ...]: ...


def find_action(node: CardNode, gesture: str) -> ActionSpec | None:
    """The action the gesture runs, or None when the card has none for it."""
    bubble = node.type == "custom:bubble-card"
    slots = _BUBBLE_SLOTS if bubble else _SLOTS
    by_slot = {entry.path: entry.spec for entry in node.actions}
    spec = by_slot.get(slots[gesture])
    if (spec is None or spec.kind == "none") and gesture in _FALLBACK:
        spec = by_slot.get(slots[_FALLBACK[gesture]])
    return None if spec is None or spec.kind == "none" else spec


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
    ) -> None:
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
        self._registries = Registries()
        self._translations = Translations()
        self._gate: Gate | None = None
        self._dialog: Dialog | None = None
        self._entity = ""  # the entity an info dialog shows
        self._pending: CallRequest | None = None
        self._last_id = 0
        self._opened = 0.0
        self._tasks: set[asyncio.Future[None]] = set()
        self._expiry: asyncio.Future[None] | None = None

    def set_model(
        self, model: Dashboard, registries: Registries, translations: Translations
    ) -> None:
        """A new allowlist from a new model; an open question no longer applies."""
        self._registries, self._translations = registries, translations
        allowlist = Allowlist.from_model(model)
        if self._gate is None:
            self._gate = Gate(
                allowlist=allowlist, registries=registries, states=self._store,
                actions_config=self._config, switches=self._switches, sender=self._sender,
                clock=self._clock, pin_enabled=True,  # no PIN set refuses, it never waves through
            )
        else:
            self._gate.adopt(allowlist, registries)
        self.close()

    def on_action(self, action: CardAction) -> None:
        if action.gesture not in GESTURES or not self._ready():
            return
        if self._dialog is not None and self._dialog.kind != NOTICE:
            return  # a dialog is modal, whatever the screen let through
        node = self._node(action.path)
        spec = None if node is None else find_action(node, action.gesture)
        if spec is None:
            return
        if spec.kind == "more_info" and spec.entity_id is not None:
            self._open_info(spec.entity_id)
        elif spec.kind in ("toggle", "perform_action"):
            self._call(spec, action)
        elif spec.kind == "navigate":
            self._notice(NOT_BUILT)
        else:
            self._notice(NOT_ALLOWED)

    def on_answer(self, answer: DialogAnswer) -> None:
        dialog, pending = self._dialog, self._pending
        if dialog is None or answer.id != dialog.id:
            return  # an answer to a dialog that is gone
        if answer.accepted and self._clock() - self._opened < ARM_SECONDS:
            return
        self.close()
        if answer.accepted and dialog.kind == CONFIRM and pending is not None and self._ready():
            self._start(self._submit(pending, frozenset({ACK_CONFIRM})))

    def on_changes(self, changes: list[Change]) -> None:
        """Keep an open information dialog current."""
        dialog = self._dialog
        if (
            dialog is not None and dialog.kind == INFO
            and any(change.entity_id == self._entity for change in changes)
        ):
            self._put(self._info(self._entity, dialog.id))

    def close(self) -> None:
        self._pending = None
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

    def _call(self, spec: ActionSpec, action: CardAction) -> None:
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
        call = CallRequest(
            domain, name, {"entity_id": targets} if targets else None, data,
            card=action.path, contact_seconds=action.seconds,
        )
        if spec.confirmation:
            self._ask(call)
        else:
            self._start(self._submit(call, frozenset()))

    async def _submit(self, call: CallRequest, acknowledged: frozenset[str]) -> None:
        gate = self._gate
        if gate is None:
            self._notice(NOT_ALLOWED)
            return
        result: GateResult = await gate.submit(
            call, self._console_state(), acknowledged=acknowledged
        )
        if result.allowed:
            return
        log.info("action refused: %s", result.reason.value)
        if result.reason is Reason.NEEDS_CONFIRM and self._ready():
            self._ask(call)
        else:
            self._notice(_NOTICES.get(result.reason, NOT_ALLOWED))

    def _ask(self, call: CallRequest) -> None:
        # What the gate would refuse anyway is said at once, not after a question.
        if self._gate is not None:
            checked = self._gate.check(call, self._console_state())
            if not checked.allowed:
                log.info("action refused: %s", checked.reason.value)
                self._notice(_NOTICES.get(checked.reason, NOT_ALLOWED))
                return
        targets = (call.target or {}).get("entity_id", [])
        verb = _VERBS.get(str(call.service), "Run")
        names = ", ".join(self._name(entity_id) for entity_id in targets[:3])
        if len(targets) > 3:
            names += f" and {len(targets) - 3} more"
        self.close()
        self._open(Dialog(self._next_id(), CONFIRM, f"{verb} {names}?" if names else f"{verb}?"))
        self._pending = call

    # -- dialogs -------------------------------------------------------------------------

    def _next_id(self) -> int:
        self._last_id += 1
        return self._last_id

    def _name(self, entity_id: str) -> str:
        return clean_text(
            entity_name(None, self._store.get(entity_id), entity_id), MAX_DETAIL_CHARS
        )

    def _notice(self, text: str) -> None:
        """A notice never replaces a question or an information dialog."""
        if self._dialog is not None and self._dialog.kind != NOTICE:
            return
        self._open(Dialog(self._next_id(), NOTICE, text))

    def _open_info(self, entity_id: str) -> None:
        self.close()
        self._entity = entity_id
        self._open(self._info(entity_id, self._next_id()))

    def _info(self, entity_id: str, dialog_id: int) -> Dialog:
        state = self._store.get(entity_id)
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
        return Dialog(dialog_id, INFO, self._name(entity_id), shown, tuple(details))

    def _open(self, dialog: Dialog) -> None:
        if self._expiry is not None:
            self._expiry.cancel()
        self._opened = self._clock()
        self._put(dialog)
        seconds = NOTICE_SECONDS if dialog.kind == NOTICE else DIALOG_SECONDS
        self._expiry = self._start(self._expire(dialog.id, seconds))

    async def _expire(self, dialog_id: int, seconds: float) -> None:
        await self._sleep(seconds)
        if self._dialog is not None and self._dialog.id == dialog_id:
            self._expiry = None  # this task: closing must not cancel it
            self.close()

    def _put(self, dialog: Dialog | None) -> None:
        if dialog != self._dialog:
            self._dialog = dialog
            self._show(dialog)

    def _start(self, work: Coroutine[Any, Any, None]) -> asyncio.Future[None]:
        task = asyncio.ensure_future(work)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Future[None]) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            log.error("an action task raised %s", type(error).__name__)
