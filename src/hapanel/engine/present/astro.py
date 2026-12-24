"""Sun and moon positions, times and the moon's phase for the horizon card.

Pure functions of an aware datetime and a place; no clock, no Qt. The method is the one SunCalc uses
(low-order series of the sun and the moon, a hour angle for the sun's times, a parabola through
altitudes for the moon's), with the leading terms of Meeus' lunar theory added. Azimuths are
degrees clockwise from north, altitudes degrees above the horizon with refraction. The tests check
it against JPL Horizons and US Naval Observatory values. An event that does not happen is None.
"""

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from math import acos, asin, atan2, cos, radians, sin, sqrt, tan
from typing import Final

_J2000: Final = datetime(2000, 1, 1, 12, tzinfo=UTC)
_DAY: Final = 86400.0
_OBLIQUITY: Final = radians(23.4397)
_SUN_RISE: Final = -0.833  # altitude of the sun's centre at sunrise: refraction and its radius
_CIVIL: Final = -6.0
_MOON_RISE: Final = radians(0.133)  # geocentric altitude at moonrise: parallax, refraction, radius
_SUN_KM: Final = 149_598_000.0
_EARTH_KM: Final = 6378.14
# The upper end of each phase in the share of the cycle, 0 and 1 at new moon.
PHASES: Final = (
    (0.033863, "New moon", "moon-new"),
    (0.216137, "Waxing crescent", "moon-waxing-crescent"),
    (0.283863, "First quarter", "moon-first-quarter"),
    (0.466137, "Waxing gibbous", "moon-waxing-gibbous"),
    (0.533863, "Full moon", "moon-full"),
    (0.716137, "Waning gibbous", "moon-waning-gibbous"),
    (0.783863, "Last quarter", "moon-last-quarter"),
    (0.966137, "Waning crescent", "moon-waning-crescent"),
    (1.0, "New moon", "moon-new"),
)


@dataclass(frozen=True, slots=True)
class Place:
    latitude: float
    longitude: float
    height: float = 0.0  # metres above the horizon's level, not negative


@dataclass(frozen=True, slots=True)
class SunDay:
    noon: datetime
    dawn: datetime | None
    sunrise: datetime | None
    sunset: datetime | None
    dusk: datetime | None


@dataclass(frozen=True, slots=True)
class Moon:
    azimuth: float
    altitude: float
    fraction: float  # the lit share of the disc
    phase: float  # share of the cycle: 0 new, 0.5 full
    zenith_angle: float  # degrees anticlockwise from the zenith to the middle of the lit limb


def place_of(latitude: object, longitude: object, height: object = 0.0) -> Place | None:
    """A place from untrusted numbers, or None; a missing or negative height counts as 0."""
    values = []
    for value in (latitude, longitude, height):
        ok = isinstance(value, int | float) and not isinstance(value, bool)
        try:
            values.append(float(value) if ok and math.isfinite(value) else None)  # type: ignore[arg-type]
        except OverflowError:  # an integer too large for a float
            values.append(None)
    lat, lng, up = values
    if lat is None or lng is None or abs(lat) > 90 or abs(lng) > 180:
        return None
    return Place(lat, lng, min(max(up or 0.0, 0.0), 9000.0))


def _days(at: datetime) -> float:
    return (at - _J2000).total_seconds() / _DAY


def _at(days: float) -> datetime:
    return _J2000 + timedelta(days=days)


def _equatorial(lon: float, lat: float) -> tuple[float, float]:
    """Right ascension and declination of ecliptic coordinates."""
    e = _OBLIQUITY
    return (
        atan2(sin(lon) * cos(e) - tan(lat) * sin(e), cos(lon)),
        asin(sin(lat) * cos(e) + cos(lat) * sin(e) * sin(lon)),
    )


def _sun_mean(d: float) -> tuple[float, float]:
    """The sun's mean anomaly and ecliptic longitude."""
    m = radians(357.5291 + 0.98560028 * d)
    centre = radians(1.9148 * sin(m) + 0.02 * sin(2 * m) + 0.0003 * sin(3 * m))
    # The perihelion moves by 1.72 degrees a century; without it the phase drifts.
    return m, m + centre + radians(102.9372 + 4.7069e-5 * d) + math.pi


def _moon_place(d: float) -> tuple[float, float, float]:
    """The moon's right ascension, declination and distance in km."""
    m = radians(134.963 + 13.064993 * d)
    f = radians(93.272 + 13.229350 * d)
    e2 = 2 * radians(297.850 + 12.190749 * d)
    sun = radians(357.5291 + 0.98560028 * d)
    lon = 218.316 + 13.176396 * d + (
        6.289 * sin(m) + 1.274 * sin(e2 - m) + 0.658 * sin(e2) + 0.214 * sin(2 * m)
        - 0.186 * sin(sun) - 0.114 * sin(2 * f)
    )
    lat = 5.128 * sin(f) + 0.281 * sin(m + f) + 0.278 * sin(m - f) + 0.173 * sin(e2 - f)
    km = 385001 - 20905 * cos(m) - 3699 * cos(e2 - m) - 2956 * cos(e2) - 570 * cos(2 * m)
    ra, dec = _equatorial(radians(lon), radians(lat))
    return ra, dec, km


def _hour_angle(d: float, place: Place, ra: float) -> float:
    return radians(280.4606 + 360.98564737 * d + place.longitude) - ra


def _altitude(hour: float, phi: float, dec: float) -> float:
    value = sin(phi) * sin(dec) + cos(phi) * cos(dec) * cos(hour)
    return asin(max(-1.0, min(1.0, value)))


def _azimuth(hour: float, phi: float, dec: float) -> float:
    south = atan2(sin(hour), cos(hour) * sin(phi) - tan(dec) * cos(phi))
    return math.degrees(south + math.pi) % 360.0


def _refracted(altitude: float) -> float:
    h = max(altitude, 0.0)
    return altitude + 0.0002967 / tan(h + 0.00312536 / (h + 0.08901179))


def sun_position(at: datetime, place: Place) -> tuple[float, float]:
    """The sun's azimuth and altitude."""
    d = _days(at)
    ra, dec = _equatorial(_sun_mean(d)[1], 0.0)
    phi, hour = radians(place.latitude), _hour_angle(d, place, ra)
    return _azimuth(hour, phi, dec), math.degrees(_refracted(_altitude(hour, phi, dec)))


def sun_day(noon: datetime, place: Place) -> SunDay:
    """The sun's times of the solar day around `noon` (12:00 local time of the day wanted)."""
    phi = radians(place.latitude)
    transit = round(_days(noon) + place.longitude / 360) - place.longitude / 360
    dec = 0.0
    for _ in range(2):  # to the moment the sun is due south
        ra, dec = _equatorial(_sun_mean(transit)[1], 0.0)
        transit -= math.remainder(_hour_angle(transit, place, ra), math.tau) / math.tau
    dip = -2.076 * sqrt(place.height) / 60

    def around(degrees: float) -> tuple[datetime | None, datetime | None]:
        wanted = sin(radians(degrees + dip)) - sin(phi) * sin(dec)
        scale = cos(phi) * cos(dec)
        if abs(wanted) >= abs(scale):
            return None, None  # the sun stays above or below this altitude all day
        half = acos(wanted / scale) / math.tau
        return _at(transit - half), _at(transit + half)

    dawn, dusk = around(_CIVIL)
    sunrise, sunset = around(_SUN_RISE)
    return SunDay(_at(transit), dawn, sunrise, sunset, dusk)


def moon_at(at: datetime, place: Place) -> Moon:
    """The moon's place in the sky and how much of it is lit."""
    d = _days(at)
    ra, dec, km = _moon_place(d)
    phi, hour = radians(place.latitude), _hour_angle(d, place, ra)
    centre = _altitude(hour, phi, dec)
    seen = centre - asin(_EARTH_KM / km * cos(centre))  # from the ground, not the earth's centre
    parallactic = atan2(sin(hour), tan(phi) * cos(dec) - sin(dec) * cos(hour))

    sun_ra, sun_dec = _equatorial(_sun_mean(d)[1], 0.0)
    apart = acos(max(-1.0, min(1.0, (
        sin(sun_dec) * sin(dec) + cos(sun_dec) * cos(dec) * cos(sun_ra - ra)
    ))))
    inc = atan2(_SUN_KM * sin(apart), km - _SUN_KM * cos(apart))
    limb = atan2(
        cos(sun_dec) * sin(sun_ra - ra),
        sin(sun_dec) * cos(dec) - cos(sun_dec) * sin(dec) * cos(sun_ra - ra),
    )
    return Moon(
        azimuth=_azimuth(hour, phi, dec),
        altitude=math.degrees(_refracted(seen)),
        fraction=(1 + cos(inc)) / 2,
        phase=0.5 + 0.5 * inc * (-1 if limb < 0 else 1) / math.pi,
        zenith_angle=math.degrees(limb - parallactic),
    )


def phase_of(phase: float) -> tuple[str, str]:
    """The English name and the icon of a share of the moon's cycle."""
    for end, name, icon in PHASES:
        if phase <= end:
            return name, icon
    return PHASES[0][1:]


def moon_times(midnight: datetime, place: Place) -> tuple[datetime | None, datetime | None]:
    """The first moonrise and moonset in the 24 hours from `midnight`; one of them is often
    missing, because the moon rises about 50 minutes later each day."""
    phi, start = radians(place.latitude), _days(midnight)

    def above(hours: float) -> float:
        d = start + hours / 24
        ra, dec, _km = _moon_place(d)
        return _altitude(_hour_angle(d, place, ra), phi, dec) - _MOON_RISE

    rise = down = None
    before = above(0)
    for hour in range(1, 25):
        after = above(hour)
        if (before < 0) != (after < 0):
            low, high = hour - 1.0, float(hour)
            for _ in range(12):  # to a second
                middle = (low + high) / 2
                if (above(middle) < 0) == (before < 0):
                    low = middle
                else:
                    high = middle
            at = midnight + timedelta(hours=low)
            if before < 0:
                rise = rise or at
            else:
                down = down or at
        before = after
    return rise, down
