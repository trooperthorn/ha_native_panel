"""`hapanel shadow --digest` and `hapanel digest` (PLAN.md 14.2 M2 row).

The server is `tests/fakeha.py` on 127.0.0.1 and the token is made up. The digest lines are
awaited by polling the captured log with a guard timeout, never by sleeping for a set time.
"""

import asyncio
import hashlib
import logging
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from fakeha import TIMEOUT, TOKEN, FakeHA
from hapanel.cli import main
from hapanel.engine.ha.digest import digest_of_text, format_last_changed
from hapanel.engine.ha.startup import StartupSequence
from hapanel.engine.ha.store import Change, ChangeKind, EntityStore
from hapanel.shadow import EXIT_OK, ShadowError, _log_started, _Sink, run_shadow

DASHBOARD = {
    "views": [{
        "path": "home", "type": "sections",
        "sections": [{"cards": [{"type": "tile", "entity": "light.kitchen"}]}],
    }]
}
CONFIG_RESULT = {"state": "RUNNING", "time_zone": "America/Chicago", "version": "2026.12.0"}
SWITCH_VARS = ("HAPANEL_READONLY", "HAPANEL_ACTIONS", "HAPANEL_BRIDGE", "HAPANEL_MEDIA")
# Values chosen to be easy to find in a log if they ever leak.
STATE_ON = "zz-state-marker"
STATE_OFF = "yy-state-marker"
LC_ON = 1_800_000_000.25
LC_OFF = 1_800_000_100.5


@pytest.fixture(autouse=True)
def debug_logging(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)


@pytest.fixture
async def fake() -> AsyncIterator[FakeHA]:
    ha = FakeHA()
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


def expected(entity_id: str, state: str, epoch: float) -> str:
    text = "\n".join((entity_id, state, format_last_changed(epoch)))
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def digest_lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.getMessage().startswith("digest ")]


async def until(predicate: Callable[[], bool]) -> None:
    async with asyncio.timeout(TIMEOUT):
        while not predicate():
            await asyncio.sleep(0)


def snapshot(state: str, lc: float) -> dict[str, object]:
    return {"a": {
        "light.kitchen": {"s": state, "a": {}, "c": "ctx", "lc": lc},
        "light.hall": {"s": state, "a": {}, "c": "ctx", "lc": lc},
    }}


async def run_with(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], ids: list[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    stop = asyncio.Event()
    task = asyncio.ensure_future(run_shadow(
        config, tmp_path / "state", False, {**env, "HAPANEL_HA_URL": fake.url}, stop,
        digest_ids=ids,
    ))
    try:
        await fake.wait_command(lambda: bool(fake.of_type("subscribe_entities")))
        sub_id = fake.of_type("subscribe_entities")[0]["id"]
        await fake.push(sub_id, snapshot(STATE_ON, LC_ON))
        await until(lambda: len(digest_lines(caplog)) >= len(ids))
        first = digest_lines(caplog)
        assert first == [f"digest {i} {expected(i, STATE_ON, LC_ON)}" for i in ids]
        await fake.push(sub_id, {"c": {
            "light.kitchen": {"+": {"s": STATE_OFF, "lc": LC_OFF}},
            "light.hall": {"+": {"s": STATE_OFF, "lc": LC_OFF}},
        }})
        await until(lambda: len(digest_lines(caplog)) >= 2 * len(ids))
    finally:
        stop.set()
        async with asyncio.timeout(TIMEOUT):
            assert await task == EXIT_OK


async def test_digest_lines_after_first_snapshot_and_after_a_change(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    await run_with(fake, tmp_path, env, ["light.kitchen"], caplog)
    assert digest_lines(caplog) == [
        f"digest light.kitchen {expected('light.kitchen', STATE_ON, LC_ON)}",
        f"digest light.kitchen {expected('light.kitchen', STATE_OFF, LC_OFF)}",
    ]
    assert "light.hall" not in "\n".join(digest_lines(caplog))


async def test_listed_entities_only_and_nothing_secret_is_logged(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    await run_with(fake, tmp_path, env, ["light.kitchen", "light.hall"], caplog)
    assert len(digest_lines(caplog)) == 4
    for needle in (STATE_ON, STATE_OFF, format_last_changed(LC_ON), str(LC_ON),
                   format_last_changed(LC_OFF), str(LC_OFF), TOKEN):
        assert needle not in caplog.text


async def test_no_digest_option_logs_no_digest(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    stop = asyncio.Event()
    task = asyncio.ensure_future(run_shadow(
        config, tmp_path / "state", False, {**env, "HAPANEL_HA_URL": fake.url}, stop
    ))
    await fake.wait_command(lambda: bool(fake.of_type("subscribe_entities")))
    await fake.push(fake.of_type("subscribe_entities")[0]["id"], snapshot(STATE_ON, LC_ON))
    await until(lambda: "entities 2 (changed 2)" in caplog.text)
    stop.set()
    async with asyncio.timeout(TIMEOUT):
        assert await task == EXIT_OK
    assert digest_lines(caplog) == []


@pytest.mark.parametrize("ids", [
    [f"light.l{n}" for n in range(21)],
    ["light.kitchen", "Light.Kitchen"],
    ["light.kitchen", "not an id"],
    ["light.kitchen", "light..x"],
    [""],
])
async def test_bad_digest_ids_are_refused_naming_the_option_only(
    ids: list[str], tmp_path: Path, env: dict[str, str]
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    with pytest.raises(ShadowError) as caught:
        await run_shadow(config, tmp_path / "state", True, env, asyncio.Event(), digest_ids=ids)
    assert str(caught.value).startswith("--digest: ")
    for value in ids:
        if value:
            assert value not in str(caught.value)


def test_twenty_ids_are_accepted_by_the_check() -> None:
    from hapanel.engine.ha.digest import check_digest_ids

    ids = [f"light.l{n}" for n in range(20)]
    assert check_digest_ids(ids) == ids


def test_cli_refuses_bad_digest_ids(
    tmp_path: Path, env: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    code = main(["shadow", "--config", str(config), "--once", "--digest", "BAD ID secret"])
    assert code == 1
    err = capsys.readouterr().err
    assert "--digest" in err
    assert "secret" not in err


def test_digest_command_equals_the_helper_and_the_log_prefix(
    capsys: pytest.CaptureFixture[str]
) -> None:
    text = format_last_changed(LC_ON)
    assert main(["digest", "light.kitchen", STATE_ON, text]) == 0
    printed = capsys.readouterr().out.strip()
    assert printed == digest_of_text("light.kitchen", STATE_ON, text)
    assert printed == expected("light.kitchen", STATE_ON, LC_ON)
    # The same instant written with Z, and with a non-UTC offset, gives the same prefix.
    assert digest_of_text("light.kitchen", STATE_ON, text.replace("+00:00", "Z")) == printed
    assert main(["digest", "light.kitchen", STATE_ON, "2027-01-15T10:00:00.250000+02:00"]) == 0
    assert capsys.readouterr().out.strip() == printed


@pytest.mark.parametrize("argv", [
    ["digest", "Light.Kitchen", "on", "2026-12-14T12:00:00+00:00"],
    ["digest", "light.kitchen", "on", "yesterday"],
])
def test_digest_command_refuses_bad_input(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(argv) == 1
    out = capsys.readouterr()
    assert out.out == ""
    assert "yesterday" not in out.err


def seeded_store(**last_changed: float) -> EntityStore:
    store = EntityStore()
    store.apply({"a": {
        f"light.{name}": {"s": STATE_ON, "a": {}, "c": "ctx", "lc": lc}
        for name, lc in last_changed.items()
    }})
    return store


def test_out_of_range_last_changed_logs_unavailable(caplog: pytest.LogCaptureFixture) -> None:
    store = seeded_store(kitchen=1e300, hall=LC_ON)
    ids = ["light.kitchen", "light.hall"]
    _Sink(store, ids).log_digests(store)
    lines = digest_lines(caplog)
    assert f"digest light.hall {expected('light.hall', STATE_ON, LC_ON)}" in lines
    assert "digest light.kitchen unavailable" in lines
    assert len(lines) == 2
    assert "1e+300" not in caplog.text


async def test_run_shadow_survives_out_of_range_last_changed(
    fake: FakeHA, tmp_path: Path, env: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    config = tmp_path / "config.toml"
    config.write_text("", encoding="ascii")
    stop = asyncio.Event()
    task = asyncio.ensure_future(run_shadow(
        config, tmp_path / "state", False, {**env, "HAPANEL_HA_URL": fake.url}, stop,
        digest_ids=["light.kitchen"],
    ))
    try:
        await fake.wait_command(lambda: bool(fake.of_type("subscribe_entities")))
        await fake.push(fake.of_type("subscribe_entities")[0]["id"], snapshot(STATE_ON, 1e300))
        await until(lambda: "digest light.kitchen unavailable" in caplog.text)
    finally:
        stop.set()
        async with asyncio.timeout(TIMEOUT):
            assert await task == EXIT_OK
    assert "1e+300" not in caplog.text


def test_log_started_logs_digest_for_seeded_store(caplog: pytest.LogCaptureFixture) -> None:
    store = seeded_store(kitchen=LC_ON)
    sink = _Sink(store, ["light.kitchen"])
    sequence = cast(StartupSequence, SimpleNamespace(registries=None))
    _log_started(store, sequence, sink)
    assert digest_lines(caplog) == [
        f"digest light.kitchen {expected('light.kitchen', STATE_ON, LC_ON)}"
    ]
    sink.on_changes([Change("light.kitchen", ChangeKind.CHANGED, frozenset())])
    assert len(digest_lines(caplog)) == 1
