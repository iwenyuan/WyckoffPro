"""告警提炼/冷却 与 诊断 near-miss。"""
import tempfile
import os
import pandas as pd
from data.storage import DataStorage
from alerts.notifier import AlertDispatcher, build_alerts_from_scan
from engine.diagnostics import SignalDiagnostics
from engine.thresholds import Thresholds


def test_build_alerts_from_scan():
    result = {
        "stock_code": "000001.SZ",
        "phase": "ACC-C",
        "counter_score": 55,
        "alert_level": "ORANGE",
        "advice": {"advice_type": "BUY", "confidence": 70, "summary": "测试买入"},
        "signals": [
            {"signal_type": "Spring", "likelihood": 0.8, "rule_detail": "穿透=0.5"},
            {"signal_type": "PSY", "likelihood": 0.4, "rule_detail": "弱"},
        ],
    }
    alerts = build_alerts_from_scan(result, {
        "alerts": {
            "min_advice_types": ["BUY"],
            "min_signal_likelihood": 0.6,
            "critical_signals": ["Spring"],
            "alert_on_ce_levels": ["ORANGE"],
        }
    }, stock_name="平安银行")
    kinds = {a["kind"] for a in alerts}
    assert "advice:BUY" in kinds
    assert "signal:Spring" in kinds
    assert "ce:ORANGE" in kinds


def test_alert_cooldown():
    with tempfile.TemporaryDirectory() as td:
        storage = DataStorage(os.path.join(td, "t.db"))
        disp = AlertDispatcher({
            "alerts": {"enabled": True, "channels": ["local"], "cooldown_hours": 24}
        }, storage=storage)
        alerts = [{
            "stock_code": "000001.SZ", "stock_name": "X",
            "kind": "advice:BUY", "title": "BUY", "detail": "d",
        }]
        sent1 = disp.dispatch(alerts)
        sent2 = disp.dispatch(alerts)
        assert len(sent1) == 1
        assert len(sent2) == 0  # 冷却


def test_diagnostics_near_miss_or_triggered():
    df = pd.DataFrame({
        "trade_date": [f"2023-01-{i:02d}" for i in range(1, 11)],
        "open":  [10 - 0.1 * i for i in range(10)],
        "high":  [10.2 - 0.1 * i for i in range(10)],
        "low":   [9.5 - 0.1 * i for i in range(10)],
        "close": [9.8 - 0.1 * i for i in range(10)],
        "volume": [100] * 9 + [80],
    })
    # 制造 Spring 形态
    df.loc[9, "low"] = 8.6
    df.loc[9, "close"] = 9.4
    df.loc[9, "high"] = 9.5
    df.loc[9, "open"] = 8.8
    thr = Thresholds(avg_vol_20=100, atr_20=0.5, climax_vol_threshold=200,
                     joc_vol_threshold=150, low_vol_threshold=80)
    diag = SignalDiagnostics({"signals": {"min_likelihood_to_record": 0.3},
                              "diagnostics": {"near_miss_band": 0.15}})
    misses = diag.diagnose(
        df, thr, phase_code="ACC-B",
        context={"tr_lower": 9.0, "has_sc": True, "phase_code": "ACC-B", "atr_20": 0.5},
        focus_types=["Spring"],
    )
    assert misses
    assert misses[0].signal_type == "Spring"
    assert misses[0].status in ("TRIGGERED", "NEAR_MISS")


def test_diagnostics_blocked_without_tr():
    df = pd.DataFrame({
        "trade_date": [f"2023-01-0{i}" for i in range(1, 6)],
        "open": [10]*5, "high": [10.2]*5, "low": [9.8]*5,
        "close": [10]*5, "volume": [100]*5,
    })
    thr = Thresholds(avg_vol_20=100, atr_20=0.5)
    diag = SignalDiagnostics({"signals": {"min_likelihood_to_record": 0.3}})
    misses = diag.diagnose(df, thr, context={"tr_lower": 0, "phase_code": "UNKNOWN"},
                           focus_types=["Spring"])
    assert misses[0].status in ("BLOCKED", "FAR")
    assert "无TR" in misses[0].detail or misses[0].likelihood == 0
