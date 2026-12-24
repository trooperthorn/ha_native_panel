"""Map tile arithmetic and distances (engine/present/geo.py). Invented coordinates only."""

import math

import pytest

from hapanel.engine.present.astro import Place
from hapanel.engine.present.geo import (
    EDGE,
    ZOOMS,
    best_tile,
    distance_m,
    distance_text,
    tile_at,
    tile_metres,
)


def _place(zoom: int, x: float, y: float) -> Place:
    """The place at tile coordinates (x, y) of a zoom level."""
    n = 2**zoom
    latitude = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    return Place(latitude, x / n * 360 - 180)


def test_a_tile_and_the_spot_inside_it() -> None:
    assert tile_at(Place(0.0, 0.0), 0) == (0, 0, 0.5, 0.5)
    assert tile_at(Place(0.0, 90.0), 2) == (3, 2, 0.0, 0.0)
    x, y, fx, fy = tile_at(_place(16, 1000.25, 2000.75), 16)
    assert (x, y) == (1000, 2000)
    assert fx == pytest.approx(0.25, abs=1e-6) and fy == pytest.approx(0.75, abs=1e-6)


@pytest.mark.parametrize(
    ("place", "column", "row"),
    [(Place(90.0, 0.0), 4, 0), (Place(-90.0, 0.0), 4, 7), (Place(0.0, 180.0), 7, 4),
     (Place(0.0, -180.0), 0, 4)],
)
def test_the_poles_and_the_date_line_stay_inside_the_grid(
    place: Place, column: int, row: int
) -> None:
    x, y, fx, fy = tile_at(place, 3)
    assert (x, y) == (column, row)
    assert 0.0 <= fx <= 1.0 and 0.0 <= fy <= 1.0


def test_the_closest_zoom_that_keeps_the_spot_off_the_edge_is_taken() -> None:
    assert ZOOMS == (16, 15, 14, 13) and EDGE == 0.2
    assert best_tile(_place(16, 1000.5, 2000.5))[:3] == (16, 1000, 2000)
    zoom, x, y, fx, fy = best_tile(_place(16, 1001.1, 2000.5))  # 0.1 from the edge at 16
    assert (zoom, x, y) == (15, 500, 1000)
    assert fx == pytest.approx(0.55, abs=1e-6) and fy == pytest.approx(0.25, abs=1e-6)


def test_a_spot_near_an_edge_at_every_zoom_takes_the_widest_margin() -> None:
    zoom, _x, _y, fx, _fy = best_tile(_place(16, 1024.08, 2000.5))
    assert zoom == 16 and fx == pytest.approx(0.08, abs=1e-6)


def test_the_width_of_a_tile_in_metres() -> None:
    assert tile_metres(0.0, 0) == pytest.approx(40075016.686)
    assert tile_metres(60.0, 1) == pytest.approx(40075016.686 / 4)
    assert tile_metres(90.0, 16) >= 0.0


def test_the_distance_between_two_places() -> None:
    assert distance_m(Place(10.0, 20.0), Place(10.0, 20.0)) == 0.0
    assert distance_m(Place(0.0, 0.0), Place(0.0, 1.0)) == pytest.approx(111195, rel=1e-3)
    assert distance_m(Place(0.0, 179.5), Place(0.0, -179.5)) == pytest.approx(111195, rel=1e-3)


@pytest.mark.parametrize(
    ("metres", "miles", "text"),
    [(0.0, False, "At home"), (49.0, True, "At home"), (80.0, False, "0.1 km"),
     (1234.0, False, "1.2 km"), (25400.0, False, "25 km"), (1609.344, True, "1.0 mi"),
     (50.0, True, "0.1 mi"), (50.0, False, "0.1 km"),
     (160934.4, True, "100 mi")],
)
def test_the_distance_text_follows_the_unit(metres: float, miles: bool, text: str) -> None:
    assert distance_text(metres, miles) == text
