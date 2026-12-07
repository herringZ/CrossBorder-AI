# @local/dsh-demo-mcp — 配置型 MCP 客户端 bundle 模板（P2.6-006 → P2.7-001 用户级身份）

配置型 bundle，仅 `cordis.patch.yml`，无 Host/Client 入口文件。插入已安装的
`@deepseek-ai/dsh-mcp-client` 一行，连接 CrossBorder AI Remote MCP Server。

- 目标 DSH：`@deepseek-ai/dsh` 0.2.2-rc.5（`@deepseek-ai/dsh-mcp-client`，`transport: streamable-http`）
- 工具命名：`mcp__<serverName>__<tool>`，本示例 `serverName: demo` → `mcp__demo__<tool>`
- 暴露工具（P2.6-006 + P2.8-06 + P2.9-08）：
  - `system_ping`（健康/连通性）
  - 只读业务工具：`list_stores`、`list_products`、`get_product`、`list_orders`、`get_order`、`get_inventory`
  - **P2.9-08 业务统计工具**：`get_store_overview`、`get_product_statistics`、`get_order_statistics`、`list_low_stock_items`（本地镜像聚合；返回来源+最后同步；订单金额按币种隔离）
  - P2.8-06 同步工具：`list_sync_tasks`、`get_sync_task`（只读查询）+ `trigger_sync`（受控**只读**同步触发，仅 products/orders/inventory；默认不等待、返回 task_id）

## P2.7-001 用户级身份（核心变更）

不再使用固定 `BIZ_API_TOKEN`（单一 org）。**每个 DSH 设备用一个独立的设备凭证**：

```
DSH Agent / LLM  --(tools/call, 无 org/user_id)-->  MCP Server
MCP Server  --(Authorization: Bearer <device_credential>)--  从请求头取设备凭证
MCP Server  --(Authorization: Device <device_credential>)-->  Backend POST /api/v1/identity/mcp/token
Backend  --> 短期用户 JWT（sub=user, dev=device, org=提示）
MCP Server  --(Authorization: Bearer <user JWT>)-->  Backend /api/v1/... (SEC-1 依用户身份解析 org)
```

- **工具无 org/user_id 参数**；org 由后端 SEC-1 依用户身份实时解析，Agent 无法切租户。
- **设备凭证 → 用户 JWT** 由 MCP Server 服务端完成并缓存（剩余 <20% 自动刷新）。
- **fail-closed**：无/失效/撤销设备凭证 → HTTP 401 或结构化工具错误，绝不匿名或回退固定 org。
- 设备凭证 / 用户 JWT **不写日志、不返回 Agent**；工具输出剔除 `organization_id`/`user_id` 等内部标识。

## 配对（Pairing）流程 — UI / 配置

一次性配对码由**人在 Web（已登录）生成**（E1，Web 页面由 TASK-05 提供）：

1. 用户登录 **CrossBorder Web 工作台** → 设备管理 → “生成配对码”（5 分钟内有效，明文仅显示一次）。
2. 在 DSH 所在机器运行配对脚本（E2 兑换设备凭证，明文仅返回一次）：
   ```powershell
   pwsh -File E:\Project\crossborder-ai\dsh\pair-device.ps1 -PairingCode "K7Q4-2M9Z" -BackendUrl http://127.0.0.1:8001
   # 成功后设备凭证保存到 %USERPROFILE%\.crossborder\device-credential，并打印 active_org / orgs
   ```
3. 让 DSH 会话可读取设备凭证（bundle 通过 `process.env.CROSSBORDER_DEVICE_CREDENTIAL` 引用，**不入库**）：
   ```powershell
   $env:CROSSBORDER_DEVICE_CREDENTIAL = Get-Content -Raw "$env:USERPROFILE\.crossborder\device-credential"
   ```
4. 安装/启用本 bundle 并重启会话（见下）。

> **“配对 UI” 说明**：配对码的**生成**发生在 Web 工作台（人在浏览器里操作，属 TASK-05 Web 范围）；
> DSH 侧的**输入/绑定**由本目录的 `pair-device.ps1`（headless/CLI 形态）完成，等价于 GUI 设置面板。
> DSH **桌面 GUI 内的图形化配对面板**尚为后续项，**NOT VERIFIED**（无 GUI 环境验证）；脚本 + 配置路径已就绪。

## 前置：启动 MCP Server

MCP Server 需要能访问后端（身份 + 业务 API）；**不再需要** `BIZ_API_TOKEN`：

```powershell
# 终端 A：启动 MCP Server（默认 127.0.0.1:8000/mcp）
$env:BIZ_API_BASE_URL='http://127.0.0.1:8001'   # 后端 REST（身份 /api/v1/identity + 业务 /api/v1）
# 可选：$env:MCP_TOKEN='<local-protocol-token>'  # 仅本地协议测试；无法读取任何租户业务数据
pwsh -File E:\Project\crossborder-ai\mcp\run_server.ps1
# 健康检查：预期 200 {"status":"ok","auth":"exempt","identity":"device-credential"}
curl http://127.0.0.1:8000/health
```

## 安装与验证

```powershell
# 通过插件管理安装本目录（会写入当前 profile，需用户确认）
# plugin_manager -> install_bundle -> target = E:\Project\crossborder-ai\dsh\mcp-bundle-example
# 或 Plugins -> Add plugin -> 选择本目录
```

1. 新会话中应出现 `mcp__demo__*` 工具（`listTools` 发现 **14 个**工具：system_ping + 6 只读业务 + 4 业务统计 + 3 同步）。
2. 调用 `mcp__demo__system_ping` → 返回 `status=ok`、`version=0.5.0`。
3. 调用 `mcp__demo__list_stores` → 返回**当前登录用户活动组织**的店铺列表（未见其他组织的店）。
4. 调用 `mcp__demo__list_products {store_id}` / `mcp__demo__get_order {store_id, order_id}`
   验证商品/订单/库存（订单买家 PII 默认脱敏）。
5. 统计：`mcp__demo__get_store_overview {store_id}` / `get_product_statistics` / `get_order_statistics`
   （金额按币种隔离）/ `list_low_stock_items {store_id, page_size}` —— 返回含 `data_source` + `last_sync_at`。
6. 同步：`mcp__demo__list_sync_tasks`（只读查询本 org 任务）、
   `mcp__demo__trigger_sync {store_id, resource:"products"}`（受控只读触发，默认不等待、立即返回 task_id；仅 products/orders/inventory）。
7. 切换组织：在 Web/DSH 显式切换（E5），MCP 换发的用户 JWT 随之变更；**不是 MCP 工具参数**。

## 健康检查 / 认证失败处理

```powershell
pwsh -File E:\Project\crossborder-ai\dsh\health-check.ps1
# 校验 MCP /health、后端 /health/live，以及设备凭证是否可换取 /identity/me（显示 user/active_org）
```

| 场景 | 现象 | 处置 |
|---|---|---|
| `GET /health` 200 | Server 存活 | 正常 |
| `/mcp` 无 Authorization | HTTP 401（`error.code=-32001`） | 检查是否已配对并设置 `CROSSBORDER_DEVICE_CREDENTIAL` |
| 设备凭证无效/撤销/过期 | 业务工具返回 `{ok:false, error.code:"invalid_device_credential"/"device_revoked"/"device_expired"}` | 重新配对或轮换（E7）/检查设备状态 |
| 多组织且未选活动组织 | 业务工具返回 `{ok:false, error.code:"org_required"}` | 在 DSH/Web 显式切换组织（E5）后再调用 |
| 后端不可达/超时 | 业务工具返回 `{ok:false, error.code:"upstream_unavailable"/"upstream_timeout"/"identity_unavailable"}` | 检查 `BIZ_API_BASE_URL`、`BIZ_API_TIMEOUT` |
| 首次连接失败且 `failOnStartupError: true` | 该行激活失败（预期保护行为） | 修正 url/凭证后重启会话 |

> **状态**：MCP 服务/协议与「MCP→真实后端 REST→Service」集成使用 Mock 平台客户端 + SQLite 真实验证；
> 多租户隔离（不同用户不同 org）、撤销/失效拒绝已用真实后端 + 真实 MCP 验证（`mcp/verify_identity_live.ps1`，19/19）。
> **真实 Shopee / MySQL8 / Redis = NOT VERIFIED**；DSH 桌面 GUI 图形化配对面板 **NOT VERIFIED**。
