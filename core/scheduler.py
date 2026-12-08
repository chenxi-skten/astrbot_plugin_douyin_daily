"""Daily scheduling, run locking, and limit enforcement."""

from __future__ import annotations

import asyncio
import random
import zoneinfo
from datetime import date, datetime, timedelta
from typing import Any, Callable

from astrbot.api import logger

from .config import DailyState, PluginConfig, PluginSettings
from .models import VideoItem


def pick_videos(videos: list[VideoItem], count: int) -> list[VideoItem]:
    """Choose which videos to share, keeping feed order.

    Random sampling is avoided so the report stays readable: the first
    ``count`` distinct videos are taken in the order they were browsed.

    Args:
        videos: All videos collected during the run.
        count: How many to share.

    Returns:
        At most ``count`` videos, de-duplicated by work id.
    """
    if count <= 0:
        return []
    seen: set[str] = set()
    picked: list[VideoItem] = []
    for item in videos:
        if item.aweme_id in seen:
            continue
        seen.add(item.aweme_id)
        picked.append(item)
        if len(picked) >= count:
            break
    return picked


def next_run_at(
    now: datetime, hour: int, minute: int
) -> datetime:
    """Return the next occurrence of ``hour:minute`` strictly after ``now``.

    Args:
        now: Timezone-aware current time.
        hour: Target hour.
        minute: Target minute.

    Returns:
        The next scheduled instant.
    """
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


class DailyScheduler:
    """Run the daily job once per day at the configured time.

    Startup never backfills a missed slot: the first wait target is always
    strictly in the future.
    """

    def __init__(
        self,
        config: PluginConfig,
        runner: Callable[[str], Any],
        *,
        tz_name: str | None = None,
    ):
        self.config = config
        self.runner = runner
        self.tz = zoneinfo.ZoneInfo(tz_name) if tz_name else zoneinfo.ZoneInfo("Asia/Shanghai")
        self._task: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        self._stopping = False
        self.last_error: str = ""

    # -- lifecycle --------------------------------------------------------

    def start(self) -> None:
        """Start the background loop when scheduling is enabled."""
        settings = self.config.settings()
        if not settings.enabled:
            logger.info("抖音日报: 定时任务未启用")
            return
        if self._task is not None and not self._task.done():
            return
        self._stopping = False
        self._task = asyncio.create_task(self._loop(), name="douyin-daily-scheduler")
        hour, minute = settings.schedule_time
        logger.info(f"抖音日报: 定时任务已启动, 每天 {hour:02d}:{minute:02d} 执行")

    async def stop(self) -> None:
        """Cancel the background loop."""
        self._stopping = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    # -- loop -------------------------------------------------------------

    async def _loop(self) -> None:
        """Sleep until the next slot, run once, repeat."""
        while not self._stopping:
            settings = self.config.settings()
            hour, minute = settings.schedule_time
            now = datetime.now(self.tz)
            target = next_run_at(now, hour, minute)
            wait = (target - now).total_seconds()
            logger.info(
                f"抖音日报: 下次执行时间 {target:%Y-%m-%d %H:%M} (等待 {wait:.0f} 秒)"
            )
            try:
                await asyncio.sleep(wait)
            except asyncio.CancelledError:
                raise
            if self._stopping:
                return
            await self.run_once("定时")

    # -- execution --------------------------------------------------------

    def today(self) -> str:
        """Current local date as an ISO string."""
        return datetime.now(self.tz).date().isoformat()

    def _state(self) -> DailyState:
        return self.config.load_state(self.today())

    def remaining_runs(self) -> int:
        """How many runs are still allowed today."""
        settings = self.config.settings()
        state = self._state()
        return max(0, settings.max_runs_per_day - state.runs)

    def remaining_comments(self) -> int:
        """How many comments are still allowed today."""
        settings = self.config.settings()
        state = self._state()
        return max(0, settings.comment_max_per_day - state.comments)

    def record_comment(self) -> None:
        """Increment today's comment counter and persist it."""
        state = self._state()
        state.comments += 1
        self.config.save_state(state)

    async def run_once(self, trigger: str = "定时") -> dict[str, Any]:
        """Execute one run, honouring the lock and the daily cap.

        Args:
            trigger: Human-readable reason, used in logs and reports.

        Returns:
            A summary dict with at least ``status`` and ``reason`` keys.
        """
        if self._lock.locked():
            logger.info(f"抖音日报: 已有任务在运行, 跳过本次{trigger}触发")
            return {"status": "busy", "reason": "已有任务在运行"}

        async with self._lock:
            settings = self.config.settings()
            state = self._state()
            if state.runs >= settings.max_runs_per_day:
                message = (
                    f"今日执行次数已达上限 ({state.runs}/{settings.max_runs_per_day})"
                )
                logger.info(f"抖音日报: {message}")
                return {"status": "limit", "reason": message}

            state.runs += 1
            self.config.save_state(state)
            logger.info(f"抖音日报: 开始{trigger}执行 (今日第 {state.runs} 次)")

            try:
                result = await self.runner(trigger)
            except Exception as exc:  # noqa: BLE001 - never kill the loop
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("抖音日报: 执行失败")
                return {"status": "error", "reason": self.last_error}
            if isinstance(result, dict):
                return result
            return {"status": "ok", "reason": ""}
