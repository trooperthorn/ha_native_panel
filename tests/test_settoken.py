"""hapanel-set-token: shape check, atomic root-owned write, and no token in any output."""

import base64
import getpass
import io
import json
import logging
import os
import stat
import subprocess
import sys
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from hapanel import settoken
from hapanel.engine.ha.auth import AuthLatch

linux_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes and symlinks")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def make_jwt(claims: dict[str, Any] | None = None, *, exp_days: float = 100.5) -> str:
    if claims is None:
        exp = (datetime.now(UTC) + timedelta(days=exp_days)).timestamp()
        claims = {"iss": "made-up", "exp": exp}
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    token = f"{header}.{_b64(json.dumps(claims).encode())}.{_b64(b'made-up-signature')}"
    _secrets.append(token)
    return token


# Every made-up token and every input fed to main() in the running test; the no-leak fixture
# checks each of them against all captured output at teardown.
_secrets: list[str] = []
_runs: list["Run"] = []


@pytest.fixture(autouse=True)
def _no_real_subprocess(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """A run as root on Linux must never reach the real systemctl."""

    def boom(*args: object, **kwargs: object) -> Any:
        raise AssertionError("real subprocess or exec reached from a test")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(os, "execvp", boom)
    yield


def _secret_fragments(texts: Sequence[str]) -> set[str]:
    """Whole inputs, their dot-separated pieces, and the first 16 characters of long pieces."""
    pieces = {piece for text in texts for piece in (text.strip(), *text.split("."))}
    fragments = {piece for piece in pieces if len(piece) >= 5}
    fragments |= {piece[:16] for piece in pieces if len(piece) > 16}
    return fragments


def _leaks(texts: Sequence[str], haystacks: Sequence[str]) -> list[str]:
    return [f for f in _secret_fragments(texts) if any(f in hay for hay in haystacks)]


def _logged_text(caplog: pytest.LogCaptureFixture) -> list[str]:
    """Every record from every phase; caplog.text only holds the current phase."""
    records = [r for when in ("setup", "call", "teardown") for r in caplog.get_records(when)]
    return [r.getMessage() for r in records] + [caplog.text]


@pytest.fixture(autouse=True)
def _no_token_leak(
    caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> Iterator[None]:
    """Whatever a test does, no token or rejected input reaches any output."""
    caplog.set_level(logging.DEBUG)
    try:
        yield
        captured = capsys.readouterr()
        haystacks = [*_logged_text(caplog), captured.out, captured.err]
        haystacks += [r.output for r in _runs]
        assert not _leaks(_secrets, haystacks), "a token or rejected input leaked into an output"
    finally:
        _secrets.clear()
        _runs.clear()


@pytest.fixture(autouse=True)
def _fake_chown(monkeypatch: pytest.MonkeyPatch) -> list[tuple[int, int]]:
    calls: list[tuple[int, int]] = []

    def fchown(fd: int, uid: int, gid: int) -> None:
        calls.append((uid, gid))

    monkeypatch.setattr(os, "fchown", fchown, raising=False)
    return calls


PANEL = "hapanel.service"
SHADOW = "hapanel-shadow.service"


class Recorder:
    """Fake systemctl: is-enabled answers per unit, reset-failed and restart per code."""

    def __init__(
        self, enabled: Sequence[str] = (SHADOW,), *, reset: int = 0, restart: int = 0
    ) -> None:
        self.calls: list[list[str]] = []
        self._enabled = set(enabled)
        self._codes = {"reset-failed": reset, "restart": restart}

    def __call__(self, argv: Sequence[str]) -> int:
        self.calls.append(list(argv))
        if argv[1] == "is-enabled":
            return 0 if argv[-1] in self._enabled else 1
        return self._codes[argv[1]]


def _enabled_queries() -> list[list[str]]:
    return [["systemctl", "is-enabled", "--quiet", unit] for unit in (PANEL, SHADOW)]


class Run:
    def __init__(self, tmp_path: Path) -> None:
        self.target = tmp_path / "credstore" / "hapanel-ha-token"
        self.latch = tmp_path / "state" / "auth-latch.json"
        self.runner = Recorder()
        self.euid = 0
        self.out = io.StringIO()
        self.err = io.StringIO()
        _runs.append(self)

    def go(self, text: str | None, argv: Sequence[str] = ()) -> int:
        _secrets.append(text or "")
        _secrets.extend(a for a in argv if not a.startswith("--"))
        return settoken.main(
            argv,
            io.StringIO(text or ""),
            self.out,
            self.err,
            target=self.target,
            latch_path=self.latch,
            runner=self.runner,
            geteuid=lambda: self.euid,
        )

    @property
    def output(self) -> str:
        return self.out.getvalue() + self.err.getvalue()

    def temps(self) -> list[Path]:
        parent = self.target.parent
        return [p for p in parent.iterdir() if p != self.target] if parent.exists() else []


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


def test_valid_token_written_with_exact_content(run: Run) -> None:
    token = make_jwt()
    assert run.go(token + "\n") == 0
    assert run.target.read_bytes() == (token + "\n").encode()
    assert "expires in 100 days" in run.out.getvalue()
    assert token not in run.output
    assert run.temps() == []


def test_chown_to_root_requested(run: Run, _fake_chown: list[tuple[int, int]]) -> None:
    assert run.go(make_jwt()) == 0
    assert _fake_chown == [(0, 0)]


def test_expired_token_refused_and_old_file_kept(run: Run) -> None:
    good = make_jwt()
    assert run.go(good) == 0
    AuthLatch(run.latch).latch("old-token", datetime.now(UTC))
    run.runner.calls.clear()
    run.out, run.err = io.StringIO(), io.StringIO()
    expired = make_jwt(exp_days=-3)
    assert run.go(expired) == 1
    assert run.err.getvalue().strip() == "refused: the token has expired"
    assert run.target.read_text().strip() == good
    assert run.latch.exists()
    assert run.runner.calls == []
    assert expired not in run.output
    assert run.temps() == []


@linux_only
def test_modes_and_directory_created_0700(run: Run) -> None:
    assert run.go(make_jwt()) == 0
    assert stat.S_IMODE(run.target.stat().st_mode) == 0o600
    assert stat.S_IMODE(run.target.parent.stat().st_mode) == 0o700


@linux_only
def test_existing_directory_mode_left_alone(run: Run) -> None:
    run.target.parent.mkdir(mode=0o755)
    run.target.parent.chmod(0o755)
    assert run.go(make_jwt()) == 0
    assert stat.S_IMODE(run.target.parent.stat().st_mode) == 0o755


@linux_only
def test_symlink_target_refused(run: Run, tmp_path: Path) -> None:
    run.target.parent.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.write_text("old")
    run.target.symlink_to(elsewhere)
    token = make_jwt()
    assert run.go(token) == 1
    assert elsewhere.read_text() == "old"
    assert "symbolic link" in run.err.getvalue()
    assert token not in run.output
    assert run.runner.calls == []


def test_non_root_refused_without_reading(run: Run) -> None:
    run.euid = 1000
    token = make_jwt()
    assert run.go(token) == 1
    assert not run.target.exists()
    assert "root" in run.err.getvalue()
    assert token not in run.output


def test_missing_geteuid_refused(run: Run) -> None:
    code = settoken.main(
        [],
        io.StringIO(make_jwt()),
        run.out,
        run.err,
        target=run.target,
        latch_path=run.latch,
        runner=run.runner,
        geteuid=None,
    )
    assert code == 1
    assert not run.target.exists()


def test_argv_refused_without_echo(run: Run) -> None:
    token = make_jwt()
    assert run.go(token, argv=[token]) == 2
    assert token not in run.output
    assert not run.target.exists()


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def _tty_run(run: Run) -> int:
    return settoken.main(
        [],
        _Tty(),
        run.out,
        run.err,
        target=run.target,
        latch_path=run.latch,
        runner=run.runner,
        geteuid=lambda: 0,
    )


def test_tty_reads_with_getpass(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    token = make_jwt()
    seen: dict[str, Any] = {}

    def fake_getpass(prompt: str = "", stream: Any = None) -> str:
        seen["stream"] = stream
        return token

    monkeypatch.setattr(getpass, "getpass", fake_getpass)
    assert _tty_run(run) == 0
    assert seen["stream"] is run.err
    assert run.target.read_text() == token + "\n"


def test_getpass_warning_refused(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    import warnings

    def warns(prompt: str = "", stream: Any = None) -> str:
        warnings.warn("Can not control echo on the terminal.", getpass.GetPassWarning, stacklevel=1)
        return make_jwt()

    monkeypatch.setattr(getpass, "getpass", warns)
    assert _tty_run(run) == 1
    assert not run.target.exists()
    assert "cannot hide" in run.err.getvalue()


def test_getpass_eof_refused(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    def eof(prompt: str = "", stream: Any = None) -> str:
        raise EOFError

    monkeypatch.setattr(getpass, "getpass", eof)
    assert _tty_run(run) == 1
    assert not run.target.exists()


def _bad_shapes() -> list[tuple[str, str]]:
    good = make_jwt()
    header, payload, sig = good.split(".")
    nonjson = _b64(b"not json at all")
    array = _b64(b"[1, 2]")
    return [
        ("two_parts", f"{header}.{payload}"),
        ("four_parts", good + ".extra"),
        ("bad_base64_length", f"{header}.abcde.{sig}"),
        ("bad_base64_chars", f"{header}.pay!load.{sig}"),
        ("header_not_json", f"{nonjson}.{payload}.{sig}"),
        ("payload_not_json", f"{header}.{nonjson}.{sig}"),
        ("header_array", f"{array}.{payload}.{sig}"),
        ("payload_array", f"{header}.{array}.{sig}"),
        ("missing_exp", make_jwt({"iss": "x"})),
        ("string_exp", make_jwt({"exp": "soon"})),
        ("bool_exp", make_jwt({"exp": True})),
        ("null_exp", make_jwt({"exp": None})),
        ("empty_segment", f"{header}..{sig}"),
        ("empty", ""),
        ("blank_line", "\n"),
        ("multi_line", good + "\n" + good + "\n"),
        ("embedded_space", good[:20] + " " + good[20:]),
        ("non_ascii", good + "\u00e9"),
        ("too_long", good + "A" * settoken.MAX_INPUT_CHARS),
    ]


@pytest.mark.parametrize(("name", "text"), _bad_shapes(), ids=[n for n, _ in _bad_shapes()])
def test_bad_shapes_refused(
    run: Run, caplog: pytest.LogCaptureFixture, name: str, text: str
) -> None:
    caplog.set_level(logging.DEBUG)
    assert run.go(text) == 1
    assert not run.target.exists()
    assert run.runner.calls == []
    assert "expected shape" in run.err.getvalue() or "no token" in run.err.getvalue()
    for secret in {text.strip(), *text.split(".")} - {""}:
        if len(secret) > 6:
            assert secret not in run.output
            assert secret not in caplog.text


def test_nonfinite_exp_refused(run: Run) -> None:
    header = _b64(b'{"alg":"none"}')
    for literal in ("Infinity", "NaN", "1e999"):
        payload = _b64(f'{{"exp": {literal}}}'.encode())
        assert run.go(f"{header}.{payload}.sig") == 1
    assert not run.target.exists()


def test_token_never_in_output_on_success_or_failure(
    run: Run, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    caplog.set_level(logging.DEBUG)
    token = make_jwt()
    run.runner = Recorder(restart=1)
    assert run.go(token) == 1
    assert "did not restart" in run.err.getvalue()
    assert token not in run.output
    assert token not in caplog.text

    def failing_replace(src: object, dst: object) -> None:
        raise OSError(f"cannot replace {token}")

    monkeypatch.setattr(os, "replace", failing_replace)
    run2 = Run(run.target.parent.parent / "second")
    assert run2.go(token) == 1
    assert token not in run2.output
    assert token not in caplog.text


def test_failure_mid_write_keeps_old_file_and_leaves_no_temp(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    run.target.parent.mkdir()
    run.target.write_text("old-token\n")

    def failing_fsync(fd: int) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "fsync", failing_fsync)
    assert run.go(make_jwt()) == 1
    assert run.target.read_text() == "old-token\n"
    assert run.temps() == []
    assert "OSError" in run.err.getvalue()
    assert run.runner.calls == _enabled_queries()


def test_failure_at_replace_keeps_old_file_and_leaves_no_temp(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    run.target.parent.mkdir()
    run.target.write_text("old-token\n")

    def failing_replace(src: object, dst: object) -> None:
        raise PermissionError("no")

    monkeypatch.setattr(os, "replace", failing_replace)
    assert run.go(make_jwt()) == 1
    assert run.target.read_text() == "old-token\n"
    assert run.temps() == []


def test_replaces_existing_token(run: Run) -> None:
    run.target.parent.mkdir()
    run.target.write_text("old-token\n")
    token = make_jwt()
    assert run.go(token) == 0
    assert run.target.read_text() == token + "\n"


def test_latch_cleared_and_shadow_restarted_when_only_shadow_enabled(run: Run) -> None:
    AuthLatch(run.latch).latch("old-token", datetime.now(UTC))
    assert run.latch.exists()
    assert run.go(make_jwt()) == 0
    assert not run.latch.exists()
    assert run.runner.calls == [
        *_enabled_queries(),
        ["systemctl", "reset-failed", SHADOW],
        ["systemctl", "restart", SHADOW],
    ]


def test_panel_restarted_when_only_panel_enabled(run: Run) -> None:
    run.runner = Recorder([PANEL])
    AuthLatch(run.latch).latch("old-token", datetime.now(UTC))
    assert run.go(make_jwt()) == 0
    assert not run.latch.exists()
    assert run.runner.calls == [
        *_enabled_queries(),
        ["systemctl", "reset-failed", PANEL],
        ["systemctl", "restart", PANEL],
    ]
    assert "service restarted" in run.out.getvalue()


def test_neither_enabled_installs_and_says_how_to_enable(run: Run) -> None:
    run.runner = Recorder([])
    token = make_jwt()
    assert run.go(token) == 0
    assert run.target.read_text() == token + "\n"
    assert run.runner.calls == _enabled_queries()
    assert (
        "neither unit is enabled, nothing restarted; enable the one you use with: "
        "systemctl enable --now hapanel.service or systemctl enable --now hapanel-shadow.service"
    ) in run.out.getvalue()


def test_both_enabled_refused_and_nothing_changed(run: Run) -> None:
    run.runner = Recorder([PANEL, SHADOW])
    run.target.parent.mkdir()
    run.target.write_bytes(b"old-token\n")
    AuthLatch(run.latch).latch("old-token", datetime.now(UTC))
    latch_before = run.latch.read_bytes()
    token = make_jwt()
    assert run.go(token) == 1
    assert run.target.read_bytes() == b"old-token\n"
    assert run.latch.read_bytes() == latch_before
    assert run.temps() == []
    assert run.runner.calls == _enabled_queries()
    assert run.err.getvalue() == (
        "refused: both hapanel.service and hapanel-shadow.service are enabled; "
        "disable one with: systemctl disable <unit>, then run this command again\n"
    )
    assert token not in run.output


def test_an_unanswered_systemctl_is_refused_and_nothing_changed(run: Run) -> None:
    calls: list[list[str]] = []

    def cannot_run(argv: Sequence[str]) -> int:
        calls.append(list(argv))
        return settoken.CANNOT_RUN

    run.runner = cannot_run  # type: ignore[assignment]
    run.target.parent.mkdir()
    run.target.write_bytes(b"old-token\n")
    AuthLatch(run.latch).latch("old-token", datetime.now(UTC))
    latch_before = run.latch.read_bytes()
    assert run.go(make_jwt()) == 1
    assert run.target.read_bytes() == b"old-token\n"
    assert run.latch.read_bytes() == latch_before
    assert calls == _enabled_queries()
    assert "systemctl did not answer, nothing written" in run.err.getvalue()


def test_no_restart_flag_calls_nothing_but_still_clears_latch(run: Run) -> None:
    AuthLatch(run.latch).latch("old-token", datetime.now(UTC))
    assert run.go(make_jwt(), argv=["--no-restart"]) == 0
    assert run.runner.calls == []
    assert not run.latch.exists()
    assert run.target.exists()
    assert (
        "restart skipped (--no-restart); to apply, run these for the unit you use: "
        "systemctl reset-failed hapanel.service; systemctl restart hapanel.service (panel), "
        "or systemctl reset-failed hapanel-shadow.service; "
        "systemctl restart hapanel-shadow.service (shadow)"
    ) in run.out.getvalue()


def test_dir_fsync_failure_warns_and_still_clears_latch_and_restarts(
    run: Run, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(directory: Path) -> None:
        raise OSError("made-up sync failure")

    monkeypatch.setattr(settoken, "_fsync_dir", fail)
    AuthLatch(run.latch).latch("old-token", datetime.now(UTC))
    token = make_jwt()
    assert run.go(token) == 0
    assert run.target.read_text() == token + "\n"
    assert not run.latch.exists()
    assert [c[1] for c in run.runner.calls] == [
        "is-enabled",
        "is-enabled",
        "reset-failed",
        "restart",
    ]
    assert "warning: token file written but the directory sync failed" in run.err.getvalue()
    assert token not in run.output
    assert token not in caplog.text


@pytest.mark.parametrize("argv", [[], ["--no-restart"]])
def test_latch_clear_failure_fails_before_systemctl(run: Run, argv: list[str]) -> None:
    run.latch.mkdir(parents=True)
    token = make_jwt()
    assert run.go(token, argv=argv) == 1
    assert (
        "failed: the token is installed but the auth latch could not be removed; "
        "delete /var/lib/hapanel/auth-latch.json"
    ) in run.err.getvalue()
    assert run.target.read_text() == token + "\n"
    assert all(c[1] == "is-enabled" for c in run.runner.calls)
    assert len(run.runner.calls) == (0 if argv else 2)
    assert token not in run.output


def test_unknown_flag_is_usage_error(run: Run) -> None:
    assert run.go(make_jwt(), argv=["--no-restart", "--other"]) == 2
    assert run.runner.calls == []
    assert not run.target.exists()


def test_failed_restart_exit_code_and_no_token_in_output(run: Run) -> None:
    token = make_jwt()
    run.runner = Recorder(restart=1)
    assert run.go(token) == 1
    assert [c[1] for c in run.runner.calls] == [
        "is-enabled",
        "is-enabled",
        "reset-failed",
        "restart",
    ]
    assert "did not restart" in run.err.getvalue()
    assert token not in run.output


def test_missing_latch_is_fine(run: Run) -> None:
    assert not run.latch.exists()
    assert run.go(make_jwt()) == 0


def test_autouse_guard_blocks_real_subprocess() -> None:
    with pytest.raises(AssertionError):
        subprocess.run(["systemctl", "status"], check=False)  # noqa: S607
    with pytest.raises(AssertionError):
        subprocess.Popen(["systemctl"])  # noqa: S607
    with pytest.raises(AssertionError):
        os.execvp("systemctl", ["systemctl"])  # noqa: S606, S607


def test_default_runner_passes_argv_list_and_maps_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[Any] = []

    def fake_run(argv: Any, **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        seen.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 3)

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert settoken.run_command(["systemctl", "restart", "x"]) == 3
    assert seen[0][0] == ["systemctl", "restart", "x"]
    assert "shell" not in seen[0][1]

    def missing(argv: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    assert settoken.run_command(["systemctl"]) == 127


def test_failed_reset_failed_still_restarts(run: Run) -> None:
    run.runner = Recorder(reset=1)
    assert run.go(make_jwt()) == 0
    assert [c[1] for c in run.runner.calls] == [
        "is-enabled",
        "is-enabled",
        "reset-failed",
        "restart",
    ]
    assert "service restarted" in run.out.getvalue()


def test_failed_reset_failed_then_failed_restart_exits_1(run: Run) -> None:
    run.runner = Recorder(reset=1, restart=1)
    assert run.go(make_jwt()) == 1
    assert [c[1] for c in run.runner.calls] == [
        "is-enabled",
        "is-enabled",
        "reset-failed",
        "restart",
    ]
    assert "did not restart" in run.err.getvalue()


def test_no_leak_check_detects_planted_leaks(caplog: pytest.LogCaptureFixture) -> None:
    token = make_jwt()
    assert _leaks([token], ["clean output"]) == []
    assert _leaks([token], [f"oops {token}"])
    assert _leaks([token], [f"oops {token.split('.')[2]}"])
    assert _leaks([token], [f"oops {token[:20]}"])
    logging.getLogger("planted").debug("tok %s", token)
    assert _leaks([token], _logged_text(caplog))
    _secrets.clear()
