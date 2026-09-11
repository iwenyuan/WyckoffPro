"""
main.py — WyckoffPro V3.1 主入口
初始化所有模块，提供每日分析 pipeline，启动 Streamlit UI。
"""
from __future__ import annotations
import os
import sys
import time
import yaml
import asyncio
from datetime import datetime, timedelta
from typing import List, Dict
from loguru import logger
import pandas as pd

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv 未安装时直接从系统环境变量读取


# ─── 全局配置加载 ───
def load_config(config_path: str = "config/default.yaml") -> dict:
    with open(config_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    # 环境变量覆盖 yaml 占位符（优先级：.env / 系统环境变量 > yaml）
    if os.getenv("TUSHARE_TOKEN"):
        cfg["data"]["tushare_token"] = os.getenv("TUSHARE_TOKEN")
    for key_name in ("MOONSHOT_API_KEY", "AI_API_KEY", "DEEPSEEK_API_KEY"):
        if os.getenv(key_name):
            cfg["ai"]["api_key"] = os.getenv(key_name)
            break
    return cfg


CONFIG_PATH = os.path.join(os.path.dirname(__file__), "config", "default.yaml")
config = load_config(CONFIG_PATH)

# ─── 日志配置 ───
logger.remove()
logger.add(sys.stderr, level="INFO", format="<green>{time:HH:mm:ss}</green> | <level>{level}</level> | {message}")
logger.add("logs/wyckoffpro_{time:YYYY-MM-DD}.log", rotation="1 day", retention="30 days", level="DEBUG")

# ─── 模块初始化 ───
from data.storage import DataStorage
from data.collector import DataCollector
from data.cleaner import DataCleaner
from engine.thresholds import AdaptiveThresholds
from engine.signal_detector import SignalDetector
from engine.phase_fsm import PhaseFSM
from engine.counter_evidence import CounterEvidenceTracker
from engine.signal_chain import SignalChainTracker
from engine.nine_tests import NineBuyingTests
from engine.supply_demand import SupplyDemandScore
from engine.weis_wave import WeisWave
from engine.channel import ChannelAnalyzer
from engine.pnf_chart import PnFAnalyzer
from engine.mtf_analyzer import MTFAnalyzer
from engine.supply_demand import SDContext
from engine.analysis_context import (
    enrich_ce_context, count_support_tests, count_resistance_tests,
    calc_relative_strength, north_flow_stats, pick_pnf_downside_target,
    DEFAULT_BENCHMARK,
)
from ai.llm_client import LLMClient
from ai.falsification_engine import FalsificationEngine
from ai.falsification_aggregator import FalsificationAggregator
from ai.falsification_scheduler import FalsificationScheduler
from ai.advisor import AIAdvisor, UserContext, build_quant_scores
from trade.risk_manager import RiskManager
from trade.plan_generator import TradePlanGenerator
from trade.position_tracker import PositionTracker
from data.tushare_hub import TushareHub
from data.trading_calendar import TradingCalendar
from alerts.notifier import AlertDispatcher, build_alerts_from_scan
from engine.diagnostics import SignalDiagnostics


# ─── 单例初始化 ───
storage = DataStorage(config["data"].get("db_path", "wyckoffpro.db"))
collector = DataCollector(config["data"], storage)
cleaner = DataCleaner()
adaptive_thresholds = AdaptiveThresholds(config["thresholds"].get("adaptive_lookback", 120))
signal_detector = SignalDetector(config)
phase_fsm = PhaseFSM(config, storage)
counter_tracker = CounterEvidenceTracker(config, storage)
chain_tracker = SignalChainTracker(storage)
nine_tests = NineBuyingTests()
sd_scorer = SupplyDemandScore()
weis = WeisWave()
channel_analyzer = ChannelAnalyzer()
pnf_analyzer = PnFAnalyzer()
mtf_analyzer = MTFAnalyzer()
trading_calendar = TradingCalendar(storage)
signal_diagnostics = SignalDiagnostics(config)
alert_dispatcher = AlertDispatcher(config, storage=storage)

llm = LLMClient(config)
falsification_engine = FalsificationEngine(llm, config)
falsification_aggregator = FalsificationAggregator()
falsification_scheduler = FalsificationScheduler(config, storage=storage)
advisor = AIAdvisor(llm, config)
risk_mgr = RiskManager(config)
plan_gen = TradePlanGenerator(config, storage, risk_mgr)
position_tracker = PositionTracker(storage)

tushare_hub = TushareHub(
    token=config["data"].get("tushare_token", ""),
    db_path=config["data"].get("db_path", "data/wyckoffpro.db"),
)

# 各周期允许的最大交易日缺口（超过则自动补数）
STALE_TRADING_GAPS = {"daily": 1, "weekly": 5, "monthly": 20}




async def daily_analysis_pipeline(stock_code: str, timeframe: str = "daily",
                                   ai_enabled: bool = True,
                                   compare_rule: bool = True) -> dict:
    """
    每日收盘后对单只股票的完整分析流程。

    compare_rule=True（默认）时，在同一次状态推进中同时产出规则建议与 AI 建议，
    避免 Analysis 页双跑 pipeline 导致 FSM/CE 被重复改写。
    """
    start_time = time.time()
    execution_meta = {
        "start_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "steps": []
    }
    
    logger.info(f"═══ 开始分析 {stock_code} ({timeframe}) ═══")

    # 交易日历未覆盖到今天时先续写，避免误判「已是最新」而跳过补数
    try:
        if trading_calendar.is_calendar_behind():
            bench0 = config.get("data", {}).get("benchmark_index", DEFAULT_BENCHMARK)
            await asyncio.to_thread(collector.ensure_benchmark_and_calendar, bench0, 1)
            trading_calendar.invalidate()
    except Exception as e:
        logger.debug(f"分析前日历续写跳过: {e}")

    # ── L1: 数据获取（按交易日缺口判断新鲜度）──
    stale_gap = STALE_TRADING_GAPS.get(timeframe, 1)
    latest_date = storage.get_latest_date(stock_code, timeframe)
    latest_dt = None
    trading_gap = 9999
    if latest_date:
        try:
            latest_dt = pd.to_datetime(str(latest_date))
            trading_gap = trading_calendar.trading_days_since(latest_dt)
        except Exception as _e:
            logger.warning(f"{stock_code} 日期解析失败: {latest_date!r} → {_e}")

    need_sync = (latest_dt is None) or (trading_gap >= stale_gap)
    if need_sync:
        if latest_dt is not None:
            start_fetch = (latest_dt + timedelta(days=1)).strftime("%Y%m%d")
            logger.info(
                f"{stock_code} [{timeframe}] 数据截至 {latest_dt.date()}，"
                f"交易日缺口 {trading_gap}（阈值≥{stale_gap}），增量补数 from {start_fetch}..."
            )
        else:
            logger.warning(f"{stock_code} [{timeframe}] 无本地数据，全量拉取...")
            years = config.get("data", {}).get("history_years", 2)
            start_fetch = (datetime.now() - timedelta(days=years * 365)).strftime("%Y%m%d")

        df_new = await asyncio.to_thread(
            collector.fetch_klines, stock_code, timeframe, start_fetch
        )
        execution_meta["steps"].append({
            "name": f"Data Sync ({timeframe})",
            **collector.last_fetch_metrics
        })
        if not df_new.empty:
            storage.save_klines(stock_code, df_new, timeframe)
            logger.info(f"{stock_code} [{timeframe}] 补数完成，新增 {len(df_new)} 条")
        else:
            logger.warning(f"{stock_code} [{timeframe}] 补数失败，将使用已有数据继续分析")
    else:
        execution_meta["steps"].append({
            "name": "Data Load (Local)",
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "duration": 0.01,
            "source": "SQLite",
            "trading_gap": trading_gap,
        })

    # 威科夫分析取最近250根K线（约1年交易日）
    df = storage.get_klines(stock_code, timeframe, 250)
    if df.empty:
        return {"error": f"无法获取 {stock_code} 数据，请检查数据源连通性"}

    df = cleaner.clean(df)
    thresholds = adaptive_thresholds.calc(df)

    # 构建上下文
    phase_state = phase_fsm.get_current_phase(stock_code, timeframe)
    context = _build_context(df, phase_state, thresholds)
    context = enrich_ce_context(df, context, config)

    # 北向资金（CE + 供需共用）
    nf_stats = north_flow_stats(storage.get_north_flow(30))
    context.update(nf_stats)

    # ── L1: 信号检测 ──
    signals = signal_detector.scan(df, thresholds, getattr(phase_state, "phase_code", ""), context)
    for sig in signals:
        storage.save_signal({
            "stock_code": stock_code,
            "signal_date": sig.signal_date or df.iloc[-1].get("trade_date", ""),
            "signal_type": sig.signal_type,
            "likelihood": sig.likelihood,
            "strength": sig.strength,
            "phase_code": sig.phase_code,
            "trigger_price": sig.trigger_price,
            "trigger_volume": sig.trigger_volume,
            "rule_detail": sig.rule_detail,
            "timeframe": timeframe,
        })
        # 从真实信号回填 SC 低点
        if sig.signal_type == "SC" and sig.trigger_price:
            sc_low = float(df.iloc[-1].get("low", sig.trigger_price))
            prev = float(context.get("sc_low") or sc_low)
            context["sc_low"] = min(prev, sc_low)

    # ── L1: 反面证据积分更新 ──
    counter_tracker.sync_hypothesis(stock_code, getattr(phase_state, "phase_code", ""))
    ce_result = counter_tracker.update(stock_code, df.iloc[-1], context, [s.to_dict() for s in signals])

    # ── L1: 阶段FSM更新 ──
    phase_state = phase_fsm.process_bar(stock_code, df, signals, ce_result, timeframe)

    # ── L1: 信号链更新 ──
    chain = chain_tracker.update(stock_code, signals, getattr(phase_state, "phase_code", ""), timeframe)

    # ── L1: 供需评分（接入 Weis / 通道 / 北向）──
    waves = weis.calculate(df.tail(60))
    weis_balance = weis.analyze_balance(waves)
    channel = channel_analyzer.analyze(df, getattr(phase_state, "tr_upper", 0), getattr(phase_state, "tr_lower", 0))
    context["weis_balance"] = weis_balance
    context["channel_position"] = channel.channel_position
    has_stopping = any(s.signal_type in ("SC", "AR", "ST", "Spring") for s in signals)
    sd_ctx = SDContext(
        df=df.tail(20),
        up_vol=context.get("up_vol", 0),
        down_vol=context.get("down_vol", 0),
        channel_position=channel.channel_position,
        north_flow_normalized=context.get("north_flow_normalized", 0.0),
        weis_balance=weis_balance,
        has_stopping_behavior=has_stopping or bool(context.get("spring_confirmed")),
    )
    sd_score = sd_scorer.calculate(df.tail(20), sd_ctx)
    sd_breakdown = sd_scorer.get_breakdown(df.tail(20), sd_ctx)

    # ── L1: P&F目标价 ──
    pnf_chart = pnf_analyzer.build(df)
    pnf_targets = pnf_analyzer.get_targets(pnf_chart)

    # ── L1: 相对强度（自动补齐基准指数 + 交易日历）──
    bench = config.get("data", {}).get("benchmark_index", DEFAULT_BENCHMARK)
    try:
        sync_meta = await asyncio.to_thread(
            collector.ensure_benchmark_and_calendar, bench, 1
        )
        if sync_meta.get("index_rows") or sync_meta.get("calendar_rows"):
            execution_meta["steps"].append({
                "name": "Benchmark/Calendar Sync",
                "index_rows": sync_meta.get("index_rows", 0),
                "calendar_rows": sync_meta.get("calendar_rows", 0),
                "index_latest": sync_meta.get("index_latest"),
            })
            trading_calendar.invalidate()  # 刷新缓存
    except Exception as e:
        logger.warning(f"基准指数/交易日历同步失败: {e}")
    index_df = storage.get_index_daily(bench, limit=80)
    rs = calc_relative_strength(df, index_df, lookback=20)
    context["relative_strength"] = rs if rs is not None else 0.0
    context["relative_strength_available"] = rs is not None

    # ── L1: 九大检验 ──
    nine_context = _build_nine_tests_context(
        df, phase_state, chain, context, thresholds, pnf_targets=pnf_targets
    )
    nine_result = nine_tests.evaluate(stock_code, df, nine_context, thresholds)

    # ── L1: 真实 MTF（周线阶段独立评估）──
    weekly_phase_state = await _ensure_htf_phase(stock_code, "weekly")
    mtf_alignment = mtf_analyzer.analyze(
        weekly_phase=getattr(weekly_phase_state, "phase_code", "UNKNOWN"),
        weekly_conf=getattr(weekly_phase_state, "confidence", 0.5),
        daily_phase=getattr(phase_state, "phase_code", "UNKNOWN"),
        daily_conf=getattr(phase_state, "confidence", 0.5),
    )

    # ── L4: 量化评分（规则层，两种模式共用）──
    qs = build_quant_scores(
        phase_state, chain, nine_result, sd_score, mtf_alignment, ce_result,
        relative_strength=context.get("relative_strength"),
        relative_strength_available=context.get("relative_strength_available", False),
    )
    user_ctx = UserContext()
    pos = position_tracker.get_position(stock_code)
    if pos:
        user_ctx = UserContext(
            holding=True, holding_qty=pos.get("quantity", 0),
            cost_price=pos.get("cost_price", 0),
            current_price=float(df.iloc[-1].get("close", 0))
        )

    # ── 始终先生成规则建议（同一次状态，避免双跑）──
    adj_rule = {
        "phase_confidence_delta": 0, "counter_evidence_delta": 0,
        "advice_gate": "PASS", "alerts": [],
        "phase_falsification_summary": "规则引擎",
    }
    advice_rule = advisor._rule_based_advice(stock_code, qs, adj_rule, user_ctx, channel, pnf_targets)
    advice_rule["generated_by"] = "RULE_ENGINE"
    advice_rule["alerts"] = []
    execution_meta["steps"].append({"name": "Rule Engine Advice", "duration": 0, "source": "rules"})

    # 规则视角快照（AI 调整状态前冻结）
    rule_view = {
        "stock_code": stock_code,
        "trade_date": str(df.iloc[-1].get("trade_date", "")),
        "phase": getattr(phase_state, "phase_code", "UNKNOWN"),
        "phase_confidence": getattr(phase_state, "confidence", 0),
        "signals": [s.to_dict() for s in signals],
        "chain_completion": getattr(chain, "completion_pct", 0) if chain else 0,
        "sd_score": sd_score,
        "counter_score": ce_result.get("score", 0),
        "alert_level": ce_result.get("alert_level", "NONE"),
        "nine_tests_passed": nine_result[1] if nine_result else 0,
        "quant_total": qs.total,
        "advice": advice_rule,
        "ai_enabled": False,
        "falsification_summary": None,
    }

    falsification_summary = None
    if ai_enabled:
        # ── L2-F: 信号证伪（Prompt B）──
        signal_falsifications = {}
        falsi_min_lik = config.get("ai", {}).get("falsification", {}).get("signal_falsify_min_likelihood", 0.50)
        critical_types = set(config.get("ai", {}).get("falsification", {}).get("signal_falsify_critical_types", []))

        for sig in signals:
            should_falsi = (sig.likelihood >= falsi_min_lik or sig.signal_type in critical_types)
            if should_falsi and falsification_scheduler.should_falsify(stock_code, "DAILY"):
                _r = falsification_engine.falsify_signal(stock_code, sig, df, phase_state, context)
                execution_meta["steps"].append({
                    "name": f"Signal Falsify ({sig.signal_type})",
                    **llm.last_call_metrics
                })
                if _r:
                    signal_falsifications[sig.signal_type] = {**_r, "original_likelihood": sig.likelihood}

        # ── L2-F: 阶段证伪（Prompt A）──
        phase_falsification = None
        should_phase_falsi = (
            getattr(phase_state, "duration_days", 0) >= 30 or
            ce_result.get("alert_level") in ("YELLOW", "ORANGE", "RED") or
            falsification_scheduler.should_falsify(stock_code, "DAILY")
        )
        if should_phase_falsi:
            phase_falsification = falsification_engine.falsify_phase(stock_code, phase_state, df, context)
            execution_meta["steps"].append({"name": "Phase Falsify", **llm.last_call_metrics})
            if phase_falsification:
                falsification_scheduler.record(stock_code, phase_falsification.get("falsification_result", ""))

        # ── L2-F: 叙事一致性（Prompt C）──
        narrative_check = falsification_engine.check_narrative(
            stock_code, phase_state, chain, sd_score, sd_breakdown, ce_result, mtf_alignment
        )
        execution_meta["steps"].append({"name": "Narrative Check", **llm.last_call_metrics})

        # ── 聚合 & 应用调整（仅此一次改写状态）──
        adj = falsification_aggregator.process_results(
            stock_code, phase_falsification, signal_falsifications, narrative_check
        )
        phase_fsm.adjust_confidence(stock_code, adj["phase_confidence_delta"], timeframe)
        if adj["counter_evidence_delta"] != 0:
            counter_tracker.adjust_score(stock_code, adj["counter_evidence_delta"], "AI", "AI证伪聚合调整")

        final_ce = counter_tracker.get_state(stock_code)
        if final_ce.score >= config.get("emergency_reversal", {}).get("red_reversal_threshold", 71):
            logger.warning(f"[{stock_code}] 🚨 AI证伪后触发紧急反转，积分={final_ce.score:.1f}")

        advice = advisor.generate_advice(stock_code, qs, adj, user_ctx, channel, pnf_targets)

        if phase_falsification or signal_falsifications:
            storage.save_falsification_log({
                "stock_code": stock_code,
                "falsification_type": "DAILY",
                "result": phase_falsification.get("falsification_result", "N/A") if phase_falsification else "NOT_RUN",
                "detail": {"phase": phase_falsification, "signals": signal_falsifications, "narrative": narrative_check},
                "adjustments_applied": adj,
                "token_used": llm.daily_used,
            })

        falsification_summary = {
            "signal_results": {k: v.get("falsification_result") for k, v in signal_falsifications.items()},
            "phase_result":   phase_falsification.get("falsification_result") if phase_falsification else None,
            "narrative":      narrative_check.get("overall_consistency") if narrative_check else None,
            "conf_delta":     adj.get("phase_confidence_delta", 0),
            "ce_delta":       adj.get("counter_evidence_delta", 0),
            "gate":           adj.get("advice_gate", "PASS"),
        }
        # AI 调整后的 CE 分数写入结果
        ce_score_final = final_ce.score
        ce_alert_final = final_ce.alert_level
        phase_conf_final = getattr(phase_fsm.get_current_phase(stock_code, timeframe), "confidence",
                                   getattr(phase_state, "confidence", 0))
    else:
        adj = adj_rule
        advice = advice_rule
        ce_score_final = ce_result.get("score", 0)
        ce_alert_final = ce_result.get("alert_level", "NONE")
        phase_conf_final = getattr(phase_state, "confidence", 0)

    # ── 保存建议 ──
    advice_id = storage.save_advice({
        "stock_code": stock_code,
        "advice_type": advice.get("advice_type", "WAIT"),
        "confidence": advice.get("confidence", 0),
        "summary": advice.get("summary", ""),
        "reasoning": advice.get("reasoning", ""),
        "trade_plan": advice.get("trade_plan", {}),
        "key_watch_points": advice.get("key_watch_points", []),
        "invalidation": advice.get("invalidation", ""),
        "valid_until": advice.get("valid_until", ""),
        "quant_score": qs.total,
        "nine_tests_passed": qs.nine_tests_passed,
        "counter_evidence_score": round(ce_score_final),
        "falsification_gate": adj.get("advice_gate", "PASS"),
    })
    advice["id"] = advice_id

    if ai_enabled or advice.get("advice_type") in ("BUY", "STRONG_BUY"):
        plan_gen.generate(
            stock_code=stock_code,
            advice=advice,
            channel_levels=channel,
            pnf_targets=pnf_targets,
            portfolio_value=config.get("risk", {}).get("portfolio_value", 0),
        )

    end_time = time.time()
    execution_meta["end_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    execution_meta["total_duration"] = round(end_time - start_time, 2)

    result = {
        "stock_code": stock_code,
        "trade_date": str(df.iloc[-1].get("trade_date", "")),
        "phase": getattr(phase_state, "phase_code", "UNKNOWN"),
        "phase_confidence": phase_conf_final,
        "signals": [s.to_dict() for s in signals],
        "chain_completion": getattr(chain, "completion_pct", 0) if chain else 0,
        "sd_score": sd_score,
        "counter_score": ce_score_final,
        "alert_level": ce_alert_final,
        "nine_tests_passed": nine_result[1] if nine_result else 0,
        "quant_total": qs.total,
        "advice": advice,
        "advice_rule": advice_rule,
        "rule_view": rule_view if compare_rule else None,
        "pnf_targets": pnf_targets,
        "execution_meta": execution_meta,
        "channel": {
            "support_1": channel.support_1,
            "support_2": channel.support_2,
            "resistance_1": channel.resistance_1,
            "cr_upper": channel.upper,
            "cr_lower": channel.lower,
        },
        "alerts": adj.get("alerts", []),
        "ai_enabled": ai_enabled,
        "falsification_summary": falsification_summary,
    }

    # 规则快照（始终存一份，便于 UI 对比）
    if compare_rule:
        storage.save_analysis_snapshot({
            "stock_code":        stock_code,
            "timeframe":         timeframe,
            "trade_date":        rule_view["trade_date"],
            "phase_code":        rule_view["phase"],
            "phase_confidence":  rule_view["phase_confidence"],
            "advice_type":       advice_rule.get("advice_type", "WAIT"),
            "confidence":        advice_rule.get("confidence", 0),
            "advice_id":         advice_id,
            "quant_total":       rule_view["quant_total"],
            "sd_score":          rule_view["sd_score"],
            "counter_score":     rule_view["counter_score"],
            "alert_level":       rule_view["alert_level"],
            "nine_tests_passed": rule_view["nine_tests_passed"],
            "chain_completion":  rule_view["chain_completion"],
            "signals_json":      rule_view["signals"],
            "start_time":        execution_meta.get("start_time"),
            "total_duration":    execution_meta.get("total_duration"),
            "steps_json":        [{"name": "Rule Engine Advice"}],
            "ai_enabled":        0,
        })

    # 主结果快照（AI 或纯规则）
    storage.save_analysis_snapshot({
        "stock_code":        stock_code,
        "timeframe":         timeframe,
        "trade_date":        result["trade_date"],
        "phase_code":        result["phase"],
        "phase_confidence":  result["phase_confidence"],
        "advice_type":       advice.get("advice_type", "WAIT"),
        "confidence":        advice.get("confidence", 0),
        "advice_id":         advice_id,
        "quant_total":       result["quant_total"],
        "sd_score":          result["sd_score"],
        "counter_score":     result["counter_score"],
        "alert_level":       result["alert_level"],
        "nine_tests_passed": result["nine_tests_passed"],
        "chain_completion":  result["chain_completion"],
        "signals_json":      result["signals"],
        "start_time":        execution_meta.get("start_time"),
        "total_duration":    execution_meta.get("total_duration"),
        "steps_json":        execution_meta.get("steps", []),
        "ai_enabled":        1 if ai_enabled else 0,
    })

    mode = "AI增强" if ai_enabled else "纯规则"
    logger.success(f"[{mode}] 完成分析 {stock_code}: {advice.get('advice_type')} ({advice.get('confidence')}%)")
    return result


def _build_context(df, phase_state, thresholds) -> dict:
    """构建分析上下文"""
    ctx = {}
    if df.empty:
        return ctx

    close = df["close"]
    volume = df["volume"]
    ma20 = close.rolling(20, min_periods=5).mean()

    if not ma20.empty and not pd.isna(ma20.iloc[-1]):
        c = float(close.iloc[-1])
        m = float(ma20.iloc[-1])
        ctx["trend"] = "UP" if c > m * 1.02 else ("DOWN" if c < m * 0.98 else "SIDEWAYS")

    ctx["low_60d"] = float(df["low"].tail(60).min())
    ctx["high_60d"] = float(df["high"].tail(60).max())
    ctx["tr_upper"] = getattr(phase_state, "tr_upper", 0)
    ctx["tr_lower"] = getattr(phase_state, "tr_lower", 0)
    ctx["creek_line"] = getattr(phase_state, "creek_line", 0)
    ctx["ice_line"] = getattr(phase_state, "ice_line", 0)
    ctx["phase_code"] = getattr(phase_state, "phase_code", "UNKNOWN")
    ctx["atr_20"] = float(df["atr_20"].iloc[-1]) if "atr_20" in df.columns else 1.0

    # 上涨/下跌波量
    up = df[df["close"] >= df["open"]]
    down = df[df["close"] < df["open"]]
    ctx["up_vol"] = float(up["volume"].tail(20).mean()) if not up.empty else 0
    ctx["down_vol"] = float(down["volume"].tail(20).mean()) if not down.empty else 0
    ctx["vol_reversal"] = ctx["down_vol"] > ctx["up_vol"]

    return ctx


def _build_nine_tests_context(df, phase_state, chain, context, thresholds,
                              pnf_targets: dict = None) -> dict:
    """构建九大买入检验上下文（使用真实 P&F / 支撑测试 / 相对强度）。"""
    events = getattr(chain, "events", []) or [] if chain else []
    event_types = {
        (e.signal_type if hasattr(e, "signal_type") else e.get("signal_type", ""))
        for e in events
    }
    atr = float(context.get("atr_20") or getattr(thresholds, "atr_20", 1) or 1)
    tr_lower = float(context.get("tr_lower") or getattr(phase_state, "tr_lower", 0) or 0)
    current = float(df["close"].iloc[-1]) if df is not None and not df.empty else 0
    pf_target = pick_pnf_downside_target(pnf_targets or {}, current)

    # 相对强度：无指数数据时给 0，使 T6 诚实失败（避免硬编码 1.1 虚通过）
    rs = context.get("relative_strength")
    if not context.get("relative_strength_available"):
        rs = 0.0

    return {
        "pf_target": pf_target,
        "has_stopping_sequence": {"SC", "AR", "ST"}.issubset(event_types) or (
            "SC" in event_types and "ST" in event_types
        ),
        "up_vol": context.get("up_vol", 1),
        "down_vol": context.get("down_vol", 1),
        "support_tests": count_support_tests(df, tr_lower, atr),
        "last_test_vol": float(df["volume"].iloc[-1]) if df is not None and not df.empty else 0,
        "relative_strength": float(rs or 0),
        "spring_confirmed": bool(
            context.get("spring_confirmed") or "Spring" in event_types
        ),
        "shakeout_confirmed": bool(context.get("shakeout_confirmed", False)),
        "downtrend_broken": context.get("trend") in ("UP", "SIDEWAYS"),
        "sos_detected": "SOS" in event_types,
        "tr_duration": getattr(phase_state, "duration_days", 0),
        "resistance_tests": count_resistance_tests(
            df, float(context.get("tr_upper") or 0), atr
        ),
    }


async def _ensure_htf_phase(stock_code: str, htf: str = "weekly"):
    """
    确保更高时间框架阶段可用：必要时补数，并在该周期上跑轻量信号+FSM。
    不再把日线阶段伪装成周线。
    """
    stale_gap = STALE_TRADING_GAPS.get(htf, 5)
    latest = storage.get_latest_date(stock_code, htf)
    need_sync = True
    if latest:
        try:
            need_sync = trading_calendar.trading_days_since(latest) >= stale_gap
        except Exception:
            need_sync = True

    if need_sync:
        years = config.get("data", {}).get("history_years", 2)
        start_fetch = (datetime.now() - timedelta(days=years * 365)).strftime("%Y%m%d")
        if latest:
            try:
                start_fetch = (pd.to_datetime(str(latest)) + timedelta(days=1)).strftime("%Y%m%d")
            except Exception:
                pass
        df_new = await asyncio.to_thread(collector.fetch_klines, stock_code, htf, start_fetch)
        if df_new is not None and not df_new.empty:
            storage.save_klines(stock_code, df_new, htf)

    df_htf = storage.get_klines(stock_code, htf, 120)
    if df_htf.empty:
        logger.warning(f"{stock_code} [{htf}] 无数据，MTF 使用 UNKNOWN")
        return phase_fsm.get_current_phase(stock_code, htf)

    df_htf = cleaner.clean(df_htf)
    thr = adaptive_thresholds.calc(df_htf)
    phase_state = phase_fsm.get_current_phase(stock_code, htf)
    ctx = _build_context(df_htf, phase_state, thr)
    sigs = signal_detector.scan(df_htf, thr, getattr(phase_state, "phase_code", ""), ctx)
    # HTF 不做完整 CE 累积，避免污染日线反面积分；仅推进阶段
    ce_stub = {"score": 0, "alert_level": "NONE", "reversal_triggered": False}
    return phase_fsm.process_bar(stock_code, df_htf, sigs, ce_stub, htf)


async def scan_watchlist_with_alerts(ai_enabled: bool = None) -> List[dict]:
    """扫描全部自选股并发送告警。供 CLI / Docker scanner 使用。"""
    if ai_enabled is None:
        ai_enabled = bool(config.get("ai", {}).get("enabled", False))
    wl = storage.get_watchlist()
    results = []
    all_alerts = []
    for w in wl:
        code = w["stock_code"]
        name = w.get("stock_name", "")
        try:
            res = await daily_analysis_pipeline(code, "daily", ai_enabled=ai_enabled)
            if "error" in res:
                logger.error(f"{code} 扫描失败: {res['error']}")
                continue
            results.append(res)
            alerts = build_alerts_from_scan(res, config, stock_name=name)
            all_alerts.extend(alerts)
        except Exception as e:
            logger.error(f"{code} 扫描异常: {e}")
    sent = alert_dispatcher.dispatch(all_alerts)
    logger.info(f"扫描完成: {len(results)} 只股票, 告警候选 {len(all_alerts)}, 已发送 {len(sent)}")
    return results


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "analyze"
    stocks = [s["stock_code"] for s in storage.get_watchlist()]

    if cmd == "hub-full":
        tushare_hub.full_sync(stocks)

    elif cmd == "hub-daily":
        trade_date = sys.argv[2] if len(sys.argv) > 2 else None
        tushare_hub.daily_sync(stocks, trade_date)

    elif cmd == "hub-weekly":
        tushare_hub.weekly_sync(stocks)

    elif cmd == "hub-monthly":
        tushare_hub.monthly_sync()

    elif cmd == "kline-full":
        years = int(sys.argv[2]) if len(sys.argv) > 2 else 5
        tushare_hub.sync_all_klines_full(history_years=years)

    elif cmd == "kline-daily":
        trade_date = sys.argv[2] if len(sys.argv) > 2 else None
        tushare_hub.sync_klines_daily(trade_date)

    elif cmd == "scan-alert":
        # 盘后扫描 + 告警（Docker profile / cron）
        asyncio.run(scan_watchlist_with_alerts())

    else:
        for s in stocks:
            asyncio.run(daily_analysis_pipeline(s))
