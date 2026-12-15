"""`hapanel shadow` health report and the state directory precedence (PLAN.md 12.7, 12.1).

The server is `tests/fakeha.py` on 127.0.0.1 and the token is made up. The report interval is
driven by an injected sleep, so nothing waits on the wall clock.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.cli import main
from hapanel.shadow import (
    DEFAULT_STATE_DIR,
    EXIT_OK,
    EXIT_REFUSED,
    ShadowError,
    resolve_state_dir,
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
    for name in (*SWITCH_VARS, "HAPANEL_HA_URL", "HAPANEL_FAKE", "STATE_DIRECTORY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(creds))
    return {"CREDENTIALS_DIRECTORY": str(creds)}


def health_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("health ")]


async def test_health_lines_carry_counts_only(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    report = asyncio.Event()

    async def report_sleep(_seconds: float) -> None:
        if report.is_set():
            await asyncio.Event().wait()
        report.set()

    stop = asyncio.Event()
    full_env = {**env, "HAPANEL_HA_URL": fake.url}
    task = asyncio.ensure_future(
        run_shadow(config, tmp_path / "state", False, full_env, stop, report_sleep=report_sleep)
    )
    async with asyncio.timeout(TIMEOUT):
        while "startup complete" not in caplog.text:
            await asyncio.sleep(0)
    stop.set()
    async with asyncio.timeout(TIMEOUT):
        assert await task == EXIT_OK
    lines = health_lines(caplog)
    assert [line.split()[1] for line in lines] == ["event=start", "event=report", "event=stop"]
    assert "connects=1" in lines[-1]
    for line in lines:
        assert " memory_target=629145600 " in line
    for text in (caplog.text, *lines):
        assert TOKEN not in text
        assert fake.url not in text
        assert USER_NAME not in text


async def test_state_dir_option_beats_the_environment(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    monkeypatch.setenv("HAPANEL_HA_URL", fake.url)
    monkeypatch.setenv("STATE_DIRECTORY", "/nonexistent/hapanel-test:/other")
    argv = ["shadow", "--config", str(config), "--state-dir", str(tmp_path / "state"), "--once"]
    async with asyncio.timeout(TIMEOUT):
        assert await asyncio.to_thread(main, argv) == EXIT_OK
    assert (tmp_path / "state" / "model.json").exists()


def test_environment_beats_the_default() -> None:
    assert resolve_state_dir(None, {"STATE_DIRECTORY": "/var/lib/other"}) == Path("/var/lib/other")
    assert resolve_state_dir(None, {}) == DEFAULT_STATE_DIR
    assert resolve_state_dir(Path("x"), {"STATE_DIRECTORY": "/var/lib/other"}) == Path("x")


@pytest.mark.parametrize("value", ["/var/lib/a:/var/lib/b", "relative/dir", ""])
def test_bad_state_directory_names_the_variable_only(value: str) -> None:
    with pytest.raises(ShadowError) as caught:
        resolve_state_dir(None, {"STATE_DIRECTORY": value})
    assert "STATE_DIRECTORY" in str(caught.value)
    assert "relative" not in str(caught.value)
    assert "/var/lib" not in str(caught.value)


@pytest.mark.parametrize("value", ["/var/lib/a:/var/lib/b", "relative-secret-dir"])
def test_cli_refuses_a_bad_state_directory(
    value: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    monkeypatch.setenv("STATE_DIRECTORY", value)
    assert main(["shadow", "--config", str(config)]) == EXIT_REFUSED
    err = capsys.readouterr().err
    assert "STATE_DIRECTORY" in err
    assert value not in err


def test_main_passes_state_directory_env_to_cmd_shadow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Path] = []

    def recorder(_config: Path, state_dir: Path, *_rest: object) -> int:
        seen.append(state_dir)
        return 0

    monkeypatch.setattr("hapanel.cli.cmd_shadow", recorder)
    monkeypatch.setenv("STATE_DIRECTORY", "/var/lib/hapanel-test")
    assert main(["shadow", "--config", str(tmp_path / "config.toml")]) == 0
    assert seen == [Path("/var/lib/hapanel-test")]


def test_main_state_dir_option_beats_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Path] = []

    def recorder(_config: Path, state_dir: Path, *_rest: object) -> int:
        seen.append(state_dir)
        return 0

    monkeypatch.setattr("hapanel.cli.cmd_shadow", recorder)
    monkeypatch.setenv("STATE_DIRECTORY", "/var/lib/hapanel-test")
    argv = ["shadow", "--config", str(tmp_path / "c.toml"), "--state-dir", "/opt/opt-state"]
    assert main(argv) == 0
    assert seen == [Path("/opt/opt-state")]


class _CancellingNotifier:
    def __init__(self) -> None:
        self.events: list[str] = []

    def ready(self) -> bool:
        self.events.append("READY=1")
        task = asyncio.current_task()
        assert task is not None
        task.cancel()
        return True

    def status(self, text: str) -> bool:
        self.events.append(f"STATUS={text}")
        return True

    def watchdog(self) -> bool:
        self.events.append("WATCHDOG=1")
        return True

    def stopping(self) -> bool:
        self.events.append("STOPPING=1")
        return True


async def test_cancel_right_after_ready_still_sends_stopping(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    notifier = _CancellingNotifier()
    full_env = {**env, "HAPANEL_HA_URL": fake.url}

    async def report_sleep(_seconds: float) -> None:
        await asyncio.Event().wait()

    with pytest.raises(asyncio.CancelledError):
        async with asyncio.timeout(TIMEOUT):
            await run_shadow(
                config, tmp_path / "state", False, full_env, asyncio.Event(),
                notifier=notifier, report_sleep=report_sleep,
            )
    assert notifier.events[-1] == "STOPPING=1"
    assert "health event=stop" in caplog.text


async def test_helper_task_failure_is_logged_without_message(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    full_env = {**env, "HAPANEL_HA_URL": fake.url}
    stop = asyncio.Event()

    async def report_sleep(_seconds: float) -> None:
        raise RuntimeError("secret-text")

    task = asyncio.ensure_future(
        run_shadow(config, tmp_path / "state", False, full_env, stop, report_sleep=report_sleep)
    )
    async with asyncio.timeout(TIMEOUT):
        while "startup complete" not in caplog.text:
            await asyncio.sleep(0)
    stop.set()
    async with asyncio.timeout(TIMEOUT):
        assert await task == EXIT_OK
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("RuntimeError" in m for m in errors)
    assert "secret-text" not in caplog.text
