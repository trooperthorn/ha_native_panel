"""The faces of the climate and media cards: a dial for a thermostat or a humidifier, and what a
media player plays. Both are drawn above their controls (`controls.build_controls`) and take a
touch on those only.

The dial is a 270 degree arc, open at the bottom, over the entity's own range. The set point's
side of it is coloured: from the low end up to a heating (or humidifying) set point, from a
cooling (or drying) one to the high end, both for a range. A large disc marks each set point and
a small one the measured value. Everything is in card pixels, so QML only draws. The colours and
sizes follow the look of the browser cards and are UNVERIFIED against a browser dump.
"""

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace

from hapanel.engine.format import clean_text, state_text
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.stills import art_source
from hapanel.engine.ha.store import ENTITY_PICTURE_DIGEST, EntityState
from hapanel.engine.icons import glyph_for, icon_for
from hapanel.engine.importer.model import CardNode
from hapanel.engine.layout import CONTROL_ROW_HEIGHT
from hapanel.engine.present.controls import ControlView, build_controls, hidden_parts
from hapanel.engine.present.items import entity_name
from hapanel.engine.present.rose import RoseSegment
from hapanel.engine.present.sky import SkyDisc
from hapanel.engine.present.views import NO_SLOT, CardView, Rect, ViewStyle, acts
from hapanel.engine.theme import ThemeTokens, card_style
from hapanel.engine.translations import Translations

CLIMATE_TYPE = "climate"
MEDIA_TYPE = "media"

ARC_START, ARC_SWEEP = 135.0, 270.0  # degrees, clockwise from the right
ARC_WIDTH = 14.0
ARC_TOP = 44.0  # the name line
ARC_MARGIN = 12.0
MAX_RADIUS = 108.0
_DROP = math.sin(math.radians(45))  # how far the open ends hang below the centre, in radii

HEAT, COOL, IDLE = "#ff8100", "#2b9af9", "#8a8a8a"
_MODE_COLOURS = {
    "heat": HEAT, "cool": COOL, "heat_cool": HEAT, "auto": "#4caf50", "dry": "#efbd07",
    "fan_only": IDLE, "off": IDLE,
}
_AWAY = frozenset({"off", "standby", "unavailable", "unknown"})
_NOT_PLAYING = _AWAY | {"idle"}
MAX_LINE = 80


@dataclass(frozen=True, slots=True)
class ClimateView(CardView):
    name: str
    state_text: str  # what it does now, or its mode
    value_text: str  # the large number, "" without one
    note: str  # the other number: the measured one, or the set point
    value_color: str  # the colour of the mode, or of the words when it is off
    cx: float
    cy: float
    radius: float
    segments: tuple[RoseSegment, ...]  # the track, then the coloured part or parts
    sky_discs: tuple[SkyDisc, ...]  # the measured value, then the set points
    controls: tuple[ControlView, ...] = ()


@dataclass(frozen=True, slots=True)
class MediaView(CardView):
    icon: str
    icon_glyph: str
    name: str
    state_text: str  # "" when the title already says it
    title: str  # what plays, else the state
    note: str  # the artist, the app and "Muted", as far as they are known
    value_color: str  # the icon's colour: the accent while it plays
    controls: tuple[ControlView, ...] = ()
    source_text: str = ""  # the source and the sound mode, in every state that reports them
    slot: int = NO_SLOT  # the still slot of its album art
    generation: int = 0  # of the art of what plays now, 0 until it arrived
    has_still: bool = False


def _num(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _words(value: object) -> str:
    return value.replace("_", " ").capitalize() if isinstance(value, str) else ""


def _with_glyphs(
    controls: tuple[ControlView, ...], codepoints: Mapping[str, int]
) -> tuple[ControlView, ...]:
    return tuple(replace(c, glyph=glyph_for(c.icon, codepoints)) for c in controls)


def _controls(
    node: CardNode, state: EntityState | None, codepoints: Mapping[str, int] | None
) -> tuple[ControlView, ...]:
    return _with_glyphs(tuple(c.view for c in build_controls(node, state)), codepoints or {})


def _entity_id(node: CardNode) -> str:
    entity = node.fields.get("entity")
    return entity if isinstance(entity, str) else ""


def _style(state: EntityState | None, tokens: ThemeTokens) -> ViewStyle:
    style = card_style("unavailable" if state is None else state, tokens)
    return ViewStyle(style.background, style.icon, style.name_text, style.state_text)


def climate_view(
    node: CardNode, rect: Rect, visible: bool, state: EntityState | None,
    registries: Registries, tokens: ThemeTokens, translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None,
) -> ClimateView:
    """The dial of a thermostat or a humidifier. A missing or unavailable entity, or one without
    a usable range, has the bare track."""
    entity_id = _entity_id(node)
    controls = _controls(node, state, codepoints)
    rows = controls[-1].row + 1 if controls else 0
    room = rect.height - rows * CONTROL_ROW_HEIGHT - ARC_TOP - ARC_WIDTH - ARC_MARGIN
    radius = max(0.0, min(
        room / (1 + _DROP), (rect.width - ARC_WIDTH) / 2 - ARC_MARGIN, MAX_RADIUS
    ))
    cx, cy = rect.width / 2, ARC_TOP + ARC_WIDTH / 2 + radius
    style = _style(state, tokens)

    humidity = entity_id.startswith("humidifier.")
    kind, unit = ("humidity", "%") if humidity else ("temp", "\u00b0")
    attributes: Mapping[str, object] = {} if state is None else state.attributes
    raw = "unavailable" if state is None else state.state
    live = raw not in ("unavailable", "unknown")
    now = _num(attributes.get("current_humidity" if humidity else "current_temperature"))
    single = _num(attributes.get("humidity" if humidity else "temperature"))
    low_set = None if humidity else _num(attributes.get("target_temp_low"))
    high_set = None if humidity else _num(attributes.get("target_temp_high"))
    if single is not None:  # a set point and a range are never both in use
        low_set = high_set = None
    low, high = _num(attributes.get(f"min_{kind}")), _num(attributes.get(f"max_{kind}"))

    if raw == "off":
        colour = IDLE
    elif humidity:
        colour = COOL
    else:
        colour = _MODE_COLOURS.get(raw, tokens.primary_color)
    dries = raw == "cool" or (humidity and attributes.get("device_class") == "dehumidifier")

    segments: list[RoseSegment] = []
    discs: list[SkyDisc] = []

    def arc(start: float, end: float, tint: str) -> None:
        if end > start:
            segments.append(RoseSegment(
                round(cx, 2), round(cy, 2), round(radius, 2), ARC_WIDTH,
                round(ARC_START + ARC_SWEEP * start, 2), round(ARC_SWEEP * (end - start), 2), tint,
            ))

    def disc(at: float, size: float, tint: str, border: str) -> None:
        angle = math.radians(ARC_START + ARC_SWEEP * at)
        discs.append(SkyDisc(
            round(cx + radius * math.cos(angle), 2), round(cy + radius * math.sin(angle), 2),
            size, tint, border,
        ))

    arc(0.0, 1.0, tokens.divider)
    if live and low is not None and high is not None and low < high:
        def part(value: float) -> float:
            return min(1.0, max(0.0, (value - low) / (high - low)))

        if single is not None:
            arc(*((part(single), 1.0) if dries else (0.0, part(single))), colour)
        if low_set is not None:
            arc(0.0, part(low_set), IDLE if raw == "off" else HEAT)
        if high_set is not None:
            arc(part(high_set), 1.0, IDLE if raw == "off" else COOL)
        if now is not None:
            disc(part(now), 4.0, tokens.secondary_text, "")
        for point in (single, low_set, high_set):
            if point is not None:
                disc(part(point), ARC_WIDTH / 2 + 2, tokens.primary_text, tokens.card_background)

    points = [f"{v:g}" for v in (single, low_set, high_set) if v is not None]
    target = " - ".join(points) + unit if live and points else ""
    measured = f"{now:g}{unit}" if live and now is not None else ""
    if node.fields.get("show_current_as_primary") is True and measured or not target:
        value, note = measured, f"Set to {target}" if target else ""
    else:
        value, note = target, f"Now {measured}" if measured else ""
    text = "Unavailable" if state is None else state_text(
        state, registries.entities.get(entity_id), translations
    )
    action = _words(attributes.get("action" if humidity else "hvac_action"))
    return ClimateView(
        path=node.path, type=CLIMATE_TYPE, rect=rect, visible=visible,
        interactive=card_style(state, tokens).interactive and acts(node),
        style=style, name=entity_name(node.fields.get("name"), state, entity_id, registries),
        state_text=clean_text(action if live and action else text, MAX_LINE),
        value_text=value, note=note,
        value_color=colour if live and raw != "off" else style.state_color,
        cx=round(cx, 2), cy=round(cy, 2), radius=round(radius, 2),
        segments=tuple(segments), sky_discs=tuple(discs), controls=controls,
    )  # fmt: skip


def media_art(node: CardNode, state: EntityState | None) -> str | None:
    """The still source of the album art the card shows now; None for a player that is off or has
    none, and for a card that shows neither art nor icon."""
    if (
        state is None or state.state in _AWAY or "icon" in hidden_parts(node)
        or node.fields.get("artwork") == "none" or node.fields.get("show_icon") is False
    ):
        return None
    return art_source(state.entity_id, state.attributes.get(ENTITY_PICTURE_DIGEST))


def media_view(
    node: CardNode, rect: Rect, visible: bool, state: EntityState | None,
    registries: Registries, tokens: ThemeTokens, translations: Translations | None = None,
    codepoints: Mapping[str, int] | None = None, slot: int = NO_SLOT, generation: int = 0,
) -> MediaView:
    """What a media player plays, without the parts its `hide` names. Its art is the still of
    `slot`, over the icon."""
    entity_id = _entity_id(node)
    entry = registries.entities.get(entity_id)
    text = "Unavailable" if state is None else state_text(state, entry, translations)
    text = text[:1].upper() + text[1:]
    raw = "unavailable" if state is None else state.state
    attributes: Mapping[str, object] = {} if state is None else state.attributes
    hide = hidden_parts(node)
    if "state_label" in hide:
        text = ""

    def said(*keys: str) -> str:
        for key in keys:
            value = attributes.get(key)
            if isinstance(value, str) and value.strip():
                return clean_text(value, MAX_LINE)
        return ""

    title = note = ""
    if raw not in _NOT_PLAYING and "info" not in hide:
        title = said("media_title")
        parts = [
            said("media_artist", "media_series_title", "media_channel"),
            said("app_name"),
            "Muted" if attributes.get("is_volume_muted") is True else "",
        ]
        note = " \u00b7 ".join(dict.fromkeys(p for p in parts if p and p != title))
    source = " \u00b7 ".join(
        f"{label}: {said(key)}" for label, key in (("Source", "source"), ("Sound", "sound_mode"))
        if said(key) and key not in hide
    )
    configured = node.fields.get("icon")
    icon = icon_for(configured if isinstance(configured, str) else None, state, entry, entity_id)
    if "icon" in hide or node.fields.get("show_icon") is False:
        icon = ""
    style = _style(state, tokens)
    name = entity_name(node.fields.get("name"), state, entity_id, registries)
    return MediaView(
        path=node.path, type=MEDIA_TYPE, rect=rect, visible=visible,
        interactive=card_style(state, tokens).interactive and acts(node),
        style=style, icon=icon, icon_glyph=glyph_for(icon, codepoints or {}),
        name="" if "name" in hide else name,
        state_text=text if title else "", title=title or text, note=note,
        value_color=tokens.primary_color if raw == "playing" else style.icon_color,
        controls=_controls(node, state, codepoints), source_text=source,
        slot=slot, generation=generation, has_still=generation > 0,
    )  # fmt: skip


__all__ = [
    "CLIMATE_TYPE", "MEDIA_TYPE", "ClimateView", "MediaView", "climate_view",
    "media_art", "media_view",
]
