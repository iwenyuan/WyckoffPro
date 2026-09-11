"""
ui/pages/6_Settings.py — 自选股 + 可写系统参数
"""
import streamlit as st
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '../..')))
from main import storage, collector
from config.runtime import (
    load_yaml, apply_env_overrides, mask_secret,
    update_settings, apply_to_main_module, DEFAULT_YAML, save_yaml,
)

st.set_page_config(page_title="Settings - WyckoffPro", page_icon="⚙️")
st.title("⚙️ 系统设置")

tab1, tab2, tab3, tab4 = st.tabs(["自选股管理 (Watchlist)", "系统参数", "数据同步", "告警"])

with tab1:
    st.subheader("当前自选股")
    wl = storage.get_watchlist()

    if wl:
        for w in wl:
            col1, col2, col3, col4 = st.columns([2, 3, 3, 2])
            col1.write(f"**{w['stock_code']}**")
            col2.write(w.get("stock_name", ""))
            col3.write(w.get("added_at", "-"))
            if col4.button("删除", key=f"del_{w['stock_code']}"):
                with storage._get_conn() as conn:
                    conn.execute("DELETE FROM watchlist WHERE stock_code=?", (w['stock_code'],))
                st.success(f"已删除 {w['stock_code']}")
                st.rerun()
    else:
        st.info("自选股为空")

    st.divider()
    st.subheader("添加自选股")
    new_code = st.text_input("股票代码 (如 000001.SZ, 600519.SH)")
    new_name = st.text_input("股票名称")
    if st.button("➕ 添加"):
        if new_code:
            try:
                storage.add_to_watchlist(new_code, new_name)
                st.success("添加成功！")
                st.rerun()
            except Exception as e:
                st.error(f"添加失败: {e}")

with tab2:
    st.subheader("关键参数（可保存）")
    cfg = apply_env_overrides(load_yaml())
    data_cfg = cfg.get("data", {})
    ai_cfg = cfg.get("ai", {})
    risk_cfg = cfg.get("risk", {})

    with st.form("settings_form"):
        st.markdown("**数据源**")
        c1, c2 = st.columns(2)
        with c1:
            tushare_token = st.text_input(
                "Tushare Token",
                value="",
                type="password",
                placeholder=mask_secret(data_cfg.get("tushare_token", "")) or "未配置",
                help="留空表示不修改；密钥默认写入 .env，不进 yaml",
            )
            tushare_api_url = st.text_input(
                "Tushare API URL（可选代理）",
                value=data_cfg.get("tushare_api_url") or "",
                placeholder="留空=官方默认",
            )
            benchmark = st.text_input(
                "相对强度基准指数",
                value=data_cfg.get("benchmark_index", "000001.SH"),
            )
        with c2:
            moonshot_key = st.text_input(
                "月之暗面 (Moonshot/Kimi) API Key",
                value="",
                type="password",
                placeholder=mask_secret(ai_cfg.get("api_key", "")) or "未配置",
                help="在 platform.moonshot.cn 申请；写入 .env 的 MOONSHOT_API_KEY",
            )
            ai_model = st.text_input(
                "AI 模型",
                value=ai_cfg.get("model", "moonshot-v1-32k"),
                help="常用: moonshot-v1-32k / kimi-k2.5 / kimi-k3",
            )
            ai_enabled = st.checkbox("启用 AI 证伪", value=bool(ai_cfg.get("enabled", True)))
            portfolio_value = st.number_input(
                "账户总资产 portfolio_value（元）",
                min_value=0.0,
                value=float(risk_cfg.get("portfolio_value", 1_000_000) or 0),
                step=10000.0,
                help="用于自动仓位；0=跳过仓位计算",
            )

        keep_in_yaml = st.checkbox("同时把密钥写入 default.yaml（不推荐）", value=False)
        submitted = st.form_submit_button("💾 保存配置", type="primary")

    if submitted:
        try:
            new_cfg = update_settings(
                tushare_token=tushare_token or None,
                ai_api_key=moonshot_key or None,
                tushare_api_url=tushare_api_url,
                ai_enabled=ai_enabled,
                portfolio_value=portfolio_value,
                benchmark_index=benchmark,
                keep_secrets_in_yaml=keep_in_yaml,
            )
            # 模型名直接写 yaml
            if ai_model and ai_model.strip():
                raw_cfg = load_yaml()
                raw_cfg.setdefault("ai", {})["model"] = ai_model.strip()
                raw_cfg["ai"]["api_provider"] = "moonshot"
                raw_cfg["ai"]["api_base_url"] = "https://api.moonshot.cn/v1"
                save_yaml(raw_cfg)
                new_cfg = apply_env_overrides(raw_cfg)
            apply_to_main_module(new_cfg)
            st.success("已保存。密钥写入 `.env`，其余写入 `config/default.yaml`，并已热更新当前进程。")
        except Exception as e:
            st.error(f"保存失败: {e}")

    st.divider()
    st.caption(f"配置文件路径: `{DEFAULT_YAML}`")
    with st.expander("查看当前 YAML（密钥已脱敏展示于上方）"):
        raw = load_yaml()
        # 脱敏展示
        if raw.get("data", {}).get("tushare_token"):
            raw["data"]["tushare_token"] = mask_secret(raw["data"]["tushare_token"]) or "YOUR_TUSHARE_TOKEN_HERE"
        if raw.get("ai", {}).get("api_key"):
            raw["ai"]["api_key"] = mask_secret(raw["ai"]["api_key"]) or "YOUR_MOONSHOT_API_KEY_HERE"
        st.json(raw)

with tab3:
    st.subheader("基准指数 / 交易日历")
    st.caption("相对强度与新鲜度判断依赖本地指数日线与交易日历。")
    bench = apply_env_overrides(load_yaml()).get("data", {}).get("benchmark_index", "000001.SH")
    latest_idx = storage.get_latest_index_date(bench)
    n_cal = len(storage.get_trade_dates() or [])
    st.write(f"基准 **{bench}** 最新日期: `{latest_idx or '无数据'}`")
    st.write(f"交易日历缓存: **{n_cal}** 个交易日")

    if st.button("☁️ 立即同步基准指数与交易日历", type="primary"):
        with st.spinner("同步中…"):
            try:
                meta = collector.ensure_benchmark_and_calendar(bench, max_trading_gap=1)
                st.success(
                    f"完成：指数新增 {meta.get('index_rows', 0)} 条，"
                    f"日历写入 {meta.get('calendar_rows', 0)} 条，"
                    f"最新 {meta.get('index_latest')}"
                )
                st.rerun()
            except Exception as e:
                st.error(f"同步失败: {e}")

with tab4:
    st.subheader("盘后告警")
    cfg = load_yaml()
    alert_cfg = cfg.setdefault("alerts", {})
    with st.form("alerts_form"):
        enabled = st.checkbox("启用告警", value=bool(alert_cfg.get("enabled", True)))
        channels = st.multiselect(
            "通道",
            options=["local", "telegram"],
            default=alert_cfg.get("channels") or ["local"],
        )
        cooldown = st.number_input(
            "冷却小时数", min_value=1.0, max_value=168.0,
            value=float(alert_cfg.get("cooldown_hours", 20)),
        )
        tg_token = st.text_input(
            "Telegram Bot Token",
            value="",
            type="password",
            placeholder=mask_secret(alert_cfg.get("telegram_bot_token", "") or os.getenv("TELEGRAM_BOT_TOKEN", "")) or "未配置",
            help="也可设置环境变量 TELEGRAM_BOT_TOKEN",
        )
        tg_chat = st.text_input(
            "Telegram Chat ID",
            value=alert_cfg.get("telegram_chat_id") or os.getenv("TELEGRAM_CHAT_ID", "") or "",
            help="也可设置环境变量 TELEGRAM_CHAT_ID",
        )
        saved = st.form_submit_button("💾 保存告警配置")

    if saved:
        alert_cfg["enabled"] = enabled
        alert_cfg["channels"] = channels or ["local"]
        alert_cfg["cooldown_hours"] = float(cooldown)
        if tg_token:
            alert_cfg["telegram_bot_token"] = ""  # 优先 env
            from config.runtime import write_env_secrets, ENV_PATH
            # 追加 telegram 到 env
            existing = {}
            if os.path.exists(ENV_PATH):
                with open(ENV_PATH, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith("#") and "=" in line:
                            k, v = line.split("=", 1)
                            existing[k.strip()] = v.strip()
            existing["TELEGRAM_BOT_TOKEN"] = tg_token.strip()
            if tg_chat:
                existing["TELEGRAM_CHAT_ID"] = tg_chat.strip()
            with open(ENV_PATH, "w", encoding="utf-8") as f:
                f.write("\n".join(f"{k}={v}" for k, v in existing.items()) + "\n")
            os.environ["TELEGRAM_BOT_TOKEN"] = tg_token.strip()
        if tg_chat:
            alert_cfg["telegram_chat_id"] = tg_chat.strip()
            os.environ["TELEGRAM_CHAT_ID"] = tg_chat.strip()
        save_yaml(cfg)
        try:
            from main import alert_dispatcher as ad
            from alerts.notifier import AlertDispatcher
            import main as m
            m.alert_dispatcher = AlertDispatcher(apply_env_overrides(cfg), storage=storage)
        except Exception:
            pass
        st.success("告警配置已保存。")

    st.caption("CLI / Docker: `python main.py scan-alert` 或 `docker compose --profile scanner run --rm scanner`")
