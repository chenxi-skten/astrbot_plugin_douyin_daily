"""Offline tests for scheduling, the run lock, and daily limits."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from core.config import DailyState
from core.scheduler import DailyScheduler, next_run_at, pick_videos
from core.models import VideoItem


class FakeContext:
    def get_config(self) -> dict:
        return {"admins_id": []}

    def get_registered_star(self, name: str):
        return None


def make_scheduler(raw: dict | None = None, runner=None) -> DailyScheduler:
    from core.config import PluginConfig

    cfg = PluginConfig(raw or {}, FakeContext())
    return DailyScheduler(cfg, runner or _noop, tz_name="Asia/Shanghai")


async def _noop(trigger: str) -> dict:
    return {"status": "ok"}


# -- next_run_at ----------------------------------------------------------


def test_next_run_at_today_when_before_slot() -> None:
    now = datetime(2026, 3, 1, 8, 0, tzinfo=_tz())
    assert next_run_at(now, 21, 0) == datetime(2026, 3, 1, 21, 0, tzinfo=_tz())


def test_next_run_at_tomorrow_when_slot_passed() -> None:
    now = datetime(2026, 3, 1, 22, 0, tzinfo=_tz())
    assert next_run_at(now, 21, 0) == datetime(2026, 3, 2, 21, 0, tzinfo=_tz())


def test_next_run_at_is_strictly_future() -> None:
    """A slot equal to now must roll to the next day, never fire immediately."""
    now = datetime(2026, 3, 1, 21, 0, tzinfo=_tz())
    target = next_run_at(now, 21, 0)
    assert target > now
    assert target == datetime(2026, 3, 2, 21, 0, tzinfo=_tz())


def _tz():
    import zoneinfo

    return zoneinfo.ZoneInfo("Asia/Shanghai")


# -- pick_videos ----------------------------------------------------------


def _videos(n: int) -> list[VideoItem]:
    return [VideoItem(aweme_id=str(i), title=f"t{i}") for i in range(n)]


def test_pick_videos_takes_first_n() -> None:
    picked = pick_videos(_videos(5), 3)
    assert [v.aweme_id for v in picked] == ["0", "1", "2"]


def test_pick_videos_deduplicates() -> None:
    videos = [VideoItem("a"), VideoItem("a"), VideoItem("b")]
    assert [v.aweme_id for v in pick_videos(videos, 5)] == ["a", "b"]


def test_pick_videos_handles_zero_and_empty() -> None:
    assert pick_videos(_videos(3), 0) == []
    assert pick_videos([], 3) == []


def test_pick_videos_returns_fewer_when_not_enough() -> None:
    assert len(pick_videos(_videos(2), 10)) == 2


# -- run lock and limits --------------------------------------------------


@pytest.mark.asyncio
async def test_run_once_respects_daily_cap(data_root: Path) -> None:
    calls: list[str] = []

    async def runner(trigger: str) -> dict:
        calls.append(trigger)
        return {"status": "ok"}

    scheduler = make_scheduler({"schedule": {"max_runs_per_day": 2}}, runner)
    assert (await scheduler.run_once())["status"] == "ok"
    assert (await scheduler.run_once())["status"] == "ok"
    third = await scheduler.run_once()
    assert third["status"] == "limit"
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_run_once_records_counter(data_root: Path) -> None:
    scheduler = make_scheduler({"schedule": {"max_runs_per_day": 5}})
    await scheduler.run_once()
    state = scheduler.config.load_state(scheduler.today())
    assert state.runs == 1


@pytest.mark.asyncio
async def test_run_once_serialises_concurrent_calls(data_root: Path) -> None:
    """Two overlapping triggers must not both execute."""
    started = asyncio.Event()
    release = asyncio.Event()
    active = 0
    peak = 0

    async def runner(trigger: str) -> dict:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        started.set()
        await release.wait()
        active -= 1
        return {"status": "ok"}

    scheduler = make_scheduler({"schedule": {"max_runs_per_day": 5}}, runner)
    first = asyncio.create_task(scheduler.run_once())
    await started.wait()
    second = await scheduler.run_once()
    assert second["status"] == "busy"
    release.set()
    await first
    assert peak == 1


@pytest.mark.asyncio
async def test_run_once_survives_runner_exception(data_root: Path) -> None:
    async def runner(trigger: str) -> dict:
        raise RuntimeError("boom")

    scheduler = make_scheduler({}, runner)
    result = await scheduler.run_once()
    assert result["status"] == "error"
    assert "boom" in result["reason"]


@pytest.mark.asyncio
async def test_remaining_counters(data_root: Path) -> None:
    scheduler = make_scheduler(
        {"schedule": {"max_runs_per_day": 3}, "comment": {"max_per_day": 2}}
    )
    assert scheduler.remaining_runs() == 3
    assert scheduler.remaining_comments() == 2
    scheduler.config.save_state(
        DailyState(day=scheduler.today(), runs=3, comments=1)
    )
    assert scheduler.remaining_runs() == 0
    assert scheduler.remaining_comments() == 1


@pytest.mark.asyncio
async def test_record_comment_increments(data_root: Path) -> None:
    scheduler = make_scheduler({"comment": {"max_per_day": 3}})
    scheduler.record_comment()
    scheduler.record_comment()
    assert scheduler.config.load_state(scheduler.today()).comments == 2


@pytest.mark.asyncio
async def test_remaining_comments_never_negative(data_root: Path) -> None:
    scheduler = make_scheduler({"comment": {"max_per_day": 1}})
    scheduler.config.save_state(DailyState(day=scheduler.today(), comments=5))
    assert scheduler.remaining_comments() == 0


# -- lifecycle ------------------------------------------------------------


@pytest.mark.asyncio
async def test_start_skipped_when_disabled(data_root: Path) -> None:
    scheduler = make_scheduler({"enabled": False})
    scheduler.start()
    assert scheduler._task is None


@pytest.mark.asyncio
async def test_stop_is_idempotent(data_root: Path) -> None:
    scheduler = make_scheduler({"schedule": {"time": "23:59"}})
    scheduler.start()
    await scheduler.stop()
    await scheduler.stop()
    assert scheduler._task is None
