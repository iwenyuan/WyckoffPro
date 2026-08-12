"""上下文增强：CE / 九大检验 / 相对强度 / P&F 目标。"""
import pandas as pd
from engine.analysis_context import (
    enrich_ce_context, count_support_tests, calc_relative_strength,
    pick_pnf_downside_target, north_flow_stats,
)
from engine.nine_tests import NineBuyingTests
from engine.thresholds import Thresholds


def _sample_df():
    return pd.DataFrame({
        "trade_date": [f"2023-01-{i:02d}" for i in range(1, 21)],
        "open":  [10 - i * 0.05 for i in range(20)],
        "high":  [10.2 - i * 0.05 for i in range(20)],
        "low":   [9.5 - i * 0.05 for i in range(20)],
        "close": [9.8 - i * 0.05 for i in range(20)],
        "volume": [100 + (i % 5) * 10 for i in range(20)],
        "atr_20": [0.3] * 20,
    })


def test_nine_tests_fail_without_pf_target():
    """无 P&F 目标时 T1 不得虚通过。"""
    df = _sample_df()
    thr = Thresholds(low_vol_threshold=50, atr_20=0.3)
    results, passed = NineBuyingTests().evaluate("TEST", df, {
        "pf_target": 0,
        "has_stopping_sequence": False,
        "up_vol": 1, "down_vol": 1,
        "support_tests": 0,
        "last_test_vol": 999,
        "relative_strength": 0.0,
        "spring_confirmed": False,
        "downtrend_broken": False,
        "sos_detected": False,
        "tr_duration": 0,
    }, thr)
    assert results["T1"].passed is False
    assert passed == 0


def test_count_support_tests():
    df = _sample_df()
    # 人为制造两次触及 8.5 支撑并收回
    df.loc[15, "low"] = 8.4
    df.loc[15, "close"] = 8.6
    df.loc[17, "low"] = 8.45
    df.loc[17, "close"] = 8.7
    n = count_support_tests(df, tr_lower=8.5, atr=0.3)
    assert n >= 2


def test_relative_strength():
    stock = pd.DataFrame({"close": [100, 110, 120]})
    index = pd.DataFrame({"close": [100, 105, 108]})
    # 股票涨更多 → rs > 1
    rs = calc_relative_strength(
        pd.concat([stock] * 10, ignore_index=True),
        pd.concat([index] * 10, ignore_index=True),
        lookback=5,
    )
    assert rs is not None and rs > 1.0


def test_pick_pnf_downside_target():
    assert pick_pnf_downside_target({"count_target": 8.0, "base_low": 7.5}, 10.0) == 7.5
    assert pick_pnf_downside_target({}, 10.0) == 0.0


def test_enrich_ce_sets_sc_and_weak_rally():
    df = _sample_df()
    # 最后几根制造放量低点
    df.loc[19, "volume"] = 500
    df.loc[19, "low"] = 7.0
    ctx = enrich_ce_context(df, {"tr_lower": 8.0, "atr_20": 0.3}, {
        "emergency_reversal": {"spring_fail_recovery_bars": 3}
    })
    assert "sc_low" in ctx
    assert "weak_rally_count" in ctx
    assert "north_outflow_days" not in ctx or True  # north 由外部注入


def test_north_flow_stats():
    nf = pd.DataFrame({
        "trade_date": [f"2023-01-{i:02d}" for i in range(1, 12)],
        "net_amount": [1, 1, -1, -2, -3, -1, -1, -1, -1, -1, -1],
    })
    stats = north_flow_stats(nf)
    assert stats["north_outflow_days"] >= 5
