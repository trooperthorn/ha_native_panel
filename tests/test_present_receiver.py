"""The receiver display drawn in place of the dashboard's HTML card."""

from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityState, EntityStore
from hapanel.engine.importer.model import CardNode
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.receiver import (
    ReceiverView,
    digit_bars,
    receiver_entities,
    receiver_height,
    receiver_view,
    volume_text,
)
from hapanel.engine.present.views import Rect
from hapanel.engine.theme import ThemeTokens
from test_card_controls import any_card
from test_presenter import _import

RX, TV = "media_player.rx", "media_player.tv"
CARD: dict[str, Any] = {
    "type": "custom:html-template-card", "entities": [RX, TV],
    "content": "{% set raw = state_attr(ent, 'sound_mode_raw') %}<b>{{ raw }}</b>",
}
PLAYING = {
    "source": "HDMI <b>1</b>", "sound_mode": "Straight", "sound_mode_raw": "2ch Stereo",
    "volume_level": 0.425, "media_content_type": "music",
}


def players(state: str = "on", tv: str = "Roku", **attributes: Any) -> EntityStore:
    store = EntityStore()
    store._set(EntityState(RX, state, {**PLAYING, **attributes}))
    store._set(EntityState(TV, "on", {"source": tv}))
    return store


def drawn(state: str = "on", width: float = 536.0, **attributes: Any) -> ReceiverView:
    node = any_card(CARD)
    found = receiver_entities(node)
    assert found is not None
    rect = Rect(0.0, 0.0, width, receiver_height(width))
    return receiver_view(node, found, rect, True, players(state, **attributes))


def test_it_says_what_the_template_says() -> None:
    view = drawn()
    assert (view.title, view.note, view.state_text) == ("HDMI <b>1</b>", "2CH STEREO", "")
    assert [(r.label, r.value) for r in view.readouts] == [
        ("MODE", "STRAIGHT"), ("TYPE", "MUSIC"), ("TV", "ROKU"),
    ]
    assert not view.interactive


def test_missing_attributes_have_the_templates_words() -> None:
    node = any_card(CARD)
    store = EntityStore()
    store._set(EntityState(RX, "idle", {}))
    view = receiver_view(node, (RX, TV), Rect(0, 0, 536, 193), True, store)
    assert (view.title, view.note) == ("TV Audio", "STEREO")
    assert [(r.label, r.value) for r in view.readouts] == [("MODE", "STEREO"), ("TYPE", "CHANNEL")]


@pytest.mark.parametrize("state", ["off", "standby", "unavailable", "unknown"])
def test_off_is_dark(state: str) -> None:
    view = drawn(state)
    assert view.state_text == "MAIN OFF" and not view.digits and not view.readouts
    assert receiver_view(
        any_card(CARD), (RX,), Rect(0, 0, 536, 193), True, EntityStore()
    ).state_text == "MAIN OFF"


@pytest.mark.parametrize(
    ("attributes", "text"),
    [
        ({"volume_level": 0.425}, "42.5"), ({"volume_level": 1}, "100.0"), ({}, "0.0"),
        ({"volume_level": 0.4, "is_volume_muted": True}, "--.-"),
        ({"volume_level": "loud"}, "0.0"), ({"volume_level": float("nan")}, "0.0"),
        ({"volume_level": 1e300}, "0.0"), ({"volume_level": True}, "0.0"),
    ],
)
def test_the_volume(attributes: dict[str, Any], text: str) -> None:
    assert volume_text(attributes) == text


def test_every_digit_lights_its_own_segments() -> None:
    counts = {"0": 6, "1": 2, "2": 5, "3": 5, "4": 4, "5": 5, "6": 6, "7": 3, "8": 7,
              "9": 6, "-": 1}
    looks = set()
    for char, count in counts.items():
        bars = digit_bars(char, 100.0, 50.0, 40.0)
        assert len(bars) == 7 and sum(b.lit for b in bars) == count
        looks.add(tuple(b.lit for b in bars))
    assert len(looks) == len(counts)


@pytest.mark.parametrize("width", [300.0, 340.0, 536.0, 1080.0])
@pytest.mark.parametrize("level", [0.0, 0.425, 1.0])
def test_everything_stays_inside_and_the_volume_clear_of_the_words(
    width: float, level: float
) -> None:
    view = drawn(width=width, volume_level=level)
    height = view.rect.height
    for bar in view.digits:
        assert 0 <= bar.x and bar.x + bar.width <= width - 15.9
        assert 0 <= bar.y and bar.y + bar.height <= height
    words = max(r.x + r.width for r in view.readouts)
    assert words <= 16.01 + view.text_width
    assert min(b.x for b in view.digits) >= words


def test_a_long_mode_takes_more_of_the_row() -> None:
    mode, kind, tv = drawn(sound_mode="Surround Decoder").readouts
    assert mode.width > 2 * kind.width and kind.width > tv.width
    assert mode.x + mode.width < kind.x and kind.x + kind.width < tv.x


@pytest.mark.parametrize(
    "change",
    [
        {"content": "<b>{{ states('sensor.a') }}</b>"}, {"entities": []}, {"entities": None},
        {"entities": ["sensor.a"]}, {"entities": [{"entity": RX}]},
    ],
)
def test_any_other_html_card_is_not_one(change: dict[str, Any]) -> None:
    node: CardNode = any_card({k: v for k, v in {**CARD, **change}.items() if v is not None})
    assert receiver_entities(node) is None


def test_the_presenter_draws_it_and_follows_both_players() -> None:
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [CARD]}]}]}
    model, digest = _import(raw, Registries(), {})
    store, updates = players(), list[PresenterUpdate]()
    presenter = Presenter(store, Registries(), ThemeTokens(), 1000.0, updates.append)
    presenter.on_model(model, digest)
    (view,) = [v for v in updates[-1].views if isinstance(v, ReceiverView)]
    assert view.rect.height == receiver_height(view.rect.width)
    store._set(EntityState(RX, "on", {**PLAYING, "volume_level": 0.5}))
    presenter.on_changes([Change(RX, ChangeKind.CHANGED)])
    assert [name for name, _ in updates[-1].deltas[0].changes] == ["digits"]
    store._set(EntityState(TV, "on", {"source": "Xbox"}))
    presenter.on_changes([Change(TV, ChangeKind.CHANGED)])
    assert [name for name, _ in updates[-1].deltas[0].changes] == ["readouts"]


def test_both_players_are_subscribed_and_the_template_is_not() -> None:
    from hapanel.engine.config import Config
    from hapanel.engine.ha.subscriptions import subscription_ids
    from hapanel.engine.ha.templates import collect_templates

    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [CARD]}]}]}
    model, _digest = _import(raw, Registries(), {})
    assert {RX, TV} <= set(subscription_ids(model, Config()).ids)
    assert not collect_templates(model, "panel")
