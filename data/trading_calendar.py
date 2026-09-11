"""
data/trading_calendar.py — A股交易日历
优先使用本地缓存的交易所日历；无数据或日历未覆盖到 until 时回退到工作日近似。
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

    def invalidate(self) -> None:
        self._days = None

    def max_date(self) -> Optional[date]:
        days = self._load()
        if not days:
            return None
        return max(pd.to_datetime(ds).date() for ds in days)

    def is_calendar_behind(self, until: date = None) -> bool:
        """本地日历最大日期是否早于 until（默认今天）。"""
        end = until or date.today()
        mx = self.max_date()
        return mx is None or mx < end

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
        dt = pd.to_datetime(ds).date()
        mx = self.max_date()
        # 日历已覆盖该日：严格按交易所日历
        if days and (mx is None or dt <= mx):
            return ds in days
        # 超出日历覆盖范围：工作日近似，避免漏判交易日
        return dt.weekday() < 5

    @staticmethod
    def _weekday_count(start: date, end: date) -> int:
        """(start, end] 内的工作日数量。"""
        count = 0
        cur = start + timedelta(days=1)
        while cur <= end:
            if cur.weekday() < 5:
                count += 1
            cur += timedelta(days=1)
        return count

    def trading_days_since(self, from_date, until: date = None) -> int:
        """from_date 之后到 until（默认今天）之间的交易日数量（不含 from_date）。"""
        start = pd.to_datetime(_to_ymd(from_date)).date()
        end = until or date.today()
        if end <= start:
            return 0

        days = self._load()
        if not days:
            return self._weekday_count(start, end)

        mx = self.max_date()
        # 日历覆盖到 end：完全按日历
        if mx is not None and mx >= end:
            return sum(
                1 for ds in days
                if start < pd.to_datetime(ds).date() <= end
            )

        # 日历未覆盖到 end：已覆盖段按日历，超出段按工作日近似
        covered_end = mx if mx is not None else start
        covered = 0
        if covered_end > start:
            covered = sum(
                1 for ds in days
                if start < pd.to_datetime(ds).date() <= covered_end
            )
        # 超出日历后的工作日（从 covered_end 之后到 end）
        tail_start = max(start, covered_end)
        tail = self._weekday_count(tail_start, end)
        return covered + tail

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
