"""
engine/analysis_context.py — 分析上下文增强
为 CE / 九大检验 / 供需评分 / 相对强度提供可复用的真实特征，避免硬编码占位。
"""
from __future__ import annotations
from typing import Optional
import numpy as np
import pandas as pd


DEFAULT_BENCHMARK = "000001.SH"


def count_support_tests(df: pd.DataFrame, tr_lower: float, atr: float,
                        lookback: int = 60, tol_atr: float = 0.6) -> int:
    """统计近 lookback 根内对 TR 下轨的有效支撑测试次数（触及后收回）。"""
    if df is None or df.empty or tr_lower <= 0 or atr <= 0:
        return 0
    tol = atr * tol_atr
    count = 0
    for _, row in df.tail(lookback).iterrows():
        touched = row["low"] <= tr_lower + tol and row["low"] >= tr_lower - atr * 1.5
        recovered = row["close"] >= tr_lower
        if touched and recovered:
            count += 1
    return count


def count_resistance_tests(df: pd.DataFrame, tr_upper: float, atr: float,
                           lookback: int = 60, tol_atr: float = 0.6) -> int:
    """统计近 lookback 根内对 TR 上轨的有效阻力测试次数。"""
    if df is None or df.empty or tr_upper <= 0 or atr <= 0:
        return 0
    tol = atr * tol_atr
    count = 0
    for _, row in df.tail(lookback).iterrows():
        touched = row["high"] >= tr_upper - tol and row["high"] <= tr_upper + atr * 1.5
        rejected = row["close"] <= tr_upper
        if touched and rejected:
            count += 1
    return count


def calc_relative_strength(stock_df: pd.DataFrame, index_df: pd.DataFrame,
                           lookback: int = 20) -> Optional[float]:
    """
    个股相对大盘强度：(1+股票收益)/(1+指数收益)。
    >1 强于大盘；无指数数据时返回 None。
    """
    if stock_df is None or stock_df.empty or index_df is None or index_df.empty:
        return None
    if len(stock_df) < lookback + 1 or len(index_df) < lookback + 1:
        return None
    try:
        s0 = float(stock_df["close"].iloc[-lookback - 1])
        s1 = float(stock_df["close"].iloc[-1])
        i0 = float(index_df["close"].iloc[-lookback - 1])
        i1 = float(index_df["close"].iloc[-1])
        if s0 <= 0 or i0 <= 0:
            return None
        stock_ret = s1 / s0 - 1.0
        index_ret = i1 / i0 - 1.0
        return round((1.0 + stock_ret) / (1.0 + index_ret + 1e-12), 4)
    except Exception:
        return None


def north_flow_stats(nf_df: pd.DataFrame) -> dict:
    """北向资金：连续流出天数 + 归一化净流入分数(-100~100)。"""
    if nf_df is None or nf_df.empty or "net_amount" not in nf_df.columns:
        return {"north_outflow_days": 0, "north_flow_normalized": 0.0}

    series = nf_df.sort_values("trade_date")["net_amount"].astype(float)
    outflow = 0
    for v in reversed(series.tolist()):
        if v < 0:
            outflow += 1
        else:
            break

    recent = series.tail(20)
    scale = float(recent.abs().quantile(0.9)) if len(recent) else 0.0
    if scale <= 0:
        norm = 0.0
    else:
        norm = float(np.clip(recent.mean() / scale * 100, -100, 100))
    return {"north_outflow_days": outflow, "north_flow_normalized": round(norm, 1)}


def enrich_ce_context(df: pd.DataFrame, base_ctx: dict, config: dict = None) -> dict:
    """
    为反面证据 tracker 补充多 bar 事件字段。
    依赖 base_ctx 中的 tr_lower / atr_20 / sc_low（若已有）。
    """
    ctx = dict(base_ctx or {})
    if df is None or df.empty or len(df) < 5:
        return ctx

    cfg = (config or {}).get("emergency_reversal", {})
    recovery_bars = int(cfg.get("spring_fail_recovery_bars", 3))
    vol_mult = float(cfg.get("spring_fail_vol_multiplier", 1.5))
    atr = float(ctx.get("atr_20") or (df["atr_20"].iloc[-1] if "atr_20" in df.columns else 1.0) or 1.0)
    tr_lower = float(ctx.get("tr_lower") or 0)
    avg_vol = float(df["volume"].tail(20).mean() or 1.0)

    # ── Spring 定位：近 15 根内低点刺穿 TR 下轨且当日收回 ──
    spring_idx = None
    if tr_lower > 0:
        start = max(0, len(df) - 15)
        for i in range(start, len(df)):
            row = df.iloc[i]
            penetration = (tr_lower - float(row["low"])) / (atr + 1e-9)
            if 0 < penetration <= 1.5 and float(row["close"]) > tr_lower:
                spring_idx = i
                ctx["spring_date"] = str(row.get("trade_date", ""))
                break

    if spring_idx is not None:
        spring_bar = df.iloc[spring_idx]
        after = df.iloc[spring_idx + 1: spring_idx + 1 + recovery_bars]
        failed = False
        vol_expanding = False
        if len(after) >= recovery_bars:
            if (after["close"] < tr_lower).any() and float(after.iloc[-1]["close"]) < tr_lower:
                failed = True
                vol_expanding = float(after["volume"].mean()) > avg_vol * vol_mult
            elif (after["close"] >= tr_lower).all():
                ctx["spring_confirmed"] = True
        ctx["spring_failed"] = failed
        ctx["spring_vol_expanding"] = vol_expanding
        if spring_idx == len(df) - 1 and float(spring_bar["close"]) > tr_lower:
            ctx.setdefault("spring_confirmed", True)

    # ── SC 低点：近 60 日最低点近似（若未从信号注入）──
    if not ctx.get("sc_low"):
        # 高潮量日的低点近似 SC
        recent = df.tail(60)
        if not recent.empty:
            vol_thr = recent["volume"].quantile(0.90)
            climax = recent[recent["volume"] >= vol_thr]
            if not climax.empty:
                # 取放量日中最低价作为 SC 近似
                sc_row = climax.loc[climax["low"].idxmin()]
                ctx["sc_low"] = float(sc_row["low"])

    sc_low = float(ctx.get("sc_low") or 0)
    if sc_low > 0:
        break_days = 0
        for _, row in df.tail(20).iloc[::-1].iterrows():
            if float(row["close"]) < sc_low:
                break_days += 1
            else:
                break
        ctx["sc_break_days"] = break_days

    # ── 弱反弹：连续上涨波成交量递减 ──
    weak = 0
    last_up_vols = []
    for _, row in df.tail(12).iterrows():
        if row["close"] > row["open"]:
            last_up_vols.append(float(row["volume"]))
        elif last_up_vols:
            # 一段反弹结束
            if len(last_up_vols) >= 2 and all(
                last_up_vols[i] > last_up_vols[i + 1] for i in range(len(last_up_vols) - 1)
            ):
                weak += 1
            last_up_vols = []
    if last_up_vols and len(last_up_vols) >= 2 and all(
        last_up_vols[i] > last_up_vols[i + 1] for i in range(len(last_up_vols) - 1)
    ):
        weak += 1
    ctx["weak_rally_count"] = weak

    # ── ST 成功：缩量测试支撑 ──
    bar = df.iloc[-1]
    if tr_lower > 0:
        near_support = abs(float(bar["low"]) - tr_lower) <= atr * 0.8
        shrink = float(bar["volume"]) < avg_vol * 0.7
        holds = float(bar["close"]) >= tr_lower
        ctx["st_success"] = bool(near_support and shrink and holds)

    # BC 高点突破（派发假设反面）
    high_60 = float(df["high"].tail(60).max())
    ctx["bc_high_break"] = float(bar["close"]) > high_60 * 0.995 and float(bar["volume"]) > avg_vol

    return ctx


def pick_pnf_downside_target(pnf_targets: dict, current_price: float) -> float:
    """选取用于九大买入检验的下跌/吸筹侧 P&F 目标。"""
    if not pnf_targets:
        return 0.0
    candidates = []
    for key in ("count_target", "projection_target", "base_low"):
        v = pnf_targets.get(key) or 0
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        if v > 0:
            candidates.append(v)
    if not candidates:
        return 0.0
    # 优先不高于现价的目标（已达到）；否则取最低目标
    below = [c for c in candidates if c <= current_price * 1.05]
    return min(below) if below else min(candidates)
