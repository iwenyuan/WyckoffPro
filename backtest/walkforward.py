"""
按日 walk-forward：重放 SignalDetector + PhaseFSM + 反面证据。

与旧实现的差异：
  - 不再把 phase_code 冻结为 ACC-B
  - 不再默认 has_sc=True
  - TR / Creek / Ice 来自 FSM 当前状态，而不是窗口分位数硬编码
  - 状态写在 WalkForwardStore，不污染生产库
"""
from __future__ import annotations
import pandas as pd
from loguru import logger

from backtest.memory_store import WalkForwardStore
from engine.analysis_context import enrich_ce_context
from engine.counter_evidence import CounterEvidenceTracker
from engine.phase_fsm import PHASES, PhaseFSM, PhaseState
from engine.signal_detector import SignalDetector
from engine.thresholds import AdaptiveThresholds


def ensure_atr(df: pd.DataFrame) -> pd.DataFrame:
    out = df.sort_values("trade_date").reset_index(drop=True).copy()
    if "atr_20" not in out.columns or out["atr_20"].fillna(0).eq(0).all():
        prev_close = out["close"].shift(1)
        tr = pd.concat([
            out["high"] - out["low"],
            (out["high"] - prev_close).abs(),
            (out["low"] - prev_close).abs(),
        ], axis=1).max(axis=1)
        out["atr_20"] = tr.rolling(20, min_periods=1).mean()
    return out


def as_date(val) -> str:
    return pd.to_datetime(val).strftime("%Y-%m-%d")


def _trend(window: pd.DataFrame) -> str:
    close = window["close"]
    ma20 = close.rolling(20, min_periods=5).mean()
    c = float(close.iloc[-1])
    m = float(ma20.iloc[-1]) if not pd.isna(ma20.iloc[-1]) else c
    if c > m * 1.02:
        return "UP"
    if c < m * 0.98:
        return "DOWN"
    return "SIDEWAYS"


def _build_context(
    window: pd.DataFrame,
    phase_state: PhaseState,
    sc_low: Optional[float],
    sc_volume: Optional[float],
    sc_idx: Optional[int],
) -> dict:
    bar = window.iloc[-1]
    up = window[window["close"] >= window["open"]]
    down = window[window["close"] < window["open"]]
    ctx = {
        "trend": _trend(window),
        "low_60d": float(window["low"].tail(60).min()),
        "high_60d": float(window["high"].tail(60).max()),
        "tr_upper": float(getattr(phase_state, "tr_upper", 0) or 0),
        "tr_lower": float(getattr(phase_state, "tr_lower", 0) or 0),
        "creek_line": float(getattr(phase_state, "creek_line", 0) or 0),
        "ice_line": float(getattr(phase_state, "ice_line", 0) or 0),
        "phase_code": phase_state.phase_code,
        "atr_20": float(bar.get("atr_20") or 1) or 1.0,
        "has_sc": sc_idx is not None,
        "sc_low": float(sc_low or 0),
        "sc_volume": float(sc_volume or 0),
        "sc_date_idx": int(sc_idx) if sc_idx is not None else None,
        "up_vol": float(up["volume"].tail(20).mean()) if not up.empty else 0.0,
        "down_vol": float(down["volume"].tail(20).mean()) if not down.empty else 0.0,
    }
    ctx["vol_reversal"] = ctx["down_vol"] > ctx["up_vol"] > 0
    return ctx


def walkforward_replay(
    df: pd.DataFrame,
    config: dict,
    min_bars: int = 60,
    stock_code: str = "WF",
    timeframe: str = "daily",
) -> dict:
    """
    返回:
      signals     — 可直接喂给 BacktestEngine.run 的信号字典
      phase_path  — 每日 FSM 状态
      ce_path     — 每日反面积分
    """
    empty = {"signals": [], "phase_path": [], "ce_path": []}
    if df is None or df.empty or len(df) < min_bars + 5:
        return empty

    df = ensure_atr(df)
    store = WalkForwardStore()
    fsm = PhaseFSM(config, store)
    ce = CounterEvidenceTracker(config, store)
    detector = SignalDetector(config)
    thresholds_calc = AdaptiveThresholds(
        config.get("thresholds", {}).get("adaptive_lookback", 120)
    )

    signals_out: list[dict] = []
    phase_path: list[dict] = []
    ce_path: list[dict] = []
    sc_low: Optional[float] = None
    sc_volume: Optional[float] = None
    sc_idx: Optional[int] = None

    for i in range(min_bars, len(df)):
        window = df.iloc[: i + 1]
        bar = window.iloc[-1]
        today = as_date(bar["trade_date"])
        phase_state = fsm.get_current_phase(stock_code, timeframe)
        ce.sync_hypothesis(stock_code, phase_state.phase_code)

        ctx = _build_context(window, phase_state, sc_low, sc_volume, sc_idx)
        ctx = enrich_ce_context(window, ctx, config)
        thr = thresholds_calc.calc(window)
        detected = detector.scan(window, thr, phase_state.phase_code, context=ctx)

        for sig in detected:
            if sig.signal_type == "SC":
                bar_low = float(bar["low"])
                if sc_idx is None:
                    sc_idx = i
                    sc_volume = float(bar["volume"])
                sc_low = bar_low if sc_low is None else min(sc_low, bar_low)
                ctx["has_sc"] = True
                ctx["sc_low"] = sc_low
                ctx["sc_volume"] = sc_volume
                ctx["sc_date_idx"] = sc_idx

        sig_dicts = [s.to_dict() for s in detected]
        ce_result = ce.update(stock_code, bar, ctx, sig_dicts)
        phase_state = fsm.process_bar(stock_code, window, detected, ce_result, timeframe)
        ce.sync_hypothesis(stock_code, phase_state.phase_code)

        ce_state = ce.get_state(stock_code)
        for d in sig_dicts:
            d["signal_date"] = today
            d["phase_code"] = phase_state.phase_code
            d["ce_score"] = round(float(ce_state.score), 2)
            d["ce_alert"] = ce_state.alert_level
            signals_out.append(d)

        phase_path.append({
            "date": today,
            "phase_code": phase_state.phase_code,
            "confidence": round(float(phase_state.confidence), 3),
            "tr_upper": round(float(phase_state.tr_upper or 0), 4),
            "tr_lower": round(float(phase_state.tr_lower or 0), 4),
            "hypothesis": (PHASES.get(phase_state.phase_code) or {}).get("hypothesis"),
        })
        ce_path.append({
            "date": today,
            "score": round(float(ce_state.score), 2),
            "alert": ce_state.alert_level,
            "hypothesis": ce_state.hypothesis,
            "reversal": bool(ce_result.get("reversal_triggered")),
        })

    logger.info(
        f"Walk-forward 重放 {stock_code}: 信号 {len(signals_out)} 条，"
        f"覆盖 {len(phase_path)} 个交易日"
    )
    return {"signals": signals_out, "phase_path": phase_path, "ce_path": ce_path}
