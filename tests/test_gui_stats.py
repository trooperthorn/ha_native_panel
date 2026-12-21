"""The panel's bench counters (E23): windows, sampling, loop lag and the health line."""

import asyncio
import logging
from pathlib import Path

import pytest

from hapanel.engine.config import Config
from hapanel.engine.health import (
    LATENCY_EVERY,
    GuiStats,
    HealthCounters,
    HealthReporter,
    LoopTick,
    run_ticker,
)
from hapanel.engine.present.frame import UiFrame
from hapanel.engine.runtime import PanelRuntime
from hapanel.engine.switches import Switches

SCENARIO = Path(__file__).parent / "fixtures" / "scenarios" / "overview-synthetic"
EMPTY = (
    "frames=0 deltas=0 max_batch_ms=none build_ms=none"
    " latency_ms=none latency_samples=0 loop_lag_ms=none"
)


def test_take_gives_the_maxima_and_starts_a_new_window() -> None:
    stats = GuiStats()
    assert stats.on_frame(0, 0.25, build=True) is False
    stats.on_frame(3, 0.002, build=False)
    stats.on_frame(2, 0.0015, build=False)
    stats.on_latency(0.040)
    stats.on_latency(0.030)
    stats.on_loop_lag(0.0)
    stats.on_loop_lag(0.7)
    assert stats.take() == (
        "frames=3 deltas=5 max_batch_ms=2.0 build_ms=250.0"
        " latency_ms=40.0 latency_samples=2 loop_lag_ms=700.0"
    )
    assert stats.take() == EMPTY


def test_one_delta_frame_in_fifty_is_sampled_and_other_frames_never() -> None:
    stats = GuiStats()
    picks = [stats.on_frame(1, 0.0, build=False) for _ in range(LATENCY_EVERY * 2)]
    assert [i for i, pick in enumerate(picks, start=1) if pick] == [50, 100]
    for _ in range(LATENCY_EVERY):
        assert stats.on_frame(0, 0.0, build=False) is False


def test_the_shadow_line_has_no_gui_fields_and_the_panel_line_ends_with_them() -> None:
    plain = HealthReporter(HealthCounters()).line("start")
    assert plain.endswith("disconnects=none")
    line = HealthReporter(HealthCounters(), gui=GuiStats()).line("start")
    assert line.endswith(f"disconnects=none {EMPTY}")


async def test_the_ticker_reports_how_late_each_wake_was() -> None:
    now = 0.0
    waits = iter([1.0, 1.8, 0.9])
    lags: list[float] = []

    async def sleep(_seconds: float) -> None:
        nonlocal now
        step = next(waits, None)
        if step is None:
            raise asyncio.CancelledError
        now += step

    with pytest.raises(asyncio.CancelledError):
        await run_ticker(LoopTick(), lambda: now, sleep, on_lag=lags.append)
    assert lags == pytest.approx([0.0, 0.8, 0.0])


@pytest.mark.parametrize("with_stats", [True, False])
def test_the_panel_logs_health_lines_only_with_stats(
    with_stats: bool, caplog: pytest.LogCaptureFixture
) -> None:
    class Sink:
        def on_frame(self, frame: UiFrame) -> None:
            pass

    switches = Switches(True, True, True, True, None, SCENARIO)
    runtime = PanelRuntime(
        Config(), switches, None, Sink(), stats=GuiStats() if with_stats else None
    )
    with caplog.at_level(logging.INFO, logger="hapanel.engine.health"):
        runtime.start()
        runtime.stop()
    lines = [r.getMessage() for r in caplog.records if r.getMessage().startswith("health ")]
    events = [line.split()[1] for line in lines]
    assert events == (["event=start", "event=stop"] if with_stats else [])
    assert all("loop_lag_ms=" in line for line in lines)
