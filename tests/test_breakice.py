"""BreakIce 信号检测与派发链覆盖。"""
import pandas as pd
from engine.signal_detector import SignalDetector
from engine.thresholds import Thresholds
from engine.signal_chain import DIS_CHAIN


def test_breakice_in_signal_types_and_chain():
    assert "BreakIce" in DIS_CHAIN
    from engine.signal_detector import SIGNAL_TYPES
    assert "BreakIce" in SIGNAL_TYPES


def test_breakice_detection():
    df = pd.DataFrame({
        "trade_date": ["2023-01-01", "2023-01-02", "2023-01-03", "2023-01-04", "2023-01-05"],
        "open":  [10.0, 9.9, 9.8, 9.7, 9.5],
        "high":  [10.2, 10.0, 9.9, 9.8, 9.6],
        "low":   [9.8, 9.7, 9.5, 9.4, 8.8],
        "close": [9.9, 9.8, 9.7, 9.6, 8.9],  # 跌破 ice=9.2
        "volume": [100, 110, 120, 130, 220],  # 放量
    })
    detector = SignalDetector({"signals": {"min_likelihood_to_record": 0.3}})
    thr = Thresholds(
        avg_vol_20=100, atr_20=0.4, joc_vol_threshold=150,
        climax_vol_threshold=200, climax_range_threshold=1.0,
    )
    ctx = {"ice_line": 9.2, "tr_lower": 9.2, "phase_code": "DIS-D", "trend": "DOWN"}
    signals = detector.scan(df, thr, phase_code="DIS-D", context=ctx)
    assert "BreakIce" in [s.signal_type for s in signals]
