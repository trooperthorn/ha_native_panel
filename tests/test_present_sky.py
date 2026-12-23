"""Sun and moon astronomy (`present.astro`) and the full horizon card (`present.sky`).

The reference values are JPL Horizons (positions) and US Naval Observatory (times) for two public
cities, 2026-12-21, as collected in SunCalc's test fixtures.
"""

import math
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from hapanel.engine.ha.registries import Registries
from hapanel.engine.ha.store import EntityStore
from hapanel.engine.layout import content_height
from hapanel.engine.present.astro import (
    PHASES,
    Place,
    moon_at,
    moon_times,
    phase_of,
    place_of,
    sun_day,
    sun_position,
)
from hapanel.engine.present.charts import ChartBox
from hapanel.engine.present.presenter import Presenter, PresenterUpdate
from hapanel.engine.present.sky import (
    DAY_PAST,
    NIGHT_PAST,
    STEP_SECONDS,
    UNITS_HIGH,
    UNITS_WIDE,
    Sky,
    sky,
    sky_height,
)
from hapanel.engine.present.views import HORIZON_NOTE_UNAVAILABLE, HorizonView
from hapanel.engine.theme import ThemeTokens
from test_presenter import _import

ISTANBUL = Place(41.01384, 28.94966)
MELBOURNE = Place(-37.814, 144.96332)
TROMSO = Place(69.6489, 18.95508)
DAY = date(2026, 12, 21)
ALL = dict.fromkeys(
    ("sunrise", "sunset", "dawn", "noon", "dusk", "azimuth", "elevation", "moonrise", "moonset",
     "moon_phase"), True,
)
BOX = ChartBox(8.0, 8.0, 358.0, 400.0)


def _utc(text: str, day: date = DAY) -> datetime:
    hour, minute = text.split(":")
    return datetime(day.year, day.month, day.day, int(hour), int(minute), tzinfo=UTC)


# --- astronomy ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("place", "hour", "sun", "moon"),
    [
        (ISTANBUL, 6, (126.739, 4.732), (342.574, -24.644)),
        (ISTANBUL, 12, (208.672, 20.038), (58.976, 0.491)),
        (ISTANBUL, 18, (269.676, -36.290), (121.543, 63.363)),
        (MELBOURNE, 0, (73.951, 57.283), (143.368, -70.265)),
        (MELBOURNE, 12, (213.793, -20.034), (354.529, 27.531)),
    ],
)
def test_positions_match_jpl_horizons(
    place: Place, hour: int, sun: tuple[float, float], moon: tuple[float, float]
) -> None:
    at = datetime(2026, 12, 21, hour, tzinfo=UTC)
    seen = moon_at(at, place)
    assert sun_position(at, place) == pytest.approx(sun, abs=0.3)
    assert (seen.azimuth, seen.altitude) == pytest.approx(moon, abs=0.5)


@pytest.mark.parametrize(
    ("place", "sun", "moon"),
    [
        (ISTANBUL, ("04:54", "05:26", "10:02", "14:39", "15:10"), ("11:55", "02:22")),
        (MELBOURNE, ("18:23", "18:55", "02:18", "09:42", "10:13"), ("06:43", "16:27")),
    ],
)
def test_times_match_the_naval_observatory(
    place: Place, sun: tuple[str, ...], moon: tuple[str, str]
) -> None:
    midnight = datetime(2026, 12, 21, tzinfo=UTC)
    days = [sun_day(midnight + timedelta(hours=12 + 24 * k), place) for k in (-1, 0, 1)]
    for name, text in zip(("dawn", "sunrise", "noon", "sunset", "dusk"), sun, strict=True):
        off = min(abs(getattr(d, name) - _utc(text)) for d in days)
        assert off <= timedelta(minutes=2), name
    for got, text in zip(moon_times(midnight, place), moon, strict=True):
        assert got is not None and abs(got - _utc(text)) <= timedelta(minutes=2)


def test_the_moons_lit_share_and_phase() -> None:
    at = datetime(2026, 12, 21, 12, tzinfo=UTC)
    assert moon_at(at, ISTANBUL).fraction == pytest.approx(0.90298, abs=0.003)
    assert phase_of(moon_at(at, ISTANBUL).phase)[0] == "Waxing gibbous"
    # New moon of 2026-01-18 and full moon of 2026-01-03.
    assert phase_of(moon_at(datetime(2026, 1, 18, 20, tzinfo=UTC), ISTANBUL).phase)[1] == "moon-new"
    full = moon_at(datetime(2026, 1, 3, 10, tzinfo=UTC), ISTANBUL)
    assert phase_of(full.phase)[1] == "moon-full" and full.fraction > 0.99


def test_every_phase_has_a_glyph_in_the_icon_font() -> None:
    from hapanel.engine.icons import glyph_for
    from test_icons import load_codepoints

    table = load_codepoints()
    assert all(glyph_for(f"mdi:{icon}", table) for _end, _name, icon in PHASES)


def test_a_polar_night_and_day_have_no_sunrise_and_still_draw() -> None:
    for month, up in ((12, False), (6, True)):
        noon = datetime(2026, month, 21, 11, tzinfo=UTC)
        day = sun_day(noon, TROMSO)
        assert day.sunrise is None and day.sunset is None
        assert (sun_position(day.noon, TROMSO)[1] > 0) is up
        drawn = sky(noon, TROMSO, UTC, BOX, ALL)
        assert [c.value for c in drawn.cells[:2]] == ["-", "-"]
        fills = {s.fill for s in drawn.shapes if s.fill}
        assert fills == ({DAY_PAST} if up else {NIGHT_PAST})


@pytest.mark.parametrize("bad", [(None, 1), (91, 0), (0, 181), (math.nan, 0), ("1", 2), (True, 1)])
def test_a_bad_location_is_no_place(bad: tuple[Any, Any]) -> None:
    assert place_of(*bad) is None


def test_a_height_below_the_sea_or_missing_counts_as_none() -> None:
    assert place_of(1, 2, -4) == place_of(1, 2, None) == Place(1.0, 2.0, 0.0)


# --- the drawing ----------------------------------------------------------------------------------


def _sky(hour: float, fields: object = None, **kw: Any) -> Sky:
    at = datetime(2026, 12, 21, tzinfo=UTC) + timedelta(hours=hour)
    return sky(at, ISTANBUL, UTC, BOX, ALL if fields is None else fields, **kw)


def test_what_is_past_is_filled_and_the_sun_moves_right() -> None:
    fills = {h: [s.fill for s in _sky(h).shapes if s.fill] for h in (3.0, 10.0, 18.0)}
    assert fills == {
        3.0: [NIGHT_PAST], 10.0: [NIGHT_PAST, DAY_PAST], 18.0: [NIGHT_PAST, DAY_PAST, NIGHT_PAST],
    }
    xs = [_sky(h).discs[0].x for h in (0.0, 5.0, 10.0, 15.0, 20.0)]
    assert xs == sorted(xs)
    assert _sky(10.03).discs[0].x == pytest.approx(BOX.x + BOX.width / 2, abs=1)  # solar noon


def test_the_sun_is_on_the_horizon_line_at_sunrise_and_sunset() -> None:
    line = BOX.y + 48.0 + 84.0 * BOX.width / UNITS_WIDE
    for hour in (5 + 26 / 60, 14 + 39 / 60):
        assert _sky(hour).discs[0].y == pytest.approx(line, abs=1.5)


def test_everything_stays_inside_the_card() -> None:
    height = sky_height(ALL, BOX.width)
    for hour in range(0, 24 * 30, 5):
        drawn = _sky(hour)
        for shape in (*drawn.shapes, *drawn.lit):
            points = shape.points.points
            assert all(BOX.x <= x <= BOX.x + BOX.width for x in points[0::2])
            assert all(BOX.y <= y <= BOX.y + height for y in points[1::2])
        for cell in drawn.cells:
            assert BOX.x <= cell.x and cell.x + cell.width <= BOX.x + BOX.width + 0.1
            assert cell.y + cell.height <= BOX.y + height + 0.1


def test_the_texts() -> None:
    cells = {(c.label or c.icon): (c.value, c.second) for c in _sky(12.0).cells}
    assert cells["Sunrise"][0] == "5:26 AM" and cells["Sunset"][0] == "2:39 PM"
    assert cells["Moonrise"][0] in ("11:54 AM", "11:55 AM", "11:56 AM")
    assert cells["mdi:moon-waxing-gibbous"] == ("Waxing gibbous", "")
    assert cells["Azimuth"][0].startswith("Sun 208.") and cells["Azimuth"][1].startswith("Moon 5")
    assert len(cells) == 10


def test_the_fields_option_picks_the_rows() -> None:
    assert [c.label for c in _sky(12.0, {}).cells] == ["Sunrise", "Sunset", "Dawn", "Noon", "Dusk"]
    assert _sky(12.0, False).cells == ()
    one = _sky(12.0, {"sunrise": False, "sunset": False, "dawn": False, "noon": False,
                      "dusk": False, "sun_elevation": True}).cells
    assert [(c.label, c.second) for c in one] == [("Elevation", "")]
    graph = 358.0 * UNITS_HIGH / UNITS_WIDE
    assert sky_height(False, 358.0) == pytest.approx(graph)
    assert sky_height(ALL, 358.0) == pytest.approx(graph + 48 + 48 + 66 + 48)


def test_without_the_moon_only_the_sun_is_drawn() -> None:
    assert len(_sky(12.0).discs) == 2 and len(_sky(12.0).lit) == 1
    drawn = _sky(12.0, show_moon=False)
    assert len(drawn.discs) == 1 and drawn.lit == ()


# --- the card -------------------------------------------------------------------------------------


class Rig:
    def __init__(self, place: Place | None = ISTANBUL, **fields: Any) -> None:
        self.now = datetime(2026, 12, 21, 10, 0, tzinfo=UTC)
        self.updates: list[PresenterUpdate] = []
        self.presenter = Presenter(
            EntityStore(), Registries(), ThemeTokens(), 390.0, self.updates.append,
            now=lambda: self.now, time_zone="UTC", place=place,
            codepoints={"moon-waxing-gibbous": 0xF0F68},
        )
        card = {"type": "custom:horizon-card", "fields": ALL, **fields}
        model, digest = _import(
            {"views": [{"type": "sections", "sections": [{"type": "grid", "cards": [card]}]}]},
            Registries(), {},
        )
        self.card = model.views[0].sections[0].cards[0]
        self.presenter.on_model(model, digest)

    def view(self) -> HorizonView:
        snapshot = self.presenter.snapshot()
        assert snapshot is not None
        (view,) = snapshot.views
        assert isinstance(view, HorizonView)
        return view


def test_the_card_draws_the_sky_with_a_location_and_the_simple_arc_without() -> None:
    rig = Rig(title="Sun")
    view = rig.view()
    assert view.note == "" and len(view.sky_cells) == 10 and view.day == ()
    assert [c.icon for c in view.sky_cells if c.icon] == [chr(0xF0F68)]
    assert view.rect.height == pytest.approx(content_height(rig.card, view.rect.width), abs=0.01)
    last = view.sky_cells[-1]
    assert last.y + last.height <= view.rect.height
    assert Rig(None).view().note == HORIZON_NOTE_UNAVAILABLE


def test_a_clock_tick_changes_the_card_every_five_minutes_only() -> None:
    rig = Rig()
    rig.now += timedelta(seconds=STEP_SECONDS - 60)
    assert rig.presenter.tick_clock() is False
    rig.now += timedelta(seconds=60)
    assert rig.presenter.tick_clock() is True


def test_a_location_that_arrives_later_redraws_the_card() -> None:
    rig = Rig(None)
    rig.presenter.set_place(ISTANBUL)
    assert rig.view().sky_shapes and rig.view().note == ""


def test_moon_false_and_the_elevation_option() -> None:
    assert len(Rig(moon=False).view().sky_discs) == 1
    high = Rig(elevation=2000).view().sky_cells[0].value
    assert high < Rig().view().sky_cells[0].value  # from a height the sun rises earlier
