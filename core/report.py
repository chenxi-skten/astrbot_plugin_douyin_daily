"""Compose and deliver the daily report and admin notifications."""

from __future__ import annotations

from typing import Any

from astrbot.api import logger

from .config import PluginConfig, PluginSettings
from .models import RISK_LABELS, BrowseResult, PendingComment, RiskKind, VideoItem

RISK_ADVICE: dict[RiskKind, str] = {
    RiskKind.CAPTCHA: "已停止本次任务。请手动打开抖音完成验证后再试。",
    RiskKind.SLIDER: "已停止本次任务。请手动完成滑块验证后再试。",
    RiskKind.RATE_LIMIT: "已停止本次任务。建议今天不要再执行，明天再试。",
    RiskKind.LOGIN_EXPIRED: "登录已失效，请先发送「解析登录 抖音」重新扫码登录。",
    RiskKind.LOGIN_REQUIRED: "未找到登录凭证，请先发送「解析登录 抖音」完成登录。",
    RiskKind.UNKNOWN: "页面状态异常，已停止本次任务。",
}


class Notifier:
    """Send text to the bound conversation and to the admin."""

    def __init__(self, context: Any, config: PluginConfig):
        self.context = context
        self.config = config

    async def _send(self, umo: str, text: str) -> bool:
        """Send a plain-text message, swallowing transport errors."""
        if not umo:
            return False
        try:
            from astrbot.api.event import MessageChain

            chain = MessageChain().message(text)
            await self.context.send_message(umo, chain)
            return True
        except Exception as exc:  # noqa: BLE001 - platform may reject the target
            logger.warning(f"抖音日报: 发送消息到 {umo} 失败: {exc}")
            return False

    async def to_target(self, text: str) -> bool:
        """Send to the conversation bound with ``抖音日报 绑定``."""
        return await self._send(self.config.settings().share_target, text)

    def admin_umo(self) -> str:
        """Build a private-conversation origin for the first configured admin."""
        try:
            admins = self.context.get_config().get("admins_id", []) or []
        except Exception:  # noqa: BLE001
            admins = []
        if not admins:
            return ""
        admin = str(admins[0]).strip()
        if not admin:
            return ""
        # Private chat on the default OneBot platform.
        return f"aiocqhttp:FriendMessage:{admin}"

    async def to_admin(self, text: str) -> bool:
        """Notify the admin privately when the setting allows it."""
        if not self.config.settings().notify_admin:
            return False
        umo = self.admin_umo()
        if not umo:
            logger.warning("抖音日报: 未配置 admins_id, 无法私聊通知管理员")
            return False
        return await self._send(umo, text)

    async def risk_alert(self, kind: RiskKind, detail: str = "") -> None:
        """Tell the admin why the run stopped and what to do."""
        label = RISK_LABELS.get(kind, "异常")
        advice = RISK_ADVICE.get(kind, RISK_ADVICE[RiskKind.UNKNOWN])
        text = f"【抖音日报】{label}，{advice}"
        if detail:
            text += f"\n详情：{detail[:120]}"
        await self.to_admin(text)


def build_report(
    videos: list[VideoItem],
    picked: list[VideoItem],
    *,
    settings: PluginSettings,
    trigger: str,
    run_index: int,
    risk: RiskKind | None = None,
    error: str = "",
) -> str:
    """Render the daily report text.

    Args:
        videos: Everything browsed this run.
        picked: The subset being shared.
        settings: Current settings, used for the header.
        trigger: Why the run started.
        run_index: Which run of the day this is.
        risk: Stop reason, if the run ended early.
        error: Failure detail, if any.

    Returns:
        The message body.
    """
    lines: list[str] = ["📺 抖音日报", ""]
    lines.append(f"触发：{trigger} · 今日第 {run_index} 次 · 共刷到 {len(videos)} 条")

    if risk is not None:
        lines.append(f"⚠️ 提前结束：{RISK_LABELS.get(risk, '异常')}")
    elif error:
        lines.append(f"⚠️ 异常：{error[:100]}")

    if not picked:
        lines.append("")
        lines.append("本次没有可分享的视频。")
        return "\n".join(lines)

    lines.append("")
    lines.append(f"精选 {len(picked)} 条：")
    lines.append("")
    for index, item in enumerate(picked, start=1):
        lines.append(item.summary_line(index))
        lines.append("")

    if settings.comment_enabled:
        lines.append("（评论模式：" + ("需确认" if settings.comment_mode == "confirm" else "自动") + "）")
    return "\n".join(lines).rstrip()


def build_confirm_prompt(pending: list[PendingComment]) -> str:
    """Render the confirmation request for ``confirm`` comment mode."""
    if not pending:
        return ""
    lines = ["💬 待确认评论", "", "回复「确认评论 <编号>」才会真正发出，编号可一次回多个（如 确认评论 1 2）。", ""]
    for item in pending:
        lines.append(f"{item.index}. 《{item.video_title or '无标题'}》")
        lines.append(f"   评论：{item.text}")
        lines.append(f"   {item.video_url}")
        lines.append("")
    return "\n".join(lines).rstrip()
