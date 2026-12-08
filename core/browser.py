"""Playwright driver for the Douyin recommend feed.

Selectors here were verified against the live site. Douyin ships hashed CSS
class names that change between builds, so every locator anchors on stable
attributes instead: ``data-aweme-id`` for cards, ``data-e2e`` for chrome, and
the cover image's ``alt`` attribute for the caption.
"""

from __future__ import annotations

import asyncio
import random
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from astrbot.api import logger

from .models import BrowseResult, RiskKind, VideoItem, detect_risk

FEED_URL = "https://www.douyin.com/?recommend=1"
VIDEO_URL = "https://www.douyin.com/video/{aweme_id}"

# Verified against the live site.
CARD_SELECTOR = "[data-aweme-id]"
CARD_COVER_SELECTOR = "img.discover-video-card-img, [data-aweme-id] img"
LOGIN_MODAL_SELECTOR = "#douyin-login-new-id"
LOGIN_BUTTON_SELECTOR = 'button:has-text("登录")'
COMMENT_EDITOR_SELECTOR = (
    '[data-e2e="comment-input"] textarea, '
    '[contenteditable="true"][data-e2e="comment-input"], '
    '.comment-input-inner-container [contenteditable="true"], '
    'textarea[placeholder*="评论"], '
    'div[contenteditable="true"][data-placeholder*="评论"]'
)
COMMENT_SEND_SELECTOR = '[data-e2e="comment-publish"], button:has-text("发送")'

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class RiskStop(Exception):
    """Raised when a stop signal means the run must end immediately."""

    def __init__(self, kind: RiskKind, detail: str = ""):
        super().__init__(detail or str(kind))
        self.kind = kind
        self.detail = detail


def build_cookies(credential: dict[str, str]) -> list[dict[str, Any]]:
    """Convert the parser's cookie mapping into Playwright cookie objects.

    Args:
        credential: Cookie name/value pairs read from the parser's credential
            file.

    Returns:
        Cookie dicts scoped to ``.douyin.com``.
    """
    return [
        {
            "name": name,
            "value": value,
            "domain": ".douyin.com",
            "path": "/",
        }
        for name, value in credential.items()
        if name and value
    ]


class DouyinBrowser:
    """Drive a headless Chromium session against Douyin."""

    def __init__(
        self,
        *,
        credential: dict[str, str],
        proxy: str | None = None,
        headless: bool = True,
        page_timeout: int = 45,
    ):
        self.credential = credential
        self.proxy = proxy
        self.headless = headless
        self.page_timeout = page_timeout

    @asynccontextmanager
    async def session(self) -> AsyncIterator[Any]:
        """Open a browser context preloaded with the login cookies."""
        from playwright.async_api import async_playwright

        launch_args: dict[str, Any] = {"headless": self.headless}
        if self.proxy:
            launch_args["proxy"] = {"server": self.proxy}

        async with async_playwright() as pw:
            browser = await pw.chromium.launch(**launch_args)
            context = await browser.new_context(
                user_agent=USER_AGENT,
                viewport={"width": 1440, "height": 900},
                locale="zh-CN",
                timezone_id="Asia/Shanghai",
            )
            await context.add_cookies(build_cookies(self.credential))
            try:
                yield context
            finally:
                await context.close()
                await browser.close()

    async def _guard(self, page: Any) -> None:
        """Raise when the page shows a captcha, slider, or login wall."""
        try:
            text = await page.inner_text("body")
        except Exception:  # noqa: BLE001 - page may be mid-navigation
            return
        kind = detect_risk(text)
        if kind is not None:
            raise RiskStop(kind, text[:200])
        if await page.locator(LOGIN_MODAL_SELECTOR).count():
            visible = await page.locator(LOGIN_MODAL_SELECTOR).first.is_visible()
            if visible:
                raise RiskStop(RiskKind.LOGIN_EXPIRED, "登录弹窗出现")

    async def browse(self, *, count: int, dwell_low: int, dwell_high: int) -> BrowseResult:
        """Open the recommend feed and collect videos.

        Args:
            count: How many videos to collect.
            dwell_low: Minimum seconds to linger on one video.
            dwell_high: Maximum seconds to linger on one video.

        Returns:
            Collected videos plus any stop reason.
        """
        result = BrowseResult()
        try:
            async with self.session() as context:
                page = await context.new_page()
                await page.goto(
                    FEED_URL, wait_until="domcontentloaded", timeout=self.page_timeout * 1000
                )
                await page.wait_for_timeout(random.randint(3000, 5000))
                await self._guard(page)

                seen: set[str] = set()
                idle_rounds = 0
                while len(result.videos) < count and idle_rounds < 4:
                    cards = await self._scrape_cards(page)
                    added = 0
                    for item in cards:
                        if item.aweme_id in seen:
                            continue
                        seen.add(item.aweme_id)
                        result.videos.append(item)
                        added += 1
                        if len(result.videos) >= count:
                            break
                    if added == 0:
                        idle_rounds += 1
                    else:
                        idle_rounds = 0
                    if len(result.videos) >= count:
                        break

                    # Watch the current video for a randomised dwell, then scroll.
                    await page.wait_for_timeout(
                        random.randint(dwell_low, dwell_high) * 1000
                    )
                    await self._guard(page)
                    await page.mouse.wheel(0, random.randint(700, 1200))
                    await page.wait_for_timeout(random.randint(1500, 3000))

                result.videos = result.videos[:count]
        except RiskStop as stop:
            result.risk = stop.kind
            result.error = stop.detail
        except Exception as exc:  # noqa: BLE001 - surface as a plain failure
            logger.exception("抖音日报: 浏览推荐流失败")
            result.error = f"{type(exc).__name__}: {exc}"
        return result

    async def _scrape_cards(self, page: Any) -> list[VideoItem]:
        """Read the video cards currently rendered in the DOM."""
        raw = await page.evaluate(
            """() => {
                const out = [];
                for (const card of document.querySelectorAll('[data-aweme-id]')) {
                    const id = card.getAttribute('data-aweme-id');
                    if (!id) continue;
                    const img = card.querySelector('img');
                    const alt = img ? (img.getAttribute('alt') || '') : '';
                    let author = '';
                    for (const span of card.querySelectorAll('span')) {
                        const t = (span.innerText || '').trim();
                        if (t.startsWith('@') && t.length > 1 && t.length < 40) {
                            author = t.slice(1).split('\\n')[0].trim();
                            break;
                        }
                    }
                    out.push({id, alt, author});
                }
                return out;
            }"""
        )
        items: list[VideoItem] = []
        for row in raw or []:
            aweme_id = str(row.get("id") or "").strip()
            if not aweme_id:
                continue
            items.append(
                VideoItem(
                    aweme_id=aweme_id,
                    title=(row.get("alt") or "").strip(),
                    author=(row.get("author") or "").strip(),
                )
            )
        return items

    async def post_comment(self, aweme_id: str, text: str) -> tuple[bool, str]:
        """Open a video page and submit a comment through the UI.

        Args:
            aweme_id: Target work id.
            text: Comment body, already validated by the caller.

        Returns:
            ``(posted, detail)`` where detail explains a failure.
        """
        try:
            async with self.session() as context:
                page = await context.new_page()
                await page.goto(
                    VIDEO_URL.format(aweme_id=aweme_id),
                    wait_until="domcontentloaded",
                    timeout=self.page_timeout * 1000,
                )
                await page.wait_for_timeout(random.randint(3000, 5000))
                await self._guard(page)

                editor = page.locator(COMMENT_EDITOR_SELECTOR).first
                if not await editor.count():
                    # The comment box only renders for a logged-in session.
                    return False, "未找到评论框（可能是登录态失效）"

                await editor.click()
                await page.wait_for_timeout(random.randint(500, 1200))
                await editor.type(text, delay=random.randint(60, 140))
                await page.wait_for_timeout(random.randint(800, 1600))

                send = page.locator(COMMENT_SEND_SELECTOR).first
                if not await send.count():
                    return False, "未找到发送按钮"
                await send.click()
                await page.wait_for_timeout(random.randint(2000, 3500))

                await self._guard(page)
                return True, ""
        except RiskStop as stop:
            return False, f"风控拦截: {stop.kind}"
        except Exception as exc:  # noqa: BLE001
            logger.exception("抖音日报: 发表评论失败")
            return False, f"{type(exc).__name__}: {exc}"


async def sleep_jitter(base: float, spread: float = 0.35) -> None:
    """Sleep for ``base`` seconds with multiplicative jitter."""
    delay = base * random.uniform(1 - spread, 1 + spread)
    await asyncio.sleep(max(0.0, delay))
