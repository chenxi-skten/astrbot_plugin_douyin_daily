"""Shared fixtures: stub the astrbot package so tests run offline."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import pytest

PLUGIN_DIR = Path(__file__).resolve().parents[1]


def _install_astrbot_stub() -> None:
    """Register a minimal ``astrbot`` package when the real one is absent."""
    if "astrbot.api" in sys.modules and hasattr(sys.modules["astrbot.api"], "logger"):
        return

    astrbot = sys.modules.setdefault("astrbot", types.ModuleType("astrbot"))

    api = types.ModuleType("astrbot.api")

    class _Logger:
        def info(self, *a: Any, **k: Any) -> None: ...
        def warning(self, *a: Any, **k: Any) -> None: ...
        def error(self, *a: Any, **k: Any) -> None: ...
        def exception(self, *a: Any, **k: Any) -> None: ...
        def debug(self, *a: Any, **k: Any) -> None: ...

    api.logger = _Logger()
    sys.modules["astrbot.api"] = api
    astrbot.api = api

    core = types.ModuleType("astrbot.core")
    sys.modules["astrbot.core"] = core
    astrbot.core = core

    config_mod = types.ModuleType("astrbot.core.config")
    sys.modules["astrbot.core.config"] = config_mod
    astrbot_config = types.ModuleType("astrbot.core.config.astrbot_config")

    class AstrBotConfig(dict):
        def save_config(self) -> None: ...

    astrbot_config.AstrBotConfig = AstrBotConfig
    sys.modules["astrbot.core.config.astrbot_config"] = astrbot_config

    star = types.ModuleType("astrbot.core.star")
    sys.modules["astrbot.core.star"] = star
    context_mod = types.ModuleType("astrbot.core.star.context")

    class Context: ...

    context_mod.Context = Context
    sys.modules["astrbot.core.star.context"] = context_mod

    utils = types.ModuleType("astrbot.core.utils")
    sys.modules["astrbot.core.utils"] = utils
    path_mod = types.ModuleType("astrbot.core.utils.astrbot_path")

    def get_astrbot_plugin_data_path() -> str:
        return str(_DATA_ROOT[0])

    path_mod.get_astrbot_plugin_data_path = get_astrbot_plugin_data_path
    path_mod.get_astrbot_plugin_path = lambda: str(_DATA_ROOT[0])
    path_mod.get_astrbot_temp_path = lambda: str(_DATA_ROOT[0])
    sys.modules["astrbot.core.utils.astrbot_path"] = path_mod

    _install_event_stub(astrbot)
    _install_star_stub()


def _install_event_stub(astrbot: types.ModuleType) -> None:
    """Stub ``astrbot.api.event`` including the filter decorators."""

    class MessageChain:
        def __init__(self) -> None:
            self.text = ""

        def message(self, text: str) -> "MessageChain":
            self.text = text
            return self

    class AstrMessageEvent: ...

    event_mod = types.ModuleType("astrbot.api.event")
    event_mod.AstrMessageEvent = AstrMessageEvent
    event_mod.MessageChain = MessageChain
    event_mod.filter = _make_filter()
    sys.modules["astrbot.api.event"] = event_mod
    sys.modules["astrbot.api"].event = event_mod
    astrbot.api.event = event_mod


def _make_filter() -> types.SimpleNamespace:
    """Build a filter namespace whose decorators record their arguments."""

    class _Marker:
        """Decorator that records the decorator name and args on the function."""

        def __init__(self, name: str, args: tuple, kwargs: dict):
            self.name = name
            self.args = args
            self.kwargs = kwargs

        def __call__(self, func):
            decorators = getattr(func, "_dsh_decorators", [])
            decorators.append((self.name, self.args, self.kwargs))
            func._dsh_decorators = decorators
            return func

    class PermissionType:
        ADMIN = "admin"
        MEMBER = "member"

    def command(*args, **kwargs):
        return _Marker("command", args, kwargs)

    def permission_type(*args, **kwargs):
        return _Marker("permission_type", args, kwargs)

    return types.SimpleNamespace(
        command=command,
        permission_type=permission_type,
        PermissionType=PermissionType,
    )


def _install_star_stub() -> None:
    """Stub ``astrbot.api.star`` with a no-op ``Star`` base class."""
    star_api = types.ModuleType("astrbot.api.star")

    class Star:
        def __init__(self, context=None) -> None:
            self.context = context

    star_api.Star = Star
    star_api.Context = object
    sys.modules["astrbot.api.star"] = star_api
    sys.modules["astrbot.api"].star = star_api

    # ``astrbot.core.star.filter.command`` used by main.py for GreedyStr.
    star_pkg = types.ModuleType("astrbot.core.star.filter")
    sys.modules["astrbot.core.star.filter"] = star_pkg
    cmd_mod = types.ModuleType("astrbot.core.star.filter.command")

    class GreedyStr(str): ...

    cmd_mod.GreedyStr = GreedyStr
    sys.modules["astrbot.core.star.filter.command"] = cmd_mod


_DATA_ROOT: list[Path] = [Path("/tmp")]

# Install at import time: test modules import ``core.*`` during collection,
# which happens before any fixture runs.
_install_astrbot_stub()


@pytest.fixture(autouse=True)
def data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the plugin data path at a temporary directory."""
    _DATA_ROOT[0] = tmp_path
    return tmp_path


@pytest.fixture
def plugin_dir() -> Path:
    return PLUGIN_DIR
