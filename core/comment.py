"""Generate safe, on-topic comments for a video title."""

from __future__ import annotations

import re
from typing import Any

from astrbot.api import logger

# Content the plugin must never post: advertising, off-platform diversion,
# @-mentions, and link spam.
FORBIDDEN_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"https?://", "包含链接"),
    (r"www\.", "包含链接"),
    (r"@\S+", "包含 @ 提及"),
    (r"加\s*微信|加\s*V|vx|weixin|qq\s*群", "引流内容"),
    (r"私信|私聊|关注我|点我头像", "引流内容"),
    (r"代刷|刷单|兼职|返利|优惠|折扣|下单|购买|链接在", "广告内容"),
    (r"1[3-9]\d{9}", "包含手机号"),
    (r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+", "包含邮箱"),
)

MAX_COMMENT_LENGTH = 40

PROMPT_TEMPLATE = (
    "你在抖音刷到一条视频，标题是：{title}\n"
    "请写一句中文评论，要求：\n"
    "1. 只输出评论本身，不要引号、不要解释、不要署名；\n"
    "2. 自然口语，像普通用户随口一评，不超过 20 个字；\n"
    "3. 与标题内容相关，可以表达感受或共鸣；\n"
    "4. 不要提问索要联系方式，不要出现链接、@、广告、引流、私信、关注等字眼；\n"
    "5. 不要重复标题原文。"
)

FALLBACK_COMMENTS: tuple[str, ...] = (
    "这个有点意思",
    "看着挺不错的",
    "学到了，谢谢分享",
    "这个必须点个赞",
    "讲得挺清楚的",
)


class CommentRejected(ValueError):
    """Raised when generated text violates the posting rules."""


def sanitize_comment(text: str) -> str:
    """Normalise a generated comment and strip wrapping punctuation.

    Args:
        text: Raw model output.

    Returns:
        A single-line comment without quotes or leading markers.
    """
    cleaned = (text or "").strip()
    # Keep the first non-empty line only.
    for line in cleaned.splitlines():
        if line.strip():
            cleaned = line.strip()
            break
    cleaned = cleaned.strip("\"'“”‘’《》 \t")
    cleaned = re.sub(r"^\s*\d+[.、)]\s*", "", cleaned)
    return cleaned.strip()


def check_comment(text: str) -> str:
    """Validate a comment against the plugin's posting rules.

    Args:
        text: Candidate comment.

    Returns:
        The accepted comment.

    Raises:
        CommentRejected: When the text is empty, too long, or forbidden.
    """
    cleaned = sanitize_comment(text)
    if not cleaned:
        raise CommentRejected("评论为空")
    if len(cleaned) > MAX_COMMENT_LENGTH:
        raise CommentRejected(f"评论过长（{len(cleaned)} 字）")
    for pattern, reason in FORBIDDEN_PATTERNS:
        if re.search(pattern, cleaned, flags=re.IGNORECASE):
            raise CommentRejected(reason)
    return cleaned


def fallback_comment(seed: str = "") -> str:
    """Pick a neutral comment when the model is unavailable.

    Args:
        seed: Title text, used only to vary the choice deterministically.

    Returns:
        A safe generic comment.
    """
    index = sum(ord(char) for char in seed) % len(FALLBACK_COMMENTS)
    return FALLBACK_COMMENTS[index]


async def generate_comment(context: Any, umo: str, title: str) -> str:
    """Ask the chat model for a comment, falling back to a stock phrase.

    Args:
        context: AstrBot plugin context.
        umo: Conversation used to pick the chat provider.
        title: Video caption used as the prompt subject.

    Returns:
        A comment that already passed :func:`check_comment`.

    Raises:
        CommentRejected: When no acceptable comment could be produced.
    """
    prompt = PROMPT_TEMPLATE.format(title=(title or "（无标题）")[:120])
    try:
        provider_id = await context.get_current_chat_provider_id(umo=umo)
        response = await context.llm_generate(
            chat_provider_id=provider_id, prompt=prompt
        )
        candidate = getattr(response, "completion_text", "") or ""
        return check_comment(candidate)
    except CommentRejected:
        raise
    except Exception as exc:  # noqa: BLE001 - model may be unconfigured
        logger.warning(f"抖音日报: LLM 生成评论失败, 使用兜底文案: {exc}")
        return check_comment(fallback_comment(title))
