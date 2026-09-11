"""日净值 Sharpe / Calmar，而不是每笔收益 × √252。"""
import numpy as np
import pandas as pd
from backtest.metrics import calc_metrics


def test_sharpe_from_daily_equity_not_trade_pnl():
    rng = np.random.default_rng(0)
    rets = rng.normal(0.001, 0.01, 252)
    eq = 100_000.0 * np.cumprod(1.0 + rets)
    eq = np.concatenate([[100_000.0], eq])
    dates = pd.bdate_range("2022-01-03", periods=len(eq)).strftime("%Y-%m-%d")
    curve = [{"date": d, "equity": float(e), "benchmark": 100_000.0} for d, e in zip(dates, eq)]
    fake_trades = [
        {"pnl_pct": 50.0, "pnl_amount": 1000, "hold_days": 2,
         "open_date": dates[0], "close_date": dates[10]},
        {"pnl_pct": -10.0, "pnl_amount": -200, "hold_days": 2,
         "open_date": dates[20], "close_date": dates[30]},
    ]
    m = calc_metrics(fake_trades, 100_000, equity_curve=curve)
    daily = np.diff(eq) / eq[:-1]
    expect = float(np.mean(daily) / np.std(daily, ddof=1) * np.sqrt(252))
    assert abs(m.sharpe_ratio - round(expect, 2)) < 0.05
    # 若误用两笔交易，Sharpe 会在 8+ 附近，与日收益口径差一个数量级
    assert abs(m.sharpe_ratio) < 4


def test_calmar_and_excess_vs_benchmark():
    dates = pd.bdate_range("2022-01-03", periods=10).strftime("%Y-%m-%d")
    curve = []
    eq = 100.0
    bench = 100.0
    for i, d in enumerate(dates):
        eq *= 1.01
        bench *= 1.005
        curve.append({"date": d, "equity": eq, "benchmark": bench})
    m = calc_metrics([], 100.0, equity_curve=curve)
    assert m.total_return > m.benchmark_return
    assert m.excess_return == round(m.total_return - m.benchmark_return, 1)
    assert m.max_drawdown == 0.0
    assert m.calmar_ratio == 0.0


def test_drawdown_from_equity_curve():
    dates = ["2022-01-01", "2022-01-02", "2022-01-03", "2022-01-04"]
    curve = [
        {"date": dates[0], "equity": 100.0, "benchmark": 100.0},
        {"date": dates[1], "equity": 120.0, "benchmark": 100.0},
        {"date": dates[2], "equity": 90.0, "benchmark": 100.0},
        {"date": dates[3], "equity": 108.0, "benchmark": 100.0},
    ]
    m = calc_metrics([], 100.0, equity_curve=curve)
    assert m.max_drawdown == -25.0
    assert m.total_return == 8.0
    assert m.calmar_ratio != 0
