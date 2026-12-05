# ADR-0001：记录架构决策（采用 ADR 制度）

- **状态**：已接受（Accepted）
- **日期**：2026-12-03
- **决策者**：Tech Lead
- **相关**：Brief 第六节「执行规则」、第九节「文件归属」

---

## 一、背景（Context）

CrossBorder AI 为多 Agent 并行研发的 greenfield 项目。多个 Agent 会同时推进前端、后端、平台集成与 Agent 集成；若各自就架构走向（如分层方式、数据边界、Token 处理策略）自行决定，将产生难以收敛的接口与结构分叉。Brief 第六节已明确要求：**遇到技术决策冲突时先记录 ADR，不允许 Agent 各自做决定**。

## 二、决策（Decision）

1. 采用 **ADR（Architecture Decision Record）** 作为项目架构决策的唯一书面载体，存放于 `docs/ADR/`。
2. 任何涉及**公共接口、数据库结构、架构走向、安全边界**的决策，均须先提交 ADR，经 Tech Lead 统一后方可落地实现。
3. ADR 采用本文件「附录 A：ADR 模板」的格式；文件按 `NNNN-短横线标题.md` 命名。
4. ADR 定稿后不覆写；被替代时保留原件，新 ADR 注明 `Supersedes: ADR-XXXX`。

## 三、后果（Consequences）

- **正面**：决策可追溯、可评审；减少 Agent 各自为政导致的结构分叉；新成员可快速理解历史取舍。
- **负面**：新增少量文档开销；需在实现前预留评审环节。
- **遵循成本**：低（模板化，一次成型）。

## 四、替代方案（Alternatives）

- 仅在代码注释/口头约定中记录决策 → 不可追溯，弃用。
- 使用重量级架构文档集中维护 → 与 ADR 理念重叠且更新滞后，弃用。

---

## 附录 A：ADR 模板（复制此段新建 ADR）

```markdown
# ADR-NNNN：<决策标题（短横线/短语）>

- **状态**：提议（Proposed） / 已接受（Accepted） / 已废弃（Deprecated） / 被替代（Superseded by ADR-XXXX）
- **日期**：YYYY-MM-DD
- **决策者**：<Tech Lead / 角色>
- **相关**：<关联任务编号 / 文档 / 上游 ADR>

---

## 一、背景（Context）
<问题是什么？有哪些约束（来自 Brief 的工程约束）？为什么现在需要决策？>

## 二、决策（Decision）
<我们决定做什么。用肯定陈述句，具体到可执行。>

## 三、后果（Consequences）
<带来什么影响：正面 / 负面 / 风险 / 需要随之改变的实现。>

## 四、替代方案（Alternatives）
<考虑过但未采用的方案，以及各自被否的原因。>

## 五、参考资料（References）
<官方文档链接 / 相关 PR / 任务编号。>
```

---

## 参考资料

- [`../PROJECT_BRIEF.md`](../PROJECT_BRIEF.md) 第六节、第九节
- 首个业务架构决策见 [ADR-0002：采用模块化单体架构](0002-adopt-modular-monolith.md)
