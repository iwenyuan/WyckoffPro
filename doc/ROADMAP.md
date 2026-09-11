# WyckoffPro 路线图

## 已完成
### 可信度
- 周线真实 MTF、九大检验/供需/CE 真接线、BreakIce
- Walk-forward **按日重放 PhaseFSM + 反面积分**（不再冻结 ACC-B）；日净值 Sharpe / Calmar；T+1、涨停买不进、滑点
- 教科书级合成夹具（SC→Spring、UTAD→BreakIce）+ 病理序列
- 证伪冷却持久化、CI / LICENSE
- Settings 可写、基准指数同步、交易日新鲜度、Analysis 单次双视图

### 产品体验
- Docker / Compose 一键启动 UI
- 盘后告警（local 日志 + Telegram）+ 冷却；`scan-alert` CLI
- 诊断模式（near-miss / blockers）页

## 规划中（设计文档曾宣称，代码未实现）
| 项 | 说明 | 优先级 |
|----|------|--------|
| DeadCorner / Shakeout / SOT / EvR | 早期 V3 设计信号，未进检测器 | 低 |
| LightGBM 阶段 ML | `requirements` 已移除未用依赖 | 低 |
| 60min MTF | schema 有表，管线未跑 | 中低 |
| Discord 告警 / Demo 无 Token 体验 | 体验增强 | 中 |
| 板块强弱排序 | 选股层 | 中 |
| 实盘接入（vn.py 等） | 中长期 | 低 |

## 下一步建议
1. ZigZag Weis Wave + Volume Profile
2. 板块强弱排序 / Scanner 截面
3. Demo 无 Token 模式；实盘与 ML 保持研究态
