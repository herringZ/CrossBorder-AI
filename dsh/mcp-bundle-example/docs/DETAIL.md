# DSH demo MCP client bundle (P2.6-006 → P2.7-001 用户级身份)

配置型 bundle（无 Host/Client 入口文件），仅通过 `cordis.patch.yml` 插入
`@deepseek-ai/dsh-mcp-client` 一行，用于连接 CrossBorder AI Remote MCP Server。

## 关键配置

| 字段 | 值 | 说明 |
|---|---|---|
| `serverName` | `demo` | 工具命名空间：`mcp__demo__<tool>` |
| `transport` | `streamable-http` | 远程 HTTP 传输；本地进程用 `stdio` |
| `url` | `http://127.0.0.1:8000/mcp` | 远程 MCP 端点（按实际地址替换） |
| `headers.Authorization` | `Bearer ${process.env.CROSSBORDER_DEVICE_CREDENTIAL}` | **设备凭证**（P2.7-001）；由配对获得，运行时注入，不入库 |
| `failOnStartupError` | `true` | 首连/工具同步失败时拒绝激活（预期保护） |

## 身份模型（P2.7-001）

- 客户端每请求带 `Authorization: Bearer <device_credential>`；MCP Server 用
  `Authorization: Device <device_credential>` 调后端 `POST /api/v1/identity/mcp/token` 换**短期用户 JWT**，
  再以 `Bearer <user JWT>` 调后端只读业务 API。
- 工具**无 org/user_id 参数**；org 由后端 SEC-1 依用户身份实时解析；Agent 无法切租户。
- 无/失效/撤销设备凭证 -> fail-closed（HTTP 401 或结构化工具错误），无匿名/固定 org 回退。
- 设备凭证/用户 JWT 不写日志、不返回 Agent；工具输出剔除 `organization_id`/`user_id` 等内部标识。

## 暴露的工具（P2.6-006 + P2.8-06 + P2.9-08）

| 工具（DSH 名） | 说明 | 只读 |
|---|---|---|
| `mcp__demo__system_ping` | 服务状态/版本（健康探测） | — |
| `mcp__demo__list_stores` | 当前认证用户活动组织的店铺列表 | ✅ |
| `mcp__demo__list_products` | 商品列表（分页/状态/ID/关键词） | ✅ |
| `mcp__demo__get_product` | 商品详情 | ✅ |
| `mcp__demo__list_orders` | 订单列表（时间窗 ≤15 天，PII 脱敏） | ✅ |
| `mcp__demo__get_order` | 订单详情（买家 PII 默认脱敏） | ✅ |
| `mcp__demo__get_inventory` | 库存详情（可按 model_id） | ✅ |
| `mcp__demo__get_store_overview` | 店铺/组织总览聚合（来源+最后同步；P2.9-08） | ✅ |
| `mcp__demo__get_product_statistics` | 商品统计（总数/在架/软删/按状态；P2.9-08） | ✅ |
| `mcp__demo__get_order_statistics` | 订单统计（状态分布；金额按币种隔离；P2.9-08） | ✅ |
| `mcp__demo__list_low_stock_items` | 低库存商品列表（分页；阈值店铺默认+SKU 覆盖；P2.9-08） | ✅ |
| `mcp__demo__list_sync_tasks` | 本 org 同步任务列表（P2.8-06） | ✅ |
| `mcp__demo__get_sync_task` | 同步任务详情（P2.8-06） | ✅ |
| `mcp__demo__trigger_sync` | 受控**只读**同步触发（仅 products/orders/inventory；默认不等待、返回 task_id；P2.8-06/P2.9-08） | ✅（只读同步） |

> 无任何写工具 / 通用 execute / SQL / 任意 HTTP 绕过。

## 配对与验证

1. Web 登录生成一次性配对码（E1，5 分钟有效）。
2. `pwsh -File dsh\pair-device.ps1 -PairingCode <码> -BackendUrl http://127.0.0.1:8001`
   （E2 兑换设备凭证，保存到 `%USERPROFILE%\.crossborder\device-credential`，打印 active_org/orgs）。
3. 设置 `$env:CROSSBORDER_DEVICE_CREDENTIAL`（读取上面文件）。
4. 启动 MCP Server（`$env:BIZ_API_BASE_URL` 指向后端；见 `README.md`）并安装本 bundle。
5. 新会话调用 `mcp__demo__system_ping`（`version=0.5.0`）与 `mcp__demo__list_stores`（仅本 org 店铺）；统计工具见上表。
6. 健康检查：`pwsh -File dsh\health-check.ps1`（MCP /health + 后端 /health/live + 设备凭证 /identity/me）。

> MOCK / NOT VERIFIED：业务演示依赖后端 Mock 平台客户端与种子数据；真实 Shopee / MySQL8 / Redis 未验证。
> DSH 桌面 GUI 图形化配对面板 **NOT VERIFIED**（headless 脚本 + 配置路径已就绪）。
> 详见 `docs/MCP_TOOLS.md` 与 `docs/P2.7_IDENTITY.md`。
