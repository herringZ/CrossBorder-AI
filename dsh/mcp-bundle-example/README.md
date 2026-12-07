# @local/dsh-demo-mcp — 配置型 MCP 客户端 bundle 模板（P2.6-006）

配置型 bundle，仅 `cordis.patch.yml`，无 Host/Client 入口文件。插入已安装的
`@deepseek-ai/dsh-mcp-client` 一行，连接 CrossBorder AI Remote MCP Server。

- 目标 DSH：`@deepseek-ai/dsh` 0.2.2-rc.5（`@deepseek-ai/dsh-mcp-client`，`transport: streamable-http`）
- 工具命名：`mcp__<serverName>__<tool>`，本示例 `serverName: demo` → `mcp__demo__<tool>`
- 暴露工具（P2.6-006）：
  - `system_ping`（健康/连通性）
  - 只读业务工具：`list_stores`、`list_products`、`get_product`、`list_orders`、`get_order`、`get_inventory`
  - 即 `mcp__demo__list_stores` / `mcp__demo__list_products` / `mcp__demo__get_product` /
    `mcp__demo__list_orders` / `mcp__demo__get_order` / `mcp__demo__get_inventory`

## 前置：启动 MCP Server

MCP Server 需以业务内部 API 凭证启动（org 由服务端解析，不来自 Agent）：

```powershell
# 终端 A：启动 MCP Server（默认 127.0.0.1:8000/mcp）
$env:MCP_TOKEN='<mcp-bearer-token>'                 # Agent -> MCP 认证
$env:BIZ_API_BASE_URL='http://127.0.0.1:8001'        # 后端 REST 业务 API
$env:BIZ_API_TOKEN='<backend-jwt>'                   # MCP -> 后端内部 API（服务端凭证，非 Agent 提供）
pwsh -File E:\Project\crossborder-ai\mcp\run_server.ps1
# 健康检查：预期 200 {"status":"ok","auth":"exempt"}
curl http://127.0.0.1:8000/health
```

## 安装与验证

```powershell
# 通过插件管理安装本目录（会写入当前 profile，需用户确认）
# plugin_manager -> install_bundle -> target = E:\Project\crossborder-ai\dsh\mcp-bundle-example
# 或 Plugins -> Add plugin -> 选择本目录
```

1. 新会话中应出现 `mcp__demo__*` 工具（`listTools` 发现 7 个工具）。
2. 调用 `mcp__demo__system_ping` → 返回 `status=ok`、`version=0.2.0`。
3. 调用 `mcp__demo__list_stores` → 返回当前租户店铺列表。
4. 调用 `mcp__demo__list_products {store_id}` / `mcp__demo__get_order {store_id, order_id}`
   验证商品/订单/库存（订单买家 PII 默认脱敏）。

## 健康检查 / 认证失败处理

| 场景 | 现象 | 处置 |
|---|---|---|
| `GET /health` 200 | Server 存活 | 正常 |
| `/mcp` 无/错 Bearer | HTTP 401（`error.code=-32001`） | 检查 `MCP_TOKEN` 与 Server 一致 |
| `MCP_TOKEN` 未配置（服务端） | `/mcp` 503 fail-closed | 启动前设置 `MCP_TOKEN` |
| 后端 `BIZ_API_TOKEN` 缺失 | 业务工具返回 `{ok:false, error.code:"biz_api_not_configured"}` | 启动 MCP Server 时配置后端凭证 |
| 后端不可达/超时 | 业务工具返回 `{ok:false, error.code:"upstream_unavailable"/"upstream_timeout"}` | 检查后端地址/`BIZ_API_TIMEOUT` |
| 首次连接失败且 `failOnStartupError: true` | 该行激活失败（预期保护行为） | 修正 url/token 后重启会话 |

> **状态**：MCP 服务/协议与「MCP→真实后端 REST→Service」集成已真实验证（Mock 平台客户端 + SQLite）；
> **真实 Shopee / MySQL8 / Redis = NOT VERIFIED**。DSH GUI 会话端到端见 `docs/MCP_TOOLS.md §e2e`（隔离 profile）。
