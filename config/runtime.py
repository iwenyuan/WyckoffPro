"""
config/runtime.py — 配置读写与运行时热更新
供 Settings UI 与启动加载共用。敏感字段以环境变量优先。
"""
from __future__ import annotations
import os
from copy import deepcopy
from typing import Any, Dict, Optional
import yaml

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_YAML = os.path.join(ROOT, "config", "default.yaml")
ENV_PATH = os.path.join(ROOT, ".env")

SENSITIVE_PATHS = (
    ("data", "tushare_token"),
    ("ai", "api_key"),
)

# 兼容旧 DeepSeek 环境变量名
_AI_KEY_ENV_CANDIDATES = ("MOONSHOT_API_KEY", "AI_API_KEY", "DEEPSEEK_API_KEY")


def load_yaml(path: str = DEFAULT_YAML) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def save_yaml(cfg: dict, path: str = DEFAULT_YAML) -> None:
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False, default_flow_style=False)


def _resolve_ai_api_key() -> Optional[str]:
    for name in _AI_KEY_ENV_CANDIDATES:
        val = os.getenv(name)
        if val:
            return val
    return None


def apply_env_overrides(cfg: dict) -> dict:
    cfg = deepcopy(cfg)
    if os.getenv("TUSHARE_TOKEN"):
        cfg.setdefault("data", {})["tushare_token"] = os.getenv("TUSHARE_TOKEN")
    ai_key = _resolve_ai_api_key()
    if ai_key:
        cfg.setdefault("ai", {})["api_key"] = ai_key
    if os.getenv("TUSHARE_API_URL"):
        cfg.setdefault("data", {})["tushare_api_url"] = os.getenv("TUSHARE_API_URL")
    return cfg


def mask_secret(value: str) -> str:
    if not value or value.startswith("YOUR_"):
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return value[:3] + "*" * (len(value) - 6) + value[-3:]


def write_env_secrets(tushare_token: Optional[str] = None,
                      ai_api_key: Optional[str] = None,
                      tushare_api_url: Optional[str] = None) -> None:
    """将密钥写入 .env（不提交仓库），供下次启动 load_dotenv。"""
    existing: Dict[str, str] = {}
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip().strip('"').strip("'")

    if tushare_token:
        existing["TUSHARE_TOKEN"] = tushare_token
    if ai_api_key:
        existing["MOONSHOT_API_KEY"] = ai_api_key
        # 清理旧键，避免启动时仍优先读到 DeepSeek
        existing.pop("DEEPSEEK_API_KEY", None)
        existing.pop("AI_API_KEY", None)
    if tushare_api_url is not None:
        if tushare_api_url:
            existing["TUSHARE_API_URL"] = tushare_api_url
        else:
            existing.pop("TUSHARE_API_URL", None)

    lines = [f"{k}={v}" for k, v in existing.items()]
    with open(ENV_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))


def update_settings(
    *,
    tushare_token: str = None,
    ai_api_key: str = None,
    deepseek_key: str = None,  # 兼容旧调用方
    tushare_api_url: str = None,
    ai_enabled: bool = None,
    portfolio_value: float = None,
    benchmark_index: str = None,
    keep_secrets_in_yaml: bool = False,
) -> dict:
    """
    更新 default.yaml 中的非敏感/可选字段，密钥默认写入 .env。
    返回更新后的完整配置（含 env 覆盖）。
    """
    if ai_api_key is None and deepseek_key is not None:
        ai_api_key = deepseek_key

    cfg = load_yaml()
    cfg.setdefault("data", {})
    cfg.setdefault("ai", {})
    cfg.setdefault("risk", {})

    if ai_enabled is not None:
        cfg["ai"]["enabled"] = bool(ai_enabled)
    if portfolio_value is not None:
        cfg["risk"]["portfolio_value"] = float(portfolio_value)
    if benchmark_index:
        cfg["data"]["benchmark_index"] = benchmark_index.strip()
    if tushare_api_url is not None:
        cfg["data"]["tushare_api_url"] = tushare_api_url.strip()

    token_to_env = tushare_token.strip() if tushare_token and not tushare_token.startswith("YOUR_") else None
    key_to_env = ai_api_key.strip() if ai_api_key and not ai_api_key.startswith("YOUR_") else None

    if keep_secrets_in_yaml:
        if token_to_env:
            cfg["data"]["tushare_token"] = token_to_env
        if key_to_env:
            cfg["ai"]["api_key"] = key_to_env
    else:
        if token_to_env:
            cfg["data"]["tushare_token"] = "YOUR_TUSHARE_TOKEN_HERE"
        if key_to_env:
            cfg["ai"]["api_key"] = "YOUR_MOONSHOT_API_KEY_HERE"

    save_yaml(cfg)
    write_env_secrets(token_to_env, key_to_env, tushare_api_url)
    if token_to_env:
        os.environ["TUSHARE_TOKEN"] = token_to_env
    if key_to_env:
        os.environ["MOONSHOT_API_KEY"] = key_to_env
        os.environ.pop("DEEPSEEK_API_KEY", None)
        os.environ.pop("AI_API_KEY", None)
    if tushare_api_url is not None:
        if tushare_api_url:
            os.environ["TUSHARE_API_URL"] = tushare_api_url.strip()
        else:
            os.environ.pop("TUSHARE_API_URL", None)
    return apply_env_overrides(cfg)


def apply_to_main_module(cfg: dict) -> None:
    """热更新 main 模块中的 config 与关键客户端（无需重启进程）。"""
    try:
        import main as m
    except Exception:
        return

    m.config = cfg
    try:
        m.collector.config = cfg.get("data", {})
        m.collector.tushare_token = cfg.get("data", {}).get("tushare_token", "")
        m.collector._ts_available = False
        m.collector._ts_pro = None
        m.collector._init_sources()
    except Exception:
        pass
    try:
        m.llm = m.LLMClient(cfg)
        m.falsification_engine = m.FalsificationEngine(m.llm, cfg)
        m.advisor = m.AIAdvisor(m.llm, cfg)
    except Exception:
        pass
    try:
        m.risk_mgr = m.RiskManager(cfg)
        m.plan_gen = m.TradePlanGenerator(cfg, m.storage, m.risk_mgr)
    except Exception:
        pass
