"""Walk-forward 用的内存存储：不落生产库，只满足 PhaseFSM / CE 的读写接口。"""
from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple


class WalkForwardStore:
    def __init__(self) -> None:
        self._phases: Dict[Tuple[str, str], dict] = {}
        self._ce: Dict[str, dict] = {}

    def get_current_phase(self, stock_code: str, timeframe: str = "daily") -> Optional[Dict]:
        row = self._phases.get((stock_code, timeframe))
        if not row or row.get("end_date"):
            return None
        return dict(row)

    def save_phase(self, stock_code: str, phase_data: dict) -> None:
        tf = phase_data.get("timeframe", "daily")
        self._phases[(stock_code, tf)] = {
            "stock_code": stock_code,
            "phase_code": phase_data.get("phase_code", "UNKNOWN"),
            "start_date": phase_data.get("start_date", ""),
            "end_date": phase_data.get("end_date"),
            "confidence": phase_data.get("confidence", 0.0),
            "tr_upper": phase_data.get("tr_upper", 0.0),
            "tr_lower": phase_data.get("tr_lower", 0.0),
            "ice_line": phase_data.get("ice_line", 0.0),
            "creek_line": phase_data.get("creek_line", 0.0),
            "timeframe": tf,
        }

    def execute(self, sql: str, params=()) -> List[Dict]:
        sql_l = " ".join(str(sql).lower().split())
        if "update wyckoff_phase set end_date" in sql_l and len(params) >= 3:
            date, stock_code, timeframe = params[0], params[1], params[2]
            key = (stock_code, timeframe)
            row = self._phases.get(key)
            if row and not row.get("end_date"):
                row["end_date"] = date
        return []

    def get_counter_evidence(self, stock_code: str) -> Optional[Dict]:
        row = self._ce.get(stock_code)
        return dict(row) if row else None

    def save_counter_evidence(self, stock_code: str, data: dict) -> None:
        events = data.get("events") or []
        if isinstance(events, str):
            events = []
        self._ce[stock_code] = {
            "stock_code": stock_code,
            "hypothesis": data.get("hypothesis", "ACCUMULATION"),
            "current_score": data.get("current_score", 0.0),
            "alert_level": data.get("alert_level", "NONE"),
            "events": list(events),
            "is_active": 1,
            "last_updated": data.get("last_updated", ""),
        }

    def _get_conn(self) -> Any:
        raise RuntimeError("WalkForwardStore 不提供 SQL 连接")
