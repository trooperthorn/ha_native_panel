"""The radar placeholder card: fixed text and the forecast strip of the configured entity, else
of the first weather card (D17)."""

import logging
import math
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hapanel.engine import clocktext
from hapanel.engine.ha.forecast import EntityForecast, ForecastEntry, ForecastSnapshot
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import Change, ChangeKind, EntityState, EntityStore
from hapanel.engine.layout import RADAR_HEIGHT, RADAR_PICTURE_ASPECT, ROW_HEIGHT, content_height
from hapanel.engine.popup import view_model
from hapanel.engine.present import views
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    RADAR_DEFAULT_COUNT,
    RADAR_MAX_COUNT,
    RADAR_MESSAGE,
    RADAR_MESSAGE_OLD,
    RADAR_MESSAGE_WAITING,
    RADAR_MIN_SLOT_WIDTH,
    RADAR_NOTE_NO_ENTITY,
    RADAR_NOTE_UNAVAILABLE,
    RADAR_NOTE_UNSUPPORTED,
    RADAR_NOTE_WAITING,
    RADAR_OLD_SECONDS,
    RADAR_PAD,
    ForecastSlot,
    PlaceholderView,
    RadarView,
)
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations
from test_presenter import _import
from tzfile import chicago, utc

TOKENS = ThemeTokens()
HOME = "weather.home"
NOW = datetime(2026, 12, 20, 18, 5, tzinfo=UTC)  # 12:05 PM in Chicago
WEATHER = {"type": "weather-forecast", "entity": HOME}
RADAR = {"type": "custom:weatherwise-card", "title": "Radar"}
PATHS = ("views[0].sections[0].cards[0]", "views[0].sections[0].cards[1]")
RADAR_PATH = PATHS[1]
CODEPOINTS = {"weather-sunny": 0xF0599, "weather-night": 0xF0594, "weather-rainy": 0xF0597,
              "weather-partly-cloudy": 0xF0595, "weather-cloudy": 0xF0590}


@pytest.fixture(autouse=True)
def _zones(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    zones = {"America/Chicago": chicago(), "UTC": utc()}

    def open_zone(key: str) -> Any:
        if key not in zones:
            raise KeyError(key)
        return zones[key]

    monkeypatch.setattr(clocktext, "_open_zone", open_zone)
    clocktext._zone.cache_clear()
    yield
    clocktext._zone.cache_clear()


class Wall:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


def _hours(count: int, first: datetime = NOW, **fields: Any) -> tuple[ForecastEntry, ...]:
    return tuple(
        ForecastEntry(
            (first.replace(minute=0) + timedelta(hours=i)).isoformat(),
            fields.get("condition", "cloudy"),
            20.0 + i, fields.get("templow"), fields.get("precip"),
        )
        for i in range(count)
    )


def _snap(
    entries: tuple[ForecastEntry, ...] | None = None, kind: str = "hourly", **rest: Any
) -> ForecastSnapshot:
    forecasts = () if entries is None else (EntityForecast(HOME, kind, entries),)
    return ForecastSnapshot(forecasts, rest.get("errors", ()), rest.get("unsupported", ()))


def _state(features: int | None = 3, state: str = "sunny", **attrs: Any) -> EntityState:
    attributes: dict[str, Any] = {"temperature_unit": "\u00b0C", **attrs}
    if features is not None:
        attributes["supported_features"] = features
    return EntityState(HOME, state, attributes)


class Rig:
    def __init__(
        self, cards: tuple[dict[str, Any], ...] = (WEATHER, RADAR),
        state: EntityState | None = None, wall: Wall | None = None, zone: str | None = "UTC",
        width: float = 4000.0, radar_cameras: tuple[str, ...] = (),
        translations: Translations | None = None, forecast_entity: str | None = None,
    ) -> None:
        raw = {"views": [{"type": "sections", "max_columns": 1,
                          "sections": [{"type": "grid", "cards": list(cards)}]}]}
        self.model, self.digest = _import(raw, Registries(), {})
        self.store = EntityStore()
        if state is not None:
            self.store._set(state)
        self.wall = wall or Wall()
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            self.store, Registries(), TOKENS, width, self.updates.append, now=self.wall,
            time_zone=zone, codepoints=CODEPOINTS, camera_allowlist=radar_cameras,
            radar_cameras=radar_cameras, translations=translations,
            forecast_entity=forecast_entity,
        )
        self.presenter.on_model(self.model, self.digest)

    @property
    def radar(self) -> RadarView:
        for update in reversed(self.updates):
            for view in update.views:
                if isinstance(view, RadarView):
                    return view
        raise AssertionError("no radar view")

    def view(self) -> RadarView:
        snapshot = self.presenter.snapshot()
        assert snapshot is not None
        (view,) = [v for v in snapshot.views if isinstance(v, RadarView)]
        return view


def _radar(snapshot: ForecastSnapshot | None, state: EntityState | None = None,
           cards: tuple[dict[str, Any], ...] = (WEATHER, RADAR), **kw: Any) -> RadarView:
    rig = Rig(cards, state if state is not None else _state(), **kw)
    rig.presenter.set_forecast(snapshot)
    return rig.view()


def test_a_card_without_a_strip_shows_only_the_frame_title_and_message() -> None:
    for extra in ({"view": "state"}, {"show_hourly": False}):
        view = _radar(_snap(_hours(3)), cards=(WEATHER, {**RADAR, **extra}))
        assert (view.title, view.message) == ("Radar", RADAR_MESSAGE)
        assert (view.slots, view.note, view.strip_label) == ((), "", "")
        assert view.interactive is False


def test_a_metro_card_shows_the_hourly_strip() -> None:
    view = _radar(_snap(_hours(3, templow=10.0, precip=30.0)))
    assert view.type == "radar" and view.strip_label == "Hourly forecast" and view.note == ""
    assert view.slots[0] == ForecastSlot(
        "6:00 PM", chr(CODEPOINTS["weather-cloudy"]), "20 \u00b0C", "10 \u00b0C", "30%"
    )
    assert [s.time_text for s in view.slots] == ["6:00 PM", "7:00 PM", "8:00 PM"]
    metro = _radar(_snap(_hours(3)), cards=(WEATHER, {**RADAR, "view": "metro"}))
    assert len(metro.slots) == 3


def _fits(view: RadarView) -> int:
    return max(1, int((view.rect.width - 2 * RADAR_PAD) // RADAR_MIN_SLOT_WIDTH))


def test_hourly_count_is_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    # The engine's cards are at most 500 px wide, so lower the slot width to let 48 fit.
    monkeypatch.setattr(views, "RADAR_MIN_SLOT_WIDTH", 8.0)
    entries = _hours(60)
    cards = lambda n: (WEATHER, {**RADAR, "hourly_count": n})  # noqa: E731
    assert len(_radar(_snap(entries)).slots) == RADAR_DEFAULT_COUNT
    assert len(_radar(_snap(entries), cards=cards(5)).slots) == 5
    assert len(_radar(_snap(entries), cards=cards(200)).slots) == RADAR_MAX_COUNT
    for bad in (0, -3):
        assert len(_radar(_snap(entries), cards=cards(bad)).slots) == RADAR_DEFAULT_COUNT


def test_a_narrow_card_shows_what_fits_and_at_least_one_slot() -> None:
    # A card `w` wide holds floor((w - 32) / slot width) slots; the rect is the engine's cell.
    widths = set()
    for viewport in (4000.0, 500.0, 300.0, 10.0):
        view = _radar(_snap(_hours(20)), width=viewport)
        widths.add(view.rect.width)
        assert len(view.slots) == min(_fits(view), RADAR_DEFAULT_COUNT) >= 1
    assert len(widths) >= 2 and min(widths) < 500.0


def test_the_three_labels_and_day_names() -> None:
    daily = tuple(
        ForecastEntry(f"2026-12-{d}T00:00:00+00:00", "rainy", 5.0) for d in (21, 22)
    )
    view = _radar(_snap(daily, "daily"), _state(1))
    assert view.strip_label == "Daily forecast"
    assert [s.time_text for s in view.slots] == ["Mon", "Tue"]
    twice = (
        ForecastEntry("2026-12-20T12:00:00+00:00", "sunny", 5.0, 1.0, None, True),
        ForecastEntry("2026-12-21T00:00:00+00:00", "sunny", 2.0, None, None, False),
    )
    view = _radar(_snap(twice, "twice_daily"), _state(4))
    assert view.strip_label == "Twice daily forecast"
    assert [s.time_text for s in view.slots] == ["Sun", "Mon night"]
    assert view.slots[1].icon_glyph == chr(CODEPOINTS["weather-night"])
    assert view.slots[0].icon_glyph == chr(CODEPOINTS["weather-sunny"])


def test_each_note() -> None:
    no_entity = _radar(None, cards=(RADAR,))
    assert no_entity.note == RADAR_NOTE_NO_ENTITY and no_entity.slots == ()
    assert _radar(None, _state(0)).note == RADAR_NOTE_UNSUPPORTED
    assert _radar(_snap(unsupported=(HOME,)), _state(None)).note == RADAR_NOTE_UNSUPPORTED
    assert _radar(_snap(errors=(HOME,))).note == RADAR_NOTE_UNAVAILABLE
    waiting = _radar(None)
    assert waiting.note == RADAR_NOTE_WAITING and waiting.strip_label == "Hourly forecast"
    assert len({RADAR_NOTE_NO_ENTITY, RADAR_NOTE_UNSUPPORTED, RADAR_NOTE_UNAVAILABLE,
                RADAR_NOTE_WAITING}) == 4
    assert _radar(_snap(())).note == RADAR_NOTE_UNAVAILABLE  # known empty
    # An unavailable entity is not about to answer, so the card does not say it is waiting.
    gone = _radar(None, EntityState(HOME, "unavailable", {}))
    assert gone.note == RADAR_NOTE_UNAVAILABLE


def test_entries_cut_by_a_bound_never_make_a_note() -> None:
    view = _radar(_snap(_hours(60)))
    assert len(view.slots) == min(RADAR_DEFAULT_COUNT, _fits(view)) and view.note == ""
    one = _radar(_snap(_hours(60)), width=10.0)
    assert len(one.slots) >= 1 and one.note == ""


def test_a_missing_or_unavailable_entity_takes_the_unavailable_colours() -> None:
    for state in (None, _state(state="unavailable")):
        rig = Rig((WEATHER, RADAR), state)
        view = rig.view()
        assert view.style.background == TOKENS.card_unavailable
        assert view.style.name_color == TOKENS.disabled_text
        assert view.style.icon_color == TOKENS.state_icon
        assert "red" not in repr(view.style).lower()
    assert _radar(None, cards=(RADAR,)).style.name_color == TOKENS.disabled_text
    ok = _radar(_snap(_hours(1)))
    assert ok.style.background == TOKENS.card_background
    assert ok.style.name_color == TOKENS.primary_text


def test_units_come_from_the_entity() -> None:
    view = _radar(_snap(_hours(1, templow=3.0, precip=10.0)), _state(temperature_unit="\u00b0F"))
    slot = view.slots[0]
    assert (slot.temperature_text, slot.low_text, slot.precipitation_text) == (
        "20 \u00b0F", "3 \u00b0F", "10%"
    )
    bare = _radar(_snap(_hours(1)), _state(temperature_unit=None))
    assert bare.slots[0].temperature_text == "20" and bare.slots[0].low_text == ""


def test_a_past_entry_is_dropped_at_the_injected_now() -> None:
    first = NOW - timedelta(hours=2)
    entries = _hours(5, first)  # 16:00 .. 20:00 UTC; now 18:05
    view = _radar(_snap(entries))
    assert [s.time_text for s in view.slots] == ["6:00 PM", "7:00 PM", "8:00 PM"]
    late = Rig(wall=Wall(NOW + timedelta(hours=10)), state=_state())
    late.presenter.set_forecast(_snap(entries))
    assert late.view().slots == () and late.view().note == RADAR_NOTE_UNAVAILABLE


def test_the_hour_rolling_over_emits_only_the_radar_delta() -> None:
    wall = Wall(datetime(2026, 12, 20, 18, 59, tzinfo=UTC))
    rig = Rig(state=_state(), wall=wall)
    rig.presenter.set_forecast(_snap(_hours(3, datetime(2026, 12, 20, 18, tzinfo=UTC))))
    rig.updates.clear()
    assert rig.presenter.tick_clock() is False and rig.updates == []
    wall.now = datetime(2026, 12, 20, 19, 0, tzinfo=UTC)
    assert rig.presenter.tick_clock() is True
    (update,) = rig.updates
    assert [d.path for d in update.deltas] == [RADAR_PATH]
    (slots,) = [value for name, value in update.deltas[0].changes if name == "slots"]
    assert [s.time_text for s in slots] == ["7:00 PM", "8:00 PM"]
    rig.updates.clear()
    assert rig.presenter.tick_clock() is False


def test_a_zone_change_moves_the_times() -> None:
    rig = Rig(state=_state(), zone="UTC")
    rig.presenter.set_forecast(_snap(_hours(2)))
    assert rig.view().slots[0].time_text == "6:00 PM"
    rig.updates.clear()
    rig.presenter.set_time_zone("America/Chicago")
    assert [d.path for u in rig.updates for d in u.deltas] == [RADAR_PATH]
    assert rig.view().slots[0].time_text == "12:00 PM"


def test_markup_stays_literal() -> None:
    hostile = "<b>x</b>&amp;"
    rig = Rig(cards=(WEATHER, {**RADAR, "title": hostile}), state=_state(temperature_unit=hostile))
    rig.presenter.set_forecast(_snap((ForecastEntry(NOW.isoformat(), "<i>", 1.0),)))
    view = rig.view()
    assert view.title == hostile
    assert view.slots[0].icon_glyph in ("", chr(CODEPOINTS["weather-partly-cloudy"]))
    assert "<i>" not in repr(view.slots)


def test_no_slot_is_built_from_nan() -> None:
    entries = (
        ForecastEntry(NOW.isoformat(), None, math.nan, math.nan, math.inf),
        ForecastEntry("not a time", "sunny", 1.0),
        ForecastEntry(NOW.isoformat(), "sunny", 2.0, math.nan, math.nan),
    )
    view = _radar(_snap(entries))
    assert [s.temperature_text for s in view.slots] == ["2 \u00b0C"]
    assert view.slots[0].low_text == "" and view.slots[0].precipitation_text == ""


def test_a_raise_restores_the_snapshot(monkeypatch: pytest.MonkeyPatch) -> None:
    rig = Rig(state=_state())
    first = _snap(_hours(2))
    rig.presenter.set_forecast(first)
    from hapanel.engine.present import presenter as module

    def boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("x")

    monkeypatch.setattr(module, "radar_view", boom)
    with pytest.raises(RuntimeError):
        rig.presenter.set_forecast(_snap(_hours(5)))
    monkeypatch.undo()
    assert rig.presenter._forecast == first
    assert len(rig.view().slots) == 2


def test_the_same_snapshot_and_unrelated_deltas_leave_the_card_alone() -> None:
    rig = Rig(state=_state())
    snapshot = _snap(_hours(2))
    assert rig.presenter.set_forecast(snapshot) is True
    rig.updates.clear()
    assert rig.presenter.set_forecast(snapshot) is False and rig.updates == []
    rig.store._set(EntityState("light.other", "on", {}))
    rig.presenter.on_changes([Change("light.other", ChangeKind.ADDED)])
    assert rig.updates == []


def test_the_entity_state_changing_rebuilds_the_strip() -> None:
    rig = Rig(state=_state())
    rig.presenter.set_forecast(_snap(_hours(1)))
    rig.updates.clear()
    rig.store._set(_state(temperature_unit="\u00b0F"))
    rig.presenter.on_changes([Change(HOME, ChangeKind.CHANGED)])
    assert [d.path for u in rig.updates for d in u.deltas] == [RADAR_PATH]
    assert rig.view().slots[0].temperature_text == "20 \u00b0F"


def test_the_first_live_weather_card_names_the_entity() -> None:
    other = {"type": "weather-forecast", "entity": "weather.other"}
    rig = Rig(cards=(other, WEATHER, RADAR), state=_state())
    assert rig.view().note == RADAR_NOTE_NO_ENTITY  # weather.other is not in the store
    rig.store._set(EntityState("weather.other", "sunny", {"supported_features": 3}))
    rig.presenter.on_changes([Change("weather.other", ChangeKind.ADDED)])
    assert rig.view().note == RADAR_NOTE_WAITING
    rig.presenter.set_forecast(_snap(_hours(1)))  # held for weather.home, not weather.other
    assert rig.view().slots == ()


def test_an_invalid_weatherwise_config_stays_a_generic_placeholder() -> None:
    rig = Rig(cards=(WEATHER, {"type": "custom:weatherwise-card", "view": 5}), state=_state())
    snapshot = rig.presenter.snapshot()
    assert snapshot is not None
    assert isinstance(snapshot.views[1], PlaceholderView)
    assert not any(isinstance(v, RadarView) for v in snapshot.views)


def test_the_auto_heights() -> None:
    def node(**fields: Any) -> Any:
        model, _ = _import(
            {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [
                {"type": "custom:weatherwise-card", **fields}]}]}]}, Registries(), {})
        return model.views[0].sections[0].cards[0]

    assert content_height(node(), 500.0, 999.0) == RADAR_HEIGHT
    assert content_height(node(view="metro"), 500.0) == RADAR_HEIGHT
    assert content_height(node(view="state"), 500.0) == ROW_HEIGHT
    assert content_height(node(show_hourly=False), 500.0) == ROW_HEIGHT
    assert content_height(node(view=5), 500.0) == ROW_HEIGHT  # invalid: a generic placeholder


def test_an_entry_whose_time_cannot_be_held_is_skipped_alone() -> None:
    entries = (
        ForecastEntry("0001-01-01T00:00:00+00:00", "sunny", 1.0),
        ForecastEntry("9999-12-31T23:30:00+00:00", "sunny", 2.0),
        ForecastEntry(NOW.isoformat(), "sunny", 3.0),
    )
    for zone in ("America/Chicago", "UTC"):
        for wall in (Wall(), Wall(NOW)):
            rig = Rig(state=_state(), zone=zone, wall=wall)
            rig.presenter.set_forecast(_snap(entries, kind="daily"))
            assert [s.temperature_text for s in rig.view().slots][-1] == "3 \u00b0C"
            rig.presenter.set_time_zone(zone)
            rig.presenter.tick_clock()
    no_now = Presenter(
        EntityStore(), Registries(), TOKENS, 4000.0, lambda _u: None, time_zone="America/Chicago",
        codepoints=CODEPOINTS,
    )
    assert no_now.set_forecast(_snap(entries)) is False  # stored before the first model


def test_a_forecast_stored_before_the_model_with_extreme_times_still_builds() -> None:
    rig = Rig.__new__(Rig)
    raw = {"views": [{"type": "sections", "max_columns": 1,
                      "sections": [{"type": "grid", "cards": [WEATHER, RADAR]}]}]}
    rig.model, rig.digest = _import(raw, Registries(), {})
    rig.store = EntityStore()
    rig.store._set(_state())
    rig.wall = Wall()
    rig.updates = []
    rig.presenter = Presenter(
        rig.store, Registries(), TOKENS, 4000.0, rig.updates.append, now=rig.wall,
        time_zone="America/Chicago", codepoints=CODEPOINTS,
    )
    entries = (
        ForecastEntry("0001-01-01T00:00:00+00:00", "sunny", 1.0),
        ForecastEntry("9999-12-31T23:30:00+00:00", "sunny", 2.0),
        ForecastEntry(NOW.isoformat(), "sunny", 3.0),
    )
    assert rig.presenter.set_forecast(_snap(entries, kind="hourly")) is False
    rig.presenter.on_model(rig.model, rig.digest)
    assert [s.temperature_text for s in rig.view().slots] == ["3 \u00b0C"]


def test_an_ended_hour_leaves_at_the_autumn_clock_change() -> None:
    first = datetime(2026, 11, 1, 6, 0, tzinfo=UTC)  # 1:00 AM CDT; the hour ended at 07:00Z
    entries = _hours(3, first)
    now = datetime(2026, 11, 1, 7, 5, tzinfo=UTC)
    rig = Rig(state=_state(), zone="America/Chicago", wall=Wall(now))
    rig.presenter.set_forecast(_snap(entries))
    assert [s.temperature_text for s in rig.view().slots] == ["21 \u00b0C", "22 \u00b0C"]


def test_a_missing_entity_says_so_and_a_card_without_a_strip_keeps_normal_colours() -> None:
    missing = Rig((WEATHER, RADAR), None).view()
    assert missing.note == RADAR_NOTE_NO_ENTITY
    plain = {"type": "custom:weatherwise-card", "title": "Radar", "show_hourly": False}
    for state in (None, _state(state="unavailable")):
        view = Rig((WEATHER, plain), state).view()
        assert view.style.background == TOKENS.card_background
        assert view.style.name_color == TOKENS.primary_text
        assert view.note == "" and view.slots == ()


# --- the radar picture (`[cameras] radar`) --------------------------------------------------------

STATE = {**RADAR, "view": "state", "title": "State"}
METRO = {**RADAR, "view": "metro", "title": "Metro"}


def _radars(rig: Rig) -> dict[str, RadarView]:
    snapshot = rig.presenter.snapshot()
    assert snapshot is not None
    return {v.title: v for v in snapshot.views if isinstance(v, RadarView)}


def test_each_radar_card_shows_the_camera_at_its_place_in_the_list() -> None:
    rig = Rig((STATE, WEATHER, METRO), _state(), radar_cameras=("camera.wide", "camera.near"))
    views = _radars(rig)
    wanted = dict(rig.presenter.wanted_stills(0.0, 1e6))
    assert wanted[views["State"].slot] == "camera.wide"
    assert wanted[views["Metro"].slot] == "camera.near"
    assert {v.message for v in views.values()} == {RADAR_MESSAGE_WAITING}

    assert rig.presenter.set_still(views["Metro"].slot, 7, 1.0)
    views = _radars(rig)
    assert (views["Metro"].generation, views["Metro"].message) == (7, "")
    assert (views["State"].generation, views["State"].message) == (0, RADAR_MESSAGE_WAITING)


def test_a_radar_picture_that_stops_coming_says_it_is_out_of_date() -> None:
    rig = Rig((METRO,), radar_cameras=("camera.near",))
    slot = rig.view().slot
    rig.presenter.set_still(slot, 1, RADAR_OLD_SECONDS)
    assert rig.view().message == ""
    rig.presenter.set_still(slot, 1, RADAR_OLD_SECONDS + 1)
    assert rig.view().message == RADAR_MESSAGE_OLD
    rig.presenter.set_still(slot, 2, 0.0)
    assert rig.view().message == ""


def test_a_radar_card_with_a_camera_is_taller_and_one_without_keeps_its_height() -> None:
    plain = _radars(Rig((STATE, METRO), width=500.0))
    rig = Rig((STATE, METRO), width=500.0, radar_cameras=("camera.wide",))
    drawn = _radars(rig)
    grown = drawn["State"].rect.height - plain["State"].rect.height
    assert grown == pytest.approx(drawn["State"].rect.width * RADAR_PICTURE_ASPECT, abs=0.01)
    assert drawn["Metro"].rect.height == plain["Metro"].rect.height
    assert (drawn["Metro"].slot, drawn["Metro"].message) == (views.NO_SLOT, RADAR_MESSAGE)
    assert [e for _s, e in rig.presenter.wanted_stills(0.0, 1e6)] == ["camera.wide"]


def _count_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records
            if r.levelno == logging.WARNING and "cameras.radar" in r.getMessage()]


def test_more_radar_cards_than_radar_cameras_is_said_once_with_counts_only(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        rig = Rig((STATE, METRO), radar_cameras=("camera.wide",))
        (line,) = _count_warnings(caplog)
        assert "1 camera" in line and "2 radar cards" in line
        assert "camera." not in line.replace("cameras.radar", "")
        # The same counts again, by a new model or by the same one, add no line.
        rig.presenter.on_model(rig.model, rig.digest)
        rig.presenter.on_model(rig.model, "another-hash")
        assert len(_count_warnings(caplog)) == 1
        # A third radar card is a new pair of counts.
        more = Rig((STATE, METRO, RADAR))
        rig.presenter.on_model(more.model, more.digest)
        lines = _count_warnings(caplog)
        assert len(lines) == 2 and "3 radar cards" in lines[1]


def test_enough_radar_cameras_or_none_at_all_is_not_warned_about(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING):
        Rig((STATE, METRO))
        Rig((STATE, METRO), radar_cameras=("camera.wide", "camera.near"))
        Rig((METRO,), radar_cameras=("camera.wide", "camera.near"))
    assert _count_warnings(caplog) == []


def _views(*counts: int) -> Any:
    return _import({"views": [
        {"type": "sections", "path": f"view{i}", "max_columns": 1,
         "sections": [{"type": "grid", "cards": [dict(METRO) for _ in range(count)]}]}
        for i, count in enumerate(counts)
    ]}, Registries(), {})


def _present(model: Any, digest: str, **kw: Any) -> list[str | None]:
    updates: list[PresenterUpdate] = []
    presenter = Presenter(
        EntityStore(), Registries(), TOKENS, 4000.0, updates.append,
        camera_allowlist=("camera.wide",), radar_cameras=("camera.wide",), **kw,
    )
    presenter.on_model(model, digest)
    return [v.message for u in updates for v in u.views if isinstance(v, RadarView)]


def test_radar_cards_on_other_screens_are_not_counted(caplog: pytest.LogCaptureFixture) -> None:
    # Each screen is drawn by its own presenter, which pairs from the start of the list.
    model, digest = _views(1, 1)
    with caplog.at_level(logging.WARNING):
        assert _present(model, digest) == ["Waiting for the radar picture"]
        second = _present(view_model(model.views[1], model), "surface")
    assert second == ["Waiting for the radar picture"]
    assert _count_warnings(caplog) == []


def test_presenters_that_share_the_warned_pairs_say_a_pair_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    model, digest = _views(0, 2)
    surface = view_model(model.views[1], model)
    warned: set[tuple[int, int]] = set()
    with caplog.at_level(logging.WARNING):
        _present(model, digest, radar_warned=warned)
        assert _count_warnings(caplog) == []
        for opened in range(3):
            _present(surface, f"surface-{opened}", radar_warned=warned)
    (line,) = _count_warnings(caplog)
    assert "1 camera" in line and "2 radar cards" in line


def test_an_outlook_without_a_temperature_shows_its_condition() -> None:
    # A Davis station forecasts one entry: the next 12 hours, a condition and nothing else.
    outlook = (ForecastEntry((NOW - timedelta(hours=1)).isoformat(), "partlycloudy", None, None,
                             None, True),)
    view = _radar(_snap(outlook, "twice_daily"), _state(4))
    assert view.note == "" and view.strip_label == ""
    (slot,) = view.slots
    assert slot.time_text == "Next 12 hours" and slot.temperature_text == "partlycloudy"
    assert slot.icon_glyph == chr(CODEPOINTS["weather-partly-cloudy"])
    assert slot.low_text == slot.precipitation_text == ""
    stale = _radar(_snap(outlook, "twice_daily"), _state(4), wall=Wall(NOW + timedelta(hours=12)))
    assert stale.slots == () and stale.note == RADAR_NOTE_UNAVAILABLE


def test_an_outlook_takes_the_translated_condition() -> None:
    rig = Rig(state=_state(4), translations=Translations(
        {"component.weather.entity_component._.state.partlycloudy": "Partly cloudy"}
    ))
    rig.presenter.set_forecast(
        _snap((ForecastEntry(NOW.isoformat(), "partlycloudy"),), "twice_daily")
    )
    assert rig.view().slots[0].temperature_text == "Partly cloudy"


# -- [weather] forecast_entity --------------------------------------------------------------

HOURLY_ID = "weather.hourly"
STATION_ID = "weather.station"
STATION_CARD = {"type": "weather-forecast", "entity": STATION_ID}


def _both(*, hourly: bool = True) -> ForecastSnapshot:
    """A snapshot that also holds the station's 12-hour outlook, which the session no longer
    fetches when the key is set, to show it is ignored; unless off, the configured entity's
    hourly forecast too."""
    outlook = (ForecastEntry((NOW - timedelta(hours=1)).isoformat(), "partlycloudy"),)
    forecasts = [EntityForecast(STATION_ID, "twice_daily", outlook)]
    if hourly:
        forecasts.append(EntityForecast(HOURLY_ID, "hourly", _hours(3)))
    return ForecastSnapshot(tuple(forecasts))


def _configured_rig(hourly: EntityState | None) -> Rig:
    rig = Rig(
        (STATION_CARD, RADAR),
        EntityState(STATION_ID, "sunny", {"supported_features": 4}),
        forecast_entity=HOURLY_ID,
    )
    if hourly is not None:
        rig.store._set(hourly)
        rig.presenter.on_changes([Change(HOURLY_ID, ChangeKind.ADDED)])
    return rig


def _hourly_state(features: int = 3, unit: str = "\u00b0C") -> EntityState:
    return EntityState(
        HOURLY_ID, "cloudy", {"temperature_unit": unit, "supported_features": features}
    )


def test_the_configured_entity_gives_the_hourly_strip() -> None:
    rig = _configured_rig(_hourly_state())
    rig.presenter.set_forecast(_both())
    view = rig.view()
    assert view.strip_label == "Hourly forecast" and view.note == ""
    assert [s.time_text for s in view.slots] == ["6:00 PM", "7:00 PM", "8:00 PM"]
    assert [s.temperature_text for s in view.slots] == ["20 \u00b0C", "21 \u00b0C", "22 \u00b0C"]


def test_a_change_of_the_configured_entity_rebuilds_the_radar_card() -> None:
    rig = _configured_rig(_hourly_state())
    rig.updates.clear()
    rig.presenter.set_forecast(_both())
    assert [d.path for u in rig.updates for d in u.deltas] == [RADAR_PATH]
    # A reconnect with the same dashboard keeps the configured entity.
    rig.presenter.on_model(rig.model, rig.digest)
    rig.updates.clear()
    rig.store._set(_hourly_state(unit="\u00b0F"))
    rig.presenter.on_changes([Change(HOURLY_ID, ChangeKind.CHANGED)])
    assert [d.path for u in rig.updates for d in u.deltas] == [RADAR_PATH]
    assert rig.view().slots[0].temperature_text == "20 \u00b0F"
    rig.updates.clear()
    rig.store._set(EntityState(STATION_ID, "rainy", {"supported_features": 4}))
    rig.presenter.on_changes([Change(STATION_ID, ChangeKind.CHANGED)])
    assert [d.path for u in rig.updates for d in u.deltas] == [PATHS[0]]


@pytest.mark.parametrize(
    ("state", "note"),
    [(None, RADAR_NOTE_NO_ENTITY), (_hourly_state(features=0), RADAR_NOTE_UNSUPPORTED)],
)
def test_a_configured_entity_that_cannot_forecast_says_so(
    state: EntityState | None, note: str
) -> None:
    rig = _configured_rig(state)
    rig.presenter.set_forecast(_both(hourly=False))  # another entity's forecast is ignored
    view = rig.view()
    assert (view.slots, view.note) == ((), note)
    if state is None:
        assert view.style.background == TOKENS.card_unavailable
