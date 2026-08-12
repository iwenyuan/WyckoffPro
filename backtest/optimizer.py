"""
backtest/optimizer.py — 参数优化（网格搜索）
参数名与 BacktestEngine.run 对齐。
"""
from __future__ import annotations
from typing import Dict, List
from itertools import product
from loguru import logger


class BacktestOptimizer:
    """网格搜索参数优化"""

    def run(self, backtest_engine, stock_code: str, df, signals: List[Dict],
            param_grid: dict = None) -> List[dict]:
        """
        网格搜索最优参数。
        默认网格键名与 BacktestEngine.run 一致：
          min_likelihood / target_rr / stop_pct / stop_type
        兼容旧键：like_threshold → min_likelihood，target_pct 忽略（改用 target_rr）。
        """
        if param_grid is None:
            param_grid = {
                "min_likelihood": [0.5, 0.6, 0.7],
                "target_rr": [1.5, 2.0, 3.0],
                "stop_pct": [3.0, 5.0, 7.0],
            }

        results = []
        keys = list(param_grid.keys())
        for combo in product(*param_grid.values()):
            params = dict(zip(keys, combo))

            # 兼容旧参数名
            min_lik = params.get("min_likelihood", params.get("like_threshold", 0.55))
            target_rr = params.get("target_rr")
            if target_rr is None and "target_pct" in params:
                # 旧语义：目标涨幅；近似映射为 RR（相对 5% 止损）
                stop = params.get("stop_pct", 5.0)
                stop = stop if stop > 1 else stop * 100  # 兼容 0.05
                tgt = params["target_pct"]
                tgt = tgt if tgt > 1 else tgt * 100
                target_rr = max(0.5, tgt / max(stop, 0.1))
            target_rr = float(target_rr or 2.0)

            stop_pct = params.get("stop_pct", 5.0)
            # 旧网格用 0.03 表示 3%
            if stop_pct < 1:
                stop_pct = stop_pct * 100

            run_kwargs = {
                "min_likelihood": float(min_lik),
                "target_rr": target_rr,
                "stop_pct": float(stop_pct),
                "stop_type": params.get("stop_type", "pct"),
            }
            result = backtest_engine.run(stock_code, df, signals, **run_kwargs)
            metrics = result.get("metrics")
            if metrics:
                results.append({
                    "params": {**params, **run_kwargs},
                    "win_rate": metrics.win_rate,
                    "profit_factor": metrics.profit_factor,
                    "max_drawdown": metrics.max_drawdown,
                    "total_return": metrics.total_return,
                    "sharpe_ratio": metrics.sharpe_ratio,
                    "score": metrics.profit_factor * metrics.win_rate / max(abs(metrics.max_drawdown), 1),
                })

        results.sort(key=lambda r: r["score"], reverse=True)
        logger.info(f"参数优化完成，共{len(results)}组，最优: {results[0] if results else 'N/A'}")
        return results
