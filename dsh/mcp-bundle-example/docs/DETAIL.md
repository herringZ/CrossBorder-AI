# DSH demo MCP client bundle

配置型 bundle（无 Host/Client 入口文件），仅通过 `cordis.patch.yml` 插入
`@deepseek-ai/dsh-mcp-client` 一行，用于连接 CrossBorder AI Remote MCP Server。

## 关键配置

| 字段 | 值 | 说明 |
|---|---|---|
| `serverName` | `demo` | 工具命名空间：`mcp__demo__<tool>` |
| `transport` | `streamable-http` | 远程 HTTP 传输；本地进程用 `stdio` |
| `url` | `http://127.0.0.1:8000/mcp` | 远程 MCP 端点（按实际地址替换） |
| `headers.Authorization` | `Bearer ${process.env.MCP_TOKEN}` | Agent→MCP 认证；令牌运行时注入，不入库 |
| `failOnStartupError` | `true` | 首连/工具同步失败时拒绝激活（预期保护） |

## 暴露的工具（P2.6-006）

| 工具（DSH 名） | 说明 | 只读 |
|---|---|---|
| `mcp__demo__system_ping` | 服务状态/版本（健康探测） | — |
| `mcp__demo__list_stores` | 当前认证租户店铺列表 | ✅ |
| `mcp__demo__list_products` | 商品列表（分页/状态/ID/关键词） | ✅ |
| `mcp__demo__get_product` | 商品详情 | ✅ |
| `mcp__demo__list_orders` | 订单列表（时间窗 ≤15 天，PII 脱敏） | ✅ |
| `mcp__demo__get_order` | 订单详情（买家 PII 默认脱敏） | ✅ |
| `mcp__demo__get_inventory` | 库存详情（可按 model_id） | ✅ |

> 无任何写工具 / 通用 execute / SQL / 任意 HTTP 绕过。org 由 MCP Server 依服务端
> `BIZ_API_TOKEN` 解析，Agent 无法传 org 切换租户。

## 用法与验证

1. 先启动 MCP Server（设置 `MCP_TOKEN`、`BIZ_API_BASE_URL`、`BIZ_API_TOKEN`；见 `README.md`）。
2. 通过 **Plugins → Add plugin** 或 `plugin_manager install_bundle` 安装本目录。
3. 新会话中应出现 `mcp__demo__list_*` / `mcp__demo__get_*`；调用 `mcp__demo__system_ping` 返回 `version=0.2.0`。
4. 商品/订单/库存演示：
   - `mcp__demo__list_stores` → 取一个 `store_id`
   - `mcp__demo__list_products { "store_id": <id> }` → 商品
   - `mcp__demo__list_orders { "store_id": <id> }` / `mcp__demo__get_order { "store_id": <id>, "order_id": "SN1" }` → 订单（PII 脱敏）
   - `mcp__demo__get_inventory { "store_id": <id>, "item_id": 1 }` → 库存

> MOCK / NOT VERIFIED：以上演示依赖后端 Mock 平台客户端与种子数据；真实 Shopee / MySQL8 / Redis
> 尚未验证。详见 `docs/P2_6_006_ACCEPTANCE.md` 与 `docs/MCP_TOOLS.md`。
