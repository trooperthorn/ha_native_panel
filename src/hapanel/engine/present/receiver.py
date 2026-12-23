"""The front panel of a receiver: the native version of the dashboard's Yamaha display.

On the dashboard it is a `custom:html-template-card`, whose HTML cannot be drawn without a browser,
so the registry drops that card and its template is never rendered. This draws the same display
from the media players the card names in `entities`: the receiver first, then the TV. Only a card
whose template reads `sound_mode_raw` is one; any other HTML card stays a placeholder.

The words, their fallbacks and "MAIN OFF" follow the template. The volume is drawn as seven segment
digits, because the browser's two display fonts are not on the panel. Everything is in card
pixels; sizes are UNVERIFIED against a browser dump.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from hapanel.engine.format import clean_text
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.present.views import CardView, Rect, ViewStyle

RECEIVER_TYPE = "receiver"
RECEIVER_CARD = "custom:html-template-card"
_MARK = "sound_mode_raw"  # an attribute only a receiver has
_OFF = frozenset({"off", "standby", "unavailable", "unknown"})
OFF_TEXT = "MAIN OFF"
MAX_LINE = 40

GLOW, DIM, FACE = "#44d9ff", "#5a8fb3", "#07090b"
PADDING = 16.0
MIN_HEIGHT, MAX_HEIGHT, ASPECT = 160.0, 243.0, 0.36
READOUT_TOP = 14.0
READOUT_GAP = 10.0
MAX_DIGIT_HEIGHT = 48.0
VOLUME_SHARE = 0.32  # the most of the width the volume takes

#   a
# f   b
#   g
# e   c
#   d
_SEGMENTS = {
    "0": "abcdef", "1": "bc", "2": "abged", "3": "abgcd", "4": "fgbc", "5": "afgcd",
    "6": "afgedc", "7": "abc", "8": "abcdefg", "9": "abcdfg", "-": "g",
}
_WIDE, _THICK, _SPACE, _POINT = 0.54, 0.12, 0.16, 0.12  # of a digit's height


@dataclass(frozen=True, slots=True)
class Readout:
    label: str
    value: str
    x: float
    y: float
    width: float


@dataclass(frozen=True, slots=True)
class DigitBar:
    """One segment of a digit, or a decimal point."""

    x: float
    y: float
    width: float
    height: float
    lit: bool


@dataclass(frozen=True, slots=True)
class ReceiverView(CardView):
    state_text: str  # "MAIN OFF", or "" while it is on
    title: str  # the source
    note: str  # the raw sound mode
    text_width: float  # of the source and the sound mode, from the left padding
    readouts: tuple[Readout, ...]
    digits: tuple[DigitBar, ...]  # the volume


def receiver_entities(node: CardNode) -> tuple[str, ...] | None:
    """The media players of a receiver display, the receiver first; None for any other card."""
    content = node.fields.get("content")
    if node.type != RECEIVER_CARD or not isinstance(content, str) or _MARK not in content:
        return None
    raw = node.fields.get("entities")
    players = tuple(
        e for e in (raw if isinstance(raw, list | tuple) else ())
        if isinstance(e, str) and e.startswith("media_player.")
    )
    return players or None


def receiver_height(width: float) -> float:
    return round(min(MAX_HEIGHT, max(MIN_HEIGHT, width * ASPECT)), 2)


def _said(state: EntityState | None, key: str, other: str = "") -> str:
    value = None if state is None else state.attributes.get(key)
    return clean_text(value, MAX_LINE) if isinstance(value, str) and value.strip() else other


def volume_text(attributes: Mapping[str, object]) -> str:
    if attributes.get("is_volume_muted") is True:
        return "--.-"
    level = attributes.get("volume_level")
    if isinstance(level, bool) or not isinstance(level, int | float) or not 0 <= level <= 1:
        level = 0.0
    return f"{level * 100:.1f}"


def _text_width(text: str) -> float:
    """The width of `text` for digits one pixel high."""
    return sum(_POINT if c == "." else _WIDE for c in text) + _SPACE * (len(text) - 1)


def digit_bars(text: str, right: float, middle: float, height: float) -> tuple[DigitBar, ...]:
    """`text` (digits, "-" and ".") as segments, ending at `right`, centred on `middle`."""
    thick, wide = height * _THICK, height * _WIDE
    x, top = right - _text_width(text) * height, middle - height / 2
    half = (height - thick) / 2  # from one horizontal segment to the next
    bars: list[DigitBar] = []

    def bar(left: float, upper: float, w: float, h: float, lit: bool) -> None:
        bars.append(DigitBar(round(left, 2), round(upper, 2), round(w, 2), round(h, 2), lit))

    for char in text:
        if char == ".":
            bar(x, top + height - thick, thick, thick, True)
            x += (_POINT + _SPACE) * height
            continue
        lit = _SEGMENTS[char]
        gap = 1.0
        for name, row in (("a", 0), ("g", 1), ("d", 2)):
            bar(x + thick, top + row * half, wide - 2 * thick, thick, name in lit)
        for name, side, row in (("f", 0, 0), ("b", 1, 0), ("e", 0, 1), ("c", 1, 1)):
            bar(
                x + side * (wide - thick), top + thick / 2 + row * half + gap,
                thick, max(0.0, half - 2 * gap), name in lit,
            )
        x += (_WIDE + _SPACE) * height
    return tuple(bars)


def receiver_view(
    node: CardNode, players: tuple[str, ...], rect: Rect, visible: bool, store: EntityStore,
) -> ReceiverView:
    state = store.get(players[0])
    tv = store.get(players[1]) if len(players) > 1 else None
    style = ViewStyle(FACE, GLOW, GLOW, DIM)
    if state is None or state.state in _OFF:
        return ReceiverView(
            node.path, RECEIVER_TYPE, rect, visible, False, style, OFF_TEXT, "", "", 0.0, (), (),
        )
    mode = _said(state, "sound_mode", "STEREO").upper()
    volume = volume_text(state.attributes)
    # Sized for the widest volume, so the digits do not change size with their number.
    height = min(MAX_DIGIT_HEIGHT, rect.width * VOLUME_SHARE / _text_width("100.0"))
    # The words keep clear of the usual "42.5" also when the volume is shorter.
    taken = max(_text_width("88.8"), _text_width(volume)) * height
    room = max(0.0, rect.width - 3 * PADDING - taken)
    shown = [
        ("MODE", mode), ("TYPE", _said(state, "media_content_type", "CHANNEL").upper()),
        ("TV", _said(tv, "source").upper()),
    ]
    shown = [entry for entry in shown if entry[1]]
    spare = max(0.0, room - READOUT_GAP * (len(shown) - 1))
    # A long mode gets more of the row than a short type, within limits.
    shares = [min(16, max(4, len(value))) for _label, value in shown]
    widths = [spare * share / sum(shares) for share in shares]
    return ReceiverView(
        path=node.path, type=RECEIVER_TYPE, rect=rect, visible=visible, interactive=False,
        style=style, state_text="", title=_said(state, "source", "TV Audio"),
        note=_said(state, "sound_mode_raw", mode).upper(), text_width=round(room, 2),
        readouts=tuple(
            Readout(
                label, value, round(PADDING + sum(widths[:i]) + i * READOUT_GAP, 2), READOUT_TOP,
                round(widths[i], 2),
            )
            for i, (label, value) in enumerate(shown)
        ),
        digits=digit_bars(volume, rect.width - PADDING, rect.height / 2, height),
    )  # fmt: skip
