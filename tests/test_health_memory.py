"""Memory readers and the periodic HealthReporter, on fixture files and injected clocks."""

import asyncio
import logging
from pathlib import Path

import pytest

from fakeha import FakeHA
from hapanel.engine.ha.conn import HAConnection
from hapanel.engine.ha.supervisor import ConnState
from hapanel.engine.health import (
    MEMORY_TARGET_BYTES,
    CgroupMemory,
    HealthCounters,
    HealthReporter,
    read_cgroup_memory,
    read_rss_bytes,
)

SERVICE = "system.slice/hapanel.service"


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="ascii")
    return path


def cgroup_fixture(tmp_path: Path, current: str | None = "1000\n", peak: str | None = "2000\n"):
    root = tmp_path / "cg"
    proc = write(tmp_path / "cgroup", f"0::/{SERVICE}\n")
    if current is not None:
        write(root / SERVICE / "memory.current", current)
    if peak is not None:
        write(root / SERVICE / "memory.peak", peak)
    root.mkdir(exist_ok=True)
    return proc, root


def test_rss_from_vmrss(tmp_path: Path) -> None:
    status = write(tmp_path / "status", "Name:\tx\nVmRSS:\t   1234 kB\nThreads:\t3\n")
    assert read_rss_bytes(status) == 1234 * 1024


@pytest.mark.parametrize(
    "text",
    ["Name:\tx\n", "VmRSS:\tabc kB\n", "VmRSS:\t12 MB\n", "VmRSS:\t12\n", "VmRSS:\t-5 kB\n", ""],
)
def test_rss_bad_content_is_none(tmp_path: Path, text: str) -> None:
    assert read_rss_bytes(write(tmp_path / "status", text)) is None


def test_rss_missing_file_is_none(tmp_path: Path) -> None:
    assert read_rss_bytes(tmp_path / "nope") is None


def test_cgroup_v2_line(tmp_path: Path) -> None:
    proc, root = cgroup_fixture(tmp_path)
    assert read_cgroup_memory(proc, root) == CgroupMemory(1000, 2000)


def test_cgroup_v2_line_among_v1_lines(tmp_path: Path) -> None:
    proc, root = cgroup_fixture(tmp_path)
    write(proc, f"12:memory:/old\n0::/{SERVICE}\n")
    assert read_cgroup_memory(proc, root) == CgroupMemory(1000, 2000)


def test_cgroup_v1_only_is_none(tmp_path: Path) -> None:
    proc, root = cgroup_fixture(tmp_path)
    write(proc, "12:memory:/x\n1:name=systemd:/x\n")
    assert read_cgroup_memory(proc, root) == CgroupMemory(None, None)


def test_cgroup_namespace_root_reads_root_files(tmp_path: Path) -> None:
    root = tmp_path / "cg"
    write(root / "memory.current", "77\n")
    proc = write(tmp_path / "cgroup", "0::/\n")
    assert read_cgroup_memory(proc, root) == CgroupMemory(77, None)


def test_cgroup_missing_peak(tmp_path: Path) -> None:
    proc, root = cgroup_fixture(tmp_path, peak=None)
    assert read_cgroup_memory(proc, root) == CgroupMemory(1000, None)


@pytest.mark.parametrize("bad", ["abc\n", "-1\n", "1.5\n", "max\n", ""])
def test_cgroup_garbage_value_is_none(tmp_path: Path, bad: str) -> None:
    proc, root = cgroup_fixture(tmp_path, current=bad, peak=bad)
    assert read_cgroup_memory(proc, root) == CgroupMemory(None, None)


def test_cgroup_missing_proc_file(tmp_path: Path) -> None:
    assert read_cgroup_memory(tmp_path / "nope", tmp_path) == CgroupMemory(None, None)


@pytest.mark.parametrize(
    "line", ["0::/../secret", f"0::/{SERVICE}/../../../secret", "0::relative", "0::", "garbage"]
)
def test_cgroup_path_traversal_refused(tmp_path: Path, line: str) -> None:
    root = tmp_path / "cg"
    root.mkdir()
    write(tmp_path / "secret" / "memory.current", "999\n")
    write(root / "memory.current", "5\n")
    proc = write(tmp_path / "cgroup", line + "\n")
    assert read_cgroup_memory(proc, root) == CgroupMemory(None, None)


def test_cgroup_symlink_out_of_root_refused(tmp_path: Path) -> None:
    root = tmp_path / "cg"
    root.mkdir()
    outside = tmp_path / "outside"
    write(outside / "memory.current", "999\n")
    try:
        (root / "link").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available here")
    proc = write(tmp_path / "cgroup", "0::/link\n")
    assert read_cgroup_memory(proc, root) == CgroupMemory(None, None)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def reporter_rig(tmp_path: Path, counters: HealthCounters, stop_after: int):
    clock = Clock()
    sleeps: list[float] = []
    proc, root = cgroup_fixture(tmp_path)
    status = write(tmp_path / "status", "VmRSS:\t10 kB\n")

    async def sleep(seconds: float) -> None:
        if len(sleeps) >= stop_after:
            raise asyncio.CancelledError
        sleeps.append(seconds)
        clock.now += seconds

    rep = HealthReporter(
        counters,
        sleep=sleep,
        monotonic=clock,
        proc_status=status,
        proc_cgroup=proc,
        cgroup_root=root,
    )
    return rep, sleeps


async def test_reporter_lines_in_order_and_stops_on_cancel(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    counters = HealthCounters()
    counters.on_state(ConnState.CONNECTED)
    counters.on_closed("http_401")
    rep, sleeps = reporter_rig(tmp_path, counters, stop_after=2)
    caplog.set_level(logging.INFO, logger="hapanel.engine.health")
    with pytest.raises(asyncio.CancelledError):
        await rep.run()
    lines = [r.getMessage() for r in caplog.records]
    assert [ln.split()[1] for ln in lines] == [
        "event=start",
        "event=report",
        "event=report",
        "event=stop",
    ]
    assert sleeps == [1800.0, 1800.0]
    assert "uptime=0" in lines[0]
    assert "uptime=1800" in lines[1]
    assert "uptime=3600" in lines[2]
    last = lines[3]
    assert "rss=10240" in last
    assert "memory_current=1000" in last
    assert "memory_peak=2000" in last
    assert f"memory_target={MEMORY_TARGET_BYTES}" in last
    assert "connects=1" in last
    assert "auth_failures=1" in last
    assert "disconnects=http_401:1" in last


async def test_reporter_unreadable_memory_logs_none(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    clock = Clock()

    async def sleep(seconds: float) -> None:
        raise asyncio.CancelledError

    rep = HealthReporter(
        HealthCounters(),
        sleep=sleep,
        monotonic=clock,
        proc_status=tmp_path / "x",
        proc_cgroup=tmp_path / "y",
        cgroup_root=tmp_path,
    )
    caplog.set_level(logging.INFO, logger="hapanel.engine.health")
    with pytest.raises(asyncio.CancelledError):
        await rep.run()
    first = caplog.records[0].getMessage()
    assert "rss=none memory_current=none memory_peak=none" in first
    assert "disconnects=none" in first


async def test_reporter_logs_no_token_url_or_user(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rep, _ = reporter_rig(tmp_path, HealthCounters(), stop_after=1)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(asyncio.CancelledError):
        await rep.run()
    text = caplog.text.lower()
    for word in ("token", "http://", "https://", "ws://", "wss://", "user", "bearer"):
        assert word not in text


def test_cgroup_non_ascii_bytes_is_none(tmp_path: Path) -> None:
    proc, root = cgroup_fixture(tmp_path)
    (root / SERVICE / "memory.current").write_bytes(b"\xff\xfe\n")
    assert read_cgroup_memory(proc, root) == CgroupMemory(None, 2000)


async def test_health_line_stays_parseable_with_hostile_command_error_code(
    tmp_path: Path,
) -> None:
    from test_health_counters import Rig

    fake = FakeHA()
    await fake.start()
    try:
        fake.reject = lambda data: (
            ("bad code\nx=1,y:z", "m") if data["type"] == "get_config" else None
        )

        async def on_connected(conn: HAConnection) -> None:
            await conn.send_command("get_config")

        rig = Rig(fake.url, tmp_path)
        await rig.run(on_connected)
    finally:
        await fake.stop()
    proc, root = cgroup_fixture(tmp_path)
    rep = HealthReporter(
        rig.counters,
        proc_status=write(tmp_path / "status", "VmRSS:\t10 kB\n"),
        proc_cgroup=proc,
        cgroup_root=root,
    )
    line = rep.line("report")
    assert "\n" not in line
    tokens = line.split()
    assert tokens[0] == "health"
    assert all(token.count("=") == 1 for token in tokens[1:])
    assert "disconnects=CommandError:invalid:1" in tokens
