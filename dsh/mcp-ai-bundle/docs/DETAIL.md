# DSH CrossBorder AI 运营分析 MCP bundle（P2.10-09）

配置型 bundle（无 Host/Client 入口文件），仅通过 `cordis.patch.yml` 插入
`@deepseek-ai/dsh-mcp-client` 一行，用于连接 CrossBorder AI Remote MCP Server，向 DSH Agent 暴露
7 个只读 AI 分析/运营工具（连同既有只读业务/统计/同步工具）。

## 关键配置

| 字段 | 值 | 说明 |
|---|---|---|
| `serverName` | `ai` | 工具命名空间：`mcp__ai__<tool>` |
| `transport` | `streamable-http` | 远程 HTTP 传输；本地进程用 `stdio` |
| `url` | `http://127.0.0.1:8000/mcp` | 远程 MCP 端点（按实际地址替换） |
| `headers.Authorization` | `Bearer ${process.env.CROSSBORDER_DEVICE_CREDENTIAL}` | **设备凭证**（P2.7-001）；由配对获得，运行时注入，不入库 |
| `failOnStartupError` | `true` | 首连/工具同步失败时拒绝激活（预期保护） |

## P2.10-09 AI 工具（DSH 自然语言分析）

| 工具（DSH 名） | 后端（只读） | 说明 |
|---|---|---|
| `mcp__ai__analyze_store_performance` | `GET /api/v1/analytics/store` | 店铺/组织经营表现快照（overview 聚合 + data_source/as_of/is_mock） |
| `mcp__ai__analyze_product_performance` | `GET /api/v1/analytics/product` | 商品分析（metrics + findings + ai_insight） |
| `mcp__ai__analyze_order_performance` | `GET /api/v1/analytics/order` | 订单分析（金额按币种隔离，绝不跨币种相加） |
| `mcp__ai__analyze_inventory_risk` | `GET /api/v1/analytics/inventory` | 库存风险（低库存阈值判定） |
| `mcp__ai__get_operation_suggestions` | `GET /api/v1/operation-suggestions` | 运营建议/待办（只读） |
| `mcp__ai__generate_operation_report` | `POST /api/v1/operation-reports/generate` | 生成日报/周报（仅写报告记录；无同步→STALE） |
| `mcp__ai__list_operation_reports` | `GET /api/v1/operation-reports` | 报表历史（只读） |

> 另有 `system_ping` + 6 只读业务 + 4 统计 + 3 同步工具（见 `docs/MCP_TOOLS.md`）。
> **无业务写工具 / 通用 execute / SQL / 任意 HTTP 绕过。**

## 契约（强制）

- **指标由后端计算**（stats/analytics Service），MCP 只透传；**LLM 只解释/建议，不编造指标**。
- 每个结果携带 `data_source`（stats_api）、`as_of`（统计时间）、`data_as_of`（数据截止）、`is_mock`。
- 订单金额 **按币种隔离**（`amount_by_currency`），**绝不跨币种求和**。
- 工具**无 org/user_id 参数**；org 由后端 SEC-1 依用户身份解析；跨租户 store → 403；多组织未选 → org_required(409)。
- **只读**：不写业务表、不进入 Phase 3；`generate_operation_report` 仅记录报告。
- 不返回设备凭证 / 用户 JWT / secret / 买家明文 PII。

## 配对与验证

1. Web 登录生成一次性配对码（E1）。
2. `pwsh -File dsh\pair-device.ps1 -PairingCode <码> -BackendUrl http://127.0.0.1:8001`（保存设备凭证）。
3. 设置 `$env:CROSSBORDER_DEVICE_CREDENTIAL`。
4. 启动 MCP Server（`$env:BIZ_API_BASE_URL` 指向后端）并安装本 bundle。
5. 新会话调用 `mcp__ai__system_ping`（`version=0.6.0`）与 `mcp__ai__analyze_product_performance {store_id}`。

> MOCK / NOT VERIFIED：业务演示依赖后端 Mock 平台客户端 + SQLite + MockProvider；真实 Shopee / MySQL8 / Redis / 真实 LLM = NOT VERIFIED。
> 详见 `docs/P2.10_MCP_DSH.md` 与 `docs/MCP_TOOLS.md` §18。
