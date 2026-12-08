"""Daily Douyin recommend-feed digest for AstrBot.

The plugin reuses the Douyin login credential written by
``astrbot_plugin_parser``; it never performs its own login flow.
"""

from __future__ import annotations

import random
from typing import Any

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star
from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.core.star.filter.command import GreedyStr

from .core.browser import DouyinBrowser, RiskStop
from .core.comment import CommentRejected, generate_comment
from .core.config import PLUGIN_NAME, PluginConfig
from .core.models import (
    RISK_LABELS,
    BrowseResult,
    CommentOutcome,
    PendingComment,
    RiskKind,
    VideoItem,
)
from .core.report import (
    Notifier,
    build_confirm_prompt,
    build_report,
)
from .core.scheduler import DailyScheduler, pick_videos

COMMAND = "抖音日报"


class DouyinDailyPlugin(Star):
    """Schedule, browse, and share a daily Douyin digest."""

    def __init__(self, context: Context, config: AstrBotConfig):
        super().__init__(context)
        self.context = context
        self.cfg = PluginConfig(config, context)
        self.notifier = Notifier(context, self.cfg)
        self.scheduler = DailyScheduler(self.cfg, self._run_daily)
        self._pending: dict[int, PendingComment] = {}
        self._admin_umo: str = ""

    async def initialize(self) -> None:
        """Start the background schedule when the plugin loads."""
        self.scheduler.start()

    async def terminate(self) -> None:
        """Stop the schedule when the plugin unloads."""
        await self.scheduler.stop()

    # -- helpers ----------------------------------------------------------

    def _remember_admin(self, event: AstrMessageEvent) -> None:
        """Remember the admin's private conversation for risk alerts."""
        try:
            if not event.is_private_chat():
                return
        except Exception:  # noqa: BLE001 - older adapters lack the helper
            pass
        umo = getattr(event, "unified_msg_origin", "")
        if umo:
            self._admin_umo = umo

    async def _notify(self, text: str) -> None:
        """Send an admin notice to the remembered or configured target."""
        if self._admin_umo:
            try:
                from astrbot.api.event import MessageChain

                await self.context.send_message(
                    self._admin_umo, MessageChain().message(text)
                )
                return
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"抖音日报: 私聊通知失败: {exc}")
        await self.notifier.to_admin(text)

    def _browser(self, settings: Any) -> DouyinBrowser:
        """Build a browser session sharing the parser's proxy and cookies."""
        return DouyinBrowser(
            credential=self.cfg.read_credential(),
            proxy=self.cfg.resolve_proxy(),
            headless=settings.headless,
            page_timeout=settings.page_timeout,
        )

    # -- business flow ----------------------------------------------------

    async def _run_daily(self, trigger: str) -> dict[str, Any]:
        """Browse the feed, share picks, and optionally comment."""
        settings = self.cfg.settings()
        credential = self.cfg.read_credential()
        if not credential:
            message = "未找到抖音登录凭证，请先发送「解析登录 抖音」完成扫码登录。"
            logger.warning(f"抖音日报: {message}")
            await self._notify(f"【抖音日报】{message}")
            return {"status": "no_credential", "reason": message}

        state = self.cfg.load_state(self.scheduler.today())
        run_index = state.runs

        browser = self._browser(settings)
        result: BrowseResult = await browser.browse(
            count=settings.video_count,
            dwell_low=settings.dwell_low,
            dwell_high=settings.dwell_high,
        )

        if result.risk is not None:
            await self.notifier.risk_alert(result.risk, result.error)
            report = build_report(
                result.videos,
                [],
                settings=settings,
                trigger=trigger,
                run_index=run_index,
                risk=result.risk,
                error=result.error,
            )
            await self.notifier.to_target(report)
            return {
                "status": "risk",
                "reason": str(result.risk),
                "videos": len(result.videos),
            }

        if result.error:
            await self._notify(f"【抖音日报】浏览失败：{result.error[:150]}")
            return {"status": "error", "reason": result.error}

        picked = pick_videos(result.videos, settings.pick_count)
        report = build_report(
            result.videos,
            picked,
            settings=settings,
            trigger=trigger,
            run_index=run_index,
        )
        await self.notifier.to_target(report)

        commented = await self._handle_comments(settings, picked)
        return {
            "status": "ok",
            "reason": "",
            "videos": len(result.videos),
            "picked": len(picked),
            "comments": commented,
        }

    async def _handle_comments(self, settings: Any, picked: list[VideoItem]) -> int:
        """Generate and post comments according to the configured mode.

        Returns:
            How many comments were actually posted.
        """
        if not settings.comment_enabled or not picked:
            return 0

        budget = self.scheduler.remaining_comments()
        if budget <= 0:
            logger.info("抖音日报: 今日评论次数已达上限")
            return 0

        umo = settings.share_target or self._admin_umo
        targets = picked[:budget]

        if settings.comment_mode == "confirm":
            pending: list[PendingComment] = []
            for index, item in enumerate(targets, start=1):
                try:
                    text = await generate_comment(self.context, umo, item.title)
                except CommentRejected as exc:
                    logger.warning(f"抖音日报: 评论被规则拒绝（{exc}），跳过 {item.aweme_id}")
                    continue
                pending.append(
                    PendingComment(
                        index=index,
                        aweme_id=item.aweme_id,
                        video_title=item.title,
                        video_url=item.url,
                        text=text,
                    )
                )
            if not pending:
                return 0
            self._pending = {item.index: item for item in pending}
            await self._notify(build_confirm_prompt(pending))
            return 0

        # auto mode
        posted = 0
        browser = self._browser(settings)
        for position, item in enumerate(targets):
            if self.scheduler.remaining_comments() <= 0:
                break
            try:
                text = await generate_comment(self.context, umo, item.title)
            except CommentRejected as exc:
                logger.warning(f"抖音日报: 评论被规则拒绝（{exc}），跳过 {item.aweme_id}")
                continue
            ok, detail = await browser.post_comment(item.aweme_id, text)
            if ok:
                self.scheduler.record_comment()
                posted += 1
                logger.info(f"抖音日报: 已评论 {item.aweme_id}")
            else:
                logger.warning(f"抖音日报: 评论 {item.aweme_id} 失败: {detail}")
                if "风控" in detail:
                    await self.notifier.risk_alert(RiskKind.RATE_LIMIT, detail)
                    break
            if position < len(targets) - 1:
                await _sleep(settings.comment_interval())
        return posted

    async def _post_pending(self, indexes: list[int]) -> list[CommentOutcome]:
        """Post the comments the admin approved."""
        settings = self.cfg.settings()
        browser = self._browser(settings)
        outcomes: list[CommentOutcome] = []
        for position, index in enumerate(indexes):
            item = self._pending.get(index)
            if item is None:
                continue
            if self.scheduler.remaining_comments() <= 0:
                outcomes.append(
                    CommentOutcome(item.aweme_id, False, "今日评论次数已达上限")
                )
                continue
            ok, detail = await browser.post_comment(item.aweme_id, item.text)
            if ok:
                self.scheduler.record_comment()
                self._pending.pop(index, None)
            outcomes.append(CommentOutcome(item.aweme_id, ok, detail))
            if position < len(indexes) - 1:
                await _sleep(settings.comment_interval())
        return outcomes

    # -- commands ---------------------------------------------------------

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command(COMMAND)
    async def douyin_daily(self, event: AstrMessageEvent, args: GreedyStr):
        """Handle ``抖音日报 <子指令>``."""
        self._remember_admin(event)
        action = (str(args or "")).strip()

        if action in {"绑定", "绑定会话"}:
            umo = getattr(event, "unified_msg_origin", "")
            if not umo:
                yield event.plain_result("无法获取当前会话标识，绑定失败。")
                return
            self.cfg.save_share_target(umo)
            yield event.plain_result(f"已把抖音日报绑定到当前会话：\n{umo}")
            return

        if action in {"状态", ""}:
            yield event.plain_result(self._status_text())
            return

        if action == "开启":
            self._set_enabled(True)
            self.scheduler.start()
            yield event.plain_result("抖音日报已开启。")
            return

        if action == "关闭":
            self._set_enabled(False)
            await self.scheduler.stop()
            yield event.plain_result("抖音日报已关闭，手动「立即执行」仍可用。")
            return

        if action in {"立即执行", "执行"}:
            remaining = self.scheduler.remaining_runs()
            if remaining <= 0:
                yield event.plain_result(
                    f"今日执行次数已达上限（{self.cfg.settings().max_runs_per_day} 次）。"
                )
                return
            yield event.plain_result("收到，开始刷抖音推荐流，可能需要几分钟…")
            result = await self.scheduler.run_once("手动")
            status = result.get("status")
            if status == "busy":
                yield event.plain_result("已有任务在运行，请稍后再试。")
            elif status == "limit":
                yield event.plain_result(result.get("reason", "已达上限"))
            elif status == "no_credential":
                yield event.plain_result(
                    "未找到抖音登录凭证，请先发送「解析登录 抖音」完成扫码登录。"
                )
            elif status == "risk":
                yield event.plain_result(
                    f"已因风控停止：{RISK_LABELS.get(RiskKind(str(result.get('reason'))), '异常')}"
                )
            elif status == "error":
                yield event.plain_result(f"执行失败：{result.get('reason', '')[:150]}")
            return

        yield event.plain_result(
            "用法：抖音日报 [立即执行|状态|开启|关闭|绑定]"
        )

    @filter.permission_type(filter.PermissionType.ADMIN)
    @filter.command("确认评论")
    async def confirm_comment(self, event: AstrMessageEvent, args: GreedyStr):
        """Handle ``确认评论 <编号>``."""
        self._remember_admin(event)
        raw = str(args or "").replace("，", " ").replace(",", " ").strip()
        if not raw:
            if not self._pending:
                yield event.plain_result("当前没有待确认的评论。")
                return
            yield event.plain_result(build_confirm_prompt(list(self._pending.values())))
            return

        indexes: list[int] = []
        for token in raw.split():
            if token.isdigit():
                indexes.append(int(token))
        if not indexes:
            yield event.plain_result("请回复编号，例如「确认评论 1」。")
            return

        unknown = [i for i in indexes if i not in self._pending]
        if unknown:
            yield event.plain_result(
                f"编号 {', '.join(str(i) for i in unknown)} 不在待确认列表里。"
            )
            return

        outcomes = await self._post_pending(indexes)
        lines: list[str] = []
        for outcome in outcomes:
            if outcome.posted:
                lines.append(f"✅ {outcome.aweme_id} 已发表评论")
            else:
                lines.append(f"❌ {outcome.aweme_id} 失败：{outcome.detail}")
        yield event.plain_result("\n".join(lines) or "没有可执行的评论。")

    # -- config helpers ---------------------------------------------------

    def _set_enabled(self, value: bool) -> None:
        """Write the enabled flag back to the plugin config."""
        raw = self.cfg.raw
        if isinstance(raw, dict):
            raw["enabled"] = value
            save = getattr(raw, "save_config", None)
            if callable(save):
                save()

    def _status_text(self) -> str:
        """Render the current status for ``抖音日报 状态``."""
        settings = self.cfg.settings()
        state = self.cfg.load_state(self.scheduler.today())
        hour, minute = settings.schedule_time
        credential = self.cfg.read_credential()
        proxy = self.cfg.resolve_proxy()

        lines = [
            "📺 抖音日报状态",
            f"开关：{'开启' if settings.enabled else '关闭'}",
            f"定时：每天 {hour:02d}:{minute:02d}",
            f"今日执行：{state.runs}/{settings.max_runs_per_day}",
            f"今日评论：{state.comments}/{settings.comment_max_per_day}",
            f"评论模式：{settings.comment_mode}",
            f"绑定会话：{settings.share_target or '未绑定'}",
            f"登录凭证：{'已找到' if credential else '缺失'}",
            f"代理：{proxy or '直连'}",
        ]
        if settings.comment_enabled and self._pending:
            lines.append(f"待确认评论：{len(self._pending)} 条")
        return "\n".join(lines)


async def _sleep(seconds: float) -> None:
    """Sleep helper kept separate for easy patching in tests."""
    import asyncio

    await asyncio.sleep(seconds)
