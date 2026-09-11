"""A 股回测约束：涨跌停、手数、T+1 语义辅助。"""
from __future__ import annotations


def limit_pct_for_code(stock_code: str) -> float:
    code = (stock_code or "").split(".")[0].upper()
    if code.startswith(("300", "301", "688")):
        return 0.20
    if len(code) == 6 and code.startswith(("8", "4")):
        return 0.30
    return 0.10


def is_limit_up(close: float, high: float, prev_close: float, limit_pct: float) -> bool:
    if prev_close <= 0 or close <= 0:
        return False
    cap = prev_close * (1.0 + limit_pct)
    return close >= cap * 0.997 and high >= cap * 0.997


def is_limit_down(close: float, low: float, prev_close: float, limit_pct: float) -> bool:
    if prev_close <= 0 or close <= 0:
        return False
    floor = prev_close * (1.0 - limit_pct)
    return close <= floor * 1.003 and low <= floor * 1.003


def round_lot(shares: int) -> int:
    return max(0, int(shares) // 100 * 100)
