"""The panel PIN (engine/actions/pin.py) and `hapanel-set-pin` (setpin.py)."""

import io
import json
import os
from pathlib import Path
from typing import Any

import pytest

from hapanel import setpin
from hapanel.engine.actions.pin import (
    ATTEMPTS_FILE,
    PIN_CREDENTIAL,
    PinGuard,
    PinResult,
    check_pin,
    hash_pin,
    read_pin_hash,
)

HASH = "$argon2id$v=19$m=102400,t=2,p=8$c29tZXNhbHQ$aGFzaGhhc2g"


class Clock:
    now = 50.0

    def __call__(self) -> float:
        return self.now


def guard(path: Path, clock: Clock, right: str = "2468") -> PinGuard:
    return PinGuard(HASH, path / ATTEMPTS_FILE, clock, lambda _hash, pin: pin == right)


def failures(path: Path) -> int:
    return int(json.loads((path / ATTEMPTS_FILE).read_text())["failures"])


async def test_a_right_pin_clears_the_count(tmp_path: Path) -> None:
    pin = guard(tmp_path, Clock())
    assert await pin.verify("1111") is PinResult.WRONG
    assert failures(tmp_path) == 1
    assert await pin.verify("2468") is PinResult.RIGHT
    assert failures(tmp_path) == 0


async def test_the_lock_starts_at_five_and_doubles_up_to_an_hour(tmp_path: Path) -> None:
    clock = Clock()
    pin = guard(tmp_path, clock)
    for _ in range(4):
        assert await pin.verify("1111") is PinResult.WRONG
        assert pin.locked_for() == 0
    waits = []
    for _ in range(9):
        assert await pin.verify("1111") is PinResult.WRONG
        waits.append(pin.locked_for())
        assert await pin.verify("2468") is PinResult.LOCKED  # not even the right one
        clock.now += waits[-1]
    assert waits == [60, 120, 240, 480, 960, 1920, 3600, 3600, 3600]


async def test_a_restart_keeps_the_count_and_starts_the_lock_again(tmp_path: Path) -> None:
    pin = guard(tmp_path, Clock())
    for _ in range(5):
        await pin.verify("1111")
    again = guard(tmp_path, Clock())
    assert again.locked_for() == 60
    assert await again.verify("2468") is PinResult.LOCKED


@pytest.mark.parametrize("text", ["", "{", "[]", '{"version": 2, "failures": 0}',
                                  '{"version": 1, "failures": -1}', '{"version": 1}'])
async def test_an_unreadable_count_starts_locked(tmp_path: Path, text: str) -> None:
    (tmp_path / ATTEMPTS_FILE).write_text(text)
    assert guard(tmp_path, Clock()).locked_for() == 60


async def test_the_attempt_is_saved_before_the_check_or_there_is_no_check(tmp_path: Path) -> None:
    seen: list[int] = []

    def check(_hash: str, _pin: str) -> bool:
        seen.append(failures(tmp_path))
        raise RuntimeError("2468")

    pin = PinGuard(HASH, tmp_path / ATTEMPTS_FILE, Clock(), check)
    assert await pin.verify("2468") is PinResult.FAILED
    assert seen == [1]
    missing = PinGuard(HASH, tmp_path / "gone" / ATTEMPTS_FILE, Clock(), lambda _h, _p: True)
    assert await missing.verify("2468") is PinResult.FAILED


def test_the_credential_is_optional_and_checked(tmp_path: Path) -> None:
    env = {"CREDENTIALS_DIRECTORY": str(tmp_path)}
    assert read_pin_hash({}) is None
    assert read_pin_hash(env) is None
    file = tmp_path / PIN_CREDENTIAL
    file.write_text(HASH + "\n")
    assert read_pin_hash(env) == HASH
    for bad in ("2468", "", "$argon2i$" + HASH[10:], HASH + "x" * 600):
        file.write_text(bad)
        assert read_pin_hash(env) is None


def test_the_real_hash() -> None:
    if os.environ.get("CI") != "true":
        pytest.importorskip("argon2")
    hashed = hash_pin("2468")
    assert "2468" not in hashed
    assert check_pin(hashed, "2468") is True
    assert check_pin(hashed, "2469") is False


# -- hapanel-set-pin --------------------------------------------------------------------------


def run(target: Path, *argv: str, text: str = "2468\n", uid: int = 0, code: int = 0) -> Any:
    calls: list[list[str]] = []

    def runner(command: Any) -> int:
        calls.append(list(command))
        return code

    out, err = io.StringIO(), io.StringIO()
    status = setpin.main(
        argv, io.StringIO(text), out, err, target=target, runner=runner,
        geteuid=lambda: uid, hasher=lambda _pin: HASH,
    )
    assert "2468" not in out.getvalue() + err.getvalue()
    return status, calls, err.getvalue()


@pytest.fixture(autouse=True)
def _no_chown(monkeypatch: pytest.MonkeyPatch) -> None:
    if hasattr(os, "fchown"):
        monkeypatch.setattr(os, "fchown", lambda *_args: None)


def test_set_writes_the_hash_and_restarts_a_running_panel(tmp_path: Path) -> None:
    target = tmp_path / "hapanel-pin"
    status, calls, _ = run(target)
    assert status == 0
    assert target.read_text() == HASH + "\n"
    assert calls == [["systemctl", "try-restart", "hapanel.service"]]
    status, calls, _ = run(target, "--clear", "--no-restart")
    assert status == 0 and calls == [] and not target.exists()


@pytest.mark.parametrize("text", ["", "123\n", "1234567890123\n", "12a4\n", "12 34\n"])
def test_a_bad_pin_changes_nothing(tmp_path: Path, text: str) -> None:
    status, calls, _ = run(tmp_path / "p", text=text)
    assert status == 1 and calls == [] and not (tmp_path / "p").exists()


def test_refusals(tmp_path: Path) -> None:
    assert run(tmp_path / "p", uid=1000)[0] == 1
    assert run(tmp_path / "p", "2468x")[0] == 2
    assert run(tmp_path / "p", "--clear", "--clear")[0] == 2
    assert not (tmp_path / "p").exists()
    status, _, err = run(tmp_path / "p", code=1)
    assert status == 1 and "did not restart" in err and (tmp_path / "p").exists()
