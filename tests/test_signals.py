"""教科书信号 + 病理序列。"""
import pandas as pd
from engine.signal_detector import SignalDetector
from engine.thresholds import AdaptiveThresholds, Thresholds
from backtest.walkforward import ensure_atr
from tests.fixtures.wyckoff_ohlcv import (
    accumulation_sc_ar_st_spring,
    distribution_utad_sow_breakice,
    flat_pathological,
    all_up_pathological,
    single_bar,
    empty_ohlcv,
)


def _thr_manual(**kwargs):
    base = dict(
        avg_vol_20=100, atr_20=0.5, low_vol_threshold=80,
        climax_vol_threshold=200, climax_range_threshold=1.0,
        st_vol_ratio=0.7, joc_vol_threshold=150, spring_max_penetration=0.75,
    )
    base.update(kwargs)
    return Thresholds(**base)


def test_spring_detection():
    df = pd.DataFrame({
        "trade_date": ["2023-01-01", "2023-01-02", "2023-01-03", "2023-01-04", "2023-01-05"],
        "open": [10.0, 9.8, 9.5, 9.2, 8.8],
        "high": [10.2, 9.9, 9.6, 9.3, 9.5],
        "low": [9.7, 9.4, 9.1, 8.7, 8.6],
        "close": [9.8, 9.5, 9.2, 8.8, 9.4],
        "volume": [100, 110, 120, 150, 80],
    })
    detector = SignalDetector({"signals": {"min_likelihood_to_record": 0.3}})
    thresholds = _thr_manual()
    ctx = {"tr_lower": 9.0, "has_sc": True}
    signals = detector.scan(df, thresholds, phase_code="ACC-B", context=ctx)
    assert "Spring" in [s.signal_type for s in signals]


def test_textbook_spring_on_labeled_bar():
    fx = accumulation_sc_ar_st_spring()
    i = fx.labels["Spring"]
    df = ensure_atr(fx.df.iloc[: i + 1])
    detector = SignalDetector({"signals": {"min_likelihood_to_record": 0.3}})
    thr = AdaptiveThresholds(60).calc(df)
    ar = fx.labels["AR"]
    tr_lower = float(df.iloc[ar:i]["low"].quantile(0.15))
    ctx = {
        "tr_lower": tr_lower,
        "tr_upper": float(df.iloc[ar:i]["high"].quantile(0.85)),
        "has_sc": True,
        "trend": "SIDEWAYS",
        "low_60d": float(df["low"].min()),
        "phase_code": "ACC-B",
        "atr_20": float(df["atr_20"].iloc[-1]),
    }
    types = [s.signal_type for s in detector.scan(df, thr, "ACC-B", ctx)]
    assert "Spring" in types


def test_textbook_breakice_on_labeled_bar():
    fx = distribution_utad_sow_breakice()
    i = fx.labels["BreakIce"]
    df = ensure_atr(fx.df.iloc[: i + 1])
    detector = SignalDetector({"signals": {"min_likelihood_to_record": 0.3}})
    thr = AdaptiveThresholds(60).calc(df)
    ice = float(df.iloc[fx.labels["BC"]:i]["low"].quantile(0.15))
    ctx = {"ice_line": ice, "tr_lower": ice, "phase_code": "DIS-D", "trend": "DOWN"}
    types = [s.signal_type for s in detector.scan(df, thr, "DIS-D", ctx)]
    assert "BreakIce" in types


def test_utad_only_in_distribution():
    fx = distribution_utad_sow_breakice()
    i = fx.labels["UTAD"]
    df = ensure_atr(fx.df.iloc[: i + 1])
    detector = SignalDetector({"signals": {"min_likelihood_to_record": 0.2}})
    thr = AdaptiveThresholds(60).calc(df)
    tr_upper = float(df["high"].tail(20).quantile(0.85))
    acc = detector.scan(df, thr, "ACC-C", context={"tr_upper": tr_upper, "phase_code": "ACC-C"})
    dis = detector.scan(df, thr, "DIS-B", context={"tr_upper": tr_upper, "phase_code": "DIS-B"})
    assert "UTAD" not in [s.signal_type for s in acc]
    scores = detector.score_all(df, thr, "DIS-B", context={"tr_upper": tr_upper, "phase_code": "DIS-B"})
    assert scores["UTAD"][0] > 0
    assert "UTAD" in [s.signal_type for s in dis] or scores["UTAD"][0] >= 0.2


def test_pathological_empty_and_single_bar():
    detector = SignalDetector({"signals": {"min_likelihood_to_record": 0.3}})
    thr = _thr_manual()
    assert detector.scan(empty_ohlcv(), thr) == []
    assert detector.scan(single_bar(), thr) == []
    assert detector.score_all(single_bar(), thr) == {}


def test_pathological_flat_no_confident_spring():
    df = ensure_atr(flat_pathological())
    detector = SignalDetector({"signals": {"min_likelihood_to_record": 0.3}})
    thr = AdaptiveThresholds(40).calc(df)
    scores = detector.score_all(df, thr, "UNKNOWN", context={"phase_code": "UNKNOWN"})
    assert scores["Spring"][0] == 0.0


def test_pathological_all_up_no_selling_climax():
    df = ensure_atr(all_up_pathological())
    detector = SignalDetector({"signals": {"min_likelihood_to_record": 0.3}})
    thr = AdaptiveThresholds(40).calc(df)
    ctx = {"trend": "UP", "low_60d": float(df["low"].min()), "phase_code": "MKU"}
    scores = detector.score_all(df, thr, "MKU", ctx)
    assert scores["SC"][0] < 0.6
