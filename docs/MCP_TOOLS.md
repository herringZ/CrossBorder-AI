# MCP 工具文档（CrossBorder AI）

> 对应任务：T002 Remote MCP 技术验证（`system_ping`）+ **P2.6-006 MCP 只读业务工具 + DSH 集成**
> 服务实现：`mcp/server/`（官方 MCP Python SDK `mcp==2.3.0`，Python ≥3.10）
> 目标 DSH：`@deepseek-ai/dsh` 0.2.2-rc.5，`@deepseek-ai/dsh-mcp-client`（`transport: streamable-http`）
> 状态：**本地协议 + 只读业务工具契约已真实验证；MCP→真实后端 REST→Service→Mock Adapter 集成已真实验证；
> 真实 Shopee / MySQL8 / Redis = NOT VERIFIED**。DSH 受控会话端到端见 §e2e；P2.6-006 只读业务工具见 §12。

---

## 1. 服务概述

| 项 | 值 |
|---|---|
| 服务名 `serverInfo.name` | `crossborder-ai-mcp` |
| 版本 `serverInfo.version` | `0.6.0`（**P2.10-09 AI 分析/运营工具 7 个**；P2.9-08 业务统计 + 受控只读同步；P2.8-06 同步查询/受控触发；P2.7-001 用户级身份） |
| 传输 | MCP Streamable HTTP（`POST/GET/DELETE /mcp`，`json_response=true`） |
| 默认监听 | `http://127.0.0.1:8000/mcp`（可用 `MCP_HOST`/`MCP_PORT` 覆盖） |
| 健康检查 | `GET /health`（免认证，仅存活探测，不暴露工具/身份） |
| 认证 | **设备凭证**（`Authorization: Bearer <device_credential>`；MCP 换短期用户 JWT，org 由后端 SEC-1 解析）；可选 `MCP_TOKEN` 仅本地协议测试 |
| 协议版本（本地协商） | `2025-11-25`（由 MCP Python SDK 2.3.0 协商得出，见 §8 限制） |

---

## 2. 工具清单

| 工具名 | 说明 | 只读 |
|---|---|---|
| `system_ping` | 返回 Remote MCP 服务状态与版本，用于连通性/工具发现/调用验证 | — |
| `list_stores` | 当前认证租户的店铺列表（P2.6-006） | ✅ |
| `list_products` | 商品列表（分页/状态/ID/关键词过滤） | ✅ |
| `get_product` | 商品详情 | ✅ |
| `list_orders` | 订单列表（时间窗 ≤15 天；买家 PII 默认脱敏） | ✅ |
| `get_order` | 订单详情（买家 PII 默认脱敏） | ✅ |
| `get_inventory` | 库存详情（按 item_id，可选 model_id） | ✅ |
| `get_store_overview` | 店铺/组织业务总览（商品/SKU/订单/低库存/同步聚合；返回来源+最后同步；P2.9-08） | ✅ |
| `get_product_statistics` | 商品统计（总数/在架/软删/按状态；来源+最后同步；P2.9-08） | ✅ |
| `get_order_statistics` | 订单统计（总数/状态分布/金额**按币种隔离**；来源+最后同步；P2.9-08） | ✅ |
| `list_low_stock_items` | 低库存商品列表（分页；阈值店铺默认+SKU 覆盖，未设/缺失不误判；P2.9-08） | ✅ |
| `list_sync_tasks` | 当前用户组织的同步任务列表（P2.8-06；只读） | ✅ |
| `get_sync_task` | 单个同步任务详情（进度/结果/错误/时间；P2.8-06；只读） | ✅ |
| `trigger_sync` | 受控**只读**同步触发（仅 products/orders/inventory；平台侧只读；P2.8-06） | ✅（只读同步） |
| `analyze_store_performance` | 店铺/组织经营表现快照（后端 stats 聚合；data_source/as_of/is_mock；P2.10-09） | ✅ |
| `analyze_product_performance` | 商品表现 AI 分析（metrics + findings + ai_insight；P2.10-09） | ✅ |
| `analyze_order_performance` | 订单表现 AI 分析（金额**按币种隔离**；P2.10-09） | ✅ |
| `analyze_inventory_risk` | 库存风险 AI 分析（低库存阈值；P2.10-09） | ✅ |
| `get_operation_suggestions` | 运营建议/待办列表（只读；P2.10-09） | ✅ |
| `generate_operation_report` | 生成日报/周报（**仅写报告记录**，不改业务数据；P2.10-09） | ✅（不改业务数据） |
| `list_operation_reports` | 日报/周报历史（只读；P2.10-09） | ✅ |

> 6 个只读业务工具的完整规范（用途/参数 Schema/边界/身份认证/组织隔离/店铺权限/统一错误/
> 结构化返回/请求追踪/超时/DSH 演示）见 **§12（P2.6-006）**；3 个同步工具（查询 + 受控只读触发）见 **§16（P2.8-06）**；
> 4 个业务统计工具（总览/商品/订单/低库存）见 **§17（P2.9-08）**；**7 个 AI 分析/运营工具见 §18（P2.10-09）**。
> 本节起为 `system_ping` 历史说明。

### 2.1 `system_ping`

- 描述：Return the Remote MCP server status and version. Lightweight health probe used to verify DSH -> MCP connectivity, tool discovery and tool invocation.
- 输入 schema（`tools/list` 实际返回）：

```json
{
  "type": "object",
  "properties": {
    "detail": { "type": "boolean", "default": false, "title": "Detail" }
  },
  "title": "system_pingArguments"
}
```

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| `detail` | boolean | 否 | `false` | 为 true 时附带运行时细节（python 版本、平台、认证模式、启动时间） |

- 输出：工具结果为 **JSON 文本**（`result.content[0].text`），字段如下：

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | string | 固定 `"ok"`（健康） |
| `service` | string | `"crossborder-ai-mcp"` |
| `version` | string | 服务版本 `"0.1.0"` |
| `transport` | string | `"mcp-streamable-http"` |
| `server_time` | string | 服务器 UTC 时间（ISO8601） |
| `uptime_seconds` | number | 进程已运行秒数 |
| `runtime.python_version` | string | 仅 `detail=true` 时返回 |
| `runtime.platform` | string | 仅 `detail=true` 时返回 |
| `runtime.auth` | string | 仅 `detail=true` 时返回（`bearer-static-token`） |
| `runtime.started_at` | string | 仅 `detail=true` 时返回 |

- 实际返回示例（`detail=true`，本机真实输出，`server_time` 会变化）：

```json
{
  "status": "ok",
  "service": "crossborder-ai-mcp",
  "version": "0.1.0",
  "transport": "mcp-streamable-http",
  "server_time": "2026-12-02T16:30:52.197128+00:00",
  "uptime_seconds": 0.014,
  "runtime": {
    "python_version": "3.11.6",
    "platform": "Windows-10-10.0.22621-SP0",
    "auth": "bearer-static-token",
    "started_at": "2026-12-02T16:30:52.183339+00:00"
  }
}
```

> 注：当前未启用 `structuredContent`（结果为 JSON 文本内容块）；如需 `structuredContent` 可后续用 `structured_output`/输出模型增强（不影响 DSH 文本消费）。

---

## 3. 认证（P2.7-001 用户级身份 / 设备凭证）

> P2.7-001 起，正式路径用**每设备凭证**代表用户身份，取代旧的固定 `BIZ_API_TOKEN`（单一 org）与静态 `MCP_TOKEN`。

- **入口守卫（HTTP 层）**：`/mcp` 及其子路径必须带 `Authorization: Bearer <device_credential>`（或 `Device <...>`）；
  缺失/格式非法 -> HTTP `401` + JSON-RPC 形状错误体（`error.code=-32001`）；`GET /health` 免认证。
  - 兼容本地协议测试：若配置了 `MCP_TOKEN`，令牌必须**等于它**或**形如设备凭证**（≥24 urlsafe 字符）；
    这只是粗粒度预过滤。**即便用 `MCP_TOKEN` 通过入口，业务工具仍会把它当设备凭证去后端换用户 JWT，
    换不到即 fail-closed —— 静态 token 无法读取任何租户业务数据。**
- **权威身份（工具层，见 §14）**：每个业务 `tools/call` 用请求头里的设备凭证向后端
  `POST /api/v1/identity/mcp/token`（`Authorization: Device <credential>`）换**短期用户 JWT**，
  再以 `Bearer <user JWT>` 调后端只读业务 API；org 由后端 SEC-1 依用户身份实时解析。
- **fail-closed**：无有效设备凭证 / 无效 / 撤销 / 过期 / 锁定 -> 结构化工具错误（`unauthorized` /
  `invalid_device_credential` / `device_revoked` / `device_expired` / `device_locked`），绝不匿名或回退固定 org。
- **最小暴露**：设备凭证/用户 JWT 不写日志、不返回 Agent；工具输出剔除 `organization_id`/`user_id` 等内部标识。
- 未授权返回示例（缺凭证）：

```json
{"jsonrpc":"2.0","id":null,"error":{"code":-32001,"message":"unauthorized: missing or invalid device credential"}}
```

---

## 4. 异常返回

| 场景 | 返回 | 证据 |
|---|---|---|
| 缺失 Token | HTTP `401`，`error.code=-32001` | 实测 PASS |
| 错误 Token | HTTP `401`，`error.code=-32001` | 实测 PASS |
| 请求体非法 JSON-RPC | HTTP `400`，`error.code=-32700`（Parse error） | 实测 PASS |
| 调用不存在的工具 | 工具结果 `isError=true`，文本 `Unknown tool: <name>` | 实测 PASS |
| 工具执行抛错 | 工具结果 `isError=true`（MCP 语义，不伪造成功） | 由 `system_ping` 实现约定 |
| Token 未配置 | HTTP `503`（fail-closed） | 代码约定 |

---

## 5. 本地运行与验证（真实、可复现）

```powershell
cd E:\Project\crossborder-ai\mcp
# 首次：创建 venv 并安装依赖
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

# 一键：启动服务 -> 等待 /health -> 跑 8 项检查 -> 关闭服务（不写 DSH profile）
pwsh -File .\verify.ps1

# 或手动前台启动（默认 127.0.0.1:8000，dev token dev-token-123）
pwsh -File .\run_server.ps1
```

本地实测结果（`pwsh -File mcp\verify.ps1`，真实输出摘要）：

```
PASS  health endpoint reachable without auth
PASS  missing token rejected (401)
PASS  wrong token rejected (401)
PASS  initialize handshake  | server=crossborder-ai-mcp v0.1.0 protocol=2025-11-25
PASS  tools/list discovery contains system_ping  | tools=['system_ping']
PASS  tools/call system_ping returns status ok
PASS  tools/call unknown tool returns error  | isError=True text=Unknown tool: does_not_exist
PASS  malformed JSON-RPC body returns an error  | HTTP 400 ... -32700 ...
SUMMARY 8/8 checks passed

# [B] 用 DSH 的 MCP 客户端同款 SDK（@modelcontextprotocol/client 2.2.0）真实连接
PASS  connect + initialize via @modelcontextprotocol/client 2.2.0
  negotiatedProtocol=2025-11-25  serverInfo={"name":"crossborder-ai-mcp","version":"0.1.0"}
PASS  listTools discovers system_ping  | tools=["system_ping"]
PASS  callTool system_ping -> status ok  | version=0.1.0
PASS  callTool unknown tool -> error (abnormal return)  | isError=true
DSH-PROBE SUMMARY 4/4 checks passed
```

---

## 6. DSH 接入方式（配置型 MCP bundle）

DSH 侧通过配置型 bundle 插入 `@deepseek-ai/dsh-mcp-client` 一行接入，工具将以 `mcp__<serverName>__<tool>` 暴露（本服务即 `mcp__demo__system_ping`）。可直接复用 `dsh/mcp-bundle-example/`：

```yaml
# cordis.patch.yml
- insert:
    - id: dsh-demo-mcp
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: demo
        transport: streamable-http
        url: http://127.0.0.1:8000/mcp
        failOnStartupError: true
        headers:
          Authorization: !!js '`Bearer ${process.env.MCP_TOKEN}`'
```

接入步骤（可复现）。**P1-007 已在隔离 profile `p1e2e` 内完成 Agent 端到端验证（见 §e2e）；全程未写用户 `desktop` profile。** 以下为通用接入步骤：

1. 先启动本服务：`pwsh -File mcp\run_server.ps1`（默认 8000 端口）。
2. 安装配置型 bundle：**Plugins → Add plugin → 选择 `E:\Project\crossborder-ai\dsh\mcp-bundle-example`**；
   或 `plugin_manager` 工具 `install_bundle`，`target = E:\Project\crossborder-ai\dsh\mcp-bundle-example`。
3. 确保运行 DSH 的环境里有 `MCP_TOKEN`（与服务器一致），或把 `headers.Authorization` 改为实际令牌引用。
4. 新会话中调用 `mcp__demo__system_ping`，预期返回 `status=ok`、`version=0.1.0`。
5. 回滚：Plugins 中关闭/移除该 bundle（不改动源码）。

---

## 7. 真实状态说明（重要，禁止视为已联调）

- ✅ **已本地真实验证（Python 客户端，8/8）**：服务真实启动；`initialize` 握手；`tools/list` 真实发现 `system_ping`；`tools/call` 真实返回；401 认证、400 解析错误、未知工具 `isError` 等异常返回；由 `mcp/tests/verify_mcp.py` 对运行中的 HTTP 端点实测。
- ✅ **已用 DSH 同款 MCP 客户端 SDK 真实验证（4/4）**：用 `@deepseek-ai/dsh-mcp-client@0.2.2-rc.5` 所依赖的官方 SDK **`@modelcontextprotocol/client@2.2.0`**（从运行中的 DSH 安装解析）作为客户端，真实连接本服务，`listTools` 发现 `system_ping`，`callTool` 返回 `status=ok/version=0.1.0`，未知工具 `isError=true`；协商协议版本 `2025-11-25`（见 `mcp/tests/dsh_client_probe.cjs`）。这证明 **DSH 的 MCP 协议栈可发现并调用 `system_ping`**。
- ✅ **已在隔离受控 DSH 会话完成插件/Agent 层端到端（P1-007，见 §e2e）**：在隔离 profile `p1e2e` 中挂载 MCP 客户端行，由真实 DSH headless Agent 发现并调用 `mcp__demo__system_ping`，`tool_result` 返回 `status=ok / version=0.1.0`。全程未触碰共享 `desktop` profile（前后 SHA256 一致）。
- ⛔ **刻意未做**：写入 live `desktop` profile 或在共享 GUI 桌面会话中执行（共享用户环境，按 Tech Lead 决策不改）。上一条已在隔离环境达成端到端，故此处不影响结论。
- 结论：阶段 0 完成标准第 4 条 **已在隔离受控 DSH 会话中由 Agent 真实发现并成功调用 `system_ping`**（证据见 §e2e）；`desktop` profile 未改动。

---

## 8. 已知限制 / 风险

1. **协议版本（已核实）**：`@deepseek-ai/dsh-mcp-client@0.2.2-rc.5` 依赖 `@modelcontextprotocol/client@2.2.0`，其 `LATEST_PROTOCOL_VERSION=2025-11-25`，`SUPPORTED_PROTOCOL_VERSIONS=[2025-11-25, 2025-06-18, 2025-03-26, 2024-11-05, 2024-10-07]`（从 DSH 安装内实测）。本服务（Python SDK 2.3.0）与 DSH 同款 SDK 客户端实测协商均为 `2025-11-25`，**协议层兼容已真实验证**；且已在隔离受控 DSH Agent 中完成“插件装载 + 工具注册 + 调用”（§e2e）。仍未验证：共享 desktop GUI 会话与多副本/共享会话存储。
2. **认证最小化**：静态 Token，不接密钥管理/OAuth；无 TLS；仅建议本地/内网验证使用。
3. **无 `structuredContent`**：`system_ping` 返回 JSON 文本内容块；如需结构化字段可后续增强。
4. **单实例/内存会话**：使用 SDK 默认 streamable-http 会话管理，未做多副本/共享会话存储。
5. **端口/依赖**：依赖 `mcp==2.3.0`（2.x 将 `FastMCP` 更名为 `MCPServer`）；`.venv` 已 `.gitignore`。

---

## §e2e. DSH 受控会话 MCP 端到端验证记录（P1-007）

> 结论：**已达成**。在**隔离 profile `p1e2e`** 中由真实 DSH headless Agent 发现并成功调用 `mcp__demo__system_ping`，`tool_result` 返回 `status=ok / version=0.1.0`。全程**未修改共享 `desktop` profile**（前后 SHA256 一致）。真实运行，非 Mock。

### e2e.1 环境与方法

| 项 | 值 |
|---|---|
| 时间 | 2026-12-05（Asia/Shanghai），本机 |
| DSH 版本 | `@deepseek-ai/dsh` 0.2.2-rc.5（`dsh --version`） |
| 隔离 profile | `p1e2e`——由发行版 `headless` 模板全新复制（`dsh --profile p1e2e --from-default-profile headless`） |
| 覆盖层 | `mcp/e2e/overlay.p1e2e.yml`（模型路由 `llm-pi-ai@magpie` + `agent-default-model=magpie/group/group` + MCP 客户端插入行） |
| MCP 服务 | `crossborder-ai-mcp` v0.1.0，`http://127.0.0.1:8000/mcp`，Bearer（`MCP_TOKEN`） |
| 模型凭证 | 从 `~/.dsh/.credentials.yaml` 的 `MAGPIE_API_KEY/RSIAI_API_KEY` 注入进程环境（不打印、不入库） |
| 共享 desktop | **未写入**；运行前后对 `desktop/cordis.patch.yml`、`desktop/package.json` 做 SHA256 比对一致 |

> 为什么用隔离 profile 而非 desktop：`desktop` 由 Electron 独占管理且为共享用户环境，按 Tech Lead 决策不得写入。隔离 profile 为 `headless` 模板副本，与 desktop 互不影响。

### e2e.2 复现命令

```powershell
# 1) 创建隔离 profile（不会动 desktop）
pwsh -File mcp\e2e\install_e2e_profile.ps1

# 2) 一键端到端：必要时启动本地 MCP server -> 用隔离 profile+overlay 跑 headless Agent
#    -> 解析 run events -> 校验 tool_call/tool_result -> 关闭 server -> 校验 desktop 未变
pwsh -File mcp\e2e\run_e2e.ps1

# 3) 回滚：停止本地 server 并删除隔离 profile p1e2e（desktop 不动）
pwsh -File mcp\e2e\rollback_e2e.ps1 -Force
```

### e2e.3 真实结果（`run_e2e.ps1` 实际运行）

控制台（摘要）：
```
[e2e] starting local MCP server on 127.0.0.1:8000
[e2e] running isolated DSH headless agent (profile=p1e2e, overlay=mcp\e2e\overlay.p1e2e.yml)
[e2e] session=session-41cdb533-bf0e-4c42-80f9-c14260d5efb4 tool_call=True tool_result_ok=True dsh_exit=0
[e2e] desktop profile unchanged: True
[e2e] stopped MCP server pid=5012
[e2e] exit=0
```

`--json` run events（节选，见 `mcp/e2e/e2e-run.jsonl` / `e2e-run.events.txt`）：
```
session id=session-41cdb533-bf0e-4c42-80f9-c14260d5efb4 cwd=E:\Project\crossborder-ai
tool_call: tool=mcp__demo__system_ping input={}
tool_result: status=completed result={ "status": "ok", "service": "crossborder-ai-mcp",
  "version": "0.1.0", "transport": "mcp-streamable-http", "server_time": "2026-12-05T14:59:59.653093+00:00",
  "uptime_seconds": 8.29 }
final: Status: `ok` Version: `0.1.0`
```

MCP 服务端访问日志（同一次运行，`POST /mcp 200` 为 DSH 客户端与 server 的真实往返；流式 MCP 含多次 POST）：
```
[crossborder-ai-mcp] starting v0.1.0 on http://127.0.0.1:8000/mcp (transport=mcp-streamable-http, auth=bearer)
INFO: 127.0.0.1:58341 - "GET /health HTTP/1.1" 200 OK
INFO: 127.0.0.1:51523 - "POST /mcp HTTP/1.1" 200 OK
INFO: 127.0.0.1:51524 - "POST /mcp HTTP/1.1" 200 OK
```

Desktop 完整性（运行前后 SHA256 一致，证据值）：
```
desktop/cordis.patch.yml  SHA256=AD7FC50F9C19D3D7149A7752CCFDE1A6482DC3796D78056749E45C2F4F4FDCBD
desktop/package.json      SHA256=E74BFEE374111446781BAEB634083BC0F6D54C2BFF630DC81989EE1AB8FBB7A9
```

### e2e.4 证据如何解读（真实性）

- `tool_call: tool=mcp__demo__system_ping` —— Agent **发现并选择了**该 MCP 工具（工具已由 `@deepseek-ai/dsh-mcp-client` 注册进 `ctx.tools`，即工具列表包含它）。
- `tool_result: status=completed` 且 `result` 为服务器返回 JSON（`status=ok/version=0.1.0`）—— **调用成功**，非伪造；该 JSON 由本服务 `system_ping` 生成。
- `final: Status: ok Version: 0.1.0` —— Agent 依据真实工具结果作答。
- 服务端 `POST /mcp 200` —— 佐证客户端与 server 的真实网络往返。
- 说明：headless CLI 无 GUI，故以 **NDJSON run events + 服务端访问日志** 作为“日志/工具列表”证据（无截图）。如需 GUI 截图，可在受控桌面会话按 §6 安装后人工截图，步骤已就绪。

### e2e.5 交付物

| 文件 | 说明 |
|---|---|
| `mcp/e2e/install_e2e_profile.ps1` | 创建隔离 profile `p1e2e`（headless 模板副本） |
| `mcp/e2e/run_e2e.ps1` | 一键端到端（启停 server、跑 Agent、校验 tool_call/tool_result、desktop 哈希校验） |
| `mcp/e2e/rollback_e2e.ps1` | 回滚：停 server + 删除 `p1e2e`（保护 desktop/web/headless） |
| `mcp/e2e/overlay.p1e2e.yml` | 隔离 profile 的模型路由 + MCP 客户端覆盖层 |
| `mcp/e2e/e2e-run.jsonl` | 真实 run events（NDJSON，UTF-8） |
| `mcp/e2e/e2e-run.events.txt` | 人类可读事件摘要 |

### e2e.6 回滚

- 执行 `pwsh -File mcp\e2e\rollback_e2e.ps1 -Force`：删除隔离 profile `p1e2e` 并停止本地 MCP server；脚本内对 `desktop/web/headless` 做保护性拒绝。
- 验证：回滚后 `Test-Path %USERPROFILE%\.dsh\profiles\desktop` 应为 True 且 desktop 文件哈希不变。
- 源文件（`mcp/`、`dsh/mcp-bundle-example/`、本文件）不受回滚影响。

---

## 11. Shopee Adapter 能力契约（P2.6-004，仅契约 · 不新增工具）

> 状态：**契约说明，Mock 实现，真实 Shopee = NOT VERIFIED**。本节仅登记 Adapter 能力如何
> **映射为未来 MCP 工具契约**，本批**不新增/不暴露任何 MCP 工具**，也不改 `mcp/server/`。

### 11.1 能力 → 工具契约（对齐 ADR-0004 / 能力驱动）

| Capability | 规划工具名（未来） | 入参（契约） | 出参 | 状态 |
|---|---|---|---|---|
| `product.read` | `shopee_product_list` / `shopee_product_get` | `offset,page_size(≤100),item_status[],item_ids[]` | `PageResult[ProductSummary]` / `ProductDetail[]` | Mock；真实 NOT VERIFIED |
| `order.read` | `shopee_order_list` / `shopee_order_get` | `time_range_field,time_from,time_to(≤15天),page_size,cursor` | `PageResult[OrderSummary]` / `OrderDetail[]`（**PII 默认脱敏**） | Mock；真实 NOT VERIFIED |
| `inventory.read` | `shopee_inventory_get` / `shopee_inventory_by_sku` | `item_id,model_id?` / `sku` | `InventoryDTO`（保留原始 id/status） | Mock；真实 NOT VERIFIED |
| `product.write` / `inventory.write` | —（不暴露） | — | — | **DISABLED（fail-closed）** |

### 11.2 不变量（MCP 侧必须遵守）

- 工具**不得**返回 token/secret 明文；Adapter 只持 `AccessTokenRef`，明文不进 MCP 响应（Brief 约束 4）。
- `UNVERIFIED`/`DISABLED` 能力调用一律 **fail-closed**（`CapabilityNotSupportedError`），不静默降级。
- 订单买家 PII 默认脱敏；未脱敏需审批（`CapabilityRequiresApprovalError`），MCP 不提供绕过。
- 跨租户/权限由服务端 `TenantContext` 强制，MCP 不信任客户端租户标识（Brief 约束 7）。
- 所有结果标注 `mock:true`/MOCK；**Mock 通过 ≠ 真实平台成功**。

---

## 12. P2.6-006 只读业务工具（MCP → 内部业务 REST API → Service 层）

> 状态：**已实现并经真实集成验证（Mock 平台客户端 + SQLite）；真实 Shopee / MySQL8 / Redis = NOT VERIFIED**。
> 服务实现：`mcp/server/biz_client.py`（内部 API 客户端）、`mcp/server/biz_tools.py`（6 工具 + 注册）。
> 交付：`docs/P2_6_006_ACCEPTANCE.md`。

### 12.1 架构与边界（强制）

```
DSH Agent
  └─(MCP Streamable HTTP + Authorization: Bearer <device_credential>)─▶ MCP Server (mcp/server)
        ├─(Authorization: Device <device_credential> → 用户 JWT, 缓存)─▶ 后端 POST /api/v1/identity/mcp/token
        └─(HTTP + Authorization: Bearer <user JWT>, X-Request-Id)─▶ 后端只读业务 REST API (/api/v1/stores...)
              └─ CatalogQueryService ─▶ SEC-1 依用户身份解析 org + Store/Org 权限校验 ─▶ ShopeeShopAdapter ─▶ (Mock)ShopeeClient
```

- **经业务 Service / 内部 API 调用**：MCP 工具全部走 `BizApiClient` → 后端 REST（`/api/v1`），
  复用 `CatalogQueryService`/Adapter；**MCP 不直连数据库、不重复实现业务逻辑**（工程约束「Web 与 MCP 共用业务 Service 层」）。
- **用户级身份（P2.7-001）**：工具签名**不含 org / user_id / device_id**。上游身份为**每设备凭证换来的
  短期用户 JWT**（`server.identity`）；org 由后端 SEC-1 依用户 JWT 的 `sub` 实时解析。**Agent 无法传 org 切换租户**。
  不再使用固定 `BIZ_API_TOKEN`（单一 org）。（详见 §14）
- **店铺权限**：仅透传路径 `store_id`，后端强制 store 属当前 org（跨租户 **403**、不存在 **404**），
  平台调用绑定该店 `shop_id`，商品/订单/SKU ID 无法跨店。
- **能力门控与 PII**：能力未授予/未验证/禁用 → **403 `capability_not_supported`**；订单买家 PII **默认脱敏**；
  不返回 token/secret/内部加密字段。
- **只读**：仅 GET；无写工具，无通用 `execute`/SQL/任意 HTTP 绕过（禁止 Phase 3 写能力）。

### 12.2 统一结构化返回信封（JSON 文本内容块）

成功：
```json
{ "ok": true, "tool": "list_products", "request_id": "<uuid>",
  "source": "internal-business-api", "mock": true,
  "data": { "items": [ ... ], "page": { "more": true, "next_offset": 2, "total_count": 2, "mock": true } } }
```
失败（统一错误，机器可读）：
```json
{ "ok": false, "tool": "list_products", "request_id": "<uuid>", "source": "internal-business-api",
  "error": { "code": "not_found", "message": "商品不存在", "http_status": 404 } }
```
- `data` 为后端业务投影（字段见 §5.7）；列表工具 `page.mock=true` 时信封顶层 `mock=true`。
- `request_id` 每次调用生成，作为 `X-Request-Id` 发往后端并回填信封（跨 MCP→REST 追踪）。

### 12.3 工具规范（用途 / 参数 Schema / 边界 / 返回）

> 以下为 `tools/list` 实际生成的 `inputSchema` 要点（由函数签名 + Pydantic 约束派生）。
> **所有工具均无 org 参数**；`store_id` 必填且 `minimum:1`，由服务端校验收属。

| 工具 | 用途 | 必填参数 | 可选参数（边界） | 返回 `data` |
|---|---|---|---|---|
| `list_stores` | 当前租户店铺列表 | — | — | `{items:[Store],total}` |
| `list_products` | 商品列表 | `store_id` | `offset`(≥0,默认0)、`page_size`(1..100,默认20)、`item_status`(逗号分隔,默认NORMAL)、`item_id`(≥1)、`keyword`(≤200,当前页内) | `{items:[ProductSummary],page}` |
| `get_product` | 商品详情 | `store_id`,`product_id`(≥1) | — | `ProductDetail` |
| `list_orders` | 订单列表 | `store_id` | `time_range_field`(create_time/update_time)、`time_from`/`time_to`(Unix 秒,≥0,**窗口 ≤15 天**)、`page_size`(1..100)、`cursor`、`order_status` | `{items:[{order_sn,order_status}],page}` |
| `get_order` | 订单详情 | `store_id`,`order_id`(SN,1..64) | — | `OrderDetail`（`recipient_address.masked=true`） |
| `get_inventory` | 库存详情 | `store_id`,`item_id`(≥1) | `model_id`(≥1) | `InventoryItem`（保留原始 id/status） |

示例 schema（`list_products` 关键片段，实际 `tools/list` 返回）：
```json
{ "type": "object",
  "properties": {
    "store_id": { "type": "integer", "minimum": 1, "description": "Store id. Must belong to the authenticated tenant (server-enforced)." },
    "offset":    { "type": "integer", "minimum": 0, "default": 0 },
    "page_size": { "type": "integer", "minimum": 1, "maximum": 100, "default": 20 },
    "item_status": { "type": ["string","null"], "default": null },
    "item_id": { "type": ["integer","null"], "minimum": 1, "default": null },
    "keyword": { "type": ["string","null"], "maxLength": 200, "default": null }
  },
  "required": ["store_id"] }
```

### 12.4 统一错误映射（MCP 客户端从后端 `{detail,code}` 透传/映射）

| 场景 | `error.code` | `http_status` |
|---|---|---|
| 未配置 `BIZ_API_TOKEN`（fail-closed，不发起匿名请求） | `biz_api_not_configured` | `null` |
| 未认证/凭证失效 | `unauthorized` / `credential_unavailable` | 401 |
| 跨租户/权限不足 | `forbidden` / `permission_denied` / `capability_not_supported` / `capability_requires_approval` | 403 |
| 店铺/商品/订单不存在 | `not_found` | 404 |
| 店铺未授权 | `store_not_authorized` | 409 |
| 参数/时间窗非法 | `validation_error` | 422 |
| 上游限流 | `rate_limited` | 429 |
| 上游超时 | `upstream_timeout` | 504 |
| 上游不可达/异常 | `upstream_unavailable` / `upstream_error` | 502/503 |

> 优先采用后端返回的 `code`；无 code 时按 HTTP 状态映射。错误信息不含堆栈/SQL/密钥/token。

### 12.5 请求追踪 / 超时 / 边界

- **追踪**：每次工具调用生成 `request_id`（UUID hex）→ `X-Request-Id` 请求头 → 回填信封；后端访问日志可据此串联。
- **超时**：`BIZ_API_TIMEOUT`（默认 10s）；超时 → `upstream_timeout`（fail-closed，不伪造成功）。
- **边界**：分页 `page_size` 1..100（schema 强制）；订单时间窗 ≤15 天（后端 422）；`keyword` ≤200；`store_id/item_id/product_id/model_id ≥1`。

### 12.6 安全不变量（MCP 侧）

- **不返回** access_token / secret / 内部加密字段；仅透传后端已脱敏业务投影。
- **不返回明文买家 PII**：订单收件人默认 `masked=true`（占位），无明文参数可开启。
- **无写能力、无绕过**：本节 6 个只读业务工具仅注册 GET；注册表经测试校验不含 write/execute/sql/http 类工具。
  （**P2.8-06 另增**只读同步查询 `list_sync_tasks`/`get_sync_task` 与受控只读同步触发 `trigger_sync`，见 **§16**；
  `trigger_sync` 仅「平台只读拉取→本地镜像」，平台侧不写、无通用写/任意 HTTP。）
- **租户隔离在服务端**：MCP 不信任客户端租户标识，org 由服务端凭证解析。

### 12.7 DSH 侧接入（配置 + 健康检查 + 工具调用验证 + 认证失败处理 + 演示）

> 复用 `dsh/mcp-bundle-example/`（配置型 bundle，插入 `@deepseek-ai/dsh-mcp-client`）。
> DSH 只连 MCP Server（`MCP_TOKEN`）；`BIZ_API_*` 是 **MCP Server 自身**访问后端所用的服务端配置。
> 以下演示依赖后端 Mock 平台客户端与种子数据：**MOCK / NOT VERIFIED（真实 Shopee）**。
>
> ⚠️ **P2.7-001 起本节 (a)(d) 的 `MCP_TOKEN`/`BIZ_API_TOKEN` 说明已过时**：正式路径为**设备凭证→用户 JWT**，
> 见 **§14**（配对/`CROSSBORDER_DEVICE_CREDENTIAL`/健康检查）与 **§15**（端到端集成/多组织/无权限）。

**(a) 启动 MCP Server（终端 A）**
```powershell
$env:MCP_TOKEN='<mcp-bearer-token>'
$env:BIZ_API_BASE_URL='http://127.0.0.1:8001'   # 后端只读业务 REST API
$env:BIZ_API_TOKEN='<backend-jwt>'              # 服务端凭证；org 由后端解析
powershell -File E:\Project\crossborder-ai\mcp\run_server.ps1
```

**(b) 健康检查**
```powershell
curl http://127.0.0.1:8000/health
# 期望 200：{"status":"ok","auth":"exempt"}
```

**(c) 安装 bundle 并做工具调用验证**
1. Plugins → Add plugin → 选择 `E:\Project\crossborder-ai\dsh\mcp-bundle-example`
   （或 `plugin_manager` → `install_bundle` → `target = ...\dsh\mcp-bundle-example`）；
2. 新会话应出现 `mcp__demo__*` 工具（当前共 **21 个**：system_ping + 6 只读业务 + 4 业务统计 `get_store_overview`/`get_product_statistics`/`get_order_statistics`/`list_low_stock_items` + 3 同步 `list_sync_tasks`/`get_sync_task`/`trigger_sync` + **7 AI 工具 `analyze_store_performance`/`analyze_product_performance`/`analyze_order_performance`/`analyze_inventory_risk`/`get_operation_suggestions`/`generate_operation_report`/`list_operation_reports`**；见 §16/§17/§18）；
3. 调用 `mcp__demo__system_ping` → `status=ok`、`version=0.2.0`；调用失败见 (d)。

**(d) 认证失败处理**

| 现象 | 原因 | 处置 |
|---|---|---|
| `/mcp` 返回 401（`code=-32001`） | 缺/错 `MCP_TOKEN` | 统一 Server 与 DSH 环境的 `MCP_TOKEN` |
| `/mcp` 返回 503 | Server 端未设置 `MCP_TOKEN` | 启动前设置 `MCP_TOKEN`（fail-closed） |
| 业务工具 `{ok:false,error.code:"biz_api_not_configured"}` | Server 未配置 `BIZ_API_TOKEN` | 启动 MCP Server 时配置后端凭证 |
| `{ok:false,error.code:"upstream_unavailable"/"upstream_timeout"}` | 后端不可达/超时 | 检查 `BIZ_API_BASE_URL`、`BIZ_API_TIMEOUT` |
| bundle 激活失败（`failOnStartupError:true`） | 首连/工具同步失败 | 修正 url/token 后重启会话（预期保护） |

**(e) 商品 / 订单 / 库存 实际演示（MOCK）**
```
mcp__demo__list_stores                                  -> 取一个 store_id（如 101）
mcp__demo__list_products  { "store_id": 101 }           -> 商品 items[].item_id（如 1,2）
mcp__demo__get_product    { "store_id": 101, "product_id": 1 }
mcp__demo__list_orders    { "store_id": 101 }           -> 订单 SN1/SN2
mcp__demo__get_order      { "store_id": 101, "order_id": "SN1" }   -> recipient_address.masked=true
mcp__demo__get_inventory  { "store_id": 101, "item_id": 1 }
```
预期：均返回 `{ok:true,...,data}`；订单买家 PII 为 `***MASKED***`（无明文）。**以上为 Mock 数据，真实 Shopee = NOT VERIFIED。**

### 12.8 本地验证与真实集成结果（真实运行，非伪造）

| 验证 | 命令 | 结果 |
|---|---|---|
| 协议 + 工具发现（system_ping） | `mcp\verify.ps1` → tests/verify_mcp.py | **9/9 PASS**（tools/list = 7 工具） |
| DSH 同款 SDK 客户端 | verify.ps1 [B]（`@modelcontextprotocol/client`） | **4/4 PASS**（发现 7 工具、调用 system_ping） |
| 只读业务工具契约（Fake 内部 API + Fake 身份端点） | `tests/verify_biz_tools.py` | **23/23 PASS**（含 403/404/500/超时/追踪/无 org/redaction/凭证不泄露/fail-closed/无写工具） |
| **业务统计工具契约（Fake 内部 API + Fake 身份端点，P2.9-08）** | `tests/verify_stats_tools.py` | **26/26 PASS**（总览/商品/订单/低库存 + 来源·最后同步 + 币种隔离 + 分页 + 多组织/无权限/跨租户拒绝 + 无 org/无 secret + 受控只读同步不等待） |
| MCP→真实后端 REST→Service→Mock Adapter（设备凭证身份） | `mcp\verify_biz_live.ps1` | **16/16 PASS**（列表/详情/PII 脱敏/404/跨租户 403/无 secret 泄露/追踪） |
| 身份解析器（缓存/刷新/fail-closed） | `tests/verify_identity_resolver.py` | **10/10 PASS**（缓存命中/提前刷新/无效/撤销/缺凭证/不可达） |
| **P2.7 多租户隔离（真实后端 + 真实 MCP，多设备）** | `mcp\verify_identity_live.ps1` | **19/19 PASS**（A/B 各见各 org、org 参数无效、跨租户 403、org_required、撤销/无效拒绝、无泄露） |
| **TASK-06 用户级身份端到端（多组织/无权限正确拒绝）** | `mcp\verify_integration.ps1` | **40/40 PASS**（A/B/C 各见各 org、禁用成员→403、空 scope→403 capability_not_supported、org_required、6 工具、PII 脱敏、mock 区分、无泄露；P2.9-08 新增 4 统计工具真实后端 + 跨租户统计 403） |

> `verify_biz_live.py` / `verify_identity_live.py` 起真实后端（backend venv，种子 SQLite + MockShopeeClient +
> 身份端点）与真实 MCP Server（mcp venv），用 MCP Python SDK 通过 Streamable HTTP 驱动。
> **真实 Shopee / MySQL8 / Redis = NOT VERIFIED。**

---

## 13. 未验证 / NOT VERIFIED（P2.6-006 / P2.7-001）

- **真实 Shopee Open Platform**（真实商品/订单/库存读取、真实限流/重试）：Mock，**NOT VERIFIED**。
- **真实 MySQL8 / Redis / Celery**：本机未起；集成验证用 SQLite + Mock，**NOT VERIFIED**。
- **多身份透传（P2.7-001）**：**已实现**——每设备凭证 → 短期用户 JWT，工具无 org/user_id；已用真实后端 + 真实 MCP 验证（§14 / `verify_identity_live.ps1` 19/19）。真实 Redis 限流/多副本会话存储仍 **NOT VERIFIED**。
- **共享 desktop GUI profile 内的端到端**：未写入（隔离 profile `p1e2e` 已达成，见 §e2e）；**共享会话未验证**。
- **DSH 桌面 GUI 图形化设备配对面板**：**NOT VERIFIED**（headless 配对脚本 `dsh/pair-device.ps1` + 配置路径已就绪；Web 端配对码生成属 TASK-05）。

---

## 14. P2.7-001 MCP 用户级身份（设备凭证 → 用户 JWT）

> 状态：**已实现并经真实后端 + 真实 MCP 集成验证（多用户多组织隔离 / 撤销 / 失效拒绝）；真实 Shopee / MySQL8 / Redis = NOT VERIFIED**。
> 契约来源：`docs/P2.7_IDENTITY.md` §7 / §9（E3 `/identity/mcp/token`）、ADR-0005/0006。服务实现：`mcp/server/identity.py`、`mcp/server/auth.py`、`mcp/server/biz_tools.py`。

### 14.1 身份链路（服务端）

```
tools/call 请求头 Authorization: Bearer <device_credential>
  → server.identity.IdentityTokenProvider.resolve(credential)
      → POST {BIZ_API_BASE_URL}/api/v1/identity/mcp/token  (Authorization: Device <credential>)
      → {access_token(用户JWT), expires_in, active_org, orgs, device_ref}
      → 进程内缓存（key=sha256(credential)，剩余 <20% 刷新；失败 fail-closed）
  → BizApiClient(token=<用户JWT>) → GET /api/v1/...        (Authorization: Bearer <用户JWT>)
      → 后端 SEC-1 依 JWT.sub 实时解析权威 org/role（+ 校验 dev 设备状态；撤销即时生效）
```

- **工具无 org/user_id 参数**（schema 已断言）；Agent 传入的 org 参数**无效**（被忽略或被 schema 拒绝）。
- **多组织无活动组织**：E3 返回 `active_org=null` 且 `orgs>1` → 工具返回 `{ok:false, error.code:"org_required"}`（不随便选，I6）；用户须在 DSH/Web 显式切换组织（E5，非工具参数）。
- **fail-closed**：无凭证 -> `unauthorized`；无效 -> `invalid_device_credential`；撤销 -> `device_revoked`；过期 -> `device_expired`；锁定 -> `device_locked`；身份服务不可达 -> `identity_unavailable`/`identity_timeout`。**绝不匿名 / 回退固定 org**。
- **最小暴露**：`server.biz_tools._redact` 在返回 Agent 前递归剔除 `organization_id`/`user_id`/`device_id` 等内部标识；`system_ping` runtime detail 仅含机制标签（`auth=device-credential->user-jwt`），不含任何凭证/JWT。

### 14.2 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `BIZ_API_BASE_URL` | `http://127.0.0.1:8001` | 后端基址（身份 `/api/v1/identity/mcp/token` + 业务 `/api/v1`） |
| `BIZ_IDENTITY_TIMEOUT` | 回退 `BIZ_API_TIMEOUT`（10s） | 身份换 token 超时 |
| `BIZ_API_TIMEOUT` | `10` | 业务调用超时 |
| `MCP_TOKEN` | （空） | **可选**本地协议测试 token；仅过入口，无法读取业务数据 |
| `CROSSBORDER_DEVICE_CREDENTIAL` | （无） | DSH 侧设备凭证（bundle 用 `!!js` 引用，不入库） |

### 14.3 DSH 侧配对与健康检查

- 配对（E2）：`dsh/pair-device.ps1 -PairingCode <码> -BackendUrl http://127.0.0.1:8001`
  → 保存设备凭证到 `%USERPROFILE%\.crossborder\device-credential`，打印 `active_org`/`orgs`。
- 配置：`dsh/mcp-bundle-example/cordis.patch.yml` 的 `headers.Authorization = Bearer ${CROSSBORDER_DEVICE_CREDENTIAL}`。
- 健康检查：`dsh/health-check.ps1`（MCP `/health` + 后端 `/health/live` + 设备凭证 `/identity/me`）。
- “配对 UI”：配对码**生成**在 Web 工作台（TASK-05）；DSH 侧**输入/绑定**由 `pair-device.ps1`（headless）完成，等价 GUI 面板；**DSH 桌面 GUI 图形化配对面板 NOT VERIFIED**。

### 14.4 自动化测试（真实运行）

| 测试 | 命令 | 结果 |
|---|---|---|
| 身份解析器（缓存/刷新/fail-closed） | `tests/verify_identity_resolver.py` | **10/10 PASS** |
| 业务工具契约（Fake 身份端点 + Fake 业务 API；redaction/fail-closed/无 org） | `tests/verify_biz_tools.py` | **23/23 PASS** |
| 真实 P2.6-006 集成（设备凭证） | `mcp\verify_biz_live.ps1` | **16/16 PASS** |
| **真实 P2.7 多租户隔离（多设备）** | `mcp\verify_identity_live.ps1` | **19/19 PASS** |
| **TASK-06 端到端集成（多组织/无权限/成员实时校验）** | `mcp\verify_integration.ps1` | **40/40 PASS** |
| 协议 + system_ping + DSH 同款 SDK | `mcp\verify.ps1` | **9/9 + 4/4 PASS** |

> `verify_identity_live.py` 用两个用户（不同 org）各自设备凭证连接：A 只见 org A 店铺(101)、B 只见 org B 店铺(201)；
> 传 `org/organization_id` 参数不改身份；cred-A 访问 org B 的 store → **403**；多组织无活动组织 → **org_required**；
> 撤销设备 → **device_revoked**；无效凭证 → 拒绝；无 Authorization → **401**；输出无 `organization_id`/无设备凭证/JWT。
> **真实 Shopee / MySQL8 / Redis = NOT VERIFIED**（SQLite + Mock 平台客户端）。

---

## 15. TASK-06 用户级身份端到端集成（MCP ↔ DSH ↔ Backend）

> 状态：**已在真实后端（含 SEC-1 成员实时校验 + L1 能力门控）+ 真实 MCP Server 上端到端验证**（`mcp/verify_integration.ps1` → `tests/verify_identity_integration.py`，**40/40 PASS**，含 P2.9-08 统计工具）。
> 真实 Shopee / MySQL8 / Redis = NOT VERIFIED（SQLite + Mock 平台客户端，非伪造）。

### 15.1 端到端身份链路（Agent 不可控身份/租户）

```
DSH Agent (LLM)
  └─ tools/call  {store_id ...}                 # 无 org / user_id / device_id 入参
       │  (MCP Streamable HTTP, Authorization: Bearer <device_credential>)
       ▼
MCP Server (mcp/server)
  ├─ identity.resolve: Authorization: Device <credential> → Backend POST /api/v1/identity/mcp/token
  │        → 短期用户 JWT (sub=user, dev=device; org=提示，非权威)
  └─ biz_client: GET /api/v1/stores/{id}/...  Authorization: Bearer <user JWT>  (X-Request-Id)
       ▼
Backend (FastAPI)
  ├─ SEC-1 resolve_tenant_context(user.sub → organization_members 实时校验)  # 禁用/非成员/跨租户 → 403
  ├─ resolve_biz_access: store∈org → account → credential(scope 快照) → L1 能力=四集合求交(fail-closed)
  └─ CatalogQueryService → Adapter(Mock) → 业务投影（PII 默认脱敏，无 secret/内部主键）
```

- **Agent 不传 org/user_id**：工具 schema 无这些参数；传入也被忽略/拒绝，改变不了身份/租户。
- **MCP 从认证上下文解析**：用户身份来自设备凭证（服务端换 JWT），非 Agent 输入。
- **Backend 再校验 Membership**：即使 MCP 签发了 token，后端每请求 SEC-1 以 DB 实时成员关系为准（禁用成员/退组/降级/跨租户即时 403）；带 `dev` 的 token 还逐请求校验设备状态（撤销即时拒绝）。

### 15.2 验收场景（真实运行结果，40/40）

| # | 场景 | 预期/结果 |
|---|---|---|
| 0 | 未认证（无 Authorization） | `/mcp` **401**（fail-closed） |
| A | Agent 传 org/organization_id 额外参数 | 身份/租户**不变**（仍 org A），输出无 `organization_id` |
| D | 6 只读工具按用户 org 工作 | A(orgA) 只见 store101、B(orgB) 只见 store201、C(orgC) 只见 store301；list_products/get_product/list_orders/get_order/get_inventory 均 ok |
| C | **无权限：禁用成员** 设备的 list_stores | 后端 SEC-1 拒绝 → **403 forbidden**（"无有效组织成员关系"） |
| H | **无权限：跨租户 store**（cred-A 访问 org B 的 201） | **403 forbidden** |
| H | **无权限：空 scope 店铺**（org C store 301 无 scope） | **403 capability_not_supported**（L1 fail-closed：`scope_not_granted:product`） |
| G | **多组织且无活动组织** | **org_required (409)**（不随便选，I6；须显式切换 E5，非工具参数） |
| — | 撤销设备 / 无效凭证 | **device_revoked(401)** / **invalid_device_credential(401)** |
| E | 工具输出 Secret/PII/内部主键 | 订单 PII 默认 `masked=true`；无 access_token/secret/设备凭证/JWT/`organization_id`/`user_id`/`device_id` |
| F | Mock/真实区分 | 信封 `mock=true` + `source=internal-business-api`（Mock 平台客户端；真实平台 NOT VERIFIED） |

### 15.3 复现命令

```powershell
# 需 mcp/.venv 与 backend/.venv 均已安装
pwsh -File mcp\verify_integration.ps1            # TASK-06 端到端（23/23）
pwsh -File mcp\verify_identity_live.ps1          # P2.7 多租户隔离（19/19）
pwsh -File mcp\verify_biz_live.ps1               # P2.6-006 设备凭证业务集成（16/16）
```

> 说明：本集成测试在**真实后端**上验证了 SEC-1 成员实时校验（禁用成员 403）、跨租户 403、L1 能力门控
> （空 scope → 403 capability_not_supported）、多组织 org_required 与 6 工具按 org 工作；所有拒绝均为
> **结构化 fail-closed**，无数据泄露。**真实 Shopee / MySQL8 InnoDB 并发 / Redis / 真实 TLS / DSH 桌面 GUI = NOT VERIFIED**。

---

## 16. P2.8-06 只读同步工具（同步查询 + 受控只读触发）

> 状态：**已实现并经真实后端（真实 Catalog 同步引擎，SQLite + MockShopeeClient）+ 真实 MCP 集成验证**；
> `verify_sync_tools.py` **20/20**、`verify_identity_integration.py` **40/40**（含同步段）。真实 Shopee / MySQL8 / Redis = NOT VERIFIED。
> 完整说明见 **`docs/P2.8_DSH_INTEGRATION.md`**。服务实现：`mcp/server/biz_client.py`、`mcp/server/biz_tools.py`。

### 16.1 工具

| 工具 | 用途 | 必填参数 | 可选参数（边界） | 返回 `data` |
|---|---|---|---|---|
| `list_sync_tasks` | 当前用户组织的同步任务列表（只读，GET `/api/v1/sync/jobs`） | — | `store_id`(≥1)、`limit`(1..200，默认50) | `{items:[SyncTask]}` |
| `get_sync_task` | 单个同步任务详情（只读，GET `/api/v1/sync/jobs/{id}`） | `job_id`(≥1) | — | `SyncTask` |
| `trigger_sync` | 受控**只读**同步触发（POST `/api/v1/sync/jobs` `{store_id,resources:[resource],job_type,run_immediately:wait}`） | `store_id`(≥1)、`resource`(`products`\|`orders`\|`inventory`) | `job_type`(`incremental`\|`full`)、`wait`(默认 `false` 不等待) | `{items:[SyncTask]}` |

- **仅只读同步**：`trigger_sync.resource` 为枚举 products/orders/inventory（无写/新增类资源）；平台侧**永不写入**，只从平台拉取 → 写本地镜像。
- **受控**：无自由 `scope`/`body`/`query`/`url` 参数，Agent 不能构造任意请求；后端再校验 store 属当前 org、角色 owner/admin/operator、能力门控。
- **不等待 / 返回 task_id（P2.9-08）**：`trigger_sync` 默认 `wait=false` → 仅创建任务（`run_immediately=false`）并**立即返回任务句柄**（`id`/`job_ref`），由调度器/Worker 异步执行；`wait=true` 兼容 P2.8 同步执行（返回最终结果）。后端对同店同资源在途任务**去重**（响应 `deduplicated`），避免重复/频繁触发堆积；**不能**按任意 `task_id` 触发（仅创建受控只读新任务）。
- **任务投影脱敏**：数据字段 `id/job_id,store_id,platform,resource,job_type,sync_type,status,attempts,scope,started_at,finished_at,stats,error`；MCP 边界剔除 `organization_id`/`requested_by_user_id`/`idempotency_key`。
- **状态**：`pending`→`running`→`success`/`partial_success`/`failed`，可 `cancelled`（终态）。

### 16.2 安全与隔离（验收相关）

- **无 org/user_id 参数**：三工具 schema 断言无 org/user_id/device_id。
- **同步查询按用户 org**：`list_sync_tasks` / `get_sync_task` 由后端按用户 JWT 解析的 org 过滤；A/B 各见各 org，互不可见。
- **跨租户正确拒绝**：`trigger_sync` 跨租户 store → **403 forbidden**；`get_sync_task` 他人任务 → **404 not_found**；**多组织无活动组织** → **org_required(409)**；**禁用成员** → **403**；**空 scope 店铺**触发 → 任务 **FAILED**（能力门控 fail-closed，非 SUCCESS）。

### 16.3 自动化测试（真实运行）

| 测试 | 命令 | 结果 |
|---|---|---|
| 同步工具契约（Fake 内部 API + Fake 身份端点） | `mcp\.venv\Scripts\python.exe tests\verify_sync_tools.py` | **20/20 PASS** |
| **TASK-06 用户级身份 + 同步 + 统计端到端** | `mcp\verify_integration.ps1` | **40/40 PASS** |

> 实测节选：`trigger_sync(products, store 101) -> status=success created=3`；`list_sync_tasks A -> ids=[1]/store101`、
> `B -> ids=[2]/store201`；`跨租户 trigger -> 403`、`跨租户 get -> 404`；`禁用成员 -> 403`；`org_required(409)`。
> **真实 Shopee / MySQL8 / Redis = NOT VERIFIED。**

---

## 17. P2.9-08 业务统计工具（总览/商品/订单/低库存）+ 受控只读同步

> 状态：**已实现并经契约测试（Fake）+ 真实后端（SQLite + MockShopeeClient）+ 真实 MCP 集成验证**；
> `verify_stats_tools.py` **26/26**、`verify_integration.py` **40/40**（含统计段）。
> **真实 Shopee / MySQL8 / Redis = NOT VERIFIED**（无凭证 / 未联网 / 无 Redis / 无 Worker）。
> 服务实现：`mcp/server/biz_client.py`（`stats_*` 方法）、`mcp/server/biz_tools.py`（4 个工具 + `_ensure_store_owned` / `_decorate_stats`）。
> **复用**：只读聚合完全复用后端 `/api/v1/stats/*`（`BusinessStatsService`，Web 与 MCP 共用 Service 层，MCP 不直连 DB、不复制统计口径）。

### 17.1 工具

| 工具 | 用途 | 后端（只读） | 必填参数 | 可选参数（边界） | 返回 `data` |
|---|---|---|---|---|---|
| `get_store_overview` | 店铺/组织总览聚合（商品/SKU/订单/低库存/同步） | `GET /api/v1/stats/overview` | — | `store_id`(≥1；省略=本 org 全店) | `{data_source,last_sync_at,as_of,store_id?,products,skus,orders,inventory,sync}` |
| `get_product_statistics` | 商品统计（总数/在架/软删/按状态） | `GET /api/v1/stats/products` | — | `store_id`(≥1) | `{data_source,last_sync_at,total,active,soft_deleted,by_status,store_id?}` |
| `get_order_statistics` | 订单统计（总数/状态分布/金额**按币种隔离**） | `GET /api/v1/stats/orders` | — | `store_id`(≥1) | `{data_source,last_sync_at,total,status_distribution,amount_by_currency,currency_isolation:true,store_id?}` |
| `list_low_stock_items` | 低库存商品列表（分页；阈值店铺默认+SKU 覆盖） | `GET /api/v1/stats/inventory/low-stock` | — | `store_id`(≥1)、`offset`(≥0)、`page_size`(1..100，默认20) | `{items,page{offset,page_size,total,returned,sample_size,truncated,sample_cap},counts,data_source,last_sync_at,store_id?}` |

### 17.2 关键口径

- **返回数据来源 + 最后同步**：每个统计结果都带
  - `data_source = "local-mirror"`（+ `data_source_note`：本地镜像，由 **Shopee 只读同步**写入，**非平台实时**）；
  - `last_sync_at`：该 org/店铺最近一次**成功**同步完成时间（来自 `/api/v1/stats/sync` 的 `last_success_at`，可为 `null`）；
  - `as_of`：本次统计生成时间（UTC）。
- **币种分开（关键）**：`get_order_statistics.amount_by_currency` 为 `[{currency, order_count, total_amount}]`，**绝不跨币种求和**（后端 `GROUP BY currency`）；工具显式置 `currency_isolation=true`，且**不**输出跨币种合并的 `total_amount`。
- **分页 / 上限**：`list_low_stock_items` 分页（`offset`/`page_size`，`page_size` ≤100）；`total`（`low_stock_count`）为权威计数，后端每次查询最多返回 `sample_cap=20` 条样例，`truncated=true` 表示还有更多（可继续分页浏览样例）。复用工具的订单时间窗仍 **≤15 天**（`list_orders` 后端 422 强制）。
- **未设阈值 / 缺失不误判**：低库存沿用 `services/low_stock.py` 口径（店铺默认 `""` + SKU 覆盖；`available<=threshold` 判低；未设阈值→不判低；`available` 缺失≠0→不判低），MCP 原样透传后端口径，不重复实现。
- **默认脱敏 / 不泄 Secret**：统计仅业务聚合，无买家明文 PII / token / secret / 加密字段；MCP 边界 `_redact` 递归剔除 `organization_id`/`user_id`/`device_id` 等内部标识。

### 17.3 安全与隔离（验收相关）

- **无 org 参数**：4 个统计工具 schema 断言不含 `org/organization_id/org_id/user_id/device_id`；org 由后端依用户 JWT 的 `sub` 实时解析（SEC-1），Agent 传入的 org 一律无效。
- **多组织无活动组织** → `org_required(409)`（不随便选 org，须在 DSH/Web 显式切换）。
- **无权限（禁用成员 / 非成员）** → `403 forbidden`（后端 SEC-1 实时成员校验，不发起统计查询）。
- **跨租户 store 正确拒绝**：给定 `store_id` 时，MCP 边界先经后端只读 `GET /api/v1/stores`（按用户 org 过滤）做**店铺归属预校验**，非本 org / 不存在 → `403 forbidden`，**不发起任何统计查询、不泄露跨租户聚合**；后端统计本身亦按 `organization_id` 过滤（双重保障）。
- **不暴露任意 SQL/HTTP**：工具为固定路径只读 GET，无 `sql/http/url/body/query/scope` 参数；注册表经断言无 write/execute/sql/shell/http 类工具。
- **受控只读同步**：复用 §16 `trigger_sync`（仅 products/orders/inventory；平台只读；默认不等待、返回 task_id；去重；不能触发任意 task）。

### 17.4 自动化测试（真实运行）

| 测试 | 命令（工作目录 `mcp/`） | 结果 |
|---|---|---|
| 统计工具契约（Fake 内部 API + Fake 身份端点） | `mcp\.venv\Scripts\python.exe tests\verify_stats_tools.py` | **26/26 PASS** |
| 业务工具契约（回归，含 6 只读业务） | `mcp\.venv\Scripts\python.exe tests\verify_biz_tools.py` | **23/23 PASS** |
| 同步工具契约（回归，含 trigger 默认不等待 + wait=true） | `mcp\.venv\Scripts\python.exe tests\verify_sync_tools.py` | **20/20 PASS** |
| 身份解析器（回归） | `mcp\.venv\Scripts\python.exe tests\verify_identity_resolver.py` | **10/10 PASS** |
| **真实后端 + 真实 MCP 端到端（含统计/跨租户）** | `mcp\verify_integration.ps1`（→ `tests/verify_identity_integration.py`） | **40/40 PASS** |

> 实测节选（真实后端，Mock 平台 + SQLite）：触发 products 只读同步后 `get_product_statistics(store 101).total=3`、
> `get_store_overview(store 101).products.total=3 / data_source=local-mirror / last_sync_at=…`；
> A 访问 B 的 store 201 统计 → **403 forbidden**，B 访问 A 的 store 101 → **403 forbidden**（双向 org 隔离）；
> `get_order_statistics` 返回 `currency_isolation=true` 且 `amount_by_currency` 为按币种列表（不跨币种求和）。
> **真实 Shopee / MySQL8 / Redis = NOT VERIFIED。**

---

## 18. P2.10-09 MCP / DSH AI 工具（分析 / 运营建议 / 报告）

> 状态：**已实现并经契约测试（Fake）+ 真实后端（真实路由/Service + SQLite + MockShopeeClient）+ 真实 MCP 集成验证**；
> `verify_ai_tools.py` **25/25**、`verify_ai_live.py` **18/18**；后端全量 **502 passed / 3 skipped** 无回归。
> **真实 Shopee / MySQL8 / Redis / Celery / 真实 LLM = NOT VERIFIED**（Mock 平台 + 本地镜像 + MockProvider）。
> 服务实现：`mcp/server/ai_tools.py`（7 工具 + 注册）、`mcp/server/biz_client.py`（`analytics*` / `operation-*` 薄客户端）。
> 完整说明见 **`docs/P2.10_MCP_DSH.md`**；DSH 接入 bundle：`dsh/mcp-ai-bundle/`。

### 18.1 工具

| 工具 | 用途 | 后端（只读） | 必填 | 可选（边界） |
|---|---|---|---|---|
| `analyze_store_performance` | 店铺/组织经营表现快照（商品/SKU/订单/库存/同步聚合） | `GET /api/v1/analytics/store` | — | `store_id`(≥1) |
| `analyze_product_performance` | 商品表现 AI 分析（metrics + findings + ai_insight） | `GET /api/v1/analytics/product` | — | `store_id`(≥1) |
| `analyze_order_performance` | 订单表现 AI 分析（金额**按币种隔离**） | `GET /api/v1/analytics/order` | — | `store_id`(≥1) |
| `analyze_inventory_risk` | 库存风险 AI 分析（低库存阈值） | `GET /api/v1/analytics/inventory` | — | `store_id`(≥1) |
| `get_operation_suggestions` | 运营建议/待办列表（只读） | `GET /api/v1/operation-suggestions` | — | `store_id`(≥1)、`status`、`priority`、`limit`(1..200) |
| `generate_operation_report` | 生成日报/周报（**仅写报告记录**，不改业务数据） | `POST /api/v1/operation-reports/generate` | `report_type`(daily/weekly) | `store_id`(≥1)、`force` |
| `list_operation_reports` | 日报/周报历史（只读） | `GET /api/v1/operation-reports` | — | `store_id`(≥1)、`report_type`、`limit`(1..200) |

### 18.2 关键口径

- **数据计算由后端**：所有指标（含金额、低库存计数）由后端 `stats/analytics` API 计算；MCP 只透传，不重算、不直连 DB。
- **LLM 只解释/建议**：`ai_insight` 由后端分析层对指标生成（与 `metrics` 结构隔离），叙述中无法对账的数字标 `verified=false`。
- **返回 data_source / 统计时间 / is_mock**：每个结果带 `data_source`（`stats_api`/`operation_*`）、`as_of`（统计生成时间）、
  `data_as_of`（数据截止/最近成功同步）、`is_mock`（是否 Mock/离线 AI；真实平台/模型 = NOT VERIFIED）。
- **金额币种隔离**：`analyze_order_performance.metrics["order.amount_by_currency"]` 为按币种列表，**绝不跨币种求和**。

### 18.3 安全与隔离（验收相关）

- **无 org 参数**：7 个工具 schema 断言不含 `org/organization_id/org_id/user_id/device_id`；org 由后端 SEC-1 依用户 JWT 解析。
- **多组织无活动组织** → `org_required(409)`；**禁用成员** → `forbidden(403)`；**跨租户 store** → `forbidden(403)`（先按 org 校验店铺归属，不发起跨租户分析）。
- **只读**：分析/查询仅 GET；`generate_operation_report` 仅创建「报告记录」，无业务数据写、无 execute/SQL/任意 HTTP 绕过。
- **不泄 secret/PII**：设备凭证/用户 JWT/密钥不返回；输出剔除内部标识；订单分析无买家明文 PII。

### 18.4 自动化测试（真实运行）

| 测试 | 命令（工作目录 `mcp/`） | 结果 |
|---|---|---|
| AI 工具契约（Fake 身份 + Fake 分析/运营后端） | `mcp\.venv\Scripts\python.exe tests\verify_ai_tools.py` | **25/25 PASS** |
| **AI 工具真实集成（真实后端 + 真实 MCP）** | `mcp\.venv\Scripts\python.exe tests\verify_ai_live.py` | **18/18 PASS** |
| 回归：只读业务 / 统计 / 同步 / 身份解析 | `tests\verify_biz_tools.py` / `verify_stats_tools.py` / `verify_sync_tools.py` / `verify_identity_resolver.py` | **23/23 · 26/26 · 20/20 · 10/10 PASS** |

> 真实集成节选：`trigger_sync(store 101, products, wait=true) -> success`；`analyze_product_performance -> analysis_type=product, is_mock=true, product.total=3`；
> `analyze_order_performance -> amount_by_currency=[TWD]`（不跨币种）；`generate_operation_report(daily) -> status=ready, data_source=stats_api`；
> 跨租户 store 201 → **403 forbidden**；多组织设备 → **org_required(409)**；禁用成员 → **403**；无 secret 泄露。**真实 Shopee / MySQL8 / Redis / 真实 LLM = NOT VERIFIED。**

### 18.5 DSH 自然语言分析接入

配置型 bundle `dsh/mcp-ai-bundle/`（`serverName=ai` → 工具名 `mcp__ai__<tool>`；设备凭证经
`CROSSBORDER_DEVICE_CREDENTIAL` 运行期注入，不入库）。DSH Agent 据自然语言选择上述只读工具，读取后端权威数据后
用自然语言解释/建议；指标不编造、每个结果可追溯到 `data_source/as_of/is_mock`。详见 `docs/P2.10_MCP_DSH.md` §四。



