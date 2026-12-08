"""Offline tests for comment generation rules and risk detection."""

from __future__ import annotations

import pytest

from core.comment import (
    CommentRejected,
    check_comment,
    fallback_comment,
    sanitize_comment,
)
from core.models import RiskKind, detect_risk


# -- sanitising -----------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("这个真不错", "这个真不错"),
        ('"这个真不错"', "这个真不错"),
        ("“这个真不错”", "这个真不错"),
        ("  《好看》  ", "好看"),
        ("1. 这个真不错", "这个真不错"),
        ("第一行\n第二行", "第一行"),
    ],
)
def test_sanitize_comment(raw: str, expected: str) -> None:
    assert sanitize_comment(raw) == expected


# -- rule enforcement -----------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "看 https://example.com 吧",
        "去 www.abc.com",
        "@张三 你觉得呢",
        "加微信 abc123",
        "加V详聊",
        "私信我",
        "关注我看更多",
        "兼职刷单日结",
        "优惠折扣下单",
        "电话 13800138000",
        "邮箱 a@b.com",
    ],
)
def test_check_comment_rejects_forbidden(text: str) -> None:
    with pytest.raises(CommentRejected):
        check_comment(text)


def test_check_comment_rejects_empty() -> None:
    with pytest.raises(CommentRejected):
        check_comment("   ")


def test_check_comment_rejects_too_long() -> None:
    with pytest.raises(CommentRejected):
        check_comment("好" * 41)


def test_check_comment_accepts_normal() -> None:
    assert check_comment("这个真有意思") == "这个真有意思"


def test_fallback_comment_is_safe_and_deterministic() -> None:
    first = fallback_comment("标题A")
    assert first == fallback_comment("标题A")
    assert check_comment(first)


# -- risk detection -------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("请完成下列验证后继续", RiskKind.CAPTCHA),
        ("请输入验证码", RiskKind.CAPTCHA),
        ("请拖动滑块完成验证", RiskKind.SLIDER),
        ("操作频繁，请稍后再试", RiskKind.RATE_LIMIT),
        ("登录后查看更多内容", RiskKind.LOGIN_REQUIRED),
        ("今天天气不错，视频很好看", None),
        ("", None),
    ],
)
def test_detect_risk(text: str, expected) -> None:
    assert detect_risk(text) == expected


def test_detect_risk_priority_captcha_before_login() -> None:
    """A captcha must win over a login hint so the advice is accurate."""
    assert detect_risk("请先登录 并完成验证") == RiskKind.CAPTCHA
