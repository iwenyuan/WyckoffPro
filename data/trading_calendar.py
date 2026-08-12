"""
data/trading_calendar.py — A股交易日历
优先使用本地缓存的交易所日历；无数据时回退到工作日近似。
"""
from __future__ import annotations
from datetime import date, datetime, timedelta
from typing import Optional, Set
import pandas as pd
from loguru import logger


class TradingCalendar:
    def __init__(self, storage=None):
        self.storage = storage
        self._days: Optional[Set[str]] = None  # YYYY-MM-DD

    def _load(self) -> Set[str]:
        if self._days is not None:
            return self._days
        days: Set[str] = set()
        if self.storage:
            try:
                days = set(self.storage.get_trade_dates() or [])
            except Exception as e:
                logger.debug(f"加载交易日历失败: {e}")
        self._days = days
        return days

    def refresh_from_df(self, df: pd.DataFrame) -> int:
        """df 需含 cal_date / is_open 或 trade_date。"""
        if df is None or df.empty or not self.storage:
            return 0
        n = self.storage.save_trade_calendar(df)
        self._days = None
        return n

    def is_trading_day(self, d) -> bool:
        ds = _to_ymd(d)
        days = self._load()
        if days:
            return ds in days
        dt = pd.to_datetime(ds).date()
        return dt.weekday() < 5

    def trading_days_since(self, from_date, until: date = None) -> int:
        """from_date 之后到 until（默认今天）之间的交易日数量（不含 from_date）。"""
        start = pd.to_datetime(_to_ymd(from_date)).date()
        end = until or date.today()
        if end <= start:
            return 0

        days = self._load()
        if days:
            return sum(
                1 for ds in days
                if start < pd.to_datetime(ds).date() <= end
            )

        # 回退：工作日
        count = 0
        cur = start + timedelta(days=1)
        while cur <= end:
            if cur.weekday() < 5:
                count += 1
            cur += timedelta(days=1)
        return count

    def is_stale(self, latest_date, max_trading_gap: int = 1) -> bool:
        """
        最新 K 线日期之后，若交易日缺口 ≥ max_trading_gap，则视为过期。
        例：daily gap=1 → 进入下一个交易日即尝试补数。
        """
        if not latest_date:
            return True
        gap = self.trading_days_since(latest_date)
        return gap >= max_trading_gap


def _to_ymd(d) -> str:
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    if isinstance(d, date):
        return d.isoformat()
    try:
        return pd.to_datetime(str(d)).strftime("%Y-%m-%d")
    except Exception:
        return str(d)[:10]
