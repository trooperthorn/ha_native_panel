"""Theme tokens, the colour allowlist, the card-mod rule and the themes fetch (E14, M3.2)."""
# ruff: noqa: F811  (the fixtures are imported from test_startup and used by argument name)

import dataclasses
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from fakeha import FakeHA
from hapanel.engine.config import Config
from hapanel.engine.ha.startup import DEBOUNCE_SECONDS, StartupSequence
from hapanel.engine.ha.store import EntityState
from hapanel.engine.theme import (
    MAX_VAR_DEPTH,
    CardStyle,
    ThemeTokens,
    card_style,
    flat_cards,
    load_fake_tokens,
    parse_colour,
    select_theme,
)
from test_startup import CAMERA, Rig, fake, make_rig, types  # noqa: F401
from test_startup_events import Sleeper, event

DEFAULT = "#123456"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("#fff", "#ffffff"),
        ("#FFF", "#ffffff"),
        ("#abc", "#aabbcc"),
        ("#1a80e6", "#1a80e6"),
        ("#1A80E6", "#1a80e6"),
        ("#1a80e6ff", "#1a80e6"),
        ("#1a80e680", "#801a80e6"),
        ("#0008", "#88000000"),
        ("rgb(26, 128, 230)", "#1a80e6"),
        ("rgb(26 128 230)", "#1a80e6"),
        ("rgb(100%, 0%, 0%)", "#ff0000"),
        ("rgb(300, 0, 0)", "#ff0000"),
        ("rgba(0, 0, 0, 0.9)", "#e6000000"),
        ("rgba(0,0,0,.9)", "#e6000000"),
        ("rgb(0 0 0 / 50%)", "#80000000"),
        ("RGBA(255, 255, 255, 1)", "#ffffff"),
        ("hsl(210 80% 50%)", "#1a80e6"),
        ("hsl(210, 80%, 50%)", "#1a80e6"),
        ("hsl(0 0% 10%)", "#1a1a1a"),
        ("hsl(0 100% 10%)", "#330000"),
        ("hsl(120deg 100% 50%)", "#00ff00"),
        ("hsl(480 100% 50%)", "#00ff00"),
        ("hsla(0, 0%, 100%, 0.5)", "#80ffffff"),
        ("  #fff  ", "#ffffff"),
        # Not on the allowlist, malformed or hostile: the default.
        ("", DEFAULT),
        ("red", DEFAULT),
        ("transparent", DEFAULT),
        ("#ff", DEFAULT),
        ("#fffff", DEFAULT),
        ("#fffffffff", DEFAULT),
        ("#gggggg", DEFAULT),
        ("rgb(1, 2)", DEFAULT),
        ("rgb(1, 2, 3, 4, 5)", DEFAULT),
        ("rgb(-1, 0, 0)", DEFAULT),
        ("rgb(1e3, 0, 0)", DEFAULT),
        ("rgb(1, 2, 3", DEFAULT),
        ("hsl(0 0 10%)", DEFAULT),
        ("hsl(0 0% 10)", DEFAULT),
        ("rgb(0, 0, 0, 2px)", DEFAULT),
        ("url(http://example.invalid/x.png)", DEFAULT),
        ("url(#fff)", DEFAULT),
        ("expression(alert(1))", DEFAULT),
        ("calc(1px + 2px)", DEFAULT),
        ("color-mix(in srgb, red, blue)", DEFAULT),
        ("rgb(0,0,0); background: url(x)", DEFAULT),
        ("#fff; color: red", DEFAULT),
        ("#fff !important", DEFAULT),
        ("javascript:alert(1)", DEFAULT),
        ("rgb(0, 0, 0)\n", "#000000"),
        ("#ff\u0661\u0661ff", DEFAULT),
        ("#" + "f" * 5000, DEFAULT),
        ("rgb(" + "1," * 5000 + ")", DEFAULT),
        ("var(--x)" + " " * 5000, DEFAULT),
        ("\x00#fff", DEFAULT),
        (None, DEFAULT),
        (255, DEFAULT),
        (1.5, DEFAULT),
        (True, DEFAULT),
        (["#fff"], DEFAULT),
        ({"a": "#fff"}, DEFAULT),
        (b"#fff", DEFAULT),
    ],
)
def test_parse_colour_table(value: object, expected: str) -> None:
    assert parse_colour(value, DEFAULT) == expected


def test_var_resolves_against_the_theme() -> None:
    variables = {"a": "#fff", "b": "var(--a)", "c": "var(--b)", "spaced": "hsl(0 0% 0%)"}
    assert parse_colour("var(--a)", DEFAULT, variables) == "#ffffff"
    assert parse_colour("var(--c)", DEFAULT, variables) == "#ffffff"
    assert parse_colour("var( --spaced )", DEFAULT, variables) == "#000000"
    assert parse_colour("var(--missing)", DEFAULT, variables) == DEFAULT
    assert parse_colour("var(--a)", DEFAULT) == DEFAULT  # no theme to resolve against


@pytest.mark.parametrize(
    "value",
    [
        "var(--a, #fff)",  # fallbacks are not accepted
        "var(a)",
        "var(--)",
        "var(--A)",
        "var(--a) var(--a)",
        "var(--a",
        "var(--" + "a" * 49 + ")",
        "var(--a);x",
    ],
)
def test_malformed_var_gives_the_default(value: str) -> None:
    assert parse_colour(value, DEFAULT, {"a": "#fff"}) == DEFAULT


def test_var_cycles_and_chains_past_the_depth_limit_give_the_default() -> None:
    cycle = {"a": "var(--b)", "b": "var(--a)", "self": "var(--self)"}
    assert parse_colour("var(--a)", DEFAULT, cycle) == DEFAULT
    assert parse_colour("var(--self)", DEFAULT, cycle) == DEFAULT
    chain = {f"v{i}": f"var(--v{i + 1})" for i in range(MAX_VAR_DEPTH + 2)}
    chain[f"v{MAX_VAR_DEPTH + 2}"] = "#fff"
    assert parse_colour("var(--v0)", DEFAULT, chain) == DEFAULT
    short = {f"v{i}": f"var(--v{i + 1})" for i in range(MAX_VAR_DEPTH - 1)}
    short[f"v{MAX_VAR_DEPTH - 1}"] = "#fff"
    assert parse_colour("var(--v0)", DEFAULT, short) == "#ffffff"


def test_var_value_that_is_not_a_colour_gives_the_default() -> None:
    hostile = {"a": "url(http://example.invalid)", "b": 5, "c": None, "d": "var(--a)"}
    for name in "abcd":
        assert parse_colour(f"var(--{name})", DEFAULT, hostile) == DEFAULT


def test_defaults_are_the_parsed_inventory_values() -> None:
    parsed = ThemeTokens.from_theme(
        {
            "primary-color": "hsl(210 80% 50%)", "accent-color": "hsl(210 80% 50%)",
            "primary-text-color": "#FFFFFF", "secondary-text-color": "hsl(0 0% 75%)",
            "disabled-text-color": "#727272", "divider-color": "#333333",
            "primary-background-color": "#000000", "card-background-color": "hsl(0 0% 10%)",
            "card-on": "hsl(0 0% 14%)", "card-off": "hsl(0 0% 7%)",
            "card-unavailable": "hsl(0 100% 10%)", "state-icon-color": "#666666",
            "state-icon-unavailable-color": "#424242", "state-inactive-color": "hsl(0 0% 20%)",
            "ha-dialog-surface-background": "hsl(0 0% 10%)",
            "mdc-dialog-scrim-color": "rgba(0, 0, 0, 0.9)",
        }
    )
    assert parsed == ThemeTokens()
    assert parsed.unknown_keys == ()


SYNTHETIC: dict[str, Any] = {
    "primary-color": "#112233",
    "card-on": "rgb(10, 20, 30)",
    "card-off": "var(--base)",
    "base": "#010203",
    "card-unavailable": "url(http://example.invalid/x)",
    "primary-text-color": 12,
    "ha-card-border-radius": "12px",
    "ha-section-grid-column-gap": "40px",
    "card-mod-card": "ha-card { color: red; }",
    "mystery-variable": "secret-looking value",
    "also.odd_key": "#fff",
    "bad key; drop": "x",
    "modes": {
        "dark": {"primary-text-color": "#eeeeee", "dark-only-extra": "#fff"},
        "light": {"primary-text-color": "#101010", "light-extra": "#000"},
    },
}


def test_tokens_from_a_synthetic_theme() -> None:
    tokens = ThemeTokens.from_theme(SYNTHETIC)
    assert tokens.primary_color == "#112233"
    assert tokens.card_on == "#0a141e"
    assert tokens.card_off == "#010203"  # var() resolved against the theme
    assert tokens.card_unavailable == ThemeTokens().card_unavailable  # url() refused
    assert tokens.primary_text == "#eeeeee"  # the dark mode overlays the top level
    assert tokens.gap == 2.0 and tokens.corner_radius == 0.0  # fixed, not read from the theme
    assert tokens.unknown_keys == (
        "also.odd_key", "base", "modes.dark.dark-only-extra", "mystery-variable",
    )
    assert tokens.unknown_count == 5  # the four named keys and "bad key; drop"
    assert "secret-looking value" not in repr(tokens)
    assert "bad key" not in repr(tokens)
    with pytest.raises(dataclasses.FrozenInstanceError):
        tokens.card_on = "#000000"  # type: ignore[misc]


def test_unknown_key_list_is_capped_and_names_no_value() -> None:
    many = {f"v{i:04d}": "#fff" for i in range(500)}
    tokens = ThemeTokens.from_theme(many)
    assert len(tokens.unknown_keys) == 64
    assert tokens.unknown_count == 500
    assert all(key.startswith("v") for key in tokens.unknown_keys)


@pytest.mark.parametrize("bad", [None, "optimized", 5, [], ["a"], b"x"])
def test_a_theme_that_is_not_a_mapping_gives_the_defaults(bad: object) -> None:
    assert ThemeTokens.from_theme(bad) == ThemeTokens()


def test_modes_that_are_not_mappings_are_ignored() -> None:
    assert ThemeTokens.from_theme({"modes": "dark"}) == ThemeTokens()
    assert ThemeTokens.from_theme({"modes": {"dark": ["x"]}}) == ThemeTokens()


def test_select_theme_picks_the_dark_default_theme() -> None:
    payload = {
        "themes": {"light-one": {"primary-color": "#111111"}, "dark-one": {"card-on": "#222222"}},
        "default_theme": "light-one",
        "default_dark_theme": "dark-one",
    }
    assert select_theme(payload) == {"card-on": "#222222"}
    del payload["default_dark_theme"]
    assert select_theme(payload) == {"primary-color": "#111111"}


@pytest.mark.parametrize(
    "payload",
    [
        None, [], "x", {}, {"themes": None}, {"themes": {}},
        {"themes": {"a": {}}, "default_theme": "missing"},
        {"themes": {"a": "text"}, "default_theme": "a"},
        {"themes": {"a": {"x": "y"}}, "default_theme": None},
        {"themes": {"a": {"x": "y"}}, "default_theme": ["a"]},
    ],
)
def test_select_theme_gives_nothing_for_a_missing_or_wrong_shape(payload: object) -> None:
    assert select_theme(payload) == {}


TOKENS = ThemeTokens.from_theme(
    {
        "primary-color": "#0000ff",
        "disabled-text-color": "#808080",
        "state-icon-color": "#707070",
        "card-on": "#111111",
        "card-off": "#222222",
        "card-unavailable": "#330000",
        "error-color": "#ff0000",
        "primary-text-color": "#fefefe",
        "secondary-text-color": "#bcbcbc",
    }
)


def state(value: str) -> EntityState:
    return EntityState("light.kitchen", value)


# Off draws on the card colour (here the default); only a room keeps card-off.
OFF = CardStyle(
    "#1a1a1a", "#808080", "#707070", dimmed=True, interactive=True,
    name_text="#808080", state_text="#808080",
)  # fmt: skip
ON = CardStyle(
    "#111111", "#0000ff", "#0000ff", dimmed=False, interactive=True,
    name_text="#fefefe", state_text="#bcbcbc",
)  # fmt: skip
OTHER = CardStyle(
    "#111111", "#0000ff", "#707070", dimmed=False, interactive=True,
    name_text="#fefefe", state_text="#bcbcbc",
)  # fmt: skip
# D40: unavailable draws disabled text and the state icon colour, never the error red.
UNAVAILABLE = CardStyle(
    "#330000", "#808080", "#707070", dimmed=True, interactive=False,
    name_text="#808080", state_text="#808080",
)  # fmt: skip


@pytest.mark.parametrize(
    ("entity_state", "expected"),
    [
        (state("off"), OFF),
        (state("on"), ON),
        (state("unavailable"), UNAVAILABLE),
        (state("unknown"), OTHER),
        (state("21.5"), OTHER),
        (state("playing"), OTHER),
        (state("open"), OTHER),
        ("off", OFF),
        (None, OTHER),
        # The rule compares exact lower-case states, as the card-mod template does.
        (state("Off"), OTHER),
        (state("ON"), OTHER),
        (state(""), OTHER),
    ],
)
def test_card_style_goldens(entity_state: Any, expected: CardStyle) -> None:
    assert card_style(entity_state, TOKENS) == expected


def test_only_a_room_that_is_off_keeps_the_card_off_colour() -> None:
    assert card_style(state("off"), TOKENS, room=True) == dataclasses.replace(
        OFF, background=TOKENS.card_off
    )
    for value, expected in (("on", ON), ("unavailable", UNAVAILABLE), ("playing", OTHER)):
        assert card_style(state(value), TOKENS, room=True) == expected


def test_flat_cards_puts_every_card_on_the_page_colour_and_keeps_the_room_grey() -> None:
    tokens = dataclasses.replace(TOKENS, page_background="#102030")
    flat = flat_cards(tokens)
    assert (flat.card_background, flat.card_on) == ("#102030", "#102030")
    assert flat == dataclasses.replace(tokens, card_background="#102030", card_on="#102030")
    assert (flat.card_off, flat.card_unavailable) == ("#222222", "#330000")
    assert flat_cards(flat) == flat
    # Through the rule: grey only for a room that is off, dark red for a fault.
    assert card_style(state("off"), flat).background == "#102030"
    assert card_style(state("on"), flat, room=True).background == "#102030"
    assert card_style(state("off"), flat, room=True).background == "#222222"
    assert card_style(state("unavailable"), flat).background == "#330000"


def test_unavailable_style_is_not_the_error_red() -> None:
    style = card_style(state("unavailable"), TOKENS)
    assert TOKENS.error not in (style.text, style.icon, style.name_text, style.state_text)
    assert (style.text, style.icon) == (TOKENS.disabled_text, TOKENS.state_icon)


def test_card_style_with_default_tokens_uses_the_theme_colours() -> None:
    style = card_style(state("off"), ThemeTokens(), room=True)
    assert style.background == "#121212"
    assert card_style(state("off"), ThemeTokens()).background == "#1a1a1a"
    assert card_style(state("unavailable"), ThemeTokens()).background == "#330000"


def test_fake_mode_reads_the_optimized_theme_by_the_offline_loader(tmp_path: Path) -> None:
    assert load_fake_tokens(tmp_path) == ThemeTokens()  # no file
    (tmp_path / "themes").mkdir()
    path = tmp_path / "themes" / "optimized.yaml"
    path.write_text("optimized:\n  card-on: '#abcdef'\n  extra: x\n", encoding="ascii")
    tokens = load_fake_tokens(tmp_path)
    assert tokens.card_on == "#abcdef"
    assert tokens.unknown_keys == ("extra",)
    path.write_text("other:\n  card-on: '#abcdef'\n", encoding="ascii")
    assert load_fake_tokens(tmp_path) == ThemeTokens()  # theme name absent
    path.write_text("optimized:\n  card-on: !secret x\n", encoding="ascii")
    assert load_fake_tokens(tmp_path) == ThemeTokens()  # !secret refused


def test_the_shipped_scenario_has_no_theme_file_and_gives_the_defaults() -> None:
    scenario = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
    assert load_fake_tokens(scenario) == ThemeTokens()


# --- the themes fetch and themes_updated, against the loopback fake HA --------------------


class ThemeSink:
    def __init__(self) -> None:
        self.tokens: list[ThemeTokens] = []

    def on_theme(self, tokens: ThemeTokens) -> None:
        self.tokens.append(tokens)


def themes_payload(card_on: str) -> dict[str, Any]:
    return {
        "themes": {"optimized": {"card-on": card_on, "mystery": "value"}},
        "default_theme": "optimized",
        "default_dark_theme": None,
        "theme": "optimized",
    }


async def started_with_theme(
    fake: FakeHA, make_rig: Callable[..., Rig], sleeper: Sleeper
) -> tuple[Rig, Any, ThemeSink]:
    sink = ThemeSink()
    rig = make_rig()
    rig.seq = StartupSequence(
        Config(camera_allowlist=(CAMERA,)), rig.entities, rig.templates, rig.sink,
        model_path=rig.model_path, state_logger=rig.states.append, sleep=sleeper,
        theme_sink=sink,
    )
    conn, _task = await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    return rig, conn, sink


async def test_startup_fetches_the_themes_once_and_publishes_the_tokens(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    fake.results["frontend/get_themes"] = lambda _d: themes_payload("#0a0b0c")
    rig, conn, sink = await started_with_theme(fake, make_rig, Sleeper())
    await conn.ping()
    assert len(fake.of_type("frontend/get_themes")) == 1
    assert [t.card_on for t in sink.tokens] == ["#0a0b0c"]
    assert sink.tokens[0].unknown_keys == ("mystery",)
    assert rig.seq.theme == sink.tokens[0]
    order = types(fake)
    assert order.index("frontend/get_themes") > order.index("lovelace/config")


async def test_themes_updated_refetches_once_per_burst(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    current = {"value": "#0a0b0c"}
    fake.results["frontend/get_themes"] = lambda _d: themes_payload(current["value"])
    sleeper = Sleeper()
    rig, conn, sink = await started_with_theme(fake, make_rig, sleeper)
    current["value"] = "#0d0e0f"
    await event(fake, conn, "themes_updated")
    await event(fake, conn, "themes_updated")
    await sleeper.release(DEBOUNCE_SECONDS)
    await fake.wait_command(lambda: len(fake.of_type("frontend/get_themes")) == 2)
    await conn.ping()
    assert len(fake.of_type("frontend/get_themes")) == 2
    assert [t.card_on for t in sink.tokens] == ["#0a0b0c", "#0d0e0f"]
    assert rig.seq.theme == sink.tokens[-1]
    assert len(fake.of_type("lovelace/config")) == 1  # a theme change re-imports nothing
    assert len(fake.of_type("get_states")) == 1


async def test_unchanged_tokens_are_not_published_again(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    fake.results["frontend/get_themes"] = lambda _d: themes_payload("#0a0b0c")
    sleeper = Sleeper()
    _rig, conn, sink = await started_with_theme(fake, make_rig, sleeper)
    await event(fake, conn, "themes_updated")
    await sleeper.release(DEBOUNCE_SECONDS)
    await fake.wait_command(lambda: len(fake.of_type("frontend/get_themes")) == 2)
    await conn.ping()
    assert len(sink.tokens) == 1


async def test_a_failed_themes_fetch_keeps_the_session_and_the_last_tokens(
    fake: FakeHA, make_rig: Callable[..., Rig], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    fake.results["frontend/get_themes"] = lambda _d: themes_payload("#0a0b0c")
    failing = {"on": False}

    def reject(data: dict[str, Any]) -> tuple[str, str] | None:
        if data["type"] == "frontend/get_themes" and failing["on"]:
            return ("unknown_error", "theme text must not be read")
        return None

    fake.reject = reject
    sleeper = Sleeper()
    rig, conn, sink = await started_with_theme(fake, make_rig, sleeper)
    failing["on"] = True
    await event(fake, conn, "themes_updated")
    await sleeper.release(DEBOUNCE_SECONDS)
    await fake.wait_command(lambda: len(fake.of_type("frontend/get_themes")) == 2)
    await conn.ping()
    assert [t.card_on for t in sink.tokens] == ["#0a0b0c"]
    assert rig.seq.theme == sink.tokens[0]
    assert rig.seq.startup_complete.is_set()
    assert "theme text must not be read" not in caplog.text
    assert "frontend/get_themes failed" in caplog.text


async def test_unknown_variable_values_are_never_logged(
    fake: FakeHA, make_rig: Callable[..., Rig], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    fake.results["frontend/get_themes"] = lambda _d: {
        "themes": {"optimized": {"mystery": "secret-value-xyz"}},
        "default_theme": "optimized", "default_dark_theme": None, "theme": "optimized",
    }
    await started_with_theme(fake, make_rig, Sleeper())
    assert "mystery" in caplog.text
    assert "secret-value-xyz" not in caplog.text


async def test_without_a_theme_sink_no_theme_command_or_subscription_is_sent(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    rig = make_rig()
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert fake.of_type("frontend/get_themes") == []
    assert "themes_updated" not in [c["event_type"] for c in fake.of_type("subscribe_events")]


async def test_a_failed_first_themes_fetch_does_not_stop_startup(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    fake.reject = lambda d: ("unknown_error", "x") if d["type"] == "frontend/get_themes" else None
    rig, _conn, sink = await started_with_theme(fake, make_rig, Sleeper())
    assert sink.tokens == []
    assert rig.seq.theme is None
    assert rig.seq.startup_complete.is_set()


async def test_a_theme_sink_that_raises_does_not_stop_startup(
    fake: FakeHA, make_rig: Callable[..., Rig]
) -> None:
    class Raising:
        def on_theme(self, tokens: ThemeTokens) -> None:
            raise RuntimeError("sink failure text")

    rig = make_rig()
    rig.seq = StartupSequence(
        Config(camera_allowlist=(CAMERA,)), rig.entities, rig.templates, rig.sink,
        model_path=rig.model_path, theme_sink=Raising(),
    )
    await rig.start()
    await fake.wait_command(lambda: "render_template" in types(fake))
    assert rig.seq.startup_complete.is_set()
    assert rig.seq.theme is not None


def test_severity_tokens_have_the_frontend_defaults_and_are_not_unknown() -> None:
    tokens = ThemeTokens()
    assert (tokens.success_color, tokens.warning_color, tokens.info_color) == (
        "#43a047", "#ffa600", "#039be5",
    )
    read = ThemeTokens.from_theme(
        {"success-color": "#010203", "warning-color": "rgb(1, 2, 3)", "info-color": "bad;"}
    )
    assert read.success_color == "#010203"
    assert read.warning_color == "#010203"
    assert read.info_color == tokens.info_color  # not on the allowlist: the default
    assert read.unknown_keys == () and read.unknown_count == 0
