# MCP 工具文档（CrossBorder AI · 阶段 0 / T002）

> 对应任务：T002 Remote MCP 技术验证（`system_ping`）
> 服务实现：`mcp/server/`（Python 3.11 + 官方 MCP Python SDK `mcp==2.3.0`）
> 目标 DSH：`@deepseek-ai/dsh` 0.2.2-rc.5，`@deepseek-ai/dsh-mcp-client` 0.2.2-rc.5（`transport: streamable-http`）
> 状态：**本地已真实运行并验证（8/8 检查通过）；DSH 侧接入未在本环境执行**（见 §7，禁止视为已联调）。

---

## 1. 服务概述

| 项 | 值 |
|---|---|
| 服务名 `serverInfo.name` | `crossborder-ai-mcp` |
| 版本 `serverInfo.version` | `0.1.0` |
| 传输 | MCP Streamable HTTP（`POST/GET/DELETE /mcp`，`json_response=true`） |
| 默认监听 | `http://127.0.0.1:8000/mcp`（可用 `MCP_HOST`/`MCP_PORT` 覆盖） |
| 健康检查 | `GET /health`（免认证，仅存活探测，不暴露工具） |
| 认证 | Bearer 静态 Token（`MCP_TOKEN` 环境变量），最小服务端校验位 |
| 协议版本（本地协商） | `2025-11-25`（由 MCP Python SDK 2.3.0 协商得出，见 §8 限制） |

---

## 2. 工具清单

| 工具名 | 说明 |
|---|---|
| `system_ping` | 返回 Remote MCP 服务状态与版本，用于连通性/工具发现/调用验证 |

（当前仅此一个测试工具；后续业务工具在同文件追加表格与章节。）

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

## 3. 认证（最小 Token 方案）

- 方案：**Bearer 静态 Token**，服务端从环境变量 `MCP_TOKEN` 读取期望值；请求头必须为 `Authorization: Bearer <MCP_TOKEN>`。
- 校验：常量时间比较；`/mcp` 及其子路径受保护；`GET /health` 免认证；`MCP_TOKEN` 未配置时 `/mcp` **fail-closed**（503），不提供服务。
- 未授权返回：HTTP `401` + JSON-RPC 形状错误体：

```json
{"jsonrpc":"2.0","id":null,"error":{"code":-32001,"message":"unauthorized: missing or invalid bearer token"}}
```

- 说明（边界）：这是**最小校验位**，不接入密钥管理/OAuth 资源服务器/令牌轮换；生产阶段应替换为正式鉴权（OAuth2 / 短期 JWT / 网关层校验），并启用 TLS。Token 不写入仓库，依据环境注入（见 `mcp/run_server.ps1`、`mcp/verify.ps1`）。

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
