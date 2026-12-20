"""Theme: the `theme` QML context property exposing the engine's ThemeTokens (GUI-DESIGN 2.4).

It is a context property, not a registered singleton: under Debian's PySide6 6.8.2,
`qmlRegisterSingletonInstance` makes every component compiled afterwards in the process fail
with "Cannot assign object to list property \"data\"" (seen in the CI qt job).

One object, one `changed` signal. `apply(tokens)` notifies once, and only when the tokens differ
from the ones shown, so a frame that repeats the theme costs nothing. The tokens are colour
strings the engine already normalised, two numbers and nothing else: no entity data.
"""

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Property, QObject, Signal, Slot

from hapanel.engine.theme import ThemeTokens

NAME = "theme"


def _getter(field: str) -> Callable[["Theme"], Any]:
    return lambda self: getattr(self._tokens, field)


class Theme(QObject):
    changed = Signal()

    def __init__(self, tokens: ThemeTokens | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._tokens = tokens if tokens is not None else ThemeTokens()

    @property
    def tokens(self) -> ThemeTokens:
        return self._tokens

    @Slot(object)
    def apply(self, tokens: object) -> None:
        if isinstance(tokens, ThemeTokens) and tokens != self._tokens:
            self._tokens = tokens
            self.changed.emit()

    primaryColor = Property(str, _getter("primary_color"), notify=changed)  # noqa: N815
    accentColor = Property(str, _getter("accent_color"), notify=changed)  # noqa: N815
    primaryText = Property(str, _getter("primary_text"), notify=changed)  # noqa: N815
    secondaryText = Property(str, _getter("secondary_text"), notify=changed)  # noqa: N815
    disabledText = Property(str, _getter("disabled_text"), notify=changed)  # noqa: N815
    divider = Property(str, _getter("divider"), notify=changed)
    pageBackground = Property(str, _getter("page_background"), notify=changed)  # noqa: N815
    cardBackground = Property(str, _getter("card_background"), notify=changed)  # noqa: N815
    cardOn = Property(str, _getter("card_on"), notify=changed)  # noqa: N815
    cardOff = Property(str, _getter("card_off"), notify=changed)  # noqa: N815
    cardUnavailable = Property(str, _getter("card_unavailable"), notify=changed)  # noqa: N815
    stateIcon = Property(str, _getter("state_icon"), notify=changed)  # noqa: N815
    stateIconUnavailable = Property(  # noqa: N815
        str, _getter("state_icon_unavailable"), notify=changed
    )
    stateInactive = Property(str, _getter("state_inactive"), notify=changed)  # noqa: N815
    dialogSurface = Property(str, _getter("dialog_surface"), notify=changed)  # noqa: N815
    dialogScrim = Property(str, _getter("dialog_scrim"), notify=changed)  # noqa: N815
    error = Property(str, _getter("error"), notify=changed)
    successColor = Property(str, _getter("success_color"), notify=changed)  # noqa: N815
    warningColor = Property(str, _getter("warning_color"), notify=changed)  # noqa: N815
    infoColor = Property(str, _getter("info_color"), notify=changed)  # noqa: N815
    gap = Property(float, _getter("gap"), notify=changed)
    cornerRadius = Property(float, _getter("corner_radius"), notify=changed)  # noqa: N815

