"""下一根开盘成交、T+1、涨停买不进。"""
import pandas as pd
from backtest.engine import BacktestEngine


def _df(rows):
    return pd.DataFrame(rows)


def test_fill_next_open_not_signal_close():
    rows = []
    for i, d in enumerate(pd.bdate_range("2022-01-03", periods=6)):
        px = 10.0 + i
        rows.append({
            "trade_date": d.strftime("%Y-%m-%d"),
            "open": px, "high": px + 0.2, "low": px - 0.2, "close": px + 0.1,
            "volume": 1000, "atr_20": 0.3,
        })
    df = _df(rows)
    sig_date = df.iloc[1]["trade_date"]
    nxt = df.iloc[2]
    engine = BacktestEngine({
        "backtest": {"initial_capital": 100000, "fill_next_bar": True, "slippage_bps": 0},
        "a_share_adapt": {"enabled": True, "t1_entry_delay": True},
    })
    res = engine.run(
        "000001.SZ", df,
        [{"signal_type": "Spring", "likelihood": 0.9, "signal_date": sig_date}],
        entry_signal_types=["Spring"], exit_signal_types=[],
        stop_type="pct", stop_pct=50.0, target_rr=10.0, min_likelihood=0.5,
    )
    assert res["trades"]
    t = res["trades"][0]
    assert t["open_date"] == nxt["trade_date"]
    assert abs(t["entry_price"] - float(nxt["open"])) < 1e-6


def test_t1_cannot_sell_on_entry_day():
    dates = pd.bdate_range("2022-01-03", periods=5).strftime("%Y-%m-%d").tolist()
    rows = [
        {"trade_date": dates[0], "open": 10, "high": 10.2, "low": 9.8, "close": 10, "volume": 1000, "atr_20": 0.3},
        {"trade_date": dates[1], "open": 10, "high": 10.2, "low": 9.8, "close": 10, "volume": 1000, "atr_20": 0.3},
        {"trade_date": dates[2], "open": 10, "high": 10.1, "low": 8.0, "close": 8.2, "volume": 1000, "atr_20": 0.3},
        {"trade_date": dates[3], "open": 8.2, "high": 8.3, "low": 7.5, "close": 7.6, "volume": 1000, "atr_20": 0.3},
        {"trade_date": dates[4], "open": 7.6, "high": 7.7, "low": 7.5, "close": 7.6, "volume": 1000, "atr_20": 0.3},
    ]
    engine = BacktestEngine({
        "backtest": {"initial_capital": 100000, "fill_next_bar": True, "slippage_bps": 0},
        "a_share_adapt": {"enabled": True, "t1_entry_delay": True},
    })
    res = engine.run(
        "600000.SH", _df(rows),
        [{"signal_type": "Spring", "likelihood": 0.9, "signal_date": dates[1]}],
        entry_signal_types=["Spring"], stop_type="pct", stop_pct=5.0,
        target_rr=8.0, min_likelihood=0.5,
    )
    assert res["trades"]
    t = res["trades"][0]
    assert t["open_date"] == dates[2]
    assert t["close_date"] != dates[2]
    assert t["exit_reason"] in ("STOP_LOSS", "END_OF_DATA")


def test_limit_up_cancels_pending_buy():
    dates = pd.bdate_range("2022-01-03", periods=4).strftime("%Y-%m-%d").tolist()
    rows = [
        {"trade_date": dates[0], "open": 10, "high": 10.1, "low": 9.9, "close": 10.0, "volume": 1000, "atr_20": 0.2},
        {"trade_date": dates[1], "open": 10, "high": 10.1, "low": 9.9, "close": 10.0, "volume": 1000, "atr_20": 0.2},
        {"trade_date": dates[2], "open": 10.5, "high": 11.0, "low": 10.4, "close": 11.0, "volume": 1000, "atr_20": 0.2},
        {"trade_date": dates[3], "open": 11.0, "high": 11.1, "low": 10.8, "close": 10.9, "volume": 1000, "atr_20": 0.2},
    ]
    engine = BacktestEngine({
        "backtest": {"initial_capital": 100000, "fill_next_bar": True, "slippage_bps": 0},
        "a_share_adapt": {"enabled": True, "t1_entry_delay": True},
    })
    res = engine.run(
        "000001.SZ", _df(rows),
        [{"signal_type": "Spring", "likelihood": 0.9, "signal_date": dates[1]}],
        entry_signal_types=["Spring"], stop_type="pct", stop_pct=20.0,
        min_likelihood=0.5,
    )
    assert res["trades"] == []
    assert res["buy_markers"] == []
