# @local/dsh-crossborder-ai-mcp — DSH AI 分析/运营 MCP 客户端 bundle（P2.10-09）

配置型 bundle（仅 `cordis.patch.yml`，无 Host/Client 入口文件），插入已安装的
`@deepseek-ai/dsh-mcp-client` 一行，连接 CrossBorder AI Remote MCP Server，向 **DSH Agent（LLM）**
暴露 7 个**只读 AI 分析/运营工具**，用于 DSH 自然语言分析（“这个店最近怎么样？”→ Agent 选择并调用工具 →
读取后端权威数据 → 用自然语言解释/建议）。

- 目标 DSH：`@deepseek-ai/dsh` 0.2.2-rc.5（`@deepseek-ai/dsh-mcp-client`，`transport: streamable-http`）
- 工具命名：`mcp__<serverName>__<tool>`；本 bundle `serverName: ai` → `mcp__ai__<tool>`
- 与示例 bundle 的区别：`serverName` 用 `ai`（可与既有 `mcp-bundle-example` 的 `demo` 并存），
  并显式面向 P2.10 AI 工具；两个 bundle 指向同一 MCP Server，暴露同一套工具。

## 暴露的工具（P2.10-09 新增 7 个 + 既有只读工具）

| 工具（DSH 名） | 说明 | 只读 |
|---|---|---|
| `mcp__ai__analyze_store_performance` | 店铺/组织经营表现快照（后端 stats 聚合：商品/SKU/订单/库存/同步 + data_source/as_of/is_mock） | ✅ |
| `mcp__ai__analyze_product_performance` | 商品表现分析（后端 stats 聚合 + 规则结论 findings + LLM 解释 ai_insight；指标由后端计算） | ✅ |
| `mcp__ai__analyze_order_performance` | 订单表现分析（状态分布 + 金额 **按币种隔离**，绝不跨币种相加；findings + ai_insight） | ✅ |
| `mcp__ai__analyze_inventory_risk` | 库存风险分析（低库存阈值：店铺默认 + SKU 覆盖；未设/缺失不误判；findings + ai_insight） | ✅ |
| `mcp__ai__get_operation_suggestions` | 运营建议/待办列表（只读；按状态/优先级/店铺筛选） | ✅ |
| `mcp__ai__generate_operation_report` | 生成日报/周报（**仅写报告记录**，内容来自后端只读 stats/analytics；无成功同步→STALE 不伪造） | ✅（不改业务数据） |
| `mcp__ai__list_operation_reports` | 日报/周报历史（只读） | ✅ |
| `mcp__ai__system_ping` | 服务状态/版本（健康探测） | — |
| `mcp__ai__list_stores` / `list_products` / `get_product` / `list_orders` / `get_order` / `get_inventory` | 只读业务工具（P2.6-006；订单 PII 默认脱敏） | ✅ |
| `mcp__ai__get_store_overview` / `get_product_statistics` / `get_order_statistics` / `list_low_stock_items` | 业务统计（P2.9-08；来源+最后同步；金额币种隔离） | ✅ |
| `mcp__ai__list_sync_tasks` / `get_sync_task` / `trigger_sync` | 同步查询 + 受控**只读**同步触发（P2.8-06；默认不等待） | ✅ |

> **无任何业务写工具 / 通用 execute / SQL / 任意 HTTP 绕过**；不进入 Phase 3。
> `generate_operation_report` 仅创建“报告记录”，内容全部来自后端只读聚合，不修改任何业务数据。

## DSH 自然语言分析如何工作（核心）

```
用户（自然语言）："最近 1 号店的库存风险和订单表现怎么样？给点建议"
   │
   ▼
DSH Agent（LLM，运行在 DSH 中）——负责“理解 / 解释 / 建议”，不编造数字
   │  选择并调用只读工具（无 org/user_id 参数）
   ├─ mcp__ai__analyze_inventory_risk { store_id }
   ├─ mcp__ai__analyze_order_performance { store_id }
   └─ mcp__ai__get_operation_suggestions { store_id }
   │
   ▼
CrossBorder AI Remote MCP Server (mcp/server)
   └─ 设备凭证 → 用户 JWT → 后端只读 REST（/api/v1/analytics/*、/api/v1/operation-*、/api/v1/stats/*）
         └─ 后端 stats/analytics Service 计算指标（本地镜像聚合；可能来自 Mock 同步）
   │
   ▼
返回结构化数据（data_source=stats_api / as_of / data_as_of / is_mock / metrics / findings / ai_insight）
   │
   ▼
DSH Agent 用中文组织回答，引用真实指标与“数据来源/统计时间/是否 Mock”，不臆造数字
```

- **数据计算由后端**：所有指标（含金额、低库存计数）由后端 stats/analytics API 计算；MCP 只透传，不重算。
- **LLM 只解释/建议**：分析工具返回的 `ai_insight` 是后端对指标的解释叙述（与 `metrics` 结构隔离）；
  DSH Agent 自身的自然语言回答也**只能解释**后端返回的数据，不得编造指标。
- **可追溯**：结果带 `data_source`（stats_api）、`as_of`（统计时间）、`data_as_of`（数据截止/最近成功同步）、
  `is_mock`（是否 Mock/离线 AI）；证据含 `evidence`/`metric_provenance`/`limitations`。

## 身份 / 安全（P2.7-001 设备凭证 → 用户 JWT）

```
DSH Agent / LLM  --(tools/call, 无 org/user_id)-->  MCP Server
MCP Server  --(Authorization: Device <device_credential>)-->  Backend POST /api/v1/identity/mcp/token
Backend  --> 短期用户 JWT（sub=user, dev=device, org=提示）
MCP Server  --(Authorization: Bearer <user JWT>)-->  Backend /api/v1/... (SEC-1 依用户身份解析 org)
```

- **工具无 org/user_id 参数**；org 由后端 SEC-1 依用户身份实时解析，Agent 无法切租户。
- **fail-closed**：无/失效/撤销/过期设备凭证 → HTTP 401 或结构化工具错误，绝不匿名或回退固定 org。
- **跨租户**：带 `store_id` 时先按当前 org 校验店铺归属，跨租户/不存在 → 403，不发起跨租户查询。
- **多组织未选活动组织** → `org_required`（409），需在 Web/DSH 显式切换组织（非工具参数）。
- 设备凭证 / 用户 JWT / secret / 买家明文 PII **不写日志、不返回 Agent**；输出剔除内部标识。

## 前置：启动 MCP Server 与配对

```powershell
# 1) 配对（Web 工作台生成一次性配对码；headless 兑换设备凭证）
pwsh -File E:\Project\crossborder-ai\dsh\pair-device.ps1 -PairingCode "K7Q4-2M9Z" -BackendUrl http://127.0.0.1:8001
$env:CROSSBORDER_DEVICE_CREDENTIAL = Get-Content -Raw "$env:USERPROFILE\.crossborder\device-credential"

# 2) 启动 MCP Server（默认 127.0.0.1:8000/mcp；BIZ_API_BASE_URL 指向后端）
$env:BIZ_API_BASE_URL='http://127.0.0.1:8001'
pwsh -File E:\Project\crossborder-ai\mcp\run_server.ps1
curl http://127.0.0.1:8000/health   # {"status":"ok",...}
```

## 安装与验证

```powershell
# 通过插件管理安装本目录（写入当前 profile，需用户确认）
# plugin_manager -> install_bundle -> target = E:\Project\crossborder-ai\dsh\mcp-ai-bundle
# 或 Plugins -> Add plugin -> 选择本目录
```

1. 新会话应出现 `mcp__ai__*` 工具（`listTools` 发现 **21 个**：system_ping + 13 只读业务/统计/同步 + 7 AI）。
2. 问一句自然语言，例如：“列出我能看到的店铺，并分析 1 号店的库存风险” →
   Agent 应调用 `mcp__ai__list_stores` + `mcp__ai__analyze_inventory_risk`，并用中文作答。
3. 直接调用 `mcp__ai__analyze_product_performance { "store_id": 101 }` →
   返回 `{ ok:true, data:{ analysis_type:"product", data_source:"stats_api", as_of, is_mock, metrics, findings, ai_insight } }`。
4. `mcp__ai__get_operation_suggestions { "store_id": 101 }` → `{ items:[...], data_source:"operation_suggestions", as_of, is_mock }`。
5. `mcp__ai__generate_operation_report { "report_type":"daily", "store_id":101 }` → 报告视图（status ready/stale）。
6. 切换组织：在 Web/DSH 显式切换（E5）；**不是 MCP 工具参数**。

## 限制 / NOT VERIFIED（如实记录）

- **真实 Shopee 平台 / MySQL8 / Redis / Celery Worker**：本机未接入，NOT VERIFIED（本地镜像 + Mock 平台客户端 + SQLite）。
- **真实 LLM（DeepSeek/OpenAI 等）**：缺真实凭证，NOT VERIFIED；演示使用 **MockProvider**（`ai_insight.is_mock=true`）。
  生产需配置真实 provider（`LLM_PROVIDER_TYPE`/`LLM_API_KEY` 等，见 `docs/P2.10_LLM_PROVIDER.md`）。
- **DSH 桌面 GUI 图形化配对面板**：NOT VERIFIED（headless 脚本 + 配置路径已就绪）；共享 desktop profile 未写入。
- **MCP 协议/工具发现/真实后端集成**：已用 DSH 同款 MCP 客户端 SDK + 真实后端验证（见 `mcp/tests/verify_ai_live.py`，18/18）。

> 详见 `docs/P2.10_MCP_DSH.md`、`docs/MCP_TOOLS.md` §18、`docs/P2.10_AGENT_RUNTIME.md`。
