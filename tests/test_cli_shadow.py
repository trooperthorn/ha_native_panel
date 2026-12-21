"""`hapanel shadow` against the shared fake Home Assistant on 127.0.0.1.

Every run uses --state-dir under tmp_path and a made-up token in a tmp_path credentials
directory. Nothing waits on the wall clock; the guard timeouts only stop a hang.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.cli import main
from hapanel.engine.ha.auth import AuthLatch
from hapanel.shadow import (
    EXIT_ADMIN_REFUSED,
    EXIT_BANNED,
    EXIT_LATCHED,
    EXIT_OK,
    EXIT_REFUSED,
    run_shadow,
)

DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "tile", "entity": "light.kitchen"}]}],
    }]
}
CONFIG_RESULT = {"state": "RUNNING", "time_zone": "America/Chicago", "version": "2026.12.0"}
USER_NAME = "Panel User"
SWITCH_VARS = ("HAPANEL_READONLY", "HAPANEL_ACTIONS", "HAPANEL_BRIDGE", "HAPANEL_MEDIA")


@pytest.fixture(autouse=True)
def debug_logging(caplog: pytest.LogCaptureFixture) -> None:
    """Capture every level, so the secret checks see what a DEBUG run would write."""
    caplog.set_level(logging.DEBUG)


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA(user_name=USER_NAME)
    await ha.start()
    ha.results["get_config"] = lambda _d: dict(CONFIG_RESULT)
    ha.results["lovelace/config"] = lambda _d: DASHBOARD
    ha.results["get_states"] = lambda _d: []
    yield ha
    await ha.stop()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    creds = tmp_path / "creds"
    creds.mkdir()
    (creds / "hapanel-ha-token").write_text(TOKEN + "\n", encoding="ascii")
    for name in (*SWITCH_VARS, "HAPANEL_HA_URL", "HAPANEL_FAKE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(creds))
    return {"CREDENTIALS_DIRECTORY": str(creds)}


def write_config(tmp_path: Path, url: str | None = None) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(f'[ha]\nurl = "{url}"\n' if url else "", encoding="ascii")
    return path


async def shadow(tmp_path: Path, config: Path, *extra: str) -> int:
    argv = ["shadow", "--config", str(config), "--state-dir", str(tmp_path / "state"), *extra]
    async with asyncio.timeout(TIMEOUT):
        return await asyncio.to_thread(main, argv)


def assert_no_secrets(caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]) -> None:
    out = capsys.readouterr()
    for text in (caplog.text, out.out, out.err):
        assert TOKEN not in text
        assert USER_NAME not in text


async def test_once_completes_with_env_url(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("HAPANEL_HA_URL", fake.url)
    assert await shadow(tmp_path, write_config(tmp_path), "--once") == EXIT_OK
    assert "using the Home Assistant address from HAPANEL_HA_URL" in caplog.text
    assert "startup complete" in caplog.text
    assert "registries entities=0" in caplog.text
    assert "model hash " in caplog.text
    assert "coverage rows=" in caplog.text
    assert "for_each rule card_node_rule" in caplog.text
    assert "connection connected" in caplog.text
    assert fake.url not in caplog.text
    assert (tmp_path / "state" / "model.json").exists()
    # Read-only: the run sends no service call.
    assert fake.of_type("call_service") == []
    assert not [c for c in fake.commands if c["type"].startswith("recorder/")]
    assert not [
        c for c in fake.commands if c["type"].startswith(("energy/", "calendar/"))
    ]
    assert_no_secrets(caplog, capsys)


async def test_the_shadow_sends_no_energy_or_calendar_command(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    fake.results["lovelace/config"] = lambda _d: {"views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [
            {"type": "energy-usage-graph"},
            {"type": "calendar", "entities": ["calendar.home"]},
        ]}],
    }]}
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_OK
    assert fake.commands
    assert not [
        c for c in fake.commands if c["type"].startswith(("energy/", "calendar/"))
    ]


async def test_the_shadow_sends_no_history_command_for_a_windrose_card(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    fake.results["lovelace/config"] = lambda _d: {"views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{
            "type": "custom:windrose-card",
            "wind_direction_entity": {"entity": "sensor.wind_dir"},
            "windspeed_entities": [{"entity": "sensor.wind_speed"}],
        }]}],
    }]}
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_OK
    assert fake.commands
    assert not [c for c in fake.commands if c["type"].startswith("history/")]


async def test_the_shadow_with_a_horizon_card_never_names_sun_sun(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    fake.results["lovelace/config"] = lambda _d: {"views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "custom:horizon-card"}]}],
    }]}
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_OK
    assert fake.of_type("subscribe_entities")
    assert "sun.sun" not in json.dumps(fake.commands)


async def test_once_with_config_url_logs_the_source(
    fake: FakeHA, tmp_path: Path, env: dict[str, str],
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str],
) -> None:
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_OK
    assert "using the Home Assistant address from config.toml" in caplog.text
    assert_no_secrets(caplog, capsys)


async def test_no_address_refuses(
    tmp_path: Path, env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert await shadow(tmp_path, write_config(tmp_path), "--once") == EXIT_REFUSED
    assert "no HA address" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("HAPANEL_READONLY", "0"),
        ("HAPANEL_ACTIONS", "on"),
        ("HAPANEL_BRIDGE", "on"),
        ("HAPANEL_MEDIA", "on"),
        ("HAPANEL_MEDIA", "stills"),
    ],
)
async def test_unsafe_switch_refuses(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str], name: str, value: str,
) -> None:
    monkeypatch.setenv(name, value)
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_REFUSED
    assert name in capsys.readouterr().err
    assert fake.connections == 0


async def test_invalid_switch_value_not_echoed(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("HAPANEL_ACTIONS", "maybe")
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_REFUSED
    err = capsys.readouterr().err
    assert "HAPANEL_ACTIONS" in err
    assert "maybe" not in err
    assert fake.connections == 0


async def test_explicit_safe_switches_and_unset_are_accepted(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HAPANEL_READONLY", "1")
    monkeypatch.setenv("HAPANEL_ACTIONS", "off")
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_OK


async def test_missing_token_refuses(
    fake: FakeHA, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_REFUSED
    assert "CREDENTIALS_DIRECTORY" in capsys.readouterr().err


async def test_auth_invalid_latches(
    fake: FakeHA, tmp_path: Path, env: dict[str, str],
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str],
) -> None:
    fake.reject_auth = True
    config = write_config(tmp_path, fake.url)
    assert await shadow(tmp_path, config, "--once") == EXIT_LATCHED
    assert AuthLatch(tmp_path / "state" / "auth-latch.json").is_latched_for(TOKEN)
    # A second run stops at the latch without connecting.
    fake.reject_auth = False
    before = fake.connections
    assert await shadow(tmp_path, config, "--once") == EXIT_LATCHED
    assert fake.connections == before
    assert_no_secrets(caplog, capsys)


async def test_admin_user_refused(
    fake: FakeHA, tmp_path: Path, env: dict[str, str],
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str],
) -> None:
    fake.is_admin = True
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_ADMIN_REFUSED
    assert_no_secrets(caplog, capsys)


async def test_banned_with_once(
    fake: FakeHA, tmp_path: Path, env: dict[str, str],
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str],
) -> None:
    fake.upgrade_status = 403
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_BANNED
    assert_no_secrets(caplog, capsys)


async def test_stop_event_ends_a_continuous_run_cleanly(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    stop = asyncio.Event()
    full_env = {**env, "HAPANEL_HA_URL": fake.url}
    task = asyncio.ensure_future(
        run_shadow(write_config(tmp_path), tmp_path / "state", False, full_env, stop)
    )
    await fake.wait_command(lambda: bool(fake.of_type("lovelace/config")))
    async with asyncio.timeout(TIMEOUT):
        while "startup complete" not in caplog.text:
            await asyncio.sleep(0)
    stop.set()
    async with asyncio.timeout(TIMEOUT):
        assert await task == EXIT_OK


async def test_fake_switch_refuses(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    scenario = tmp_path / "scenario"
    scenario.mkdir()
    monkeypatch.setenv("HAPANEL_FAKE", str(scenario))
    assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_REFUSED
    err = capsys.readouterr().err
    assert "HAPANEL_FAKE" in err
    assert str(scenario) not in err
    assert fake.connections == 0


async def test_the_shadow_with_both_weather_cards_sends_no_weather_command_and_the_same_ids(
    fake: FakeHA, tmp_path: Path, env: dict[str, str]
) -> None:
    weather = {"type": "weather-forecast", "entity": "weather.home"}
    radar = {"type": "custom:weatherwise-card"}
    for cards in ([weather], [weather, radar]):
        fake.results["lovelace/config"] = lambda _d, cards=cards: {"views": [{
            "path": "home", "type": "sections", "sections": [{"cards": cards}],
        }]}
        assert await shadow(tmp_path, write_config(tmp_path, fake.url), "--once") == EXIT_OK
    assert not [c for c in fake.commands if c["type"].startswith("weather/")]
    alone, both = (c["entity_ids"] for c in fake.of_type("subscribe_entities"))
    assert "weather.home" in alone
    assert both == alone  # the radar card adds nothing to the shadow's subscription set
