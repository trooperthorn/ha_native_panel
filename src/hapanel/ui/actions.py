"""ActionPort: the touch gestures on their way to the engine, and its dialog on the way back (M4).

A QObject on the main thread and the `actionPort` context property. `cardGesture` hands the engine
a card path, a gesture word and a length; the GUI never names a service, an entity or data. The
engine's `on_dialog` runs on the engine thread and only emits a signal; the queued slot stores the
dialog that `ActionDialog.qml` draws. `answer` names the dialog on screen, so an answer that
crosses a newer dialog is dropped by the engine. The owner keeps the port alive: QML does not.
"""

import math
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Property, QObject, Qt, Signal, Slot

from hapanel.engine.actions.session import (
    GESTURES,
    NOTICE,
    AlarmCode,
    CardAction,
    CardControl,
    CardItem,
    Dialog,
    DialogAnswer,
    DialogControl,
    EndOverride,
)
from hapanel.ui.proxy import control_map
from hapanel.ui.viewport import MAX_PATH_CHARS

Message = (
    CardAction | CardControl | CardItem | DialogControl | DialogAnswer | AlarmCode | EndOverride
)


class ActionPort(QObject):
    changed = Signal()
    dialogReady = Signal(object)  # noqa: N815

    def __init__(self, keypad: bool = False, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._keypad = keypad
        self._send: Callable[[Message], object] | None = None
        self._dialog: Dialog | None = None
        self.dialogReady.connect(self._store, Qt.ConnectionType.QueuedConnection)

    def set_send(self, send: Callable[[Message], object]) -> None:
        self._send = send

    def on_dialog(self, dialog: Dialog | None) -> None:
        """Called on the engine thread; it only emits."""
        self.dialogReady.emit(dialog)

    @Slot(object)
    def _store(self, dialog: object) -> None:
        self._dialog = dialog if isinstance(dialog, Dialog) else None
        self.changed.emit()

    @Slot(str, str, float)
    def cardGesture(self, path: str, gesture: str, seconds: float) -> None:  # noqa: N802
        if self._send is None or gesture not in GESTURES or len(path) > MAX_PATH_CHARS:
            return
        if math.isfinite(seconds) and seconds >= 0:
            self._send(CardAction(path, gesture, float(seconds)))

    @Slot(str, int, str, float)
    def cardControl(self, path: str, index: int, label: str, value: float) -> None:  # noqa: N802
        if self._send is not None and len(path) <= MAX_PATH_CHARS and math.isfinite(value):
            self._send(CardControl(path, index, label, float(value)))

    @Slot(str, int, str)
    def cardItem(self, path: str, index: int, name: str) -> None:  # noqa: N802
        if self._send is not None and len(path) <= MAX_PATH_CHARS and index >= 0:
            self._send(CardItem(path, index, name))

    @Slot(int, str, float)
    def dialogControl(self, index: int, label: str, value: float) -> None:  # noqa: N802
        if self._send is not None and self._dialog is not None and math.isfinite(value):
            self._send(DialogControl(self._dialog.id, index, label, float(value)))

    @Slot(bool)
    def answer(self, accepted: bool) -> None:
        if self._send is not None and self._dialog is not None:
            self._send(DialogAnswer(self._dialog.id, accepted))

    @Slot(str)
    def enterPin(self, code: str) -> None:  # noqa: N802
        if self._send is not None and self._dialog is not None:
            self._send(DialogAnswer(self._dialog.id, True, code))

    @Slot(str)
    def enterAlarmCode(self, code: str) -> None:  # noqa: N802
        if self._send is not None:
            self._send(AlarmCode(code))

    @Slot()
    def endOverride(self) -> None:  # noqa: N802
        if self._send is not None:
            self._send(EndOverride())

    def _get_keypad(self) -> bool:
        return self._keypad

    def _get_kind(self) -> str:
        return "" if self._dialog is None else self._dialog.kind

    def _get_modal(self) -> bool:
        return self._dialog is not None and self._dialog.kind != NOTICE

    def _get_title(self) -> str:
        return "" if self._dialog is None else self._dialog.title

    def _get_state_text(self) -> str:
        return "" if self._dialog is None else self._dialog.state

    def _get_details(self) -> list[dict[str, Any]]:
        if self._dialog is None:
            return []
        return [{"name": name, "value": value} for name, value in self._dialog.details]

    def _get_controls(self) -> list[dict[str, Any]]:
        return [] if self._dialog is None else [control_map(c) for c in self._dialog.controls]

    controls = Property("QVariantList", _get_controls, notify=changed)
    keypad = Property(bool, _get_keypad, constant=True)
    kind = Property(str, _get_kind, notify=changed)
    modal = Property(bool, _get_modal, notify=changed)
    title = Property(str, _get_title, notify=changed)
    stateText = Property(str, _get_state_text, notify=changed)  # noqa: N815
    details = Property("QVariantList", _get_details, notify=changed)
