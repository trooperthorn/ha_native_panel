"""Icon names, default tables and the codepoint loader (E15)."""

import logging
from pathlib import Path

import pytest

from hapanel.engine import icons
from hapanel.engine.ha.registries import EntityEntry
from hapanel.engine.ha.store import EntityState
from hapanel.engine.icons import (
    DOMAIN_ICONS,
    FALLBACK_DOMAIN_ICONS,
    FALLBACK_ICON,
    MDI_FONT_PATH,
    MDI_NAMES_PATH,
    glyph_for,
    icon_for,
    load_codepoints,
)


def st(entity_id: str, state: str = "on", **attributes: object) -> EntityState:
    return EntityState(entity_id, state, attributes)


def test_precedence_config_registry_attribute_default() -> None:
    state = st("light.k", icon="mdi:from-attr")
    entry = EntityEntry("light.k", icon="mdi:from-registry")
    assert icon_for("mdi:from-config", state, entry) == "mdi:from-config"
    assert icon_for(None, state, entry) == "mdi:from-registry"
    assert icon_for(None, state, EntityEntry("light.k")) == "mdi:from-attr"
    assert icon_for(None, st("light.k"), None) == "mdi:lightbulb"


def test_invalid_sources_fall_through_to_the_next() -> None:
    state = st("light.k", icon="mdi:from-attr")
    entry = EntityEntry("light.k", icon="phu:bulb")
    assert icon_for("hue:lamp", state, entry) == "mdi:from-attr"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "mdi:",
        "mdi:Upper",
        "mdi:a b",
        "mdi:a_b",
        "mdi:" + "a" * 65,
        " mdi:door",
        "mdi:door\n",
        "mdi:door; drop",
        "mdi:../x",
        "phu:bulb",
        "MDI:door",
    ],
)
def test_hostile_icon_strings_rejected(bad: str) -> None:
    assert icons.clean_icon(bad) == ""
    assert icon_for(bad, st("light.k", icon=bad), EntityEntry("light.k", icon=bad)) == (
        "mdi:lightbulb"
    )


def test_non_string_icons_rejected() -> None:
    state = st("light.k", icon=5)
    assert icon_for(None, state, None) == "mdi:lightbulb"


def test_no_entity_and_no_icon_is_empty() -> None:
    assert icon_for(None, None, None) == ""
    assert icon_for(None, None, None, "switch.x") == "mdi:toggle-switch-variant"
    assert icon_for(None, None, EntityEntry("lock.x")) == "mdi:lock-question"


@pytest.mark.parametrize(
    ("entity_id", "state", "attrs", "expected"),
    [
        ("light.k", "on", {}, "mdi:lightbulb"),
        ("light.k", "off", {}, "mdi:lightbulb-off"),
        ("light.k", "unavailable", {}, "mdi:lightbulb"),
        ("binary_sensor.d", "on", {"device_class": "door"}, "mdi:door-open"),
        ("binary_sensor.d", "off", {"device_class": "door"}, "mdi:door-closed"),
        ("binary_sensor.d", "on", {}, "mdi:checkbox-marked-circle"),
        ("binary_sensor.d", "off", {"device_class": "nonsense"}, "mdi:radiobox-blank"),
        ("binary_sensor.d", "on", {"device_class": ["door"]}, "mdi:checkbox-marked-circle"),
        ("lock.f", "locked", {}, "mdi:lock"),
        ("lock.f", "unavailable", {}, "mdi:lock-question"),  # D41
        ("lock.f", "unknown", {}, "mdi:lock-question"),  # D41
        ("lock.f", "unlocked", {}, "mdi:lock-open-variant"),
        ("input_boolean.b", "on", {}, "mdi:check-circle-outline"),
        ("input_boolean.b", "off", {}, "mdi:close-circle-outline"),
        ("person.p", "home", {}, "mdi:account"),
        ("person.p", "not_home", {}, "mdi:account-arrow-right"),
        ("timer.console_override", "active", {}, "mdi:timer-outline"),
        ("siren.s", "on", {}, "mdi:bullhorn"),
        ("valve.v", "closed", {}, "mdi:valve-closed"),
        ("todo.t", "1", {}, "mdi:clipboard-list"),
        ("lock.f", "jammed", {}, "mdi:lock-alert"),
        ("cover.g", "open", {"device_class": "garage"}, "mdi:garage-open"),
        ("cover.g", "closed", {"device_class": "garage"}, "mdi:garage"),
        ("cover.g", "opening", {}, "mdi:arrow-up-box"),
        ("cover.g", "open", {}, "mdi:dock-top"),
        ("sensor.t", "21.5", {"device_class": "temperature"}, "mdi:thermometer"),
        ("sensor.t", "x", {"device_class": "humidity"}, "mdi:water-percent"),
        ("sensor.t", "1", {}, "mdi:eye"),
        ("sensor.w", "3", {"device_class": "water"}, "mdi:water"),
        ("sensor.w", "3", {"device_class": "volume_flow_rate"}, "mdi:pipe-valve"),
        ("sensor.w", "3", {"device_class": "volume_storage"}, "mdi:storage-tank"),
        ("sensor.w", "3", {"device_class": "gas"}, "mdi:meter-gas"),
        ("sensor.w", "3", {"device_class": "carbon_monoxide"}, "mdi:molecule-co"),
        ("sensor.w", "3", {"device_class": "atmospheric_pressure"}, "mdi:thermometer-lines"),
        ("sensor.w", "3", {"device_class": "frequency"}, "mdi:sine-wave"),
        ("sensor.w", "3", {"device_class": "power_factor"}, "mdi:angle-acute"),
        ("sensor.w", "3", {"device_class": "data_rate"}, "mdi:transmission-tower"),
        ("sensor.w", "3", {"device_class": "aqi"}, "mdi:air-filter"),
        ("sensor.w", "3", {"device_class": "pm25"}, "mdi:molecule"),
        ("number.n", "4", {}, "mdi:ray-vertex"),
        ("number.n", "4", {"device_class": "temperature"}, "mdi:thermometer"),
        ("number.n", "4", {"device_class": "humidity"}, "mdi:water-percent"),
        ("number.n", "4", {"device_class": "battery"}, "mdi:battery"),
        ("number.n", "4", {"device_class": "sulfur_dioxide"}, "mdi:molecule"),
        ("number.n", "4", {"device_class": "nonsense"}, "mdi:ray-vertex"),
        ("switch.s", "on", {"device_class": "outlet"}, "mdi:power-plug"),
        ("switch.s", "off", {"device_class": "outlet"}, "mdi:power-plug-off"),
        ("media_player.m", "playing", {"device_class": "tv"}, "mdi:television-play"),
        ("weather.w", "rainy", {}, "mdi:weather-rainy"),
        ("alarm_control_panel.a", "armed_home", {}, "mdi:shield-home"),
        ("scene.x", "2026-01-01", {}, "mdi:palette"),
        ("zzz.unknown", "on", {}, FALLBACK_ICON),
        ("nodot", "on", {}, FALLBACK_ICON),
    ],
)
def test_default_icons(entity_id: str, state: str, attrs: dict[str, object], expected: str) -> None:
    assert icon_for(None, st(entity_id, state, **attrs), None) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0", "mdi:battery-alert"),
        ("-0.01", "mdi:battery-unknown"),
        ("-5", "mdi:battery-unknown"),
        ("9.99", "mdi:battery-alert"),
        ("10", "mdi:battery-10"),
        ("19", "mdi:battery-10"),
        ("20", "mdi:battery-20"),
        ("89.9", "mdi:battery-80"),
        ("90", "mdi:battery-90"),
        ("99", "mdi:battery-90"),
        ("100", "mdi:battery"),
        ("250", "mdi:battery"),
        ("unknown", "mdi:battery-unknown"),
        ("unavailable", "mdi:battery-unknown"),
        ("nan", "mdi:battery-unknown"),
        ("inf", "mdi:battery-unknown"),
        ("1e999", "mdi:battery-unknown"),
    ],
)
def test_battery_range_boundaries(value: str, expected: str) -> None:
    assert icon_for(None, st("sensor.b", value, device_class="battery"), None) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0", "mdi:arrow-down"),
        ("22.4", "mdi:arrow-down"),
        ("22.5", "mdi:arrow-bottom-left"),
        ("180", "mdi:arrow-up"),
        ("270", "mdi:arrow-right"),
        ("337.5", "mdi:arrow-down"),
        ("359", "mdi:arrow-down"),
        ("-1", "mdi:compass-rose"),
        ("unknown", "mdi:compass-rose"),
    ],
)
def test_wind_direction_range(value: str, expected: str) -> None:
    assert icon_for(None, st("sensor.w", value, device_class="wind_direction"), None) == expected


def test_sun() -> None:
    assert icon_for(None, st("sun.sun", "above_horizon"), None) == "mdi:white-balance-sunny"
    assert icon_for(None, st("sun.sun", "below_horizon"), None) == "mdi:weather-night"
    assert icon_for(None, st("sun.sun", "unavailable"), None) == "mdi:weather-night"


def test_input_datetime() -> None:
    both = st("input_datetime.x", "t", has_date=True, has_time=True)
    date = st("input_datetime.x", "t", has_date=True, has_time=False)
    time = st("input_datetime.x", "t", has_date=False, has_time=True)
    assert icon_for(None, both, None) == "mdi:calendar-clock"
    assert icon_for(None, date, None) == "mdi:calendar"
    assert icon_for(None, time, None) == "mdi:clock"


def _all_default_icons() -> set[str]:
    found = {FALLBACK_ICON, "mdi:weather-night", "mdi:calendar", "mdi:clock"}
    found.update(FALLBACK_DOMAIN_ICONS.values())
    for by_class in DOMAIN_ICONS.values():
        for row in by_class.values():
            found.add(row.default)
            found.update(row.state.values())
            found.update(name for _, name in row.range)
    return found


def test_every_default_icon_is_well_formed() -> None:
    for name in _all_default_icons():
        assert icons.ICON_PATTERN.fullmatch(name), name


def test_every_domain_has_a_default_row() -> None:
    for domain, by_class in DOMAIN_ICONS.items():
        assert "_" in by_class or domain == "sensor", domain


def test_real_vendored_file(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=icons.log.name):
        table = load_codepoints()
    assert caplog.records == []
    assert len(table) == 7447
    assert table["abacus"] == 0xF16E0
    missing = sorted(n for n in _all_default_icons() if glyph_for(n, table) == "")
    assert missing == []


def test_vendored_paths_exist() -> None:
    assert MDI_NAMES_PATH.is_file()
    assert MDI_FONT_PATH.is_file()
    assert icons.MDI_LICENSE_PATH.is_file()
    assert icons.MDI_FONT_FAMILY == "Material Design Icons"


def _scss(tmp_path: Path, *lines: str) -> Path:
    path = tmp_path / "v.scss"
    path.write_text("\n".join(["$mdi-icons: (", *lines, ");", ""]), encoding="ascii")
    return path


def test_loader_valid(tmp_path: Path) -> None:
    path = _scss(tmp_path, '  "abacus": F16E0,', '  "ab-testing": F01C9,', '  "last": F0001')
    assert dict(load_codepoints(path)) == {
        "abacus": 0xF16E0,
        "ab-testing": 0xF01C9,
        "last": 0xF0001,
    }


def test_loader_absent_logs_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger=icons.log.name):
        assert load_codepoints(tmp_path / "missing.scss") == {}
    assert len(caplog.records) == 1
    assert "missing" not in caplog.text


@pytest.mark.parametrize(
    "line",
    [
        '  "bad name": F16E0,',
        '  "Upper": F16E0,',
        '  "double--dash": F16E0,',
        '  "-lead": F16E0,',
        '  "abacus" F16E0,',
        '  "abacus": f16e0,',
        '  "abacus": XYZ12,',
        '  "abacus": F1,',
        '  "abacus": F16E0 ; evil',
        '    "abacus": F16E0,',
        '  "abacus": D800,',
        '  "abacus": DFFF,',
        '  "abacus": 110000,',
        '  "abacus": FFFFFF,',
        '  "' + "a" * 65 + '": F16E0,',
        "garbage",
        "",
    ],
)
def test_loader_rejects_bad_line(
    tmp_path: Path, line: str, caplog: pytest.LogCaptureFixture
) -> None:
    path = _scss(tmp_path, line)
    with caplog.at_level(logging.WARNING, logger=icons.log.name):
        assert load_codepoints(path) == {}
    assert len(caplog.records) == 1
    assert "abacus" not in caplog.text


def test_loader_keeps_good_lines_around_bad(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = _scss(tmp_path, '  "a": F0001,', '  "b": D800,', "  oops", '  "c": F0003,')
    with caplog.at_level(logging.WARNING, logger=icons.log.name):
        assert dict(load_codepoints(path)) == {"a": 0xF0001, "c": 0xF0003}
    assert len(caplog.records) == 1
    assert "2 unusable" in caplog.text
    assert "oops" not in caplog.text


def test_loader_ignores_lines_outside_the_map(tmp_path: Path) -> None:
    path = tmp_path / "v.scss"
    path.write_text('  "early": F0001,\n$mdi-icons: (\n  "in": F0002,\n);\n  "late": F0003,\n')
    assert dict(load_codepoints(path)) == {"in": 0xF0002}


def test_loader_binary_and_oversized_files(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    binary = tmp_path / "b.scss"
    binary.write_bytes(b"\xff\xfe\x00")
    with caplog.at_level(logging.WARNING, logger=icons.log.name):
        assert load_codepoints(binary) == {}
    assert "UnicodeDecodeError" in caplog.text
    caplog.clear()
    big = tmp_path / "big.scss"
    big.write_text("x" * (icons._MAX_FILE_BYTES + 1))
    with caplog.at_level(logging.WARNING, logger=icons.log.name):
        assert load_codepoints(big) == {}
    assert "ValueError" in caplog.text


def test_glyph_for() -> None:
    table = {"abacus": 0xF16E0, "dot": 0x41}
    assert glyph_for("mdi:abacus", table) == chr(0xF16E0)
    assert len(glyph_for("mdi:abacus", table)) == 1
    assert glyph_for("mdi:dot", table) == "A"
    assert glyph_for("mdi:nope", table) == ""
    assert glyph_for("abacus", table) == ""
    assert glyph_for("phu:abacus", table) == ""
    assert glyph_for("mdi:Abacus", table) == ""
    assert glyph_for("", table) == ""
