"""
data/collector.py — 多源数据采集
主数据源：Tushare；备用数据源：AkShare
"""
from __future__ import annotations
import os
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Optional
import pandas as pd
import numpy as np
from loguru import logger

_PROXY_ENV_KEYS = (
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
    "http_proxy", "https_proxy", "all_proxy",
)


def _is_placeholder_token(token: str) -> bool:
    t = (token or "").strip()
    return (not t) or t.startswith("YOUR_") or t in {"None", "null", "undefined"}


@contextmanager
def _without_system_proxy():
    """
    临时绕过系统/环境代理。A 股数据源（东方财富等）走本地代理常被 ConnectionReset。
    """
    saved = {k: os.environ.pop(k, None) for k in _PROXY_ENV_KEYS}
    prev_no = os.environ.get("NO_PROXY")
    prev_no_l = os.environ.get("no_proxy")
    os.environ["NO_PROXY"] = "*"
    os.environ["no_proxy"] = "*"
    try:
        yield
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v
        if prev_no is None:
            os.environ.pop("NO_PROXY", None)
        else:
            os.environ["NO_PROXY"] = prev_no
        if prev_no_l is None:
            os.environ.pop("no_proxy", None)
        else:
            os.environ["no_proxy"] = prev_no_l


class DataCollector:
    """
    多源K线数据采集。
    优先使用 Tushare；当 Tushare 不可用（未配置token / 接口失败）时，
    自动降级到 AkShare。
    """

    def __init__(self, config: dict, storage):
        self.config = config
        self.storage = storage
        self.tushare_token = config.get("tushare_token", "")
        self._ts_pro = None
        self._ts_available = False
        self._ak_available = False
        self.last_error: str = ""
        self.last_fetch_metrics = {
            "timestamp": "N/A", "duration": 0, "source": "N/A", "error": ""
        }
        self._init_sources()

    def _init_sources(self):
        """初始化数据源"""
        self.last_error = ""
        token = self.tushare_token
        if _is_placeholder_token(token):
            logger.info("未配置有效 Tushare Token，将优先使用 AkShare")
        else:
            try:
                import tushare as ts
                with _without_system_proxy():
                    self._ts_pro = ts.pro_api(token)
                    api_url = self.config.get("tushare_api_url") or os.getenv("TUSHARE_API_URL")
                    if api_url:
                        self._ts_pro._DataApi__http_url = api_url
                        logger.info(f"Tushare 使用自定义 API: {api_url}")
                    self._ts_pro.trade_cal(
                        exchange="SSE", start_date="20240101", end_date="20240102"
                    )
                self._ts_available = True
                logger.info("✅ Tushare 初始化成功")
            except Exception as e:
                self._ts_available = False
                self._ts_pro = None
                self.last_error = f"Tushare初始化失败: {e}"
                logger.warning(f"⚠️ Tushare 初始化失败：{e}，将降级到 AkShare")

        try:
            import akshare as ak  # noqa: F401
            self._ak_available = True
            logger.info("✅ AkShare 可用（备用数据源）")
        except Exception as e:
            self._ak_available = False
            logger.warning(f"⚠️ AkShare 不可用：{e}")
            if not self.last_error:
                self.last_error = f"AkShare不可用: {e}"

        if not self._ts_available and not self._ak_available:
            logger.error("❌ 没有可用的数据源！请检查依赖安装与 Tushare Token。")

    # ─── 公共接口 ───
    def fetch_klines(self, stock_code: str, timeframe: str = "daily",
                     start_date: str = None, end_date: str = None) -> pd.DataFrame:
        """
        获取K线数据并自动选择数据源。
        返回标准化的 DataFrame。
        """
        start_time = time.time()
        errors = []
        source_used = "N/A"

        if not end_date:
            end_date = datetime.now().strftime("%Y%m%d")
        if not start_date:
            years = self.config.get("history_years", 5)
            start_date = (datetime.now() - timedelta(days=years * 365)).strftime("%Y%m%d")

        start_date = str(start_date).replace("-", "")[:8]
        end_date = str(end_date).replace("-", "")[:8]

        logger.info(f"采集K线 {stock_code} [{timeframe}] {start_date}~{end_date}")

        df = None
        if self._ts_available:
            try:
                with _without_system_proxy():
                    df = self._fetch_tushare(stock_code, timeframe, start_date, end_date)
                if df is not None and not df.empty:
                    source_used = "Tushare"
                else:
                    errors.append("Tushare返回空（权限不足/无新数据/积分不够）")
            except Exception as e:
                errors.append(f"Tushare: {e}")
                logger.warning(f"Tushare 采集失败：{e}，降级到 AkShare")

        if df is None or df.empty:
            if self._ak_available:
                last_ak_err = None
                for attempt in range(2):
                    try:
                        with _without_system_proxy():
                            df = self._fetch_akshare(stock_code, timeframe, start_date, end_date)
                        if df is not None and not df.empty:
                            source_used = "AkShare"
                            break
                        last_ak_err = "AkShare返回空"
                    except Exception as e:
                        last_ak_err = str(e)
                        logger.warning(f"AkShare 采集失败（第{attempt+1}次）: {e}")
                        time.sleep(0.8 * (attempt + 1))
                if (df is None or df.empty) and last_ak_err:
                    errors.append(f"AkShare: {last_ak_err}")
            else:
                errors.append("AkShare不可用")

        if not self._ts_available and not any("Tushare" in e for e in errors):
            errors.insert(0, "未配置有效Tushare Token")

        if df is None or df.empty:
            self.last_error = "；".join(errors) if errors else "未知原因"
            self.last_fetch_metrics = {
                "timestamp": datetime.now().strftime("%H:%M:%S"),
                "duration": round(time.time() - start_time, 2),
                "source": source_used,
                "error": self.last_error,
            }
            logger.warning(f"无法获取 {stock_code} 数据：{self.last_error}")
            return pd.DataFrame()

        duration = time.time() - start_time
        self.last_error = ""
        self.last_fetch_metrics = {
            "timestamp": datetime.now().strftime("%H:%M:%S"),
            "duration": round(duration, 2),
            "source": source_used,
            "error": "",
        }

        return self._standardize(df, stock_code, timeframe)

    def update_stock(self, stock_code: str):
        """增量更新某只股票的日K线数据"""
        latest = self.storage.get_latest_date(stock_code, "daily")
        if latest:
            start_date = (datetime.strptime(latest, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y%m%d")
        else:
            years = self.config.get("history_years", 5)
            start_date = (datetime.now() - timedelta(days=years * 365)).strftime("%Y%m%d")

        df = self.fetch_klines(stock_code, "daily", start_date)
        if not df.empty:
            self.storage.save_klines(stock_code, df, "daily")
            logger.info(f"更新 {stock_code} 完成，新增 {len(df)} 条记录")
        return df

    def update_all_watchlist(self):
        """更新所有自选股数据"""
        stocks = self.storage.get_watchlist()
        for s in stocks:
            try:
                self.update_stock(s["stock_code"])
                time.sleep(0.3)  # 防止请求过快
            except Exception as e:
                logger.error(f"更新 {s['stock_code']} 失败：{e}")

    def fetch_stock_info(self, stock_code: str) -> dict:
        """获取股票基础信息"""
        if self._ts_available:
            try:
                return self._fetch_stock_info_tushare(stock_code)
            except Exception as e:
                logger.warning(f"Tushare 获取股票信息失败：{e}")
        if self._ak_available:
            try:
                return self._fetch_stock_info_akshare(stock_code)
            except Exception as e:
                logger.warning(f"AkShare 获取股票信息失败：{e}")
        return {"stock_code": stock_code, "stock_name": stock_code}

    def fetch_north_flow(self, start_date: str = None, end_date: str = None) -> pd.DataFrame:
        """获取北向资金数据"""
        if not end_date:
            end_date = datetime.now().strftime("%Y%m%d")
        if not start_date:
            start_date = (datetime.now() - timedelta(days=30)).strftime("%Y%m%d")

        if self._ts_available:
            try:
                df = self._ts_pro.moneyflow_hsgt(start_date=start_date, end_date=end_date)
                if df is not None and not df.empty:
                    df = df.rename(columns={
                        "trade_date": "trade_date",
                        "north_money": "net_amount",
                        "buy_elg_amount": "buy_amount",
                        "sell_elg_amount": "sell_amount"
                    })
                    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
                    return df[["trade_date", "net_amount", "buy_amount", "sell_amount"]]
            except Exception as e:
                logger.warning(f"北向资金获取失败：{e}")
        return pd.DataFrame()

    def fetch_index_daily(self, index_code: str = "000001.SH",
                          start_date: str = None, end_date: str = None) -> pd.DataFrame:
        """获取指数日线（相对强度基准）。Tushare 优先，AkShare 备用。"""
        if not end_date:
            end_date = datetime.now().strftime("%Y%m%d")
        if not start_date:
            start_date = (datetime.now() - timedelta(days=400)).strftime("%Y%m%d")
        start_date = str(start_date).replace("-", "")[:8]
        end_date = str(end_date).replace("-", "")[:8]

        if self._ts_available:
            try:
                with _without_system_proxy():
                    df = self._ts_pro.index_daily(
                        ts_code=index_code, start_date=start_date, end_date=end_date
                    )
                if df is not None and not df.empty:
                    df = df.rename(columns={"vol": "volume", "ts_code": "index_code"})
                    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
                    df["index_code"] = index_code
                    cols = ["index_code", "trade_date", "open", "high", "low", "close",
                            "volume", "amount", "pct_chg"]
                    cols = [c for c in cols if c in df.columns]
                    out = df[cols].rename(columns={"pct_chg": "pct_change"})
                    return out.sort_values("trade_date").reset_index(drop=True)
            except Exception as e:
                logger.warning(f"Tushare 指数日线失败 {index_code}: {e}")

        if self._ak_available:
            try:
                import akshare as ak
                if index_code == "000001.SH":
                    symbol = "sh000001"
                elif index_code == "399001.SZ":
                    symbol = "sz399001"
                else:
                    symbol = "sh000001" if index_code.endswith(".SH") else f"sz{index_code.split('.')[0]}"
                with _without_system_proxy():
                    df = ak.stock_zh_index_daily(symbol=symbol)
                if df is not None and not df.empty:
                    df = df.rename(columns={"date": "trade_date", "volume": "volume"})
                    df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
                    start_n = pd.to_datetime(start_date).strftime("%Y-%m-%d")
                    end_n = pd.to_datetime(end_date).strftime("%Y-%m-%d")
                    df = df[(df["trade_date"] >= start_n) & (df["trade_date"] <= end_n)]
                    df["index_code"] = index_code
                    keep = [c for c in ["index_code", "trade_date", "open", "high", "low",
                                        "close", "volume"] if c in df.columns]
                    return df[keep].sort_values("trade_date").reset_index(drop=True)
            except Exception as e:
                logger.warning(f"AkShare 指数日线失败 {index_code}: {e}")
        return pd.DataFrame()

    def fetch_trade_calendar(self, start_date: str = None, end_date: str = None) -> pd.DataFrame:
        """获取上交所交易日历（is_open=1）。"""
        if not end_date:
            end_date = datetime.now().strftime("%Y%m%d")
        if not start_date:
            start_date = (datetime.now() - timedelta(days=800)).strftime("%Y%m%d")
        start_date = str(start_date).replace("-", "")[:8]
        end_date = str(end_date).replace("-", "")[:8]

        if self._ts_available:
            try:
                with _without_system_proxy():
                    df = self._ts_pro.trade_cal(
                        exchange="SSE", start_date=start_date, end_date=end_date, is_open="1"
                    )
                if df is not None and not df.empty:
                    df["cal_date"] = pd.to_datetime(df["cal_date"]).dt.strftime("%Y-%m-%d")
                    df["is_open"] = 1
                    return df[["cal_date", "is_open"]]
            except Exception as e:
                logger.warning(f"交易日历获取失败: {e}")

        # Tushare 不可用时：用工作日近似生成日历，避免缺口误判
        rows = []
        cur = pd.to_datetime(start_date).date()
        end = pd.to_datetime(end_date).date()
        while cur <= end:
            if cur.weekday() < 5:
                rows.append({"cal_date": cur.isoformat(), "is_open": 1})
            cur += timedelta(days=1)
        return pd.DataFrame(rows)
    def ensure_benchmark_and_calendar(self, benchmark: str = "000001.SH",
                                      max_trading_gap: int = 1) -> dict:
        """
        确保基准指数与交易日历新鲜。供 pipeline / Settings 调用。
        返回 {"index_rows": n, "calendar_rows": n, "index_latest": str|None}
        """
        from data.trading_calendar import TradingCalendar

        result = {"index_rows": 0, "calendar_rows": 0, "index_latest": None}
        cal = TradingCalendar(self.storage)

        # 交易日历：条数过少，或最大日期未覆盖到今天 → 增量续写
        local_cal = self.storage.get_trade_dates() if self.storage else []
        if len(local_cal) < 200 or cal.is_calendar_behind():
            start = None
            mx = cal.max_date()
            if mx is not None:
                start = (mx + timedelta(days=1)).strftime("%Y%m%d")
            df_cal = self.fetch_trade_calendar(start_date=start)
            if not df_cal.empty:
                result["calendar_rows"] = cal.refresh_from_df(df_cal)

        # 指数：按交易日缺口补数
        latest = self.storage.get_latest_index_date(benchmark) if self.storage else None
        if cal.is_stale(latest, max_trading_gap=max_trading_gap) or not latest:
            if latest:
                start = (pd.to_datetime(latest) + timedelta(days=1)).strftime("%Y%m%d")
            else:
                start = (datetime.now() - timedelta(days=400)).strftime("%Y%m%d")
            df_idx = self.fetch_index_daily(benchmark, start_date=start)
            if not df_idx.empty and self.storage:
                result["index_rows"] = self.storage.save_index_daily(benchmark, df_idx)
        result["index_latest"] = (
            self.storage.get_latest_index_date(benchmark) if self.storage else None
        )
        return result

    # ─── Tushare 私有方法 ───
    def _fetch_tushare(self, stock_code: str, timeframe: str, start_date: str, end_date: str) -> pd.DataFrame:
        ts_code = self._to_tushare_code(stock_code)
        adj = "qfq"  # 前复权

        if timeframe == "daily":
            df = self._ts_pro.daily(ts_code=ts_code, start_date=start_date, end_date=end_date)
            if df is not None and not df.empty:
                logger.debug(f"Tushare Daily Result ({stock_code}):\n{df.head(3)}")
            
            if df is None or df.empty:
                return pd.DataFrame()
            # 获取前复权数据
            df_adj = self._ts_pro.adj_factor(ts_code=ts_code, start_date=start_date, end_date=end_date)
            if df_adj is not None and not df_adj.empty:
                df = df.merge(df_adj[["trade_date", "adj_factor"]], on="trade_date", how="left")
                df["adj_factor"] = df["adj_factor"].ffill().fillna(1.0)
                # 应用复权因子
                latest_factor = df["adj_factor"].iloc[0]
                df["open"] = df["open"] * df["adj_factor"] / latest_factor
                df["high"] = df["high"] * df["adj_factor"] / latest_factor
                df["low"] = df["low"] * df["adj_factor"] / latest_factor
                df["close"] = df["close"] * df["adj_factor"] / latest_factor
        elif timeframe == "weekly":
            df = self._ts_pro.weekly(ts_code=ts_code, start_date=start_date, end_date=end_date)
        elif timeframe == "monthly":
            df = self._ts_pro.monthly(ts_code=ts_code, start_date=start_date, end_date=end_date)
        elif timeframe == "hourly":
            # 60分钟数据使用 stk_mins 接口
            # 注意：stk_mins 的日期格式通常是 YYYY-MM-DD HH:MM:SS
            df = self._ts_pro.stk_mins(ts_code=ts_code, freq='60min', start_date=start_date, end_date=end_date)
            if df is not None and not df.empty:
                df = df.rename(columns={"trade_time": "trade_date", "vol": "volume"})
        else:
            raise ValueError(f"Unsupported timeframe: {timeframe}")

        if df is None or df.empty:
            return pd.DataFrame()

        df = df.sort_values("trade_date").reset_index(drop=True)
        return df

    def _fetch_stock_info_tushare(self, stock_code: str) -> dict:
        ts_code = self._to_tushare_code(stock_code)
        df = self._ts_pro.stock_basic(ts_code=ts_code, fields="ts_code,name,industry,market,list_date")
        if df is not None and not df.empty:
            logger.debug(f"Tushare Stock Info Result ({stock_code}):\n{df}")
            row = df.iloc[0]
            return {
                "stock_code": stock_code,
                "stock_name": row.get("name", ""),
                "industry": row.get("industry", ""),
                "market": row.get("market", ""),
                "list_date": row.get("list_date", "")
            }
        return {}

    # ─── AkShare 私有方法 ───
    def _fetch_akshare(self, stock_code: str, timeframe: str, start_date: str, end_date: str) -> pd.DataFrame:
        import akshare as ak
        ak_code = self._to_akshare_code(stock_code)
        period_map = {"daily": "daily", "weekly": "weekly", "monthly": "monthly", "hourly": "60"}
        period = period_map.get(timeframe, "daily")

        # AkShare / 东方财富要求 YYYYMMDD（不要带横线）
        start_compact = str(start_date).replace("-", "").replace(":", "").replace(" ", "")[:8]
        end_compact = str(end_date).replace("-", "").replace(":", "").replace(" ", "")[:8]

        try:
            df = ak.stock_zh_a_hist(
                symbol=ak_code, period=period,
                start_date=start_compact, end_date=end_compact,
                adjust="qfq"
            )
        except Exception:
            if timeframe == "hourly":
                df = pd.DataFrame()
            else:
                # 备用接口同样使用紧凑日期
                prefix = "sz" if ak_code.startswith(("0", "3")) else "sh"
                df = ak.stock_zh_a_daily(
                    symbol=f"{prefix}{ak_code}",
                    start_date=start_compact, end_date=end_compact, adjust="qfq"
                )

        if df is not None and not df.empty:
            col_map = {
                "日期": "trade_date", "开盘": "open", "最高": "high",
                "最低": "low", "收盘": "close", "成交量": "volume",
                "成交额": "amount", "换手率": "turnover_rate", "涨跌幅": "pct_change",
                "振幅": "amplitude",
                "date": "trade_date", "Date": "trade_date"
            }
            df = df.rename(columns=col_map)
            df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")
            return df.sort_values("trade_date").reset_index(drop=True)
        return pd.DataFrame()

    def _fetch_stock_info_akshare(self, stock_code: str) -> dict:
        import akshare as ak
        ak_code = self._to_akshare_code(stock_code)
        try:
            df = ak.stock_individual_info_em(symbol=ak_code)
            info = {"stock_code": stock_code}
            for _, row in df.iterrows():
                if "名称" in str(row.iloc[0]) or "股票简称" in str(row.iloc[0]):
                    info["stock_name"] = row.iloc[1]
                if "行业" in str(row.iloc[0]):
                    info["industry"] = row.iloc[1]
            return info
        except Exception:
            return {"stock_code": stock_code}

    # ─── 工具 ───
    @staticmethod
    def _standardize(df: pd.DataFrame, stock_code: str, timeframe: str = "daily") -> pd.DataFrame:
        """标准化K线DataFrame"""
        # 确保必要列存在
        required = {"trade_date", "open", "high", "low", "close", "volume"}
        for col in required:
            if col not in df.columns:
                if col == "volume" and "vol" in df.columns:
                    df["volume"] = df["vol"]
                elif col not in df.columns:
                    logger.warning(f"缺少列：{col}")
                    df[col] = np.nan

        # 日期格式处理：小时线保留时间，其他仅日期
        if timeframe == "hourly":
            df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d %H:%M:%S")
        else:
            df["trade_date"] = pd.to_datetime(df["trade_date"]).dt.strftime("%Y-%m-%d")

        # 计算派生字段
        for col in ["open", "high", "low", "close"]:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0).astype(int)
        df["amount"] = pd.to_numeric(df.get("amount", 0), errors="coerce").fillna(0)

        if "pct_change" not in df.columns:
            df["pct_change"] = df["close"].pct_change() * 100
        if "amplitude" not in df.columns:
            df["amplitude"] = (df["high"] - df["low"]) / df["close"].shift(1).replace(0, np.nan)
            df["amplitude"] = df["amplitude"].fillna(0)
        
        if timeframe == "daily":
            if "turnover_rate" not in df.columns:
                df["turnover_rate"] = 0.0
            # ATR20
            high_low = df["high"] - df["low"]
            high_prev = abs(df["high"] - df["close"].shift(1))
            low_prev = abs(df["low"] - df["close"].shift(1))
            tr = pd.concat([high_low, high_prev, low_prev], axis=1).max(axis=1)
            df["atr_20"] = tr.rolling(20, min_periods=1).mean()
            
            keep_cols = ["trade_date", "open", "high", "low", "close", "volume", 
                         "amount", "turnover_rate", "pct_change", "amplitude", "atr_20"]
        else:
            # weekly, monthly, hourly
            keep_cols = ["trade_date", "open", "high", "low", "close", "volume", 
                         "amount", "pct_change", "amplitude"]

        # 删除全空行
        df = df.dropna(subset=["close"]).reset_index(drop=True)
        
        # 只保留数据库表里存在的列
        keep_cols = [c for c in keep_cols if c in df.columns]
        return df[keep_cols]

    @staticmethod
    def _to_tushare_code(code: str) -> str:
        """转换证券代码为 Tushare 格式（如 000001.SZ）"""
        if "." in code:
            return code.upper()
        code_num = code.replace("sz", "").replace("sh", "").replace("SZ", "").replace("SH", "")
        if code_num.startswith(("0", "3")):
            return f"{code_num}.SZ"
        return f"{code_num}.SH"

    @staticmethod
    def _to_akshare_code(code: str) -> str:
        """转换证券代码为 AkShare 格式（如 000001）"""
        code = code.upper()
        if "." in code:
            return code.split(".")[0]
        return code.replace("SZ", "").replace("SH", "")
