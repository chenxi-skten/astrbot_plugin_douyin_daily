"""Offline tests for config parsing and daily state handling."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.config import (
    DailyState,
    PluginConfig,
    clamp_range,
    parse_schedule_time,
)


class FakeContext:
    """Minimal context exposing only what PluginConfig reads."""

    def __init__(self, *, admins: list[str] | None = None, stars: dict | None = None):
        self._admins = admins or []
        self._stars = stars or {}

    def get_config(self) -> dict:
        return {"admins_id": self._admins}

    def get_registered_star(self, name: str):
        return self._stars.get(name)


def make_config(raw: dict | None = None, context=None) -> PluginConfig:
    return PluginConfig(raw or {}, context or FakeContext())


# -- schedule time --------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("21:00", (21, 0)),
        ("09:05", (9, 5)),
        ("0:0", (0, 0)),
        ("23:59", (23, 59)),
        ("  08:30  ", (8, 30)),
    ],
)
def test_parse_schedule_time_accepts_valid(raw: str, expected: tuple[int, int]) -> None:
    assert parse_schedule_time(raw) == expected


@pytest.mark.parametrize(
    "raw",
    ["", None, "abc", "25:00", "12:60", "12", "12:34:56", "-1:00"],
)
def test_parse_schedule_time_falls_back(raw) -> None:
    """Bad input must never disable the task; it falls back to 21:00."""
    assert parse_schedule_time(raw) == (21, 0)


def test_parse_schedule_time_custom_default() -> None:
    assert parse_schedule_time("bogus", default="07:15") == (7, 15)


# -- range clamping -------------------------------------------------------


def test_clamp_range_swaps_inverted_values() -> None:
    assert clamp_range(20, 5, default_low=5, default_high=20) == (5, 20)


def test_clamp_range_enforces_minimum() -> None:
    assert clamp_range(0, 0, default_low=5, default_high=20, minimum=1) == (1, 1)


def test_clamp_range_handles_non_numeric() -> None:
    assert clamp_range("x", None, default_low=5, default_high=20) == (5, 20)


# -- settings -------------------------------------------------------------


def test_settings_defaults_when_config_empty() -> None:
    settings = make_config().settings()
    assert settings.enabled is True
    assert settings.schedule_time == (21, 0)
    assert settings.video_count == 10
    assert settings.pick_count == 3
    assert settings.comment_mode == "off"
    assert settings.dwell_low == 5
    assert settings.dwell_high == 20


def test_settings_reads_nested_values() -> None:
    raw = {
        "enabled": False,
        "schedule": {"time": "07:30", "max_runs_per_day": 2},
        "browse": {
            "video_count": 15,
            "dwell_min_seconds": 3,
            "dwell_max_seconds": 9,
            "headless": False,
        },
        "share": {"pick_count": 5, "use_parser": False},
        "comment": {
            "mode": "AUTO",
            "max_per_day": 1,
            "interval_min_seconds": 30,
            "interval_max_seconds": 90,
        },
        "network": {"follow_parser_proxy": False, "proxy": "http://127.0.0.1:7890"},
        "risk_control": {"notify_admin": False, "page_timeout_seconds": 60},
    }
    settings = make_config(raw).settings()
    assert settings.enabled is False
    assert settings.schedule_time == (7, 30)
    assert settings.max_runs_per_day == 2
    assert settings.video_count == 15
    assert settings.dwell_low == 3
    assert settings.dwell_high == 9
    assert settings.headless is False
    assert settings.pick_count == 5
    assert settings.use_parser is False
    assert settings.comment_mode == "auto"
    assert settings.comment_max_per_day == 1
    assert settings.comment_interval_low == 30
    assert settings.comment_interval_high == 90
    assert settings.follow_parser_proxy is False
    assert settings.proxy == "http://127.0.0.1:7890"
    assert settings.notify_admin is False
    assert settings.page_timeout == 60


def test_settings_unknown_comment_mode_becomes_off() -> None:
    settings = make_config({"comment": {"mode": "sometimes"}}).settings()
    assert settings.comment_mode == "off"
    assert settings.comment_enabled is False


def test_settings_comment_enabled_flags() -> None:
    assert make_config({"comment": {"mode": "confirm"}}).settings().comment_enabled
    assert make_config({"comment": {"mode": "auto"}}).settings().comment_enabled
    assert not make_config({"comment": {"mode": "off"}}).settings().comment_enabled


def test_settings_randomised_helpers_stay_in_range() -> None:
    settings = make_config(
        {
            "browse": {"dwell_min_seconds": 4, "dwell_max_seconds": 6},
            "comment": {"interval_min_seconds": 10, "interval_max_seconds": 12},
        }
    ).settings()
    for _ in range(30):
        assert 4 <= settings.dwell_seconds() <= 6
        assert 10 <= settings.comment_interval() <= 12


def test_settings_clamps_zero_video_count() -> None:
    settings = make_config({"browse": {"video_count": 0}}).settings()
    assert settings.video_count == 1


# -- credential -----------------------------------------------------------


def test_read_credential_missing_file(data_root: Path) -> None:
    assert make_config().read_credential() == {}


def test_read_credential_reads_parser_file(data_root: Path) -> None:
    path = data_root / "astrbot_plugin_parser" / "cookies" / "douyin_credential.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"sessionid": "abc", "ttwid": "def", "empty": ""}), encoding="utf-8"
    )
    credential = make_config().read_credential()
    assert credential == {"sessionid": "abc", "ttwid": "def"}


def test_read_credential_survives_broken_json(data_root: Path) -> None:
    path = data_root / "astrbot_plugin_parser" / "cookies" / "douyin_credential.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    assert make_config().read_credential() == {}


# -- proxy ----------------------------------------------------------------


class FakeParserCfg:
    def __init__(self, *, use_proxy: bool, proxy: str):
        self.parser = type("P", (), {"douyin": type("D", (), {"use_proxy": use_proxy})()})()
        self.network = type("N", (), {"proxy": proxy})()


class FakeStar:
    def __init__(self, cfg):
        self.cfg = cfg


def test_resolve_proxy_follows_parser_when_enabled() -> None:
    star = FakeStar(FakeParserCfg(use_proxy=True, proxy="http://127.0.0.1:7890"))
    cfg = make_config({}, FakeContext(stars={"astrbot_plugin_parser": star}))
    assert cfg.resolve_proxy() == "http://127.0.0.1:7890"


def test_resolve_proxy_returns_none_when_parser_disables_it() -> None:
    star = FakeStar(FakeParserCfg(use_proxy=False, proxy="http://127.0.0.1:7890"))
    cfg = make_config({}, FakeContext(stars={"astrbot_plugin_parser": star}))
    assert cfg.resolve_proxy() is None


def test_resolve_proxy_falls_back_to_manual_when_parser_missing() -> None:
    raw = {"network": {"follow_parser_proxy": True, "proxy": "http://127.0.0.1:1080"}}
    cfg = make_config(raw, FakeContext())
    assert cfg.resolve_proxy() == "http://127.0.0.1:1080"


def test_resolve_proxy_manual_when_not_following() -> None:
    raw = {"network": {"follow_parser_proxy": False, "proxy": "http://127.0.0.1:1080"}}
    star = FakeStar(FakeParserCfg(use_proxy=True, proxy="http://127.0.0.1:7890"))
    cfg = make_config(raw, FakeContext(stars={"astrbot_plugin_parser": star}))
    assert cfg.resolve_proxy() == "http://127.0.0.1:1080"


# -- daily state ----------------------------------------------------------


def test_daily_state_roll_resets_on_new_day() -> None:
    state = DailyState(day="2026-01-01", runs=2, comments=1)
    state.roll("2026-01-02")
    assert (state.runs, state.comments) == (0, 0)
    assert state.day == "2026-01-02"


def test_daily_state_roll_keeps_same_day() -> None:
    state = DailyState(day="2026-01-01", runs=2, comments=1)
    state.roll("2026-01-01")
    assert (state.runs, state.comments) == (2, 1)


def test_daily_state_roundtrip() -> None:
    state = DailyState(day="2026-01-01", runs=3, comments=2)
    restored = DailyState.from_dict(state.to_dict())
    assert restored == state


def test_daily_state_ignores_malformed() -> None:
    assert DailyState.from_dict("nope") == DailyState()
    assert DailyState.from_dict({"runs": "x", "comments": None}) == DailyState()


def test_state_persists_and_rolls(data_root: Path) -> None:
    cfg = make_config()
    cfg.save_state(DailyState(day="2026-01-01", runs=2, comments=1))
    loaded = cfg.load_state("2026-01-01")
    assert (loaded.runs, loaded.comments) == (2, 1)
    rolled = cfg.load_state("2026-01-02")
    assert (rolled.runs, rolled.comments) == (0, 0)


def test_save_share_target_writes_config(data_root: Path) -> None:
    raw = {"share": {}}
    cfg = make_config(raw)
    cfg.save_share_target("aiocqhttp:GroupMessage:123")
    assert raw["share"]["target"] == "aiocqhttp:GroupMessage:123"
