"""Data models shared by the browser, scheduler, and message layers."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class RiskKind(StrEnum):
    """Reason a run stopped to protect the account."""

    CAPTCHA = "captcha"
    SLIDER = "slider"
    RATE_LIMIT = "rate_limit"
    LOGIN_EXPIRED = "login_expired"
    LOGIN_REQUIRED = "login_required"
    UNKNOWN = "unknown"


RISK_LABELS: dict[RiskKind, str] = {
    RiskKind.CAPTCHA: "出现验证码",
    RiskKind.SLIDER: "出现滑块验证",
    RiskKind.RATE_LIMIT: "提示操作频繁",
    RiskKind.LOGIN_EXPIRED: "登录已失效",
    RiskKind.LOGIN_REQUIRED: "未登录或缺少登录凭证",
    RiskKind.UNKNOWN: "页面异常",
}

# Page text that means "stop now". Matching is intentionally conservative:
# a false positive only skips one day, while a false negative can burn the
# account. Slider is checked before captcha because a slider prompt also
# contains the word 验证, and the more specific diagnosis gives better advice.
RISK_PHRASES: tuple[tuple[RiskKind, tuple[str, ...]], ...] = (
    (RiskKind.SLIDER, ("拖动滑块", "滑动验证", "请拖动", "向右滑动", "滑块验证")),
    (RiskKind.CAPTCHA, ("请完成下列验证", "完成验证", "验证码", "安全验证")),
    (RiskKind.RATE_LIMIT, ("操作频繁", "请求过于频繁", "稍后再试", "访问频繁")),
    (RiskKind.LOGIN_REQUIRED, ("登录后查看", "请先登录", "登录后可")),
)


def detect_risk(page_text: str) -> RiskKind | None:
    """Scan visible page text for a stop signal.

    Args:
        page_text: ``innerText`` of the loaded page.

    Returns:
        The matched risk kind, or None when the page looks healthy.
    """
    text = page_text or ""
    for kind, phrases in RISK_PHRASES:
        if any(phrase in text for phrase in phrases):
            return kind
    return None


@dataclass(slots=True)
class VideoItem:
    """One recommended video scraped from the feed."""

    aweme_id: str
    """Douyin work id, the stable part of the URL."""

    title: str = ""
    """Caption text, taken from the cover image alt attribute."""

    author: str = ""
    """Display name of the uploader."""

    url: str = ""
    """Canonical share URL."""

    liked: str = ""
    """Like count shown on the card, kept for the summary."""

    def __post_init__(self) -> None:
        if not self.url and self.aweme_id:
            self.url = f"https://www.douyin.com/video/{self.aweme_id}"

    def summary_line(self, index: int) -> str:
        """Render one line for the daily report."""
        head = f"{index}. {self.title or '(无标题)'}"
        tail = []
        if self.author:
            tail.append(f"@{self.author}")
        if self.liked:
            tail.append(f"{self.liked}赞")
        if tail:
            head += " — " + " ".join(tail)
        return f"{head}\n{self.url}"


@dataclass(slots=True)
class BrowseResult:
    """Outcome of one browsing run."""

    videos: list[VideoItem] = field(default_factory=list)
    """Videos collected before any stop condition."""

    risk: RiskKind | None = None
    """Set when the run stopped early for account safety."""

    error: str = ""
    """Free-form failure detail, already safe to log."""

    @property
    def ok(self) -> bool:
        return self.risk is None and not self.error


@dataclass(slots=True)
class PendingComment:
    """A generated comment waiting for the admin to approve it."""

    index: int
    """Number shown to the admin in ``确认评论 <编号>``."""

    aweme_id: str
    video_title: str
    video_url: str
    text: str
    """The comment body that will be posted."""


@dataclass(slots=True)
class CommentOutcome:
    """Result of attempting to post one comment."""

    aweme_id: str
    posted: bool
    detail: str = ""
