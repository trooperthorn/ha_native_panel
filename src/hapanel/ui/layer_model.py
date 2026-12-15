"""LayerModel: the layer fields the root QML binds to (GUI-DESIGN.md 2.6, 8).

A QObject on the main thread. `apply` takes a `UiFrame`; the properties hold fixed words only
(a screen kind, a no-data kind, a normalised console text, a connection state name) plus the
clock and date text, which the model formats itself from an injected clock so no locale or
Home Assistant text reaches QML. QML never decides the layer; it reads `screen`.
"""

import time
from collections.abc import Callable
from datetime import datetime, timedelta

from PySide6.QtCore import Property, QObject, Signal, Slot

from hapanel.engine.layer import Content
from hapanel.engine.present.frame import CONSOLE_UNKNOWN, UiFrame

SCREEN_MAIN = "main"
SCREEN_LIMITED = "limited"
SCREEN_LOCKED = "locked"
SCREEN_NODATA = "nodata"

_SCREENS = {
    Content.FULL: SCREEN_MAIN,
    Content.LIMITED: SCREEN_LIMITED,
    Content.LOCKED: SCREEN_LOCKED,
    Content.TOKEN_REJECTED: SCREEN_NODATA,
    Content.BANNED: SCREEN_NODATA,
    Content.ADMIN_REFUSED: SCREEN_NODATA,
}
_NO_DATA_KINDS = {
    Content.TOKEN_REJECTED: "token_rejected",
    Content.BANNED: "banned",
    Content.ADMIN_REFUSED: "admin_refused",
}
_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


def clock_text(now: datetime) -> str:
    """The time as 12-hour text without a leading zero, e.g. "2:41 PM"."""
    return f"{now.hour % 12 or 12}:{now.minute:02d} {'AM' if now.hour < 12 else 'PM'}"


def date_text(now: datetime) -> str:
    """The long date in English, independent of the locale, e.g. "Monday, December 14"."""
    return f"{_DAYS[now.weekday()]}, {_MONTHS[now.month - 1]} {now.day}"


def since_text(now: datetime, age_seconds: float) -> str:
    """The wall-clock time `age_seconds` ago as 24-hour "HH:MM", e.g. "14:02"."""
    then = now - timedelta(seconds=max(0.0, age_seconds))
    return f"{then.hour:02d}:{then.minute:02d}"


def reconnect_text(since: str | None) -> str:
    """The status line for a FULL screen on stale data; fixed words and a time only."""
    return "reconnecting" if since is None else f"reconnecting since {since}"


def _local_now() -> datetime:
    return datetime.now().astimezone()


class LayerModel(QObject):
    changed = Signal()

    def __init__(
        self,
        now: Callable[[], datetime] = _local_now,
        parent: QObject | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        """`monotonic` is the engine's clock (frames carry `last_fresh` on it)."""
        super().__init__(parent)
        self._now = now
        self._monotonic = monotonic
        self._stale = False
        self._reconnect_text = ""
        self._since: tuple[float, str] | None = None  # (last_fresh, text), kept per last_fresh
        self._screen = SCREEN_LIMITED
        self._no_data_kind = ""
        self._locked_kind = ""
        self._threat_test = False
        self._conn_text = "connecting"
        self._console_text = CONSOLE_UNKNOWN
        self._clock_text = ""
        self._date_text = ""
        self.refresh_clock()

    @Slot(object)
    def apply(self, frame: object) -> None:
        if not isinstance(frame, UiFrame):
            return
        layer = frame.layer
        self._screen = _SCREENS[layer.content]
        self._no_data_kind = _NO_DATA_KINDS.get(layer.content, "")
        self._locked_kind = layer.locked_kind or ""
        self._threat_test = layer.threat_test
        self._conn_text = layer.conn_state
        self._console_text = layer.console_text
        self._stale = frame.conn.stale and layer.content is Content.FULL
        self._reconnect_text = (
            reconnect_text(self._since_for(frame.conn.last_fresh))
            if layer.reconnecting and layer.content is Content.FULL
            else ""
        )
        self.changed.emit()

    def _since_for(self, last_fresh: float | None) -> str | None:
        """HH:MM of the last fresh data; computed once per `last_fresh` so it never jitters."""
        if last_fresh is None:
            return None
        if self._since is None or self._since[0] != last_fresh:
            age = self._monotonic() - last_fresh
            self._since = (last_fresh, since_text(self._now(), age))
        return self._since[1]

    @Slot()
    def refresh_clock(self) -> None:
        now = self._now()
        self._clock_text = clock_text(now)
        self._date_text = date_text(now)
        self.changed.emit()

    def _get_screen(self) -> str:
        return self._screen

    def _get_no_data_kind(self) -> str:
        return self._no_data_kind

    def _get_locked_kind(self) -> str:
        return self._locked_kind

    def _get_threat_test(self) -> bool:
        return self._threat_test

    def _get_conn_text(self) -> str:
        return self._conn_text

    def _get_console_text(self) -> str:
        return self._console_text

    def _get_stale(self) -> bool:
        return self._stale

    def _get_reconnect_text(self) -> str:
        return self._reconnect_text

    def _get_clock_text(self) -> str:
        return self._clock_text

    def _get_date_text(self) -> str:
        return self._date_text

    screen = Property(str, _get_screen, notify=changed)
    noDataKind = Property(str, _get_no_data_kind, notify=changed)  # noqa: N815
    lockedKind = Property(str, _get_locked_kind, notify=changed)  # noqa: N815
    threatTest = Property(bool, _get_threat_test, notify=changed)  # noqa: N815
    connText = Property(str, _get_conn_text, notify=changed)  # noqa: N815
    consoleText = Property(str, _get_console_text, notify=changed)  # noqa: N815
    clockText = Property(str, _get_clock_text, notify=changed)  # noqa: N815
    dateText = Property(str, _get_date_text, notify=changed)  # noqa: N815
    stale = Property(bool, _get_stale, notify=changed)
    reconnectText = Property(str, _get_reconnect_text, notify=changed)  # noqa: N815
