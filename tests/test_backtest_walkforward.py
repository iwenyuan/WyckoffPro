"""Walk-forward 信号生成与优化器参数映射。"""
import pandas as pd
import numpy as np
from backtest.engine import BacktestEngine
from backtest.optimizer import BacktestOptimizer


def _ohlcv(n=120, seed=42):
    rng = np.random.default_rng(seed)
    close = 10 + np.cumsum(rng.normal(0, 0.1, n))
    high = close + rng.uniform(0.05, 0.3, n)
    low = close - rng.uniform(0.05, 0.3, n)
    open_ = close + rng.normal(0, 0.05, n)
    vol = rng.integers(80, 200, n)
    dates = pd.bdate_range("2022-01-01", periods=n).strftime("%Y-%m-%d")
    return pd.DataFrame({
        "trade_date": dates,
        "open": open_, "high": high, "low": low, "close": close,
        "volume": vol,
    })


def test_walkforward_generates_signals():
    df = _ohlcv(100)
    config = {"signals": {"min_likelihood_to_record": 0.3}, "thresholds": {"adaptive_lookback": 60}}
    signals = BacktestEngine.generate_signals_walkforward(df, config, min_bars=40)
    assert isinstance(signals, list)
    # 长序列应至少产出若干信号
    assert len(signals) >= 1
    assert "signal_type" in signals[0]
    assert "signal_date" in signals[0]


def test_optimizer_maps_params_to_engine():
    df = _ohlcv(80)
    config = {"signals": {"min_likelihood_to_record": 0.3}, "thresholds": {"adaptive_lookback": 40}}
    signals = BacktestEngine.generate_signals_walkforward(df, config, min_bars=40)
    engine = BacktestEngine(config)
    opt = BacktestOptimizer()
    results = opt.run(
        engine, "TEST.SZ", df, signals,
        param_grid={
            "min_likelihood": [0.4, 0.8],
            "target_rr": [1.5, 2.0],
            "stop_pct": [5.0],
        },
    )
    assert len(results) == 4
    assert "min_likelihood" in results[0]["params"]
    assert "target_rr" in results[0]["params"]


def test_optimizer_compat_old_keys():
    df = _ohlcv(60)
    config = {"signals": {"min_likelihood_to_record": 0.3}, "thresholds": {"adaptive_lookback": 30}}
    signals = BacktestEngine.generate_signals_walkforward(df, config, min_bars=30)
    engine = BacktestEngine(config)
    results = BacktestOptimizer().run(
        engine, "TEST.SZ", df, signals,
        param_grid={"like_threshold": [0.5], "target_pct": [0.10], "stop_pct": [0.05]},
    )
    assert len(results) == 1
    assert results[0]["params"]["stop_type"] == "pct"
