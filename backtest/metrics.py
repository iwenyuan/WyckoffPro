"""
backtest/metrics.py — 回测绩效指标

Sharpe / Calmar / 最大回撤优先用逐日净值曲线（与 Qlib / vectorbt 口径一致），
不再用「每笔收益率 × √252」。
"""
from __future__ import annotations
from typing import List, Optional
import numpy as np
import pandas as pd
from dataclasses import dataclass


@dataclass
class BacktestMetrics:
    total_trades: int = 0
    win_trades: int = 0
    lose_trades: int = 0
    win_rate: float = 0.0
    avg_win_pct: float = 0.0
    avg_loss_pct: float = 0.0
    profit_factor: float = 0.0
    max_drawdown: float = 0.0
    annualized_return: float = 0.0
    sharpe_ratio: float = 0.0
    calmar_ratio: float = 0.0
    total_return: float = 0.0
    avg_hold_days: float = 0.0
    benchmark_return: float = 0.0
    excess_return: float = 0.0


def _trade_stats(trades: list, m: BacktestMetrics) -> None:
    m.total_trades = len(trades)
    wins = [t for t in trades if t.get("pnl_pct", 0) > 0]
    losses = [t for t in trades if t.get("pnl_pct", 0) <= 0]
    m.win_trades = len(wins)
    m.lose_trades = len(losses)
    m.win_rate = round(m.win_trades / m.total_trades * 100, 1) if m.total_trades else 0.0
    m.avg_win_pct = round(float(np.mean([t["pnl_pct"] for t in wins])), 1) if wins else 0.0
    m.avg_loss_pct = round(float(np.mean([t["pnl_pct"] for t in losses])), 1) if losses else 0.0
    total_wins = sum(t.get("pnl_amount", 0) for t in wins)
    total_losses = abs(sum(t.get("pnl_amount", 0) for t in losses))
    m.profit_factor = round(total_wins / total_losses, 2) if total_losses > 0 else (
        float("inf") if total_wins > 0 else 0.0
    )
    m.avg_hold_days = round(float(np.mean([t.get("hold_days", 0) for t in trades])), 1)


def _from_equity_points(points: np.ndarray) -> tuple[float, float]:
    """返回 (total_return_pct, max_drawdown_pct)。回撤为负数。"""
    if len(points) == 0 or points[0] == 0:
        return 0.0, 0.0
    total = round(float((points[-1] / points[0] - 1.0) * 100), 1)
    peak = np.maximum.accumulate(points)
    dd = (points - peak) / np.where(peak == 0, 1.0, peak)
    max_dd = round(float(dd.min() * 100), 1)
    return total, max_dd


def _sharpe_from_daily(equity: np.ndarray) -> float:
    if len(equity) < 3:
        return 0.0
    base = equity[:-1]
    valid = base > 0
    if valid.sum() < 2:
        return 0.0
    rets = (equity[1:][valid] - base[valid]) / base[valid]
    if len(rets) < 2:
        return 0.0
    std = float(np.std(rets, ddof=1))
    if std <= 0:
        return 0.0
    return round(float(np.mean(rets) / std * np.sqrt(252)), 2)


def _annualized(start_val: float, end_val: float, start_date: str, end_date: str) -> float:
    if start_val <= 0:
        return 0.0
    try:
        start = pd.to_datetime(start_date)
        end = pd.to_datetime(end_date)
        years = max((end - start).days / 365.0, 1.0 / 365.0)
        return round(float((end_val / start_val) ** (1.0 / years) - 1.0) * 100, 1)
    except Exception:
        return 0.0


def calc_metrics(
    trades: list,
    initial_capital: float = 100000,
    equity_curve: Optional[List[dict]] = None,
) -> BacktestMetrics:
    """
    trades         — 成交列表（胜率 / 盈亏比 / 持仓天）
    equity_curve   — [{"date", "equity", "benchmark"}]；有则用其算 Sharpe / Calmar / 回撤
    """
    m = BacktestMetrics()
    if trades:
        _trade_stats(trades, m)

    if equity_curve:
        eq = np.array([float(p.get("equity", initial_capital)) for p in equity_curve], dtype=float)
        bench = np.array([
            float(p.get("benchmark", initial_capital)) for p in equity_curve
        ], dtype=float)
        m.total_return, m.max_drawdown = _from_equity_points(eq)
        m.sharpe_ratio = _sharpe_from_daily(eq)
        m.annualized_return = _annualized(
            float(eq[0]), float(eq[-1]),
            str(equity_curve[0].get("date", "")),
            str(equity_curve[-1].get("date", "")),
        )
        if m.max_drawdown < 0:
            m.calmar_ratio = round(m.annualized_return / abs(m.max_drawdown), 2)
        else:
            m.calmar_ratio = 0.0
        if len(bench) and bench[0] > 0:
            m.benchmark_return = round(float((bench[-1] / bench[0] - 1.0) * 100), 1)
            m.excess_return = round(m.total_return - m.benchmark_return, 1)
        return m

    if not trades:
        return m

    equity = [initial_capital]
    for t in trades:
        equity.append(equity[-1] + t.get("pnl_amount", 0))
    arr = np.array(equity, dtype=float)
    m.total_return, m.max_drawdown = _from_equity_points(arr)
    if len(trades) >= 1 and trades[0].get("open_date") and trades[-1].get("close_date"):
        m.annualized_return = _annualized(
            initial_capital, float(arr[-1]),
            trades[0]["open_date"], trades[-1]["close_date"],
        )
    if m.max_drawdown < 0:
        m.calmar_ratio = round(m.annualized_return / abs(m.max_drawdown), 2)
    return m
