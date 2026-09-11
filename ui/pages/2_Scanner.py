"""
ui/pages/2_Scanner.py — 全量扫描 + 告警
"""
import streamlit as st
import sys
import os
import asyncio
import pandas as pd
from datetime import date, timedelta

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
from main import (
    daily_analysis_pipeline, storage, collector, config,
    trading_calendar, STALE_TRADING_GAPS,
    alert_dispatcher,
)
from alerts.notifier import build_alerts_from_scan
from ui.components.glossary import tip, md_tip
from ui.components.translations import CN

st.set_page_config(page_title="Scanner - WyckoffPro", page_icon="🔍")
st.title("🔍 每日信号扫描")
st.write("扫描自选股：同步数据 → 分析管线 → 按规则发送告警（本地日志 / Telegram）。")

send_alerts = st.checkbox(
    "扫描后发送告警",
    value=bool(config.get("alerts", {}).get("enabled", True)),
    help="冷却期内同一标的同类告警不会重复发送",
)
ai_on = st.checkbox(
    "启用 AI 证伪（较慢，需 API）",
    value=bool(config.get("ai", {}).get("enabled", False)),
)

if st.button("🚀 开始全量扫描 (Daily Pipeline)", type="primary"):
    wl = storage.get_watchlist()
    if not wl:
        st.warning("暂无自选股。")
    else:
        progress_bar = st.progress(0)
        status_text = st.empty()

        results = []
        pending_alerts = []
        # 扫描前先确保交易日历覆盖到今天，避免缺口误判为 0
        try:
            if trading_calendar.is_calendar_behind() or len(storage.get_trade_dates() or []) < 200:
                collector.ensure_benchmark_and_calendar(
                    config.get("data", {}).get("benchmark_index", "000001.SH"), 1
                )
                trading_calendar.invalidate()
        except Exception:
            pass

        for i, w in enumerate(wl):
            code = w["stock_code"]
            name = w.get("stock_name", "")
            status_text.text(f"正在扫描: {code} {name} ... ({i+1}/{len(wl)})")

            try:
                _raw = storage.get_latest_date(code, "daily")
                _gap = 9999
                _ldt = None
                if _raw:
                    try:
                        _ldt = pd.to_datetime(str(_raw))
                        _gap = trading_calendar.trading_days_since(_ldt)
                    except Exception:
                        pass
                if _ldt is None or _gap >= STALE_TRADING_GAPS.get("daily", 1):
                    _sf = ((_ldt + timedelta(days=1)).strftime("%Y%m%d")
                           if _ldt else (date.today() - timedelta(days=730)).strftime("%Y%m%d"))
                    _dfn = collector.fetch_klines(code, "daily", _sf)
                    if not _dfn.empty:
                        storage.save_klines(code, _dfn, "daily")
                        status_text.text(f"已同步 {code} 新增 {len(_dfn)} 条，继续分析…")

                res = asyncio.run(
                    daily_analysis_pipeline(code, ai_enabled=ai_on, compare_rule=True)
                )
                if "error" in res:
                    st.error(f"{code} 扫描失败: {res['error']}")
                else:
                    results.append(res)
                    pending_alerts.extend(build_alerts_from_scan(res, config, stock_name=name))
            except Exception as e:
                st.error(f"{code} 发生异常: {e}")

            progress_bar.progress((i + 1) / len(wl))

        status_text.text("扫描完成！")
        st.success(f"扫描完毕：{len(results)} / {len(wl)} 只成功。")

        if send_alerts and pending_alerts:
            sent = alert_dispatcher.dispatch(pending_alerts)
            st.info(f"📢 告警候选 {len(pending_alerts)} 条，实际发送 {len(sent)} 条（其余在冷却中或通道未配置）")
            if sent:
                for a in sent:
                    st.write(f"- {a.get('stock_code')} {a.get('title')}")
        elif send_alerts:
            st.caption("本次无符合条件的告警。")

        if results:
            st.subheader("今日扫描信号概览")
            for r in results:
                code = r["stock_code"]
                name = next((w.get("stock_name", "") for w in wl if w["stock_code"] == code), "")
                advice = r.get("advice", {}).get("advice_type", "WAIT")
                conf = r.get("advice", {}).get("confidence", 0)
                meta = r.get("execution_meta", {})
                duration = meta.get("total_duration", 0)
                end_time = str(meta.get("end_time", "N/A"))[-8:]

                with st.expander(
                    f"[{code} {name}] 建议: {CN.advice(advice)} ({conf}%) | "
                    f"耗时: {duration}s | 完成: {end_time}"
                ):
                    if r.get("alerts"):
                        for alert in r.get("alerts"):
                            st.warning(f"⚠️ {alert.get('message')}")
                    if meta.get("steps"):
                        cols = st.columns(min(6, len(meta["steps"])))
                        for j, step in enumerate(meta["steps"][:6]):
                            cols[j].caption(f"{step.get('name')}\n{step.get('duration', 0)}s")
                    if r.get("signals"):
                        sig_html = " &nbsp;|&nbsp; ".join(
                            md_tip(s["signal_type"]) for s in r["signals"]
                        )
                        st.markdown(f"**检测到的信号：** {sig_html}", unsafe_allow_html=True)
                    st.write(r.get("advice", {}).get("summary", ""))

        with st.expander("📖 威科夫信号术语说明"):
            for term in ["SC", "AR", "ST", "Spring", "SOS", "SOW", "UT", "UTAD",
                         "JOC", "BreakIce", "LPSY", "VDB", "BC", "PSY"]:
                st.markdown(f"**{term}** — {tip(term)}")
