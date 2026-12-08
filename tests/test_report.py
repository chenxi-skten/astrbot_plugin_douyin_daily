"""Offline tests for report rendering and admin notifications."""

from __future__ import annotations

from core.config import PluginSettings
from core.models import PendingComment, RiskKind, VideoItem
from core.report import Notifier, build_confirm_prompt, build_report


def _settings(**overrides) -> PluginSettings:
    settings = PluginSettings()
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings


def _videos(n: int) -> list[VideoItem]:
    return [
        VideoItem(aweme_id=str(i), title=f"标题{i}", author=f"作者{i}", liked="1.2万")
        for i in range(n)
    ]


# -- report ---------------------------------------------------------------


def test_report_lists_picked_videos_with_links() -> None:
    videos = _videos(3)
    text = build_report(
        videos,
        videos[:2],
        settings=_settings(),
        trigger="定时",
        run_index=1,
    )
    assert "抖音日报" in text
    assert "定时" in text
    assert "共刷到 3 条" in text
    assert "标题0" in text
    assert "https://www.douyin.com/video/0" in text
    assert "标题2" not in text


def test_report_handles_empty_selection() -> None:
    text = build_report([], [], settings=_settings(), trigger="手动", run_index=2)
    assert "没有可分享的视频" in text


def test_report_includes_risk_banner() -> None:
    videos = _videos(1)
    text = build_report(
        videos,
        [],
        settings=_settings(),
        trigger="定时",
        run_index=1,
        risk=RiskKind.CAPTCHA,
    )
    assert "提前结束" in text
    assert "验证码" in text


def test_report_includes_error_banner() -> None:
    text = build_report(
        [],
        [],
        settings=_settings(),
        trigger="定时",
        run_index=1,
        error="TimeoutError: 超时",
    )
    assert "异常" in text


def test_report_mentions_comment_mode_when_enabled() -> None:
    videos = _videos(1)
    text = build_report(
        videos,
        videos,
        settings=_settings(comment_mode="confirm"),
        trigger="定时",
        run_index=1,
    )
    assert "需确认" in text


def test_report_omits_comment_hint_when_off() -> None:
    videos = _videos(1)
    text = build_report(
        videos, videos, settings=_settings(comment_mode="off"), trigger="定时", run_index=1
    )
    assert "评论模式" not in text


def test_video_summary_line_shape() -> None:
    line = VideoItem(aweme_id="9", title="标题", author="作者", liked="88").summary_line(2)
    assert line.startswith("2. 标题")
    assert "@作者" in line
    assert "88赞" in line
    assert "https://www.douyin.com/video/9" in line


def test_video_summary_line_without_metadata() -> None:
    line = VideoItem(aweme_id="9").summary_line(1)
    assert "1. (无标题)" in line


# -- confirm prompt -------------------------------------------------------


def test_confirm_prompt_lists_numbers_and_text() -> None:
    pending = [
        PendingComment(1, "a", "标题A", "https://x/1", "评论一"),
        PendingComment(2, "b", "标题B", "https://x/2", "评论二"),
    ]
    text = build_confirm_prompt(pending)
    assert "确认评论" in text
    assert "1. 《标题A》" in text
    assert "评论：评论一" in text
    assert "2. 《标题B》" in text


def test_confirm_prompt_empty() -> None:
    assert build_confirm_prompt([]) == ""


# -- notifier -------------------------------------------------------------


class FakeMessageChain:
    def __init__(self) -> None:
        self.text = ""

    def message(self, text: str):
        self.text = text
        return self


class FakeContext:
    def __init__(self, sent: list, *, admins=None, fail: bool = False):
        self.sent = sent
        self._admins = admins or []
        self._fail = fail

    def get_config(self) -> dict:
        return {"admins_id": self._admins}

    async def send_message(self, umo: str, chain) -> None:
        if self._fail:
            raise RuntimeError("platform down")
        self.sent.append((umo, chain.text))


def _notifier(raw: dict, context) -> Notifier:
    from core.config import PluginConfig

    return Notifier(context, PluginConfig(raw, context))


def test_notifier_skips_empty_target() -> None:
    sent: list = []
    notifier = _notifier({}, FakeContext(sent))
    assert notifier.admin_umo() == ""


def test_admin_umo_uses_first_admin() -> None:
    sent: list = []
    notifier = _notifier({}, FakeContext(sent, admins=["12345", "67890"]))
    assert notifier.admin_umo() == "aiocqhttp:FriendMessage:12345"


def test_to_admin_respects_notify_flag() -> None:
    sent: list = []
    context = FakeContext(sent, admins=["1"])
    notifier = _notifier({"risk_control": {"notify_admin": False}}, context)
    import asyncio

    assert asyncio.run(notifier.to_admin("hi")) is False
    assert sent == []


def test_notifier_swallows_send_errors() -> None:
    import asyncio

    notifier = _notifier({}, FakeContext([], admins=["1"], fail=True))
    assert asyncio.run(notifier.to_admin("hi")) is False
