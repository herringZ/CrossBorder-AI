# 架构决策记录（ADR）

> 唯一权威规则来源：[`../PROJECT_BRIEF.md`](../PROJECT_BRIEF.md)。归属：Docs Agent（`docs/ADR/**`）。

本目录记录 CrossBorder AI 的**架构决策记录（Architecture Decision Records, ADR）**。

- 遇到技术决策冲突或涉及公共接口 / 数据库结构 / 架构走向时，**必须先在此记录方案**，由 Tech Lead 统一后再落地（见 Brief 第六节、第九节）。
- ADR 一旦定稿即**不覆写**；被替代时保留原件，并在新 ADR 中标注 `Supersedes`。

## 索引

| 编号 | 标题 | 状态 | 日期 |
|---|---|---|---|
| [ADR-0001](0001-record-architecture-decisions.md) | 记录架构决策（采用 ADR 制度） | 已接受 | 2026-12-03 |
| [ADR-0002](0002-adopt-modular-monolith.md) | 采用模块化单体架构 | 已接受 | 2026-12-03 |
| [ADR-0003](0003-pii-dsr-approval-design.md) | PII 导出/删除采用二次确认+maker-checker 审批+幂等 | 提议（待审核） | 2026-12-06 |
| [ADR-0004](0004-capability-driven-shopee-adapter.md) | 采用能力驱动的 Shopee Adapter（避免业务层 if/else） | 已提出（待 Tech Lead/CTO 审阅） | 2026-12-06 |
| [ADR-0005](0005-mcp-multi-tenant-identity.md) | MCP 多租户身份：用户身份⟂组织 + 服务端权威解析 org + 用户级身份传递 | 提议（待 Tech Lead/CTO 审核） | 2026-12-08 |
| [ADR-0006](0006-device-pairing.md) | 设备配对（一次性短时哈希码 + 高熵设备凭证，可轮换/撤销/过期） | 提议（待 Tech Lead/CTO 审核） | 2026-12-08 |

> 新增 ADR：复制 [`0001-record-architecture-decisions.md`](0001-record-architecture-decisions.md) 中的「ADR 模板」，按 `NNNN-短横线标题.md` 命名并追加到本索引。
