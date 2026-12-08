"""Offline tests for command registration, permission, and dispatch."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

# main.py uses package-relative imports, exactly as AstrBot loads it, so the
# plugin directory's parent must be importable.
_PLUGIN_PARENT = Path(__file__).resolve().parents[2]
if str(_PLUGIN_PARENT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_PARENT))

import astrbot_plugin_douyin_daily.main as plugin_main  # noqa: E402


def _decorators(func) -> list[tuple[str, tuple, dict]]:
    return list(getattr(func, "_dsh_decorators", []))


def _has_admin(func) -> bool:
    for name, args, _kwargs in _decorators(func):
        if name == "permission_type" and args and args[0] == "admin":
            return True
    return False


def _command_names(func) -> list[str]:
    return [args[0] for name, args, _k in _decorators(func) if name == "command" and args]


# -- registration ---------------------------------------------------------


def test_daily_command_registered_and_admin_only() -> None:
    func = plugin_main.DouyinDailyPlugin.douyin_daily
    assert "抖音日报" in _command_names(func)
    assert _has_admin(func)


def test_confirm_command_registered_and_admin_only() -> None:
    func = plugin_main.DouyinDailyPlugin.confirm_comment
    assert "确认评论" in _command_names(func)
    assert _has_admin(func)


def test_every_public_command_requires_admin() -> None:
    """No command in this plugin may be reachable by a non-admin."""
    missing = [
        name
        for name, member in vars(plugin_main.DouyinDailyPlugin).items()
        if callable(member) and _command_names(member) and not _has_admin(member)
    ]
    assert missing == []


def test_all_required_subcommands_are_handled() -> None:
    """The five documented subcommands must appear in the dispatcher."""
    import inspect

    source = inspect.getsource(plugin_main.DouyinDailyPlugin.douyin_daily)
    for sub in ("立即执行", "状态", "开启", "关闭", "绑定"):
        assert sub in source, f"缺少子指令 {sub}"


# -- dispatch -------------------------------------------------------------


class FakeEvent:
    def __init__(self, umo: str = "aiocqhttp:GroupMessage:1", private: bool = False):
        self.unified_msg_origin = umo
        self._private = private
        self.replies: list[str] = []

    def is_private_chat(self) -> bool:
        return self._private

    def plain_result(self, text: str):
        self.replies.append(text)
        return text


class FakeContext:
    def __init__(self, sent: list | None = None):
        self.sent = sent or []
        self._cfg = {"admins_id": []}

    def get_config(self) -> dict:
        return self._cfg

    def get_registered_star(self, name: str):
        return None

    async def send_message(self, umo, chain) -> None:
        self.sent.append((umo, chain.text))


def _plugin(raw: dict | None = None) -> plugin_main.DouyinDailyPlugin:
    from astrbot.core.config.astrbot_config import AstrBotConfig

    return plugin_main.DouyinDailyPlugin(FakeContext(), AstrBotConfig(raw or {}))


async def _run(plugin, event, args: str) -> list[str]:
    """Drain the async generator and collect yielded replies."""
    out: list[str] = []
    async for item in plugin.douyin_daily(event, args):
        out.append(item)
    return out


def test_bind_saves_umo(data_root: Path) -> None:
    plugin = _plugin({"share": {}})
    event = FakeEvent("aiocqhttp:GroupMessage:999")
    replies = asyncio.run(_run(plugin, event, "绑定"))
    assert any("已把抖音日报绑定" in r for r in replies)
    assert plugin.cfg.raw["share"]["target"] == "aiocqhttp:GroupMessage:999"


def test_status_reports_key_fields(data_root: Path) -> None:
    plugin = _plugin({})
    replies = asyncio.run(_run(plugin, FakeEvent(), "状态"))
    text = replies[0]
    assert "抖音日报状态" in text
    assert "21:00" in text
    assert "评论模式：off" in text
    assert "未绑定" in text


def test_close_sets_flag_and_stops(data_root: Path) -> None:
    plugin = _plugin({"enabled": True})
    replies = asyncio.run(_run(plugin, FakeEvent(), "关闭"))
    assert any("已关闭" in r for r in replies)
    assert plugin.cfg.raw["enabled"] is False


def test_open_sets_flag(data_root: Path) -> None:
    plugin = _plugin({"enabled": False, "schedule": {"time": "23:59"}})
    replies = asyncio.run(_run(plugin, FakeEvent(), "开启"))
    assert any("已开启" in r for r in replies)
    assert plugin.cfg.raw["enabled"] is True
    asyncio.run(plugin.scheduler.stop())


def test_unknown_subcommand_shows_usage(data_root: Path) -> None:
    plugin = _plugin({})
    replies = asyncio.run(_run(plugin, FakeEvent(), "随便写点什么"))
    assert "用法" in replies[0]


def test_immediate_run_blocked_at_cap(data_root: Path) -> None:
    from core.config import DailyState

    plugin = _plugin({"schedule": {"max_runs_per_day": 1}})
    plugin.cfg.save_state(DailyState(day=plugin.scheduler.today(), runs=1))
    replies = asyncio.run(_run(plugin, FakeEvent(), "立即执行"))
    assert any("已达上限" in r for r in replies)


def test_immediate_run_reports_missing_credential(data_root: Path) -> None:
    """With no credential the run must stop before launching a browser."""
    plugin = _plugin({"schedule": {"max_runs_per_day": 3}})
    replies = asyncio.run(_run(plugin, FakeEvent(), "立即执行"))
    assert any("解析登录 抖音" in r for r in replies)


def test_confirm_without_pending(data_root: Path) -> None:
    plugin = _plugin({})
    out: list[str] = []

    async def collect() -> None:
        async for item in plugin.confirm_comment(FakeEvent(), ""):
            out.append(item)

    asyncio.run(collect())
    assert any("没有待确认" in r for r in out)


def test_confirm_unknown_index(data_root: Path) -> None:
    plugin = _plugin({})
    out: list[str] = []

    async def collect() -> None:
        async for item in plugin.confirm_comment(FakeEvent(), "7"):
            out.append(item)

    asyncio.run(collect())
    assert any("不在待确认列表" in r for r in out)


def test_confirm_rejects_non_numeric(data_root: Path) -> None:
    plugin = _plugin({})
    out: list[str] = []

    async def collect() -> None:
        async for item in plugin.confirm_comment(FakeEvent(), "abc"):
            out.append(item)

    asyncio.run(collect())
    assert any("请回复编号" in r for r in out)
