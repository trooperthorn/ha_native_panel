"""The picture of a remote control (`custom:universal-remote-card`): its keys, laid out.

How the card turns a key into a service call is not known here, so the registry keeps the card a
placeholder without any control, and this draws its keys only: no key takes a touch and a note
says so. `rows` is a list of nested lists. A list in it is a row, a list in a row is a column, and
so on. A string names a key, a pad or one of the card's own `custom_actions`, and null is a space.
Names and icons follow the card's README and its default key tables (UNVERIFIED: read in December
2026, not compared with a browser). A config without a usable `rows` stays a plain placeholder.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from hapanel.engine.format import clean_text, state_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.icons import glyph_for
from hapanel.engine.importer.cards import CardClass
from hapanel.engine.importer.model import CardNode
from hapanel.engine.present.items import entity_name
from hapanel.engine.present.views import CardView, Rect, ViewStyle
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations

REMOTE_TYPE = "remote"
REMOTE_CARD = "custom:universal-remote-card"
REMOTE_REASON = "universal-remote-card is a placeholder in release 1"  # the registry's text
REMOTE_NOTE = "View only"

KEY, PAD, SLIDER = "key", "pad", "slider"
PITCH = 60.0  # a key and the gap after it
GAP = 8.0
HEAD_HEIGHT = 48.0
PADDING = 12.0
MAX_DEPTH = 6
MAX_KEYS = 150
MAX_LABEL = 24

_ICONS = {
    "power": "power", "home": "home", "back": "keyboard-backspace", "menu": "menu",
    "top_menu": "backburger", "settings": "cog", "volume_up": "volume-high",
    "volume_down": "volume-medium", "volume_mute": "volume-low", "up": "chevron-up",
    "down": "chevron-down", "left": "chevron-left", "right": "chevron-right", "center": "circle",
    "play_pause": "play-pause", "play": "play", "pause": "pause", "rewind": "rewind",
    "fast_forward": "fast-forward", "previous": "skip-previous", "next": "skip-next",
    "stop": "stop", "record": "record", "replay": "replay", "page_up": "arrow-up",
    "page_down": "arrow-down", "keyboard": "keyboard", "textbox": "text-box",
    "search": "magnify", "delete": "backspace", "enter": "keyboard-return",
    "channel_up": "arrow-up-circle", "channel_down": "arrow-down-circle",
    "info": "information", "guide": "television-box", "captions": "closed-caption",
    "tv": "television-box", "source": "import", "tv_power": "power-cycle",
    "find_remote": "remote-tv", "a": "alpha-a-circle", "b": "alpha-b-circle",
    "x": "alpha-x-circle", "y": "alpha-y-circle", "red": "alpha-r-box", "green": "alpha-g-box",
    "yellow": "alpha-y-box", "blue": "alpha-b-box",
    **{f"n{n}": f"numeric-{n}" for n in range(10)},
    **{f"hdmi_{n}": "video-input-hdmi" for n in range(1, 5)},
}
_CROSS = ((None, "up", None), ("left", "center", "right"), (None, "down", None))
_GRIDS: dict[str, tuple[tuple[str | None, ...], ...]] = {
    "navigation_buttons": _CROSS, "dpad": _CROSS, "circlepad": _CROSS,
    "clickwheel": ((None, "menu", None), ("previous", "play_pause", "next"),
                   (None, "volume_mute", None)),
    "numpad": (("n1", "n2", "n3"), ("n4", "n5", "n6"), ("n7", "n8", "n9")),
    "dialpad": (("n7", "n8", "n9"), ("n4", "n5", "n6"), ("n1", "n2", "n3")),
    "xpad": ((None, "y", None), ("x", None, "b"), (None, "a", None)),
    "npad": ((None, "x", None), ("y", None, "a"), (None, "b", None)),
}
_ROUND = frozenset({"circlepad", "clickwheel"})
_PADS = frozenset({"touchpad", "dragpad", "mousepad"})
_VOLUME = ("volume_down", "volume_mute", "volume_up")
_ICON = re.compile(r"mdi:[a-z0-9-]{1,64}")


@dataclass(frozen=True, slots=True)
class RemoteKey:
    kind: str  # key | pad | slider
    x: float
    y: float
    width: float
    height: float
    glyph: str  # "" when there is no such icon; the label shows then
    label: str
    round: bool = False


@dataclass(frozen=True, slots=True)
class RemoteView(CardView):
    name: str
    state_text: str
    note: str
    keys: tuple[RemoteKey, ...]


@dataclass(frozen=True, slots=True)
class _Part:
    """A piece of the layout with its size in keys. `across` lays its parts side by side."""

    columns: float
    rows: float
    kind: str = ""  # "" for a space or a group
    name: str = ""
    round: bool = False
    across: bool = False
    parts: tuple["_Part", ...] = field(default=())


def _group(parts: Sequence[_Part], across: bool) -> _Part:
    if across:
        size = (sum(p.columns for p in parts), max((p.rows for p in parts), default=0.0))
    else:
        size = (max((p.columns for p in parts), default=0.0), sum(p.rows for p in parts))
    return _Part(*size, across=across, parts=tuple(parts))


def _key(name: str | None) -> _Part:
    return _Part(1.0, 1.0) if name is None else _Part(1.0, 1.0, KEY, name)


def _element(name: str, across: bool, own: Mapping[str, Mapping[str, object]]) -> _Part:
    kind = own.get(name, {}).get("type")
    if name == "slider" or kind == "slider":
        return _Part(3.0, 1.0, SLIDER, name)
    if name in _PADS or kind == "touchpad":
        return _Part(4.0, 3.0, PAD, name)
    if name == "volume_buttons":
        names = _VOLUME if across else _VOLUME[::-1]
        return _group([_key(n) for n in names], across)
    grid = _GRIDS.get(name)
    if grid is not None:
        made = _group([_group([_key(n) for n in row], True) for row in grid], False)
        if name not in _ROUND:
            return made
        return _Part(made.columns, made.rows, PAD, name, True, False, made.parts)
    return _key(name)


def _parse(
    items: Sequence[object], across: bool, own: Mapping[str, Mapping[str, object]], depth: int
) -> _Part:
    parts: list[_Part] = []
    for item in items[:MAX_KEYS]:
        if item is None:
            parts.append(_key(None))
        elif isinstance(item, str) and item:
            parts.append(_element(item, across, own))
        elif isinstance(item, list | tuple) and depth < MAX_DEPTH:
            made = _parse(item, not across, own, depth + 1)
            if made.columns and made.rows:
                parts.append(made)
    return _group(parts, across)


def _own_actions(node: CardNode) -> dict[str, Mapping[str, object]]:
    raw = node.fields.get("custom_actions")
    found: dict[str, Mapping[str, object]] = {}
    for item in raw if isinstance(raw, list | tuple) else ():
        name = item.get("name") if isinstance(item, Mapping) else None
        if isinstance(name, str):
            found[name] = item
    return found


def _has_key(part: _Part) -> bool:
    return bool(part.kind) or any(_has_key(p) for p in part.parts)


def remote_layout(node: CardNode) -> _Part | None:
    """The parts of a remote card, or None for any other card and for one without keys."""
    rows = node.fields.get("rows")
    if (
        node.type != REMOTE_CARD or node.card_class is not CardClass.PLACEHOLDER
        or node.reason != REMOTE_REASON or not isinstance(rows, list | tuple)
    ):
        return None
    layout = _parse(rows, False, _own_actions(node), 0)
    return layout if _has_key(layout) else None


def _pitch(layout: _Part, width: float) -> float:
    """The key size, smaller when the widest row would not fit."""
    return min(PITCH, max(0.0, width - 2 * PADDING + GAP) / layout.columns)


def remote_height(layout: _Part, width: float) -> float:
    return round(HEAD_HEIGHT + layout.rows * _pitch(layout, width) - GAP + PADDING, 2)


def remote_view(
    node: CardNode, layout: _Part, rect: Rect, visible: bool, store: EntityStore,
    registries: Registries, tokens: ThemeTokens, translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
) -> RemoteView:
    own, table = _own_actions(node), codepoints or {}
    pitch = _pitch(layout, rect.width)
    keys: list[RemoteKey] = []

    def add(part: _Part, x: float, y: float, width: float, height: float) -> None:
        custom = own.get(part.name, {})
        icon, words = custom.get("icon"), custom.get("label")
        if not (isinstance(icon, str) and _ICON.fullmatch(icon)):
            icon = f"mdi:{_ICONS[part.name]}" if part.name in _ICONS else ""
        plain = isinstance(words, str) and words.strip() and "{" not in words
        label = str(words) if plain else part.name.replace("_", " ").capitalize()
        keys.append(RemoteKey(
            part.kind, round(x, 2), round(y, 2), round(max(0.0, width - GAP), 2),
            round(max(0.0, height - GAP), 2),
            glyph_for("mdi:gesture-swipe" if part.kind == PAD else icon, table)
            if not part.round else "",
            "" if part.round else clean_text(label, MAX_LABEL), part.round,
        ))

    def place(part: _Part, x: float, y: float, width: float, height: float) -> None:
        """Put `part` in this box: a row shares out the spare width, all else is centred."""
        tall, wide = part.rows * pitch, part.columns * pitch
        if part.kind and len(keys) < MAX_KEYS:
            if part.kind == SLIDER:
                wide = width
            x, y = x + (width - wide) / 2, y + (height - tall) / 2
            add(part, x, y, wide, tall)
            width, height = wide, tall
        if part.across:
            for child in part.parts:
                share = width * child.columns / part.columns
                place(child, x, y, share, height)
                x += share
        else:
            y += (height - tall) / 2
            for child in part.parts:
                fixed = part.round  # the keys of a wheel stay together
                step = child.rows * pitch
                place(child, x, y, wide if fixed else width, step)
                y += step

    place(layout, PADDING, HEAD_HEIGHT, rect.width - 2 * PADDING + GAP, layout.rows * pitch)
    named = [node.fields.get(key) for key in ("media_player_id", "remote_id")]
    entity_id = next((e for e in named if isinstance(e, str) and e), "")
    state = store.get(entity_id) if entity_id else None
    return RemoteView(
        path=node.path, type=REMOTE_TYPE, rect=rect, visible=visible, interactive=False,
        style=ViewStyle(
            tokens.card_on, tokens.secondary_text, tokens.primary_text, tokens.secondary_text
        ),
        name=entity_name(None, state, entity_id) if entity_id else "Remote",
        state_text="" if state is None
        else state_text(state, registries.entities.get(entity_id), translations),
        note=REMOTE_NOTE, keys=tuple(keys[:MAX_KEYS]),
    )  # fmt: skip
