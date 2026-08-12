"""
alerts/notifier.py — 盘后告警（本地日志 + Telegram）与冷却
"""
from __future__ import annotations
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional
import requests
from loguru import logger

KV_KEY = "alert_cooldown_state"


class AlertDispatcher:
    """
    告警分发：
    - local: 写入 logs/alerts_YYYY-MM-DD.log
    - telegram: Bot API（需 TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID）
    同一 (stock, kind) 在 cooldown_hours 内不重复发送。
    """

    def __init__(self, config: dict, storage=None):
        cfg = config.get("alerts", {})
        self.enabled = bool(cfg.get("enabled", True))
        self.channels = cfg.get("channels", ["local"])
        self.cooldown_hours = float(cfg.get("cooldown_hours", 20))
        self.min_advice = set(cfg.get("min_advice_types", ["BUY", "STRONG_BUY", "REDUCE", "SELL"]))
        self.min_signal_likelihood = float(cfg.get("min_signal_likelihood", 0.6))
        self.critical_signals = set(cfg.get("critical_signals", ["Spring", "JOC", "BreakIce", "SOW"]))
        self.alert_on_ce = set(cfg.get("alert_on_ce_levels", ["ORANGE", "RED"]))
        self.storage = storage

        self.telegram_token = (
            os.getenv("TELEGRAM_BOT_TOKEN")
            or cfg.get("telegram_bot_token")
            or ""
        )
        self.telegram_chat_id = (
            os.getenv("TELEGRAM_CHAT_ID")
            or cfg.get("telegram_chat_id")
            or ""
        )
        self._cooldown: Dict[str, str] = {}
        self._load()

    def _load(self):
        if not self.storage:
            return
        data = self.storage.get_kv(KV_KEY, {}) or {}
        self._cooldown = data.get("cooldown", {}) or {}

    def _persist(self):
        if not self.storage:
            return
        self.storage.set_kv(KV_KEY, {"cooldown": self._cooldown})

    def _cooled(self, key: str) -> bool:
        until = self._cooldown.get(key)
        if not until:
            return False
        try:
            return datetime.now() < datetime.fromisoformat(until)
        except Exception:
            return False

    def _mark(self, key: str):
        self._cooldown[key] = (
            datetime.now() + timedelta(hours=self.cooldown_hours)
        ).isoformat()
        self._persist()

    def dispatch(self, alerts: List[dict]) -> List[dict]:
        """发送告警列表，返回实际发出的记录。"""
        if not self.enabled or not alerts:
            return []
        sent = []
        for a in alerts:
            key = f"{a.get('stock_code','')}:{a.get('kind','')}"
            if self._cooled(key):
                logger.debug(f"告警冷却中，跳过 {key}")
                continue
            text = self._format(a)
            ok = False
            for ch in self.channels:
                if ch == "local":
                    ok = self._send_local(text, a) or ok
                elif ch == "telegram":
                    ok = self._send_telegram(text) or ok
            if ok:
                self._mark(key)
                sent.append(a)
        return sent

    def _format(self, a: dict) -> str:
        code = a.get("stock_code", "")
        name = a.get("stock_name", "")
        kind = a.get("kind", "")
        title = a.get("title", kind)
        detail = a.get("detail", "")
        return (
            f"[WyckoffPro] {title}\n"
            f"{code} {name}\n"
            f"{detail}\n"
            f"时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        )

    def _send_local(self, text: str, meta: dict = None) -> bool:
        try:
            os.makedirs("logs", exist_ok=True)
            path = f"logs/alerts_{datetime.now().strftime('%Y-%m-%d')}.log"
            with open(path, "a", encoding="utf-8") as f:
                f.write(text.replace("\n", " | ") + "\n")
            logger.info(f"📢 本地告警已写入 {path}")
            return True
        except Exception as e:
            logger.warning(f"本地告警失败: {e}")
            return False

    def _send_telegram(self, text: str) -> bool:
        if not self.telegram_token or not self.telegram_chat_id:
            logger.debug("Telegram 未配置，跳过")
            return False
        try:
            url = f"https://api.telegram.org/bot{self.telegram_token}/sendMessage"
            r = requests.post(
                url,
                json={"chat_id": self.telegram_chat_id, "text": text},
                timeout=15,
            )
            if r.status_code == 200:
                logger.info("📢 Telegram 告警已发送")
                return True
            logger.warning(f"Telegram 失败: {r.status_code} {r.text[:200]}")
            return False
        except Exception as e:
            logger.warning(f"Telegram 异常: {e}")
            return False


def build_alerts_from_scan(result: dict, config: dict, stock_name: str = "") -> List[dict]:
    """从单次 pipeline 结果提炼告警。"""
    cfg = config.get("alerts", {})
    min_advice = set(cfg.get("min_advice_types", ["BUY", "STRONG_BUY", "REDUCE", "SELL"]))
    min_lik = float(cfg.get("min_signal_likelihood", 0.6))
    critical = set(cfg.get("critical_signals", ["Spring", "JOC", "BreakIce", "SOW"]))
    ce_levels = set(cfg.get("alert_on_ce_levels", ["ORANGE", "RED"]))

    code = result.get("stock_code", "")
    advice = result.get("advice") or {}
    advice_type = advice.get("advice_type", "WAIT")
    conf = advice.get("confidence", 0)
    alerts = []

    if advice_type in min_advice:
        alerts.append({
            "stock_code": code,
            "stock_name": stock_name,
            "kind": f"advice:{advice_type}",
            "title": f"建议 {advice_type} ({conf}%)",
            "detail": advice.get("summary", "")[:200],
            "severity": "high" if advice_type in ("STRONG_BUY", "SELL") else "medium",
        })

    for s in result.get("signals") or []:
        stype = s.get("signal_type", "")
        lik = float(s.get("likelihood", 0) or 0)
        if stype in critical and lik >= min_lik:
            alerts.append({
                "stock_code": code,
                "stock_name": stock_name,
                "kind": f"signal:{stype}",
                "title": f"关键信号 {stype} ({lik:.0%})",
                "detail": s.get("rule_detail", ""),
                "severity": "high",
            })

    ce = result.get("alert_level", "NONE")
    if ce in ce_levels:
        alerts.append({
            "stock_code": code,
            "stock_name": stock_name,
            "kind": f"ce:{ce}",
            "title": f"反面证据 {ce}",
            "detail": f"积分={result.get('counter_score', 0)} 阶段={result.get('phase')}",
            "severity": "critical" if ce == "RED" else "high",
        })

    return alerts
