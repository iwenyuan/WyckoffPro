"""交易日历新鲜度与 Settings 配置读写。"""
import tempfile
import os
from datetime import date, timedelta
import pandas as pd

from data.storage import DataStorage
from data.trading_calendar import TradingCalendar
from config.runtime import update_settings, load_yaml, apply_env_overrides, mask_secret


def test_trading_days_weekday_fallback():
    cal = TradingCalendar(storage=None)
    # 上周五 → 下周一：中间无交易日（若用工作日近似，周末不计）
    friday = date(2024, 1, 5)  # Friday
    # 到 Sunday：0 个工作日
    assert cal.trading_days_since(friday, until=date(2024, 1, 7)) == 0
    # 到 Monday：1 个工作日
    assert cal.trading_days_since(friday, until=date(2024, 1, 8)) == 1


def test_trading_calendar_from_storage():
    with tempfile.TemporaryDirectory() as td:
        db = os.path.join(td, "t.db")
        storage = DataStorage(db)
        df = pd.DataFrame({
            "cal_date": ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"],
            "is_open": [1, 1, 1, 1],
        })
        storage.save_trade_calendar(df)
        cal = TradingCalendar(storage)
        assert cal.is_trading_day("2024-01-03")
        assert cal.trading_days_since("2024-01-02", until=date(2024, 1, 5)) == 3


def test_calendar_behind_uses_weekday_tail():
    """本地日历未覆盖到今天时，超出部分按工作日计入缺口，避免误判已最新。"""
    with tempfile.TemporaryDirectory() as td:
        db = os.path.join(td, "t.db")
        storage = DataStorage(db)
        df = pd.DataFrame({
            "cal_date": ["2026-08-14", "2026-08-17"],
            "is_open": [1, 1],
        })
        storage.save_trade_calendar(df)
        cal = TradingCalendar(storage)
        assert cal.max_date() == date(2026, 8, 17)
        assert cal.is_calendar_behind(until=date(2026, 8, 19))
        # 08-17 → 08-19：日历外 Tue/Wed 两个工作日
        assert cal.trading_days_since("2026-08-17", until=date(2026, 8, 19)) == 2
        assert cal.is_stale("2026-08-17", max_trading_gap=1)


def test_mask_secret():
    assert mask_secret("abcdefghij") == "abc****hij"
    assert mask_secret("YOUR_TUSHARE_TOKEN_HERE") == ""


def test_update_settings_writes_env(tmp_path, monkeypatch):
    # 在临时目录构造最小 yaml
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    yaml_path = cfg_dir / "default.yaml"
    yaml_path.write_text(
        "data:\n  tushare_token: YOUR_TUSHARE_TOKEN_HERE\n  benchmark_index: 000001.SH\n"
        "ai:\n  enabled: true\n  api_key: YOUR_MOONSHOT_API_KEY_HERE\n"
        "risk:\n  portfolio_value: 100000\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("config.runtime.DEFAULT_YAML", str(yaml_path))
    monkeypatch.setattr("config.runtime.ENV_PATH", str(tmp_path / ".env"))
    monkeypatch.setattr("config.runtime.ROOT", str(tmp_path))

    cfg = update_settings(
        tushare_token="tok_abc123456",
        ai_api_key="sk_test_key_999",
        ai_enabled=False,
        portfolio_value=500000,
        benchmark_index="399001.SZ",
    )
    assert cfg["ai"]["enabled"] is False
    assert cfg["risk"]["portfolio_value"] == 500000
    assert cfg["data"]["benchmark_index"] == "399001.SZ"
    # 密钥应在 env 覆盖后可见
    env_text = (tmp_path / ".env").read_text(encoding="utf-8")
    assert "TUSHARE_TOKEN=tok_abc123456" in env_text
    assert "MOONSHOT_API_KEY=sk_test_key_999" in env_text
