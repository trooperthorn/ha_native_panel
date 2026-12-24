"""Map tile arithmetic and distances for the map card. Pure functions, no network, no Qt.

A place is shown on one raster tile of the usual web map grid (Web Mercator, 2**zoom tiles each
way). `tile_at` gives the tile of a place and the spot inside it. `best_tile` picks the zoom: the
closest of `ZOOMS` that keeps the spot at least `EDGE` of the tile away from every edge, else the
one with the widest margin. Nothing here is logged: a tile number says where somebody is.
"""

import math
from typing import Final

from hapanel.engine.present.astro import Place

ZOOMS: Final = (16, 15, 14, 13)  # default, open to change: about 0.6 km to 5 km a tile
EDGE: Final = 0.2  # the share of the tile kept free around the spot
MAX_LATITUDE: Final = 85.0511  # the grid ends there
EQUATOR_METRES: Final = 40075016.686
EARTH_RADIUS_METRES: Final = 6371008.8
HOME_METRES: Final = 50.0  # default, open to change: nearer than this is "At home"
MILE_METRES: Final = 1609.344
AT_HOME: Final = "At home"


def tile_at(place: Place, zoom: int) -> tuple[int, int, float, float]:
    """(column, row, x, y): the tile of `place` at `zoom`, and the spot inside it, 0 to 1 from
    its left and top edge."""
    count = 1 << zoom
    latitude = min(max(place.latitude, -MAX_LATITUDE), MAX_LATITUDE)
    x = (place.longitude + 180.0) / 360.0 * count
    y = (1.0 - math.asinh(math.tan(math.radians(latitude))) / math.pi) / 2.0 * count
    column = min(max(int(x), 0), count - 1)
    row = min(max(int(y), 0), count - 1)
    return column, row, min(max(x - column, 0.0), 1.0), min(max(y - row, 0.0), 1.0)


def best_tile(place: Place) -> tuple[int, int, int, float, float]:
    """(zoom, column, row, x, y) of the tile to show `place` on."""
    tiles = [(zoom, *tile_at(place, zoom)) for zoom in ZOOMS]

    def margin(tile: tuple[int, int, int, float, float]) -> float:
        return min(tile[3], 1.0 - tile[3], tile[4], 1.0 - tile[4])

    for tile in tiles:
        if margin(tile) >= EDGE:
            return tile
    return max(tiles, key=margin)


def tile_metres(latitude: float, zoom: int) -> float:
    """The width on the ground of one tile at `latitude`."""
    latitude = min(max(latitude, -MAX_LATITUDE), MAX_LATITUDE)
    return EQUATOR_METRES * math.cos(math.radians(latitude)) / (1 << zoom)


def distance_m(a: Place, b: Place) -> float:
    """Metres between two places along the surface (haversine)."""
    lat_a, lat_b = math.radians(a.latitude), math.radians(b.latitude)
    half_lat = (lat_b - lat_a) / 2.0
    half_lng = math.radians(b.longitude - a.longitude) / 2.0
    h = math.sin(half_lat) ** 2 + math.cos(lat_a) * math.cos(lat_b) * math.sin(half_lng) ** 2
    return 2.0 * EARTH_RADIUS_METRES * math.asin(min(1.0, math.sqrt(h)))


def distance_text(metres: float, miles: bool) -> str:
    """A distance from home in words: "At home", "1.2 km", "25 km", or miles when asked."""
    if metres < HOME_METRES:
        return AT_HOME
    value = max(metres / (MILE_METRES if miles else 1000.0), 0.1)  # never "0.0 mi" away
    unit = "mi" if miles else "km"
    return f"{value:.1f} {unit}" if value < 10 else f"{value:.0f} {unit}"
