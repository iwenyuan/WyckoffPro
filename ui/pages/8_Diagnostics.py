"""
ui/pages/8_Diagnostics.py — 诊断模式（near-miss）
解释为何未触发 / 差一点触发某类威科夫信号。
"""
import streamlit as st
import sys
import os
import pandas as pd

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
from main import (
    storage, cleaner, adaptive_thresholds, phase_fsm,
    signal_diagnostics, config,
)
from engine.analysis_context import enrich_ce_context
from ui.components.translations import CN

st.set_page_config(page_title="Diagnostics - WyckoffPro", page_icon="🩺", layout="wide")
st.title("🩺 诊断模式 — 为何未触发？")
st.caption("对全部信号打分，标出 TRIGGERED / NEAR_MISS / BLOCKED，并给出阻断原因与观察提示。")

wl = storage.get_watchlist()
if not wl:
    st.warning("自选股为空，请先在 Settings 添加。")
    st.stop()

stock_list = [f"{w['stock_code']} - {w.get('stock_name', '')}" for w in wl]
sel = st.selectbox("选择标的", stock_list)
code = sel.split(" ")[0]

focus_default = ["Spring", "JOC", "BreakIce", "SC", "SOW", "SOS"]
all_sigs = list(getattr(CN, "SIGNAL", {}).keys()) or focus_default
focus = st.multiselect(
    "关注信号（留空=全部）",
    options=all_sigs,
    default=[s for s in focus_default if s in all_sigs] or focus_default,
)

if st.button("🩺 运行诊断", type="primary"):
    df = storage.get_klines(code, "daily", 250)
    if df.empty:
        st.error("无本地 K 线，请先在 Analysis / Scanner 同步数据。")
        st.stop()
    df = cleaner.clean(df)
    thr = adaptive_thresholds.calc(df)
    phase = phase_fsm.get_current_phase(code, "daily")
    # 轻量上下文（与 pipeline 一致的基础字段）
    ctx = {
        "tr_lower": getattr(phase, "tr_lower", 0),
        "tr_upper": getattr(phase, "tr_upper", 0),
        "creek_line": getattr(phase, "creek_line", 0),
        "ice_line": getattr(phase, "ice_line", 0),
        "phase_code": getattr(phase, "phase_code", "UNKNOWN"),
        "atr_20": float(df["atr_20"].iloc[-1]) if "atr_20" in df.columns else 1.0,
        "low_60d": float(df["low"].tail(60).min()),
        "high_60d": float(df["high"].tail(60).max()),
    }
    close = df["close"]
    ma20 = close.rolling(20, min_periods=5).mean()
    c, m = float(close.iloc[-1]), float(ma20.iloc[-1]) if not pd.isna(ma20.iloc[-1]) else float(close.iloc[-1])
    ctx["trend"] = "UP" if c > m * 1.02 else ("DOWN" if c < m * 0.98 else "SIDEWAYS")
    ctx = enrich_ce_context(df, ctx, config)

    misses = signal_diagnostics.diagnose(
        df, thr,
        phase_code=ctx["phase_code"],
        context=ctx,
        focus_types=focus or None,
    )
    summary = signal_diagnostics.summary(misses)
    st.session_state[f"diag_{code}"] = summary

summary = st.session_state.get(f"diag_{code}")
if not summary:
    st.info("点击上方按钮运行诊断。")
    st.stop()

c1, c2, c3 = st.columns(3)
c1.metric("已触发", len(summary["triggered"]))
c2.metric("差一点 (NEAR_MISS)", len(summary["near_misses"]))
c3.metric("被阻断", len(summary["blocked"]))

if summary["triggered"]:
    st.success("已触发: " + ", ".join(
        f"{CN.signal(t)} ({t})" for t in summary["triggered"]
    ))

st.subheader("差一点触发")
if not summary["near_misses"]:
    st.caption("当前没有接近阈值的信号。")
else:
    for m in summary["near_misses"]:
        with st.expander(
            f"🟡 {CN.signal(m['signal_type'])} ({m['signal_type']}) "
            f"— 似然度 {m['likelihood']:.0%} / 阈值 {m['threshold']:.0%} "
            f"（差 {m['gap']:.0%}）",
            expanded=True,
        ):
            st.write(f"**检测详情:** {m['detail']}")
            if m["blockers"]:
                st.markdown("**阻断点:**")
                for b in m["blockers"]:
                    st.markdown(f"- {b}")
            if m["tips"]:
                st.markdown("**观察提示:**")
                for t in m["tips"]:
                    st.markdown(f"- {t}")

st.subheader("被阻断 / 条件不足")
if not summary["blocked"]:
    st.caption("无硬阻断项。")
else:
    for m in summary["blocked"]:
        st.markdown(
            f"**{CN.signal(m['signal_type'])} ({m['signal_type']})** — {m['detail']}"
        )
        for t in m.get("tips") or []:
            st.caption(f"💡 {t}")

with st.expander("全部打分明细"):
    rows = []
    for m in summary["all"]:
        rows.append({
            "信号": m["signal_type"],
            "中文": CN.signal(m["signal_type"]),
            "状态": m["status"],
            "似然度": m["likelihood"],
            "阈值": m["threshold"],
            "差距": m["gap"],
            "详情": m["detail"],
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
