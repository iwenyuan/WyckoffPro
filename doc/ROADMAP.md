# WyckoffPro 路线图

## 已完成（可信度）
- 周线真实 MTF、九大检验/供需/CE 真接线、BreakIce
- Walk-forward 回测、证伪冷却持久化、CI / LICENSE
- Settings 可写、基准指数同步、交易日新鲜度、Analysis 单次双视图

## 规划中（设计文档曾宣称，代码未实现）
| 项 | 说明 | 优先级 |
|----|------|--------|
| DeadCorner / Shakeout / SOT / EvR | 早期 V3 设计信号，未进检测器 | 低 |
| LightGBM 阶段 ML | `requirements` 已移除未用依赖 | 低 |
| 60min MTF | schema 有表，管线未跑 | 中低 |
| Telegram/Discord 告警 | 产品体验下一阶段 | 高（体验） |
| Docker 一键部署 | 产品体验下一阶段 | 高（体验） |
| 诊断模式（near-miss） | 对标 go-wyckoff | 中 |
| 板块强弱排序 | 选股层 | 中 |
| 实盘接入（vn.py 等） | 中长期 | 低 |

## 下一步建议
1. Docker + 盘后告警 + 诊断模式（产品体验）
2. 再考虑板块排序 / Volume Profile 深化
3. 实盘与 ML 因子工厂保持研究态，勿阻塞主线
