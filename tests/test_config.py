import logging
from pathlib import Path

import pytest

from hapanel.engine.config import (
    Config,
    ConfigError,
    TokenError,
    load_config,
    logical_width,
    read_token,
    resolve_ha_url,
)
from hapanel.engine.switches import Switches

URL_CFG = "ws://127.0.0.1:8123/api/websocket"
URL_ENV = "ws://127.0.0.2:8123/api/websocket"
TOKEN = "eyJhbGciOiJIUzI1NiJ9.synthetic.token"

VALID = f"""
[ha]
url = "{URL_CFG}"
tls_pin = "sha256:{"ab" * 32}"

[display]
output = "HDMI-A-1"
rotation = 270

[touch]
ids = ["ILITEK-1", "touch.two"]

[offline]
limited_after_seconds = 120

[bridge]
browser_id = "wall_panel"

[cameras]
allowlist = ["camera.front_door", "Camera.Garage"]
radar = ["Camera.Garage"]

[audio]
cameras = ["Camera.Front_Door"]
device = "default:CARD=vc4hdmi0,DEV=0"

[actions]
confirm = ["lock.front_door"]
pin = ["alarm_control_panel.house"]

[actions.remap]
"lock.unlock" = "input_button.unlock_front"
"""


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    return path


def test_valid_round_trip(tmp_path: Path) -> None:
    cfg = load_config(write(tmp_path, VALID))
    assert cfg == Config(
        ha_url=URL_CFG,
        tls_pin="sha256:" + "ab" * 32,
        display_output="HDMI-A-1",
        display_rotation=270,
        touch_ids=("ILITEK-1", "touch.two"),
        limited_after_seconds=120,
        browser_id="wall_panel",
        camera_allowlist=("camera.front_door", "camera.garage"),
        radar_cameras=("camera.garage",),
        sound_cameras=("camera.front_door",),
        audio_device="default:CARD=vc4hdmi0,DEV=0",
        action_remap=(("lock.unlock", "input_button.unlock_front"),),
        confirm_entities=("lock.front_door",),
        pin_entities=("alarm_control_panel.house",),
    )


def test_empty_file_gives_defaults(tmp_path: Path) -> None:
    cfg = load_config(write(tmp_path, ""))
    assert cfg == Config()
    assert cfg.limited_after_seconds == 600


def test_the_forecast_entity_is_loaded(tmp_path: Path) -> None:
    text = '[weather]\nforecast_entity = "weather.hourly"'
    assert load_config(write(tmp_path, text)) == Config(forecast_entity="weather.hourly")


def test_a_config_without_the_weather_table_has_no_forecast_entity(tmp_path: Path) -> None:
    # VALID is a file of the previous release: it loads, and nothing replaces the card's entity.
    assert load_config(write(tmp_path, VALID)).forecast_entity is None


def test_the_bridge_register_flag_is_loaded_and_is_off_by_default(tmp_path: Path) -> None:
    text = '[bridge]\nbrowser_id = "wall_panel"\nregister = true'
    assert load_config(write(tmp_path, text)) == Config(
        browser_id="wall_panel", bridge_register=True
    )
    # VALID is a file of the previous release: it loads, and the panel does not register.
    assert load_config(write(tmp_path, VALID)).bridge_register is False
    # The id's shape is checked only when the panel is about to register, not at load.
    loose = '[bridge]\nbrowser_id = "Wall-Panel.1"\nregister = true'
    assert load_config(write(tmp_path, loose)).browser_id == "Wall-Panel.1"


def test_map_tiles_are_off_until_the_config_turns_them_on(tmp_path: Path) -> None:
    # VALID is a file of the previous release: it loads, and no tile is ever asked for.
    assert load_config(write(tmp_path, VALID)).map_tiles is False
    assert load_config(write(tmp_path, "[map]\ntiles = true")) == Config(map_tiles=True)
    assert load_config(write(tmp_path, "[map]\ntiles = false")) == Config()


def test_a_bad_forecast_entity_is_not_echoed(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, '[weather]\nforecast_entity = "light.secret_name"'))
    assert "secret_name" not in str(info.value)


@pytest.mark.parametrize(
    ("text", "key"),
    [
        ('[ha]\nurl = "ws://example.com/api/websocket"', "ha.url"),
        ("[ha]\nurl = 5", "ha.url"),
        ('[ha]\ntls_pin = "abc"', "ha.tls_pin"),
        ('[display]\noutput = ""', "display.output"),
        ("[display]\nrotation = 45", "display.rotation"),
        ('[display]\nrotation = "90"', "display.rotation"),
        ("[display]\nrotation = true", "display.rotation"),
        ('[display]\nscale = "2"', "display.scale"),
        ("[display]\nscale = true", "display.scale"),
        ("[display]\nscale = 0", "display.scale"),
        ("[display]\nscale = -1.5", "display.scale"),
        ("[display]\nscale = inf", "display.scale"),
        ("[display]\nscale = nan", "display.scale"),
        ("[display]\nscale = 0.1", "display.scale"),
        ("[display]\nscale = 4.5", "display.scale"),
        ('[touch]\nids = "x"', "touch.ids"),
        ("[touch]\nids = [1]", "touch.ids"),
        ("[offline]\nlimited_after_seconds = 0", "offline.limited_after_seconds"),
        ("[offline]\nlimited_after_seconds = -1", "offline.limited_after_seconds"),
        ('[offline]\nlimited_after_seconds = "soon"', "offline.limited_after_seconds"),
        ("[offline]\nlimited_after_seconds = true", "offline.limited_after_seconds"),
        ("[bridge]\nbrowser_id = 3", "bridge.browser_id"),
        ('[bridge]\nregister = "yes"', "bridge.register"),
        ("[bridge]\nregister = 1", "bridge.register"),
        ('[cameras]\nallowlist = ["light.kitchen"]', "cameras.allowlist"),
        ('[cameras]\nallowlist = ["bad id"]', "cameras.allowlist"),
        ('[audio]\ncameras = ["camera.not_listed"]', "audio.cameras"),
        ('[audio]\ncameras = ["light.kitchen"]', "audio.cameras"),
        ('[audio]\ndevice = "default ! filesink"', "audio.device"),
        ('[audio]\ndevice = 0', "audio.device"),
        ('[actions]\nconfirm = ["Not An Id"]', "actions.confirm"),
        ('[actions]\npin = ["lock.ok", "nope"]', "actions.pin"),
        ('[actions.remap]\n"lock.unlock" = "switch.x"', "actions.remap"),
        ('[actions]\nremap = ["input_button.x"]', "actions.remap"),
        ("[weather]\nforecast_entity = 5", "weather.forecast_entity"),
        ('[weather]\nforecast_entity = ["weather.hourly"]', "weather.forecast_entity"),
        ('[weather]\nforecast_entity = "light.kitchen"', "weather.forecast_entity"),
        ('[weather]\nforecast_entity = "bad id"', "weather.forecast_entity"),
        ("[weather]\nextra = 1", "weather.extra"),
        ('[map]\ntiles = "yes"', "map.tiles"),
        ("[map]\ntiles = 1", "map.tiles"),
        ("[map]\nurl = 1", "map.url"),
        ("[ha]\nextra = 1", "ha.extra"),
        ("[mystery]\nx = 1", "mystery"),
        ('token = "abc"', "token"),
        ('ha = "x"', "ha"),
    ],
)
def test_each_bad_key_alone(tmp_path: Path, text: str, key: str) -> None:
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, text))
    assert key in str(info.value)


@pytest.mark.parametrize(
    "url",
    [
        "ws://example.com/api/websocket",
        "ws://127.0.0.1/api/websocket?x=1",
        "ws://user:pw@127.0.0.1/api/websocket",
        "ws://127.0.0.1/api/websocket#frag",
        "ws://127.0.0.1:8123/other",
        "ws://127.0.0.1:8123/",
        "http://127.0.0.1:8123/api/websocket",
    ],
)
def test_ha_url_refusals_never_echo_value(tmp_path: Path, url: str) -> None:
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, f'[ha]\nurl = "{url}"'))
    assert "ha.url" in str(info.value)
    for part in ("example.com", "pw", "frag", "other"):
        assert part not in str(info.value)


def test_several_bad_keys_in_one_error_without_values(tmp_path: Path) -> None:
    text = """
[ha]
url = "ws://secret-host.example/api/websocket"
[display]
rotation = 13
[actions]
confirm = ["secret thing"]
[offline]
limited_after_seconds = "soon"
[mystery]
a = 1
"""
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, text))
    msg = str(info.value)
    for key in ("ha.url", "display.rotation", "actions.confirm", "offline.limited_after_seconds"):
        assert key in msg
    assert "mystery" in msg
    for value in ("secret-host", "secret thing", "soon", "13"):
        assert value not in msg


@pytest.mark.parametrize("value", ["600", '"never"', "1"])
def test_limited_after_seconds_accepts(tmp_path: Path, value: str) -> None:
    cfg = load_config(write(tmp_path, f"[offline]\nlimited_after_seconds = {value}"))
    expected = None if value == '"never"' else int(value)
    assert cfg.limited_after_seconds == expected


def test_missing_file_names_file_only(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as info:
        load_config(tmp_path / "absent.toml")
    assert "absent.toml" in str(info.value)
    assert str(tmp_path) not in str(info.value)


def test_unparsable_file_never_echoes_contents(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, '[ha\nurl = "supersecretvalue'))
    assert "config.toml" in str(info.value)
    assert "supersecretvalue" not in str(info.value)


def test_non_utf8_file(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(ConfigError):
        load_config(path)


def _switches(env_url: str | None) -> Switches:
    return Switches.from_env({"HAPANEL_HA_URL": env_url} if env_url else {})


def test_resolve_switch_only(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    assert resolve_ha_url(Config(), _switches(URL_ENV)) == (URL_ENV, "HAPANEL_HA_URL")
    assert "HAPANEL_HA_URL" in caplog.text
    assert URL_ENV not in caplog.text


def test_resolve_config_only(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    assert resolve_ha_url(Config(ha_url=URL_CFG), _switches(None)) == (URL_CFG, "config.toml")
    assert "config.toml" in caplog.text
    assert URL_CFG not in caplog.text


def test_resolve_both_switch_wins(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    result = resolve_ha_url(Config(ha_url=URL_CFG), _switches(URL_ENV))
    assert result == (URL_ENV, "HAPANEL_HA_URL")
    assert "HAPANEL_HA_URL" in caplog.text
    assert "config.toml" not in caplog.text
    assert URL_ENV not in caplog.text
    assert URL_CFG not in caplog.text


def test_resolve_neither(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    assert resolve_ha_url(Config(), _switches(None)) is None


def test_config_only_run_stays_read_only() -> None:
    assert _switches(None).readonly is True


def _cred(tmp_path: Path, content: bytes | None) -> dict[str, str]:
    if content is not None:
        (tmp_path / "hapanel-ha-token").write_bytes(content)
    return {"CREDENTIALS_DIRECTORY": str(tmp_path)}


@pytest.mark.parametrize(
    "content", [TOKEN.encode(), TOKEN.encode() + b"\n", TOKEN.encode() + b"\r\n"]
)
def test_read_token_ok(tmp_path: Path, content: bytes) -> None:
    assert read_token(_cred(tmp_path, content)) == TOKEN


@pytest.mark.parametrize(
    "content",
    [None, b"", b"\n", b"line1\nline2\n", b"a\n\n", b"has space", b"\xff\xfe", b"x" * 20000],
)
def test_read_token_refusals_leak_nothing(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: bytes | None
) -> None:
    caplog.set_level(logging.DEBUG)
    env = _cred(tmp_path, content)
    with pytest.raises(TokenError) as info:
        read_token(env)
    for text in (str(info.value), repr(info.value), caplog.text):
        assert str(tmp_path) not in text
        assert "line1" not in text
        assert "has space" not in text
    assert info.value.__cause__ is None


def test_read_token_unset_variable() -> None:
    with pytest.raises(TokenError, match="CREDENTIALS_DIRECTORY"):
        read_token({})


def test_read_token_never_logs_token(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    read_token(_cred(tmp_path, TOKEN.encode() + b"\n"))
    assert TOKEN not in caplog.text
    assert str(tmp_path) not in caplog.text


def test_read_token_multiline_error_hides_token(tmp_path: Path) -> None:
    with pytest.raises(TokenError) as info:
        read_token(_cred(tmp_path, TOKEN.encode() + b"\nextra\n"))
    assert TOKEN not in str(info.value) + repr(info.value)


def test_scale_absent_is_one(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, "[display]\nrotation = 90")).display_scale == 1.0
    assert Config().display_scale == 1.0


@pytest.mark.parametrize("value", ["0.25", "1", "1.5", "2", "4", "4.0"])
def test_scale_accepts(tmp_path: Path, value: str) -> None:
    cfg = load_config(write(tmp_path, f"[display]\nscale = {value}"))
    assert cfg.display_scale == float(value)
    assert isinstance(cfg.display_scale, float)


def test_scale_error_names_key_only(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, "[display]\nscale = 77.5"))
    assert "display.scale" in str(info.value)
    assert "77.5" not in str(info.value)


def test_logical_width() -> None:
    assert logical_width(1080, 1.0) == 1080
    assert logical_width(1080, 2.0) == 540
    assert logical_width(1200, 1.5) == 800
    for scale in (0.0, 5.0, float("nan")):
        with pytest.raises(ValueError):
            logical_width(1080, scale)
    for width in (0, -1, float("inf")):
        with pytest.raises(ValueError):
            logical_width(width, 1.0)


def test_idle_off_and_keypad_default_to_never_and_off(tmp_path: Path) -> None:
    assert (Config().idle_off_seconds, Config().keypad) == (None, False)
    cfg = load_config(
        write(tmp_path, "[display]\nidle_off_seconds = 600\n[actions]\nkeypad = true")
    )
    assert (cfg.idle_off_seconds, cfg.keypad) == (600, True)
    cfg = load_config(write(tmp_path, '[display]\nidle_off_seconds = "never"'))
    assert cfg.idle_off_seconds is None


@pytest.mark.parametrize(
    "text",
    ["[display]\nidle_off_seconds = 29", "[display]\nidle_off_seconds = true",
     '[display]\nidle_off_seconds = "600"', "[actions]\nkeypad = 1"],
)
def test_bad_idle_off_and_keypad_values(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError):
        load_config(write(tmp_path, text))


@pytest.mark.parametrize(
    "radar", ['["camera.a", "camera.secret_name"]', '"camera.a"', '["light.secret_name"]', "7"]
)
def test_a_bad_radar_list_is_dropped_whole_and_logged_by_key_only(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, radar: str
) -> None:
    # Whole: dropping one entry would move the others onto the wrong card.
    cfg = load_config(write(tmp_path, f'[cameras]\nallowlist = ["camera.a"]\nradar = {radar}'))
    assert cfg.radar_cameras == () and cfg.camera_allowlist == ("camera.a",)
    (record,) = caplog.records
    assert record.levelname == "WARNING" and "cameras.radar" in record.getMessage()
    assert "secret_name" not in caplog.text


def test_a_bad_allowlist_still_fails_with_a_radar_list(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"cameras\.allowlist"):
        load_config(write(tmp_path, '[cameras]\nallowlist = "x"\nradar = ["camera.a"]'))
