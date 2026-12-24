"""Card options the dashboard sets: state content, name items, bar gauge, clock size, colours."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from hapanel.engine.format import measure_text, state_text
from hapanel.engine.ha.registries import AreaEntry, DeviceEntry, EntityEntry, FloorEntry, Registries
from hapanel.engine.ha.store import EntityState, EntityStore
from hapanel.engine.layout import content_height
from hapanel.engine.present.charts import StatPoint
from hapanel.engine.present.items import age_text, entity_name, shows_age
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.views import (
    TRANSPARENT,
    BadgesView,
    Rect,
    TileView,
    bubble_button_view,
    clock_view,
    graph_view,
    heading_view,
    tile_view,
    weather_view,
)
from hapanel.engine.theme import ThemeTokens, named_colour
from hapanel.engine.visibility import EvalContext
from test_card_controls import any_card
from test_presenter import _import

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
TOKENS = ThemeTokens()
RECT = Rect(0.0, 0.0, 300.0, 114.0)
REGISTRIES = Registries(
    entities={"update.x": EntityEntry(
        "update.x", device_id="d", original_name="Firmware", platform="p")},
    devices={"d": DeviceEntry("d", area_id="a", name="Plug", name_by_user="Desk plug")},
    areas={"a": AreaEntry("a", floor_id="f", name="Office")},
    floors={"f": FloorEntry("f", name="Upstairs")},
)


def tile(state: str = "ok", attributes: dict[str, Any] | None = None, *, entity: str = "sensor.x",
         changed: float = 0.0, **config: Any) -> TileView:
    node = any_card({"type": "tile", "entity": entity, **config})
    shown = EntityState(entity, state, {"friendly_name": "X", **(attributes or {})},
                        last_changed=changed)
    return tile_view(node, RECT, True, shown, REGISTRIES, TOKENS, now=NOW)


@pytest.mark.parametrize(
    ("content", "text"),
    [
        ("detail", "Importing 3 kW"), (["state", "detail"], "ok \u00b7 Importing 3 kW"),
        (["installed_version", "latest_version"], "1.0 \u00b7 1.1"), ("missing", "ok"),
        ("last_changed", "5 minutes ago"), ("last-changed", "5 minutes ago"), (None, "ok"),
    ],
)
def test_a_tile_shows_its_state_content(content: Any, text: str) -> None:
    config = {} if content is None else {"state_content": content}
    attributes = {"detail": "Importing 3 kW", "installed_version": "1.0", "latest_version": "1.1"}
    view = tile("ok", attributes, changed=NOW.timestamp() - 300, **config)
    assert view.state_text == text


def test_a_tile_can_hide_its_state() -> None:
    assert tile(hide_state=True).state_text == ""


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(-5, "Just now"), (58, "Just now"), (60, "1 minute ago"), (3599, "1 hour ago"),
     (7200, "2 hours ago"), (86400, "1 day ago"), (8 * 86400, "1 week ago"),
     (40 * 86400, "1 month ago"), (800 * 86400, "2 years ago")],
)
def test_an_age_in_words(seconds: float, text: str) -> None:
    assert age_text(seconds) == text


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(58.9, "Just now"), (59, "1 minute ago"), (89, "1 minute ago"), (90, "1 minute ago"),
     (91, "2 minutes ago"), (3510, "58 minutes ago"), (3511, "59 minutes ago"),
     (3540, "1 hour ago"), (3599, "1 hour ago"), (90 * 60, "1 hour ago"),
     (91 * 60, "2 hours ago"), (10326, "3 hours ago"), (77400, "21 hours ago"),
     (79199, "22 hours ago"), (79200, "1 day ago"), (86399, "1 day ago"),
     (86400, "1 day ago"), (172799, "1 day ago"), (172800, "2 days ago")],
)
def test_an_age_rounds_as_the_frontend_does(seconds: float, text: str) -> None:
    assert age_text(seconds) == text


def test_the_clock_tick_ages_only_the_cards_that_show_it() -> None:
    cards = [{"type": "tile", "entity": "sensor.x", "state_content": "last_changed"},
             {"type": "tile", "entity": "sensor.x"}]
    raw = {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": cards}]}]}
    model, digest = _import(raw, Registries(), {})
    store, updates, now = EntityStore(), list[PresenterUpdate](), [NOW]
    store._set(EntityState("sensor.x", "ok", {}, last_changed=NOW.timestamp() - 60))
    presenter = Presenter(
        store, Registries(), TOKENS, 1000.0, updates.append, now=lambda: now[0]
    )
    presenter.on_model(model, digest)
    now[0] += timedelta(minutes=1)
    assert presenter.tick_clock()
    (delta,) = updates[-1].deltas
    assert delta.changes == (("state_text", "2 minutes ago"),)
    assert not presenter.tick_clock()


def test_what_counts_as_showing_an_age() -> None:
    assert shows_age({"sub_button": [{"show_last_changed": True}]})
    assert shows_age({"badges": ({"state_content": ["state", "last_updated"]},)})
    assert not shows_age({"state_content": "detail", "show_last_changed": False})


@pytest.mark.parametrize(
    ("configured", "text"),
    [
        ({"type": "device"}, "Desk plug"), ([{"type": "device"}], "Desk plug"),
        ([{"type": "area"}, {"type": "entity"}], "Office Firmware"),
        ([{"type": "floor"}, {"type": "text", "text": "x"}], "Upstairs x"),
        ([{"type": "nothing"}], "Friendly"), ([], "Friendly"), (["a", 3, None], "a"),
        ("Own", "Own"),
    ],
)
def test_name_items(configured: Any, text: str) -> None:
    state = EntityState("update.x", "on", {"friendly_name": "Friendly"})
    assert entity_name(configured, state, "update.x", REGISTRIES) == text


def test_a_name_item_of_an_entity_without_a_device_falls_back() -> None:
    assert tile(name=[{"type": "device"}]).name == "X"
    assert tile(entity="update.x", name=[{"type": "device"}]).name == "Desk plug"


@pytest.mark.parametrize(
    ("state", "feature", "level"),
    [("50", {}, 0.5), ("150", {}, 1.0), ("-3", {}, 0.0), ("unavailable", {}, 0.0),
     ("nan", {}, 0.0), ("30", {"min": 20, "max": 40}, 0.5), ("5", {"min": 9, "max": 1}, 0.0)],
)
def test_a_bar_gauge_has_a_level(state: str, feature: dict[str, Any], level: float) -> None:
    view = tile(state, features=[{"type": "bar-gauge", **feature}])
    assert view.bar_level == level and view.controls == ()


def test_the_bar_colour_follows_a_battery() -> None:
    bar = [{"type": "bar-gauge"}]
    colours = [tile(s, {"device_class": "battery"}, features=bar).bar_color
               for s in ("90", "50", "10")]
    assert colours == ["#4caf50", "#ff9800", "#f44336"]
    assert tile("50", features=bar).bar_color == TOKENS.primary_color
    assert tile("50", features=bar, color="teal").bar_color == "#009688"
    assert tile("50").bar_level == -1.0


@pytest.mark.parametrize(
    ("config", "height"),
    [({}, 56.0), ({"features": [{"type": "light-brightness"}]}, 114.0),
     ({"features": [{"type": "cover-open-close"}, {"type": "cover-position"}]}, 172.0),
     ({"features": [{"type": "lock-commands"}], "features_position": "inline"}, 56.0),
     ({"vertical": True}, 114.0)],
)
def test_a_tile_in_a_stack_has_room_for_its_features(config: dict[str, Any], height: float) -> None:
    node = any_card({"type": "tile", "entity": "light.x", **config})
    assert content_height(node, 300.0) == height
    stack = any_card({"type": "vertical-stack", "cards": [
        {"type": "tile", "entity": "light.x", **config}]})
    assert content_height(stack, 300.0) == height


@pytest.mark.parametrize("height", [56.0, 114.0])
def test_the_clock_takes_its_size_and_background(height: float) -> None:
    def view(**config: Any) -> Any:
        node = any_card({"type": "clock", **config})
        return clock_view(node, Rect(0, 0, 500, height), True, TOKENS, NOW)

    large = view(clock_size="large", no_background=True)
    assert large.style.background == TRANSPARENT
    assert view().style.background == TOKENS.card_background
    assert (large.time_size + large.date_size) * 1.2 + 2 <= height
    if height > 100:
        assert large.time_size > view(clock_size="medium").time_size > view().time_size


def test_a_sub_button_keeps_its_colour_when_the_light_goes_on() -> None:
    node = any_card({
        "type": "custom:bubble-card", "card_type": "button", "entity": "light.x",
        "sub_button": [{"entity": "binary_sensor.x", "show_state": True}],
    })

    def subs(light: str) -> Any:
        store = EntityStore()
        store._set(EntityState("light.x", light, {}))
        store._set(EntityState("binary_sensor.x", "on", {}))
        return bubble_button_view(
            node, RECT, True, store, Registries(), TOKENS, EvalContext(1000.0)
        ).sub_buttons

    assert subs("on") == subs("off") and subs("on")[0].color == TOKENS.primary_text


def test_a_heading_badge_takes_its_colour_only_while_active() -> None:
    node = any_card({"type": "heading", "heading": "H", "badges": [
        {"type": "entity", "entity": "lock.x", "color": "red"}]})

    def colour(state: str) -> str:
        store = EntityStore()
        store._set(EntityState("lock.x", state, {}))
        (item,) = heading_view(
            node, RECT, True, store, Registries(), TOKENS, EvalContext(1000.0)
        ).items
        return item.icon_color

    assert colour("unlocked") == "#f44336"
    assert colour("unavailable") == TOKENS.state_icon


@pytest.mark.parametrize(
    ("value", "colour"),
    [("red", "#f44336"), ("light_blue", "#03a9f4"), ("#abc", "#aabbcc"), ("state", None),
     ("none", None), ("url(x)", None), (3, None), ("primary", TOKENS.primary_color)],
)
def test_named_colours(value: Any, colour: str | None) -> None:
    assert named_colour(value, TOKENS) == colour


@pytest.mark.parametrize(
    ("raw", "attributes", "text"),
    [("12345.6", {"unit_of_measurement": "lx"}, "12,345.6 lx"),
     ("-1234", {"unit_of_measurement": "lx"}, "-1,234 lx"),
     ("999", {"unit_of_measurement": "W"}, "999 W"), ("2026", {}, "2026"),
     ("1234567", {"state_class": "total"}, "1,234,567"),
     ("1e9", {"unit_of_measurement": "W"}, "1e9 W")],
)
def test_thousands_are_grouped_in_measured_values(
    raw: str, attributes: dict[str, Any], text: str
) -> None:
    assert state_text(EntityState("sensor.x", raw, attributes)) == text


def test_an_attribute_with_a_unit_is_grouped() -> None:
    assert measure_text(1013.2, "hPa") == "1,013.2 hPa"


def test_the_weather_glyph_has_the_colour_of_its_condition() -> None:
    node = any_card({"type": "weather-forecast", "entity": "weather.x", "show_forecast": False})
    store = EntityStore()
    looks = []
    for condition in ("sunny", "rainy", "unavailable"):
        store._set(EntityState("weather.x", condition, {}))
        looks.append(weather_view(node, RECT, True, store, Registries(), TOKENS).style.icon_color)
    assert looks == ["#fdd93c", "#30b3ff", TOKENS.state_icon]


def test_the_name_in_a_state_content_is_the_configured_one() -> None:
    assert tile("5", name="Own", state_content=["name", "state"]).state_text == "Own \u00b7 5"


@pytest.mark.parametrize(
    ("value", "text"),
    [(12345.678, "12,345.68"), (1234567.0, "1,234,567"), (0.1 + 0.2, "0.3"), (100, "100"),
     (-0.001, "0"), (2026, "2,026"), (float("inf"), "ok"), (True, "On")],
)
def test_a_number_in_an_attribute_reads_like_in_the_browser(value: Any, text: str) -> None:
    assert tile("ok", {"a": value}, state_content="a").state_text == text


@pytest.mark.parametrize(
    ("value", "text"),
    [("Solar -0.0 kW", "Solar 0.0 kW"), ("-0", "0"), ("Solar -0.05 kW", "Solar -0.05 kW"),
     ("Solar -3.2 kW", "Solar -3.2 kW"), ("UTC -00:30", "UTC -00:30"), ("unit-0", "unit-0"),
     (-0.0, "0"), (-3.2, "-3.2")],
)
def test_a_zero_in_an_attribute_has_no_minus_sign(value: Any, text: str) -> None:
    view = tile("ok", {"detail": value}, state_content=["state", "detail"])
    assert view.state_text == f"ok \u00b7 {text}"


def test_an_entity_item_leaves_out_the_name_of_its_device() -> None:
    def name(own: str, *kinds: str) -> str:
        registries = Registries(
            entities={"switch.p": EntityEntry(
                "switch.p", device_id="d", original_name=own, platform="p")},
            devices=REGISTRIES.devices,
        )
        return entity_name([{"type": k} for k in kinds], None, "switch.p", registries)

    assert name("Desk plug power", "device", "entity") == "Desk plug Power"
    assert name("desk plug: Power", "entity") == "Power"
    assert name("Desk plug", "device", "entity") == "Desk plug"
    assert name("Desk plug", "entity") == "Desk plug"
    assert name("Power", "device", "entity") == "Desk plug Power"


def test_an_entity_item_without_a_name_of_its_own() -> None:
    items = [{"type": "area"}, {"type": "entity"}]
    entry = EntityEntry("switch.p", device_id="d", platform="p")
    registries = Registries(
        entities={"switch.p": entry}, devices=REGISTRIES.devices, areas=REGISTRIES.areas)
    state = EntityState("switch.p", "on", {"friendly_name": "Friendly"})
    assert entity_name(items, state, "switch.p", registries) == "Office Desk plug"
    both = [{"type": "device"}, {"type": "entity"}]
    assert entity_name(both, state, "switch.p", registries) == "Desk plug"
    other = [{"type": "text", "text": "Rack"}, {"type": "entity"}]
    assert entity_name(other, state, "switch.unknown", registries) == "Rack Friendly"


def test_a_view_badge_shows_its_age_and_grows_older() -> None:
    raw = {"views": [{"type": "sections", "sections": [], "badges": [
        {"type": "entity", "entity": "sensor.x", "state_content": "last_changed"}]}]}
    model, digest = _import(raw, Registries(), {})
    store, updates, now = EntityStore(), list[PresenterUpdate](), [NOW]
    store._set(EntityState("sensor.x", "ok", {}, last_changed=NOW.timestamp() - 600))
    presenter = Presenter(
        store, Registries(), TOKENS, 1000.0, updates.append, now=lambda: now[0]
    )
    presenter.on_model(model, digest)
    (row,) = updates[-1].views
    assert isinstance(row, BadgesView) and row.items[0].state_text == "10 minutes ago"
    now[0] += timedelta(minutes=5)
    assert presenter.tick_clock()


def test_a_graph_series_takes_name_items() -> None:
    node = any_card({"type": "statistics-graph", "entities": [
        {"entity": "update.x", "name": [{"type": "device"}]}], "stat_types": ["mean"]})
    end = NOW.timestamp()
    points = (StatPoint(end - 7200, 1.0), StatPoint(end - 3600, 2.0))
    view = graph_view(node, RECT, True, EntityStore(), TOKENS, {("update.x", "mean"): points},
                      end, None, REGISTRIES)
    assert [s.name for s in view.series] == ["Desk plug"]


def test_an_inline_bar_stands_beside_the_name() -> None:
    features = [{"type": "bar-gauge"}, {"type": "numeric-input"}]
    assert tile("5", features=features, features_position="inline").bar_inline
    assert not tile("5", features=features).bar_inline
