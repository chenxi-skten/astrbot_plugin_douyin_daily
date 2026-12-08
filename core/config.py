"""Plugin configuration, credential access, and daily state persistence."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from astrbot.api import logger
from astrbot.core.config.astrbot_config import AstrBotConfig
from astrbot.core.star.context import Context
from astrbot.core.utils.astrbot_path import get_astrbot_plugin_data_path

PLUGIN_NAME = "astrbot_plugin_douyin_daily"
PARSER_PLUGIN_NAME = "astrbot_plugin_parser"

DEFAULT_TIME = "21:00"


def _as_int(value: Any, default: int) -> int:
    """Coerce a config value to int, falling back on bad input."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_bool(value: Any, default: bool) -> bool:
    """Coerce a config value to bool, falling back on bad input."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
    return default


def parse_schedule_time(raw: Any, default: str = DEFAULT_TIME) -> tuple[int, int]:
    """Parse a ``HH:MM`` string into an (hour, minute) tuple.

    Invalid values fall back to the default so a typo never disables the task
    silently.
    """
    text = str(raw or "").strip()
    if not text:
        text = default
    parts = text.split(":")
    if len(parts) != 2:
        logger.warning(f"抖音日报: 定时时间 {text!r} 格式不正确, 回退到 {default}")
        parts = default.split(":")
    try:
        hour = int(parts[0])
        minute = int(parts[1])
    except (TypeError, ValueError):
        logger.warning(f"抖音日报: 定时时间 {text!r} 无法解析, 回退到 {default}")
        return parse_schedule_time(default, default)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        logger.warning(f"抖音日报: 定时时间 {text!r} 超出范围, 回退到 {default}")
        return parse_schedule_time(default, default)
    return hour, minute


def clamp_range(
    low: Any, high: Any, *, default_low: int, default_high: int, minimum: int = 0
) -> tuple[int, int]:
    """Return a sane ``(low, high)`` pair where ``low <= high``.

    Values below ``minimum`` are raised, and an inverted pair is repaired by
    swapping so randomisation never receives an empty range.
    """
    lo = max(minimum, _as_int(low, default_low))
    hi = max(minimum, _as_int(high, default_high))
    if lo > hi:
        lo, hi = hi, lo
    return lo, hi


@dataclass(slots=True)
class DailyState:
    """Per-day counters that enforce the hard limits."""

    day: str = ""
    """ISO date the counters belong to."""

    runs: int = 0
    """How many browse runs happened today."""

    comments: int = 0
    """How many comments were actually posted today."""

    def roll(self, today: str) -> None:
        """Reset counters when the calendar day changes."""
        if self.day != today:
            self.day = today
            self.runs = 0
            self.comments = 0

    def to_dict(self) -> dict[str, Any]:
        return {"day": self.day, "runs": self.runs, "comments": self.comments}

    @classmethod
    def from_dict(cls, raw: Any) -> DailyState:
        """Rebuild state from persisted JSON, ignoring malformed entries."""
        if not isinstance(raw, dict):
            return cls()
        return cls(
            day=str(raw.get("day") or ""),
            runs=max(0, _as_int(raw.get("runs"), 0)),
            comments=max(0, _as_int(raw.get("comments"), 0)),
        )


@dataclass(slots=True)
class PluginSettings:
    """Snapshot of the user-facing configuration."""

    enabled: bool = True
    schedule_time: tuple[int, int] = (21, 0)
    max_runs_per_day: int = 3
    video_count: int = 10
    dwell_low: int = 5
    dwell_high: int = 20
    headless: bool = True
    share_target: str = ""
    pick_count: int = 3
    use_parser: bool = True
    comment_mode: str = "off"
    comment_max_per_day: int = 3
    comment_interval_low: int = 60
    comment_interval_high: int = 300
    follow_parser_proxy: bool = True
    proxy: str = ""
    notify_admin: bool = True
    page_timeout: int = 45

    def dwell_seconds(self) -> float:
        """Pick a random dwell time for one video."""
        return float(random.randint(self.dwell_low, self.dwell_high))

    def comment_interval(self) -> float:
        """Pick a random delay between two comments."""
        return float(random.randint(self.comment_interval_low, self.comment_interval_high))

    @property
    def comment_enabled(self) -> bool:
        return self.comment_mode in {"confirm", "auto"}


class PluginConfig:
    """Read plugin configuration and own the data directory."""

    def __init__(self, config: AstrBotConfig, context: Context):
        self.raw = config
        self.context = context
        self.data_dir = Path(get_astrbot_plugin_data_path()) / PLUGIN_NAME
        self.state_file = self.data_dir / "state.json"
        self.data_dir.mkdir(parents=True, exist_ok=True)

    # -- credential (owned by astrbot_plugin_parser) ----------------------

    @property
    def credential_file(self) -> Path:
        """Path of the Douyin credential written by the parser plugin."""
        return (
            Path(get_astrbot_plugin_data_path())
            / PARSER_PLUGIN_NAME
            / "cookies"
            / "douyin_credential.json"
        )

    def read_credential(self) -> dict[str, str]:
        """Load the parser's Douyin cookies.

        Returns:
            Cookie name/value pairs, or an empty dict when the file is absent
            or unreadable.
        """
        path = self.credential_file
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning(f"抖音日报: 读取登录凭证失败: {exc}")
            return {}
        if not isinstance(raw, dict):
            return {}
        return {
            str(name): str(value)
            for name, value in raw.items()
            if name and isinstance(value, str) and value
        }

    # -- proxy ------------------------------------------------------------

    def resolve_proxy(self) -> str | None:
        """Resolve the proxy used by both the browser and every request.

        The parser plugin stores the address in ``network.proxy`` and keeps a
        per-parser ``use_proxy`` switch. Reusing both keeps the login exit and
        the browsing exit identical.
        """
        settings = self.settings()
        if not settings.follow_parser_proxy:
            return settings.proxy or None

        star = self._parser_plugin()
        if star is None:
            return settings.proxy or None

        parser_cfg = getattr(star, "cfg", None)
        if parser_cfg is None:
            return settings.proxy or None

        try:
            use_proxy = bool(parser_cfg.parser.douyin.use_proxy)
        except (AttributeError, KeyError):
            use_proxy = False
        if not use_proxy:
            return None
        proxy = getattr(getattr(parser_cfg, "network", None), "proxy", "") or ""
        return proxy or None

    def _parser_plugin(self) -> Any:
        """Return the parser plugin instance, or None when unavailable.

        ``get_registered_star`` returns ``StarMetadata`` whose plugin instance
        lives on ``star_cls``; some AstrBot builds expose the instance
        directly, so both shapes are accepted.
        """
        try:
            meta = self.context.get_registered_star(PARSER_PLUGIN_NAME)
        except Exception:  # noqa: BLE001 - registry shape varies across versions
            return None
        if meta is None:
            return None
        return getattr(meta, "star_cls", None) or meta

    def parser_api(self) -> Any:
        """Return the parser plugin's public API object, or None."""
        star = self._parser_plugin()
        return getattr(star, "parser_api", None) if star is not None else None

    # -- settings ---------------------------------------------------------

    def settings(self) -> PluginSettings:
        """Build a validated settings snapshot from the raw config."""
        raw = self.raw if isinstance(self.raw, dict) else {}

        schedule = raw.get("schedule") or {}
        browse = raw.get("browse") or {}
        share = raw.get("share") or {}
        comment = raw.get("comment") or {}
        network = raw.get("network") or {}
        risk = raw.get("risk_control") or {}

        dwell_low, dwell_high = clamp_range(
            browse.get("dwell_min_seconds"),
            browse.get("dwell_max_seconds"),
            default_low=5,
            default_high=20,
            minimum=1,
        )
        interval_low, interval_high = clamp_range(
            comment.get("interval_min_seconds"),
            comment.get("interval_max_seconds"),
            default_low=60,
            default_high=300,
            minimum=1,
        )

        mode = str(comment.get("mode") or "off").strip().lower()
        if mode not in {"off", "confirm", "auto"}:
            logger.warning(f"抖音日报: 未知评论模式 {mode!r}, 按 off 处理")
            mode = "off"

        return PluginSettings(
            enabled=_as_bool(raw.get("enabled"), True),
            schedule_time=parse_schedule_time(schedule.get("time")),
            max_runs_per_day=max(1, _as_int(schedule.get("max_runs_per_day"), 3)),
            video_count=max(1, _as_int(browse.get("video_count"), 10)),
            dwell_low=dwell_low,
            dwell_high=dwell_high,
            headless=_as_bool(browse.get("headless"), True),
            share_target=str(share.get("target") or "").strip(),
            pick_count=max(1, _as_int(share.get("pick_count"), 3)),
            use_parser=_as_bool(share.get("use_parser"), True),
            comment_mode=mode,
            comment_max_per_day=max(0, _as_int(comment.get("max_per_day"), 3)),
            comment_interval_low=interval_low,
            comment_interval_high=interval_high,
            follow_parser_proxy=_as_bool(network.get("follow_parser_proxy"), True),
            proxy=str(network.get("proxy") or "").strip(),
            notify_admin=_as_bool(risk.get("notify_admin"), True),
            page_timeout=max(5, _as_int(risk.get("page_timeout_seconds"), 45)),
        )

    # -- persistence ------------------------------------------------------

    def load_state(self, today: str | None = None) -> DailyState:
        """Load today's counters, rolling them over when the day changed."""
        today = today or date.today().isoformat()
        state = DailyState()
        if self.state_file.exists():
            try:
                state = DailyState.from_dict(
                    json.loads(self.state_file.read_text(encoding="utf-8"))
                )
            except (OSError, ValueError) as exc:
                logger.warning(f"抖音日报: 读取状态文件失败, 重新计数: {exc}")
                state = DailyState()
        state.roll(today)
        return state

    def save_state(self, state: DailyState) -> None:
        """Persist the counters; failures are logged, never raised."""
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            self.state_file.write_text(
                json.dumps(state.to_dict(), ensure_ascii=False), encoding="utf-8"
            )
        except OSError as exc:
            logger.warning(f"抖音日报: 保存状态文件失败: {exc}")

    def save_share_target(self, umo: str) -> None:
        """Persist the bound conversation id back into the plugin config."""
        raw = self.raw
        share = raw.setdefault("share", {}) if isinstance(raw, dict) else None
        if share is None:
            return
        share["target"] = umo
        save = getattr(raw, "save_config", None)
        if callable(save):
            save()
