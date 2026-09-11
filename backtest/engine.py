"""
backtest/engine.py — 回测引擎

信号来源:
  - 外部信号列表（Analysis 落库）
  - walk-forward：按日重放 Detector + PhaseFSM + 反面证据

成交规则（默认，可用 config 关闭）:
  - 信号当日不成交，下一根开盘价成交（避免用当根收盘前视）
  - A 股 T+1：买入当日不可卖出
  - 涨停买不进、跌停卖不出
  - 滑点（买卖各 slippage_bps）
"""
from __future__ import annotations
from typing import Dict, List, Optional
import pandas as pd
from loguru import logger

from backtest.ashare import is_limit_down, is_limit_up, limit_pct_for_code, round_lot
from backtest.metrics import calc_metrics
from backtest.walkforward import as_date, ensure_atr, walkforward_replay


class BacktestEngine:
    def __init__(self, config: dict):
        self.config = config or {}
        bt = self.config.get("backtest", {}) or {}
        self.initial_capital = float(bt.get("initial_capital", 100_000.0))
        self.commission_rate = float(bt.get("commission_rate", 0.0003))
        self.stamp_duty = float(bt.get("stamp_duty", 0.001))
        self.position_pct = float(bt.get("position_pct", 0.30))
        self.slippage_bps = float(bt.get("slippage_bps", 5))
        self.fill_next_bar = bool(bt.get("fill_next_bar", True))

        a_share = self.config.get("a_share_adapt", {}) or {}
        self.a_share = bool(a_share.get("enabled", True))
        self.t1_min_hold = bool(a_share.get("t1_entry_delay", True)) if self.a_share else False

    @staticmethod
    def generate_signals_walkforward(
        df: pd.DataFrame,
        config: dict,
        min_bars: int = 60,
        phase_code: str = None,
        stock_code: str = "WF",
        replay_fsm: bool = True,
    ) -> List[Dict]:
        """
        按日生成信号。默认重放 FSM；replay_fsm=False 时退回「冻结阶段」旧行为（仅测试兼容）。
        phase_code 仅在 replay_fsm=False 时使用。
        """
        if replay_fsm:
            return walkforward_replay(
                df, config, min_bars=min_bars, stock_code=stock_code
            )["signals"]

        from engine.signal_detector import SignalDetector
        from engine.thresholds import AdaptiveThresholds

        if df is None or df.empty or len(df) < min_bars + 5:
            return []
        frozen = phase_code or "ACC-B"
        df = ensure_atr(df)
        detector = SignalDetector(config)
        thresholds_calc = AdaptiveThresholds(
            config.get("thresholds", {}).get("adaptive_lookback", 120)
        )
        out: List[Dict] = []
        for i in range(min_bars, len(df)):
            window = df.iloc[: i + 1]
            bar = window.iloc[-1]
            thr = thresholds_calc.calc(window)
            close = window["close"]
            ma20 = close.rolling(20, min_periods=5).mean()
            c = float(close.iloc[-1])
            m = float(ma20.iloc[-1]) if not pd.isna(ma20.iloc[-1]) else c
            trend = "UP" if c > m * 1.02 else ("DOWN" if c < m * 0.98 else "SIDEWAYS")
            tr_lower = float(window["low"].tail(40).quantile(0.15))
            tr_upper = float(window["high"].tail(40).quantile(0.85))
            ctx = {
                "trend": trend,
                "low_60d": float(window["low"].tail(60).min()),
                "high_60d": float(window["high"].tail(60).max()),
                "tr_lower": tr_lower,
                "tr_upper": tr_upper,
                "creek_line": tr_upper,
                "ice_line": tr_lower,
                "phase_code": frozen,
                "atr_20": float(window["atr_20"].iloc[-1] or 1),
                "has_sc": True,
            }
            for s in detector.scan(window, thr, phase_code=frozen, context=ctx):
                d = s.to_dict()
                d["signal_date"] = as_date(bar["trade_date"])
                out.append(d)
        return out

    def run(
        self,
        stock_code: str,
        df: pd.DataFrame,
        signals: List[Dict],
        entry_signal_types: List[str] = None,
        exit_signal_types: List[str] = None,
        stop_type: str = "atr",
        stop_atr_mult: float = 2.0,
        stop_pct: float = 5.0,
        target_rr: float = 2.0,
        min_likelihood: float = 0.55,
    ) -> dict:
        if entry_signal_types is None:
            entry_signal_types = ["Spring", "JOC", "SOS"]
        if exit_signal_types is None:
            exit_signal_types = []

        entry_by_date: Dict[str, Dict] = {}
        exit_by_date: Dict[str, Dict] = {}
        for s in signals:
            stype = s.get("signal_type", "")
            lik = s.get("likelihood", 0)
            d = s.get("signal_date", "")
            if not d:
                continue
            d = as_date(d)
            if stype in entry_signal_types and lik >= min_likelihood:
                if d not in entry_by_date or lik > entry_by_date[d]["likelihood"]:
                    entry_by_date[d] = s
            if stype in exit_signal_types:
                if d not in exit_by_date or lik > exit_by_date[d]["likelihood"]:
                    exit_by_date[d] = s

        trades: List[Dict] = []
        buy_markers: List[Dict] = []
        sell_markers: List[Dict] = []
        equity_curve: List[Dict] = []

        capital = self.initial_capital
        position: Optional[Dict] = None
        pending_buy: Optional[Dict] = None
        slip = self.slippage_bps / 10_000.0
        limit_pct = limit_pct_for_code(stock_code) if self.a_share else 0.0

        df = ensure_atr(df)
        first_close = float(df.iloc[0].get("close", 1) or 1)

        def _hold_days(open_date: str, close_date: str) -> int:
            try:
                return int((pd.to_datetime(close_date) - pd.to_datetime(open_date)).days)
            except Exception:
                return 0

        def _close_position(date: str, exit_price: float, exit_reason: str) -> None:
            nonlocal capital, position
            if position is None:
                return
            sell_px = max(0.01, float(exit_price) * (1.0 - slip))
            pnl = (sell_px - position["entry_price"]) * position["shares"]
            pnl -= sell_px * position["shares"] * (self.commission_rate + self.stamp_duty)
            trade = {
                "stock_code": stock_code,
                "signal_type": position["signal_type"],
                "open_date": position["open_date"],
                "close_date": date,
                "entry_price": round(position["entry_price"], 3),
                "exit_price": round(sell_px, 3),
                "stop_loss": round(position["stop_loss"], 3),
                "target": round(position["target"], 3),
                "shares": position["shares"],
                "pnl_amount": round(pnl, 2),
                "pnl_pct": round((sell_px - position["entry_price"]) / position["entry_price"] * 100, 2),
                "exit_reason": exit_reason,
                "hold_days": _hold_days(position["open_date"], date),
            }
            trades.append(trade)
            sell_markers.append({"date": date, "price": sell_px, "reason": exit_reason})
            capital += pnl
            position = None

        def _open_position(date: str, fill_price: float, sig: Dict, bar_idx: int, atr20: float) -> None:
            nonlocal capital, position
            entry_price = max(0.01, float(fill_price) * (1.0 + slip))
            if stop_type == "atr" and atr20 > 0:
                sl = entry_price - atr20 * stop_atr_mult
            elif stop_type == "pct":
                sl = entry_price * (1 - stop_pct / 100)
            else:
                recent_low = float(df.iloc[max(0, bar_idx - 20): bar_idx + 1]["low"].min())
                sl = recent_low * 0.98
            sl = min(sl, entry_price * 0.9)
            if sl >= entry_price:
                sl = entry_price * 0.95
            risk = entry_price - sl
            target = entry_price + risk * target_rr
            shares = round_lot(int(capital * self.position_pct / entry_price))
            if shares <= 0:
                return
            buy_fee = entry_price * shares * self.commission_rate
            capital -= buy_fee
            position = {
                "stock_code": stock_code,
                "signal_type": sig.get("signal_type"),
                "open_date": date,
                "entry_price": entry_price,
                "stop_loss": round(sl, 3),
                "target": round(target, 3),
                "shares": shares,
            }
            buy_markers.append({
                "date": date,
                "price": entry_price,
                "signal": sig.get("signal_type", ""),
            })

        for idx, bar in df.iterrows():
            date = as_date(bar["trade_date"])
            low = float(bar.get("low", 0) or 0)
            high = float(bar.get("high", 0) or 0)
            open_px = float(bar.get("open", 0) or 0) or float(bar.get("close", 0) or 0)
            close = float(bar.get("close", 0) or 0)
            atr20 = float(bar.get("atr_20", 0) or 0)
            if close <= 0:
                continue
            prev_close = float(df.iloc[int(idx) - 1]["close"]) if int(idx) > 0 else close
            limit_up = self.a_share and is_limit_up(close, high, prev_close, limit_pct)
            limit_dn = self.a_share and is_limit_down(close, low, prev_close, limit_pct)

            can_sell = True
            if position is not None and self.t1_min_hold and date == position["open_date"]:
                can_sell = False
            if position is not None and limit_dn:
                can_sell = False

            exit_price = None
            exit_reason = None
            if position is not None and can_sell:
                if date in exit_by_date:
                    exit_price = close
                    exit_reason = "SIGNAL"
                elif low <= position["stop_loss"]:
                    exit_price = position["stop_loss"]
                    exit_reason = "STOP_LOSS"
                elif high >= position["target"]:
                    exit_price = position["target"]
                    exit_reason = "TARGET"
            if exit_price is not None:
                _close_position(date, exit_price, exit_reason)

            if position is None and pending_buy is not None:
                if limit_up:
                    pending_buy = None
                else:
                    _open_position(date, open_px, pending_buy, int(idx), atr20)
                    pending_buy = None

            if position is None and pending_buy is None and date in entry_by_date:
                sig = entry_by_date[date]
                if self.fill_next_bar:
                    pending_buy = sig
                elif not limit_up:
                    _open_position(date, close, sig, int(idx), atr20)

            if position is not None:
                equity = capital + (close - position["entry_price"]) * position["shares"]
            else:
                equity = capital
            bh_equity = self.initial_capital * (close / first_close)
            equity_curve.append({
                "date": date,
                "equity": round(equity, 2),
                "benchmark": round(bh_equity, 2),
                "in_position": position is not None,
            })

        if position is not None:
            last = df.iloc[-1]
            _close_position(as_date(last["trade_date"]), float(last.get("close") or position["entry_price"]), "END_OF_DATA")
            if equity_curve:
                equity_curve[-1]["equity"] = round(capital, 2)
                equity_curve[-1]["in_position"] = False

        metrics = calc_metrics(trades, self.initial_capital, equity_curve=equity_curve)
        logger.info(
            f"[{stock_code}] 回测完成: 信号{len(entry_by_date)}个, "
            f"交易{len(trades)}次, 胜率{metrics.win_rate}%, 总收益{metrics.total_return}%"
        )
        return {
            "trades": trades,
            "metrics": metrics,
            "signal_count": len(entry_by_date),
            "equity_curve": equity_curve,
            "buy_markers": buy_markers,
            "sell_markers": sell_markers,
        }
