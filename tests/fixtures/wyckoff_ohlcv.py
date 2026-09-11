"""教科书级 / 病理 OHLCV 夹具（合成数据，已知答案）。"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Dict, List
import numpy as np
import pandas as pd


@dataclass
class LabeledOHLCV:
    df: pd.DataFrame
    labels: Dict[str, int]


def _frame(rows: List[dict], start: str = "2020-01-01") -> pd.DataFrame:
    dates = pd.date_range(start, periods=len(rows), freq="D")
    df = pd.DataFrame(rows)
    df["trade_date"] = dates.strftime("%Y-%m-%d")
    return df[["trade_date", "open", "high", "low", "close", "volume"]]


def _bar(o, h, l, c, v) -> dict:
    h = max(h, o, c)
    l = min(l, o, c)
    return {"open": round(o, 4), "high": round(h, 4), "low": round(l, 4),
            "close": round(c, 4), "volume": int(v)}


def accumulation_sc_ar_st_spring() -> LabeledOHLCV:
    """下跌 → SC → AR → 箱体 → ST → Spring → SOS。"""
    rows: List[dict] = []
    px = 20.0
    for _ in range(45):
        o = px
        c = px * 0.988
        rows.append(_bar(o, o * 1.004, c * 0.992, c, 80_000))
        px = c

    sc_idx = len(rows)
    o = px
    l = px * 0.94
    c = px * 0.97
    rows.append(_bar(o, o * 1.002, l, c, 520_000))
    px = c

    ar_idx = len(rows)
    for _ in range(3):
        o = px
        c = px * 1.025
        rows.append(_bar(o, c * 1.006, o * 0.995, c, 95_000))
        px = c
    range_mid = px
    range_hi = px * 1.02
    range_lo = px * 0.96

    for i in range(14):
        o = range_lo + (range_hi - range_lo) * (0.4 + 0.2 * ((i % 4) / 3))
        c = o * (1.004 if i % 2 == 0 else 0.996)
        rows.append(_bar(o, max(o, c) * 1.006, min(o, c) * 0.994, c, 70_000))
        px = c

    st_idx = len(rows)
    rows.append(_bar(px, px * 1.004, range_lo * 1.002, range_lo * 1.015, 38_000))
    px = range_lo * 1.015

    for _ in range(4):
        o = px
        c = range_mid * 0.99
        rows.append(_bar(o, max(o, c) * 1.004, min(o, c) * 0.996, c, 65_000))
        px = c

    spring_idx = len(rows)
    rows.append(_bar(px, px * 1.01, range_lo * 0.97, range_lo * 1.02, 42_000))
    px = range_lo * 1.02

    sos_idx = len(rows)
    rows.append(_bar(px, range_hi * 1.04, px * 0.995, range_hi * 1.03, 240_000))

    return LabeledOHLCV(
        df=_frame(rows),
        labels={"SC": sc_idx, "AR": ar_idx, "ST": st_idx, "Spring": spring_idx, "SOS": sos_idx},
    )


def distribution_utad_sow_breakice() -> LabeledOHLCV:
    """上涨 → BC → 箱体 → UTAD → SOW → BreakIce。"""
    rows: List[dict] = []
    px = 10.0
    for _ in range(45):
        o = px
        c = px * 1.012
        rows.append(_bar(o, c * 1.006, o * 0.996, c, 80_000))
        px = c

    bc_idx = len(rows)
    o = px
    h = px * 1.06
    c = px * 1.01
    rows.append(_bar(o, h, o * 0.995, c, 540_000))
    px = c

    range_hi = h * 0.99
    range_lo = px * 0.94
    for i in range(12):
        o = range_lo + (range_hi - range_lo) * (0.5 + 0.15 * ((i % 3) / 2))
        c = o * (0.997 if i % 2 == 0 else 1.003)
        rows.append(_bar(o, max(o, c, range_hi * 0.98), min(o, c) * 0.995, c, 90_000))
        px = c

    utad_idx = len(rows)
    rows.append(_bar(px, range_hi * 1.04, range_hi * 0.98, range_hi * 0.985, 280_000))
    px = range_hi * 0.985

    sow_idx = len(rows)
    rows.append(_bar(px, px * 1.004, range_lo * 0.98, range_lo * 0.97, 260_000))
    px = range_lo * 0.97

    ice_idx = len(rows)
    rows.append(_bar(px, px * 1.002, px * 0.92, px * 0.93, 300_000))

    return LabeledOHLCV(
        df=_frame(rows),
        labels={"BC": bc_idx, "UTAD": utad_idx, "SOW": sow_idx, "BreakIce": ice_idx},
    )


def flat_pathological(n: int = 80, price: float = 10.0) -> pd.DataFrame:
    rows = [_bar(price, price * 1.001, price * 0.999, price, 100_000) for _ in range(n)]
    return _frame(rows)


def all_up_pathological(n: int = 80, start: float = 8.0) -> pd.DataFrame:
    rows = []
    px = start
    for _ in range(n):
        o = px
        c = px * 1.01
        rows.append(_bar(o, c * 1.002, o * 0.999, c, 100_000))
        px = c
    return _frame(rows)


def single_bar() -> pd.DataFrame:
    return _frame([_bar(10, 10.2, 9.8, 10.1, 100)])


def empty_ohlcv() -> pd.DataFrame:
    return pd.DataFrame(columns=["trade_date", "open", "high", "low", "close", "volume"])
