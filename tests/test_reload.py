"""ForcedReload with a fake connection and a fake clock (PLAN.md 4.9)."""

import json
from pathlib import Path
from typing import Any

from hapanel.engine.ha.reload import ForcedReload, ReloadOutcome


class FakeConn:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send_command(self, type_: str, **fields: Any) -> Any:
        self.sent.append((type_, fields))
        return {"views": []}


class FakeSwitches:
    def __init__(self, readonly: bool = False) -> None:
        self.readonly = readonly


class Clock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


def guard(tmp_path: Path, clock: Clock, readonly: bool = False) -> ForcedReload:
    return ForcedReload(FakeSwitches(readonly), tmp_path / "force-reload.json", clock=clock)


async def test_two_requests_within_60s_send_once(tmp_path: Path) -> None:
    conn, clock = FakeConn(), Clock()
    g = guard(tmp_path, clock)
    first, _ = await g.request(conn)
    clock.now += 59.0
    second, _ = await g.request(conn)
    assert (first, second) == (ReloadOutcome.SENT, ReloadOutcome.RATE_LIMITED)
    assert conn.sent == [("lovelace/config", {"force": True})]
    clock.now += 1.0
    third, _ = await g.request(conn)
    assert third is ReloadOutcome.SENT
    assert len(conn.sent) == 2


async def test_persisted_time_survives_new_guard(tmp_path: Path) -> None:
    conn, clock = FakeConn(), Clock()
    await guard(tmp_path, clock).request(conn)
    clock.now += 10.0
    outcome, _ = await guard(tmp_path, clock).request(conn)
    assert outcome is ReloadOutcome.RATE_LIMITED
    assert len(conn.sent) == 1
    saved = json.loads((tmp_path / "force-reload.json").read_text())
    assert saved == {"version": 1, "at": 1_000_000.0}


async def test_missing_file_is_allowed(tmp_path: Path) -> None:
    conn = FakeConn()
    g = guard(tmp_path, Clock())
    outcome, result = await g.request(conn)
    assert outcome is ReloadOutcome.SENT
    assert result == {"views": []}
    assert not g.persisted_unreadable


async def _corrupt_after_start(tmp_path: Path, text: str) -> tuple[ForcedReload, FakeConn]:
    """A guard built on a good file, then the file goes bad while the panel runs."""
    path = tmp_path / "force-reload.json"
    path.write_text(json.dumps({"version": 1, "at": 0}))
    g = guard(tmp_path, Clock(1000.0))
    path.write_text(text)
    return g, FakeConn()


async def test_corrupt_file_refuses_then_is_rewritten(tmp_path: Path) -> None:
    g, conn = await _corrupt_after_start(tmp_path, "{not json")
    outcome, _ = await g.request(conn)
    assert outcome is ReloadOutcome.UNREADABLE
    assert conn.sent == []
    # D36: the file is rewritten with the current time, so the flag clears and the
    # rewrite counts as a forced load: the next request within 60 s is rate limited.
    assert not g.persisted_unreadable
    assert json.loads((tmp_path / "force-reload.json").read_text()) == {"version": 1, "at": 1000.0}
    again, _ = await g.request(conn)
    assert again is ReloadOutcome.RATE_LIMITED
    assert conn.sent == []


async def test_version_2_refuses_and_is_rewritten(tmp_path: Path) -> None:
    g, conn = await _corrupt_after_start(tmp_path, json.dumps({"version": 2, "at": 1.0}))
    outcome, _ = await g.request(conn)
    assert outcome is ReloadOutcome.UNREADABLE
    assert conn.sent == []
    assert not g.persisted_unreadable


async def test_bad_at_value_refuses(tmp_path: Path) -> None:
    g, conn = await _corrupt_after_start(tmp_path, json.dumps({"version": 1, "at": "x"}))
    outcome, _ = await g.request(conn)
    assert outcome is ReloadOutcome.UNREADABLE
    assert conn.sent == []


async def test_corrupt_file_at_startup_is_rewritten(tmp_path: Path) -> None:
    path = tmp_path / "force-reload.json"
    path.write_text("{not json")
    conn = FakeConn()
    g = guard(tmp_path, Clock(1000.0))
    assert not g.persisted_unreadable
    assert json.loads(path.read_text()) == {"version": 1, "at": 1000.0}
    outcome, _ = await g.request(conn)
    assert outcome is ReloadOutcome.RATE_LIMITED
    assert conn.sent == []


async def test_readonly_sends_nothing_and_writes_nothing(tmp_path: Path) -> None:
    conn = FakeConn()
    outcome, _ = await guard(tmp_path, Clock(), readonly=True).request(conn)
    assert outcome is ReloadOutcome.READONLY
    assert conn.sent == []
    assert not (tmp_path / "force-reload.json").exists()


async def test_corrupt_file_unreadable_when_readonly(tmp_path: Path) -> None:
    (tmp_path / "force-reload.json").write_text("{bad")
    conn = FakeConn()
    g = guard(tmp_path, Clock(), readonly=True)
    assert g.persisted_unreadable
    assert conn.sent == []


async def test_huge_at_unreadable(tmp_path: Path) -> None:
    g, conn = await _corrupt_after_start(tmp_path, '{"version":1,"at":1' + "0" * 400 + "}")
    outcome, result = await g.request(conn)
    assert (outcome, result) == (ReloadOutcome.UNREADABLE, None)
    assert conn.sent == []


async def test_future_at_treated_as_clock_step(tmp_path: Path) -> None:
    (tmp_path / "force-reload.json").write_text(json.dumps({"version": 1, "at": 10**9}))
    conn = FakeConn()
    outcome, _ = await guard(tmp_path, Clock(1000.0)).request(conn)
    assert outcome is ReloadOutcome.SENT
    assert len(conn.sent) == 1
    assert json.loads((tmp_path / "force-reload.json").read_text()) == {"version": 1, "at": 1000.0}


async def test_near_future_at_rate_limited(tmp_path: Path) -> None:
    (tmp_path / "force-reload.json").write_text(json.dumps({"version": 1, "at": 1030}))
    conn = FakeConn()
    outcome, _ = await guard(tmp_path, Clock(1000.0)).request(conn)
    assert outcome is ReloadOutcome.RATE_LIMITED
    assert conn.sent == []


async def test_flag_stays_when_the_rewrite_fails(tmp_path: Path, monkeypatch: Any) -> None:
    path = tmp_path / "force-reload.json"
    path.write_text("{not json")

    def boom(src: str, dst: object) -> None:
        raise OSError("disk")

    monkeypatch.setattr("hapanel.engine.ha.reload.os.replace", boom)
    g = guard(tmp_path, Clock(1000.0))
    assert g.persisted_unreadable
    conn = FakeConn()
    outcome, _ = await g.request(conn)
    assert outcome is ReloadOutcome.UNREADABLE
    assert g.persisted_unreadable
    assert conn.sent == []
