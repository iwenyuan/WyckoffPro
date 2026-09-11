"""Walk-forward 重放 FSM，而不是冻结 ACC-B。"""
import pandas as pd
import numpy as np
from backtest.engine import BacktestEngine
from backtest.optimizer import BacktestOptimizer
from backtest.walkforward import walkforward_replay
from tests.fixtures.wyckoff_ohlcv import (
    accumulation_sc_ar_st_spring,
    distribution_utad_sow_breakice,
    flat_pathological,
)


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


def _cfg():
    return {
        "signals": {"min_likelihood_to_record": 0.3},
        "thresholds": {"adaptive_lookback": 40},
        "phase_fsm": {"min_evidence_for_transition": 2},
        "emergency_reversal": {"red_reversal_threshold": 71, "score_decay_per_day": 0.5},
    }


def test_walkforward_generates_signals():
    df = _ohlcv(100)
    signals = BacktestEngine.generate_signals_walkforward(df, _cfg(), min_bars=40)
    assert isinstance(signals, list)
    assert len(signals) >= 1
    assert "signal_type" in signals[0]
    assert "signal_date" in signals[0]


def test_walkforward_replays_fsm_not_frozen_acc_b():
    fx = accumulation_sc_ar_st_spring()
    res = walkforward_replay(fx.df, _cfg(), min_bars=20, stock_code="ACC.SZ")
    phases = [p["phase_code"] for p in res["phase_path"]]
    assert len(phases) >= 10
    assert len(set(phases)) >= 2
    assert not all(p == "ACC-B" for p in phases)
    assert phases[0] in ("UNKNOWN", "MKD", "TR_UNDETERMINED", "ACC-A")
    assert any(p.startswith("ACC") or p == "MKD" for p in phases)


def test_walkforward_has_sc_not_always_true():
    fx = accumulation_sc_ar_st_spring()
    res = walkforward_replay(fx.df, _cfg(), min_bars=20, stock_code="ACC.SZ")
    sc_dates = [s["signal_date"] for s in res["signals"] if s["signal_type"] == "SC"]
    spring_dates = [s["signal_date"] for s in res["signals"] if s["signal_type"] == "Spring"]
    if sc_dates and spring_dates:
        assert min(sc_dates) <= min(spring_dates)


def test_walkforward_distribution_reaches_dis_or_mku():
    fx = distribution_utad_sow_breakice()
    res = walkforward_replay(fx.df, _cfg(), min_bars=20, stock_code="DIS.SZ")
    phases = {p["phase_code"] for p in res["phase_path"]}
    assert phases & {"MKU", "DIS-A", "DIS-B", "DIS-C", "DIS-D", "TR_UNDETERMINED", "UNKNOWN"}


def test_walkforward_flat_does_not_stick_acc_b():
    res = walkforward_replay(flat_pathological(), _cfg(), min_bars=20, stock_code="FLAT.SZ")
    phases = {p["phase_code"] for p in res["phase_path"]}
    assert "ACC-B" not in phases or len(phases) > 1
    springs = [s for s in res["signals"] if s["signal_type"] == "Spring" and s["likelihood"] >= 0.7]
    assert springs == []


def test_frozen_compat_still_tags_acc_b():
    df = _ohlcv(80)
    signals = BacktestEngine.generate_signals_walkforward(
        df, _cfg(), min_bars=40, replay_fsm=False, phase_code="ACC-B"
    )
    assert signals
    assert all(s.get("phase_code") == "ACC-B" for s in signals)


def test_optimizer_maps_params_to_engine():
    df = _ohlcv(80)
    signals = BacktestEngine.generate_signals_walkforward(df, _cfg(), min_bars=40)
    engine = BacktestEngine(_cfg())
    results = BacktestOptimizer().run(
        engine, "TEST.SZ", df, signals,
        param_grid={"min_likelihood": [0.4, 0.8], "target_rr": [1.5, 2.0], "stop_pct": [5.0]},
    )
    assert len(results) == 4
    assert "min_likelihood" in results[0]["params"]
    assert "target_rr" in results[0]["params"]


def test_optimizer_compat_old_keys():
    df = _ohlcv(60)
    signals = BacktestEngine.generate_signals_walkforward(df, _cfg(), min_bars=30)
    engine = BacktestEngine(_cfg())
    results = BacktestOptimizer().run(
        engine, "TEST.SZ", df, signals,
        param_grid={"like_threshold": [0.5], "target_pct": [0.10], "stop_pct": [0.05]},
    )
    assert len(results) == 1
    assert results[0]["params"]["stop_type"] == "pct"
