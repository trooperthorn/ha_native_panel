"""The weather-forecast card, current conditions only: its view, delta and subscriptions (M3.5)."""

import logging
from typing import Any

import pytest

from hapanel.engine.config import Config
from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.ha.subscriptions import subscription_ids
from hapanel.engine.importer.model import CardNode
from hapanel.engine.present import views
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import NO_RECT, WeatherView, diff_fields, weather_view
from hapanel.engine.theme import ThemeTokens
from hapanel.engine.translations import Translations
from test_presenter import _import

TOKENS = ThemeTokens()
GLYPHS = {"weather-sunny": 0xF0599, "weather-rainy": 0xF0597}  # synthetic
ROOT = "views[0].sections[0].cards[0]"
ENTITY = "weather.home"
TRANSLATIONS = Translations.from_resources(
    entity_component={
        "component.weather.entity_component._.state.sunny": "Sunny",
        "component.weather.entity_component._.state.rainy": "Rain",
    }
)


@pytest.fixture(autouse=True)
def _fresh_log() -> None:
    views._logged.clear()


def _raw(**fields: Any) -> dict[str, Any]:
    card = {"type": "weather-forecast", "entity": ENTITY, "show_forecast": False, **fields}
    return {"views": [{"type": "sections", "max_columns": 1, "sections": [
        {"type": "grid", "cards": [card]}]}]}


def _node(**fields: Any) -> CardNode:
    model, _digest = _import(_raw(**fields), Registries(), {})
    return model.views[0].sections[0].cards[0]


def _store(state: str | None, **attributes: Any) -> EntityStore:
    store = EntityStore()
    if state is not None:
        store._set(EntityState(ENTITY, state, {"friendly_name": "Home", **attributes}))
    return store


def _view(store: EntityStore, **fields: Any) -> WeatherView:
    return weather_view(
        _node(**fields), NO_RECT, True, store, Registries(), TOKENS, TRANSLATIONS, GLYPHS
    )


# (state, attributes, card fields, icon, condition, temperature, humidity)
TABLE = [
    ("sunny", {"temperature": 21.5, "temperature_unit": "\u00b0C", "humidity": 40}, {},
     "mdi:weather-sunny", "Sunny", "21.5 \u00b0C", "40%"),
    ("rainy", {"temperature": 8, "temperature_unit": "\u00b0F", "humidity": 93.5}, {},
     "mdi:weather-rainy", "Rain", "8 \u00b0F", "93.5%"),
    ("rainy", {"temperature": 8.6, "temperature_unit": "\u00b0C", "humidity": 90},
     {"round_temperature": True}, "mdi:weather-rainy", "Rain", "9 \u00b0C", "90%"),
    ("sunny", {"temperature": 21.5, "temperature_unit": "\u00b0C"}, {},
     "mdi:weather-sunny", "Sunny", "21.5 \u00b0C", ""),  # no humidity attribute
    ("sunny", {"temperature": "nan", "humidity": True}, {},
     "mdi:weather-sunny", "Sunny", "", ""),  # not numbers
    ("cloudy", {"temperature": 3}, {},
     "mdi:weather-cloudy", "cloudy", "3", ""),  # no translation, no unit
    ("unavailable", {}, {},
     "mdi:weather-partly-cloudy", "Unavailable", "", ""),
]


@pytest.mark.parametrize(("state", "attrs", "fields", "icon", "cond", "temp", "hum"), TABLE)
def test_the_field_table(
    state: str, attrs: dict[str, Any], fields: dict[str, Any],
    icon: str, cond: str, temp: str, hum: str,
) -> None:
    view = _view(_store(state, **attrs), **fields)
    assert (view.type, view.icon, view.state_text) == ("weather", icon, cond)
    assert (view.temperature_text, view.humidity_text, view.name) == (temp, hum, "Home")
    glyph = GLYPHS.get(icon.removeprefix("mdi:"), 0)
    assert view.icon_glyph == (chr(glyph) if glyph else "")


def test_an_unavailable_card_uses_the_unavailable_colours_never_red() -> None:
    view = _view(_store("unavailable"))
    assert view.style.icon_color in (TOKENS.state_icon, TOKENS.state_icon_unavailable)
    assert view.style.name_color == TOKENS.disabled_text


def test_an_unknown_entity_reads_unavailable_and_inert() -> None:
    view = _view(_store(None))
    assert (view.state_text, view.temperature_text, view.humidity_text) == ("Unavailable", "", "")
    assert view.interactive is False


def test_the_card_holds_no_free_text_beyond_its_fields() -> None:
    hostile = "<b>x</b>\u0007" * 40
    view = _view(_store(hostile, temperature=1, temperature_unit=hostile, friendly_name=hostile))
    for text in (view.state_text, view.temperature_text, view.name):
        assert len(text) <= 64
        assert text.isprintable()


# --- deltas -----------------------------------------------------------------------------------


def _presenter(store: EntityStore) -> tuple[Presenter, list[PresenterUpdate]]:
    model, digest = _import(_raw(), Registries(), {})
    updates: list[PresenterUpdate] = []
    presenter = Presenter(
        store, Registries(), TOKENS, 1000.0, updates.append,
        translations=TRANSLATIONS, codepoints=GLYPHS,
    )
    presenter.on_model(model, digest)
    updates.clear()
    return presenter, updates


def test_a_temperature_change_gives_one_delta_of_one_field() -> None:
    store = _store("sunny", temperature=21.5, temperature_unit="\u00b0C", humidity=40)
    presenter, updates = _presenter(store)
    changes = store.apply({"c": {ENTITY: {"+": {"a": {"temperature": 22}}}}})
    presenter.on_changes(changes)
    (update,) = updates
    (delta,) = update.deltas
    assert (delta.path, delta.changes) == (ROOT, (("temperature_text", "22 \u00b0C"),))
    assert update.views == () and update.tree is None


def test_the_first_frame_draws_a_weather_view_not_a_placeholder() -> None:
    store = _store("sunny", temperature=21.5)
    model, digest = _import(_raw(), Registries(), {})
    updates: list[PresenterUpdate] = []
    Presenter(store, Registries(), TOKENS, 1000.0, updates.append).on_model(model, digest)
    (view,) = updates[0].views
    assert isinstance(view, WeatherView) and view.visible
    assert updates[0].tree is not None and updates[0].tree.types == ("weather",)
    assert view.rect.height > 0


def test_diff_fields_ends_with_the_weather_fields() -> None:
    old = _view(_store("sunny", temperature=1, humidity=2))
    new = _view(_store("rainy", temperature=3, humidity=4))
    names = [n for n, _ in diff_fields(old, new)]
    assert names[-3:] == ["state_text", "temperature_text", "humidity_text"]
    assert "icon" in names


# --- no forecast ------------------------------------------------------------------------------


def test_only_the_entity_is_subscribed_and_no_forecast_is_added() -> None:
    model, _digest = _import(_raw(show_forecast=True, forecast_type="daily"), Registries(), {})
    with_forecast = subscription_ids(model, Config())
    plain, _d = _import(_raw(), Registries(), {})
    without = subscription_ids(plain, Config())
    assert ENTITY in with_forecast.ids
    assert with_forecast.ids == without.ids
    assert not any("forecast" in i for i in with_forecast.ids)


def test_a_config_asking_for_the_forecast_stays_current_only_and_logs_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = _store("sunny", temperature=21.5, humidity=40)
    with caplog.at_level(logging.WARNING):
        first = _view(store, show_forecast=True, forecast_type="hourly", forecast_slots=5)
        _view(store, show_forecast=True)
        _view(store)
    assert [r.getMessage() for r in caplog.records].count(views._LOG_LINES["weather_forecast"]) == 1
    assert first.temperature_text == "21.5" and first.humidity_text == "40%"
    assert ENTITY not in "".join(r.getMessage() for r in caplog.records)


def test_a_current_only_config_logs_nothing(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        _view(_store("sunny"))
    assert caplog.records == []


def test_the_height_is_two_rows_only_when_the_forecast_is_off() -> None:
    from hapanel.engine.layout import default_grid_options

    assert default_grid_options("weather-forecast", {"show_forecast": False}).rows == 2
    assert default_grid_options("weather-forecast", {}).rows == "auto"
