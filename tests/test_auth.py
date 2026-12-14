"""Authentication-failure latch and token expiry (PLAN.md 4.10 item 1, 4.1)."""

import base64
import json
import logging
import os
import stat
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from hapanel.engine.ha import auth
from hapanel.engine.ha.auth import (
    BANNER_DAYS,
    AuthLatch,
    days_until_expiry,
    token_expiry,
    token_fingerprint,
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
TOKEN = "made-up-token-AAAA"
OTHER = "made-up-token-BBBB"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def make_jwt(claims: dict[str, object]) -> str:
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
    return f"{header}.{_b64(json.dumps(claims).encode())}.fakesignature"


def test_fingerprint_is_sixteen_hex_chars() -> None:
    fingerprint = token_fingerprint(TOKEN)
    assert len(fingerprint) == 16
    int(fingerprint, 16)
    assert fingerprint != token_fingerprint(OTHER)


def test_latch_applies_to_same_token_only(tmp_path: Path) -> None:
    latch = AuthLatch(tmp_path / "latch.json")
    assert not latch.is_latched_for(TOKEN)
    latch.latch(TOKEN, NOW)
    assert latch.is_latched_for(TOKEN)
    assert not latch.is_latched_for(OTHER)


def test_clear_removes_latch(tmp_path: Path) -> None:
    path = tmp_path / "latch.json"
    latch = AuthLatch(path)
    latch.latch(TOKEN, NOW)
    latch.clear()
    assert not path.exists()
    assert not latch.is_latched_for(TOKEN)
    latch.clear()


def test_file_holds_fingerprint_and_time_not_token(tmp_path: Path) -> None:
    path = tmp_path / "latch.json"
    AuthLatch(path).latch(TOKEN, NOW)
    text = path.read_text()
    assert TOKEN not in text
    data = json.loads(text)
    assert data["fingerprint"] == token_fingerprint(TOKEN)
    assert datetime.fromisoformat(data["latched_at"]) == NOW


def test_latch_creates_missing_parent(tmp_path: Path) -> None:
    latch = AuthLatch(tmp_path / "sub" / "latch.json")
    latch.latch(TOKEN, NOW)
    assert latch.is_latched_for(TOKEN)


@pytest.mark.parametrize("content", [b"{not json", b"", b"[]", b'{"fingerprint": 5}', b"{}"])
def test_corrupt_file_fails_closed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, content: bytes
) -> None:
    path = tmp_path / "latch.json"
    path.write_bytes(content)
    latch = AuthLatch(path)
    with caplog.at_level(logging.DEBUG):
        assert latch.is_latched_for(TOKEN)
        assert latch.is_latched_for(OTHER)
    assert "corrupt" in caplog.text
    if content:
        assert content.decode() not in caplog.text


def test_unreadable_file_fails_closed(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "latch.json"
    path.mkdir()
    with caplog.at_level(logging.DEBUG):
        assert AuthLatch(path).is_latched_for(TOKEN)
    assert "unreadable" in caplog.text
    [record] = caplog.records
    assert record.levelno == logging.ERROR
    # Only the exception type is logged: no path, no contents.
    assert record.getMessage() in {
        "auth latch unreadable (IsADirectoryError); treating as latched",
        "auth latch unreadable (PermissionError); treating as latched",
    }
    assert str(tmp_path) not in caplog.text


def test_deeply_nested_file_fails_closed(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    path = tmp_path / "latch.json"
    path.write_bytes(b"[" * 200000)
    with caplog.at_level(logging.DEBUG):
        assert AuthLatch(path).is_latched_for(TOKEN)
    assert "corrupt" in caplog.text


@pytest.mark.skipif(not hasattr(os, "O_DIRECTORY"), reason="no O_DIRECTORY on this platform")
def test_latch_fsyncs_parent_directory_after_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_fsync = os.fsync
    synced: list[bool] = []  # True for a directory

    def recording_fsync(fd: int) -> None:
        synced.append(stat.S_ISDIR(os.fstat(fd).st_mode))
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", recording_fsync)
    AuthLatch(tmp_path / "latch.json").latch(TOKEN, NOW)
    assert synced == [False, True]


def test_interrupted_write_keeps_old_file_and_leaves_no_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "latch.json"
    latch = AuthLatch(path)
    latch.latch(TOKEN, NOW)
    before = path.read_bytes()

    def boom(src: object, dst: object) -> None:
        raise OSError("simulated crash")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="simulated crash"):
        latch.latch(OTHER, NOW)
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["latch.json"]


def test_default_path() -> None:
    assert auth.DEFAULT_LATCH_PATH == Path("/var/lib/hapanel/auth-latch.json")


def test_token_expiry_valid() -> None:
    exp = int((NOW + timedelta(days=180)).timestamp())
    assert token_expiry(make_jwt({"exp": exp})) == NOW + timedelta(days=180)


@pytest.mark.parametrize(
    "token",
    [
        make_jwt({"iss": "abc"}),
        make_jwt({"exp": "soon"}),
        make_jwt({"exp": True}),
        make_jwt({"exp": 10**30}),
        "aaa.!!!notbase64!!!.ccc",
        f"aaa.{_b64(b'not json')}.ccc",
        f"aaa.{_b64(b'[1, 2]')}.ccc",
        "plainstring",
        "",
        "a.b",
    ],
)
def test_token_expiry_unreadable_is_none(token: str) -> None:
    assert token_expiry(token) is None
    assert days_until_expiry(token, NOW) is None


@pytest.mark.parametrize(("days", "show_banner"), [(31, False), (30, True), (0, True)])
def test_days_until_expiry(days: int, show_banner: bool) -> None:
    token = make_jwt({"exp": int((NOW + timedelta(days=days)).timestamp())})
    remaining = days_until_expiry(token, NOW)
    assert remaining == days
    assert (remaining <= BANNER_DAYS) is show_banner


def test_expired_token_is_negative() -> None:
    token = make_jwt({"exp": int((NOW - timedelta(hours=1)).timestamp())})
    remaining = days_until_expiry(token, NOW)
    assert remaining is not None
    assert remaining < 0


def test_token_never_in_logs_or_repr(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    jwt = make_jwt({"exp": 1})
    path = tmp_path / "latch.json"
    latch = AuthLatch(path)
    with caplog.at_level(logging.DEBUG):
        latch.latch(jwt, NOW)
        latch.is_latched_for(jwt)
        path.write_text("garbage")
        latch.is_latched_for(jwt)
        token_expiry("x.y.z")
        latch.clear()
    for text in (caplog.text, repr(latch)):
        assert jwt not in text
