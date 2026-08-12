"""
engine/diagnostics.py — 诊断模式（near-miss）
解释「为何未触发 / 差一点触发」某类威科夫信号。
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import List, Dict, Optional
import pandas as pd
from engine.thresholds import Thresholds
from engine.signal_detector import SignalDetector


@dataclass
class NearMiss:
    signal_type: str
    likelihood: float
    threshold: float
    gap: float                 # threshold - likelihood（正=未达标）
    status: str                # TRIGGERED / NEAR_MISS / FAR / BLOCKED
    detail: str
    blockers: List[str]
    tips: List[str]

    def to_dict(self) -> dict:
        return asdict(self)


# 信号级启发式阻断说明（基于 detail 文本与上下文）
_BLOCKER_HINTS = {
    "Spring": [
        ("无TR区间", "缺少震荡区下轨 tr_lower，先确认吸筹区间"),
        ("穿透", "穿透过深或未刺穿支撑，检查 ATR 与低点"),
        ("收回", "收盘未收回支撑上方，等待确认棒"),
        ("量", "成交量未收缩，供应可能仍活跃"),
    ],
    "JOC": [
        ("无Creek线", "缺少 Creek 阻力线，先标定 TR 上沿"),
        ("突破", "收盘未站上 Creek"),
        ("量", "突破量不足，需求可能不够"),
    ],
    "BreakIce": [
        ("无Ice线", "缺少 Ice 支撑线"),
        ("跌破", "收盘未有效跌破 Ice"),
        ("量", "跌破放量不足"),
    ],
    "SC": [
        ("量", "高潮量未达阈值"),
        ("新低", "未创新低，卖压高潮特征弱"),
    ],
    "SOW": [
        ("跌破支撑", "未跌破 TR 下轨"),
        ("量", "下跌放量不足"),
    ],
}


class SignalDiagnostics:
    """对全部检测器打分，标记 near-miss 与阻断原因。"""

    def __init__(self, config: dict):
        self.config = config
        self.detector = SignalDetector(config)
        self.min_likelihood = config.get("signals", {}).get("min_likelihood_to_record", 0.30)
        self.near_miss_band = float(
            config.get("diagnostics", {}).get("near_miss_band", 0.15)
        )

    def diagnose(
        self,
        df: pd.DataFrame,
        thresholds: Thresholds,
        phase_code: str = "",
        context: dict = None,
        focus_types: Optional[List[str]] = None,
    ) -> List[NearMiss]:
        if df is None or df.empty or len(df) < 5:
            return []

        scores = self.detector.score_all(df, thresholds, phase_code, context)
        results: List[NearMiss] = []
        for sig_type, (likelihood, detail) in scores.items():
            if focus_types and sig_type not in focus_types:
                continue
            thr = self.min_likelihood
            gap = round(thr - likelihood, 3)
            if likelihood >= thr:
                status = "TRIGGERED"
            elif gap <= self.near_miss_band:
                status = "NEAR_MISS"
            elif likelihood <= 0.05 and self._looks_blocked(detail):
                status = "BLOCKED"
            else:
                status = "FAR"

            blockers, tips = self._explain(sig_type, detail, likelihood, thr, context or {})
            results.append(NearMiss(
                signal_type=sig_type,
                likelihood=round(likelihood, 3),
                threshold=thr,
                gap=gap,
                status=status,
                detail=detail,
                blockers=blockers,
                tips=tips,
            ))

        # NEAR_MISS / TRIGGERED 优先
        order = {"TRIGGERED": 0, "NEAR_MISS": 1, "BLOCKED": 2, "FAR": 3}
        results.sort(key=lambda x: (order.get(x.status, 9), -x.likelihood))
        return results

    def summary(self, misses: List[NearMiss]) -> Dict:
        return {
            "triggered": [m.signal_type for m in misses if m.status == "TRIGGERED"],
            "near_misses": [m.to_dict() for m in misses if m.status == "NEAR_MISS"],
            "blocked": [m.to_dict() for m in misses if m.status == "BLOCKED"],
            "all": [m.to_dict() for m in misses],
        }

    @staticmethod
    def _looks_blocked(detail: str) -> bool:
        keys = ("无TR", "无Creek", "无Ice", "非吸筹", "非派发")
        return any(k in (detail or "") for k in keys)

    def _explain(self, sig_type: str, detail: str, lik: float, thr: float, ctx: dict):
        blockers, tips = [], []
        detail = detail or ""
        for key, tip in _BLOCKER_HINTS.get(sig_type, []):
            if key in detail or (key == "无TR区间" and "无TR" in detail):
                blockers.append(detail if detail else key)
                tips.append(tip)
        if not blockers and lik < thr:
            blockers.append(f"似然度 {lik:.2f} < 阈值 {thr:.2f}")
            tips.append("关注量价是否进一步符合该事件特征，或放宽 min_likelihood_to_record 仅作观察")
        if sig_type == "Spring" and not ctx.get("tr_lower"):
            blockers.append("上下文缺少 tr_lower")
            tips.append("先让阶段 FSM 识别震荡区，或手动确认支撑")
        # 去重保序
        def _uniq(xs):
            seen = set()
            out = []
            for x in xs:
                if x not in seen:
                    seen.add(x)
                    out.append(x)
            return out
        return _uniq(blockers), _uniq(tips)
