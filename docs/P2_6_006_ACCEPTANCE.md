# P2.6-006 验收报告 — MCP 只读业务工具 + DSH 集成

> 任务：P2.6-006（MCP Agent）｜ 基线 HEAD 477d59a（clean）｜ 团队：P26-005-BIZ-006
> 状态：**实现完成并通过本地真实运行验证**。真实 Shopee / MySQL8 / Redis = **NOT VERIFIED**（Mock + SQLite）。
> **未进入 Phase 3**：仅只读能力，无任何写工具。

---

## 1. 任务目标

在现有 `mcp/server`（`mcp==2.3.0`，已有 `system_ping`）新增 **6 个只读业务工具**：
`list_stores` / `list_products` / `get_product` / `list_orders` / `get_order` / `get_inventory`。
要求：经业务 Service / 内部 API 调用（禁止 MCP 直连 DB 或自成一套）；工具鉴权/组织隔离/店铺权限/超时/追踪/
结构化返回；PII 默认脱敏；不返回 token/secret；**严禁写工具与通用 execute/SQL/任意 HTTP 绕过**。
复用 `dsh/mcp-bundle-example` 提供 DSH 连接配置与验证步骤。交付本文件并更新 MCP_TOOLS/API_SPEC/README。
不进入 Phase 3。

**inScope（已遵守）**：`mcp/**`、`dsh/mcp-bundle-example/**`、`docs/P2_6_006_ACCEPTANCE.md`、
`docs/MCP_TOOLS.md`、`docs/API_SPEC.md`、`README.md`。

---

## 2. 架构决策（关键）

```
DSH Agent ──(MCP Streamable HTTP + Bearer MCP_TOKEN)──▶ MCP Server (mcp/server)
   └─(HTTP GET + Bearer BIZ_API_TOKEN + X-Request-Id)──▶ 后端只读业务 REST API (/api/v1/stores...)
         └─ CatalogQueryService ─▶ 组织/店铺/能力校验 ─▶ ShopeeShopAdapter ─▶ (Mock)ShopeeClient
```

- **经内部业务 API 调用，复用 Service 层**：MCP 侧仅一个极薄 HTTP 客户端 `BizApiClient`，调用后端
  只读业务 REST API（P2.6-BIZ `/api/v1/stores...`）。业务逻辑、组织隔离、店铺权限、能力门控、PII 脱敏
  全部在**后端 Service 层**实现并被 Web 与 MCP 共用（工程约束「Web 与 MCP 共用业务 Service 层」）。
  **MCP 不含业务逻辑、不直连数据库、不重复造轮子。**
- **两层认证**：
  - Agent → MCP：静态 Bearer `MCP_TOKEN`（既有 `BearerAuthASGI`，`/mcp` 受保护、`/health` 免认证、未配置 fail-closed 503、错/缺 token 401）。
  - MCP → 后端：**服务端服务凭证** `BIZ_API_TOKEN`（后端 JWT）。org 由后端依该身份 SEC-1 实时解析。
- **Agent 不可切换租户**：工具签名**无 org / organization_id 参数**；上游 org 只来自服务端凭证。店铺归属由后端强制。
- **只读**：无写工具；无通用 execute/SQL/任意 HTTP 绕过；仅注册 6 个 GET 工具（测试断言注册表不含 write/execute/sql/http 类）。

---

## 3. 交付物

| 文件 | 类型 | 说明 |
|---|---|---|
| `mcp/server/biz_client.py` | 代码 | 内部业务 API 客户端：统一 GET、超时、错误映射、`X-Request-Id` 追踪、fail-closed、无 DB |
| `mcp/server/biz_tools.py` | 代码 | 6 只读工具 + 统一结构化信封 + `register_biz_tools()` |
| `mcp/server/app.py` | 代码 | 注册 6 工具；版本 0.1.0 → **0.2.0**；更新 instructions |
| `mcp/tests/verify_biz_tools.py` | 测试 | Fake 内部 API 契约测试（**19/19 PASS**） |
| `mcp/tests/verify_biz_live.py` | 测试 | 真实集成：MCP→真实后端 REST→Service→Mock Adapter（**16/16 PASS**） |
| `mcp/tests/support/serve_biz_backend.py` | 测试支撑 | backend venv 下的真实后端 harness（种子 SQLite + MockShopeeClient） |
| `mcp/tests/verify_mcp.py` | 测试 | 增补「6 业务工具发现」检查（9 项） |
| `mcp/verify.ps1` / `mcp/verify_biz_live.ps1` | 脚本 | 一键契约验证 / 一键真实集成验证 |
| `mcp/README.md` | 文档 | 工具清单、环境变量（BIZ_API_*）、结构、验证命令 |
| `dsh/mcp-bundle-example/*` | 配置/文档 | cordis 配置注释、README、DETAIL、locale 更新（工具清单+健康检查+认证失败+演示） |
| `docs/MCP_TOOLS.md` | 文档 | §2 工具清单 + **§12 P2.6-006 全量规范** + §13 NOT VERIFIED |
| `docs/API_SPEC.md` | 文档 | **§5.8 MCP 只读工具↔REST 映射** + §11 更新 |
| `README.md` | 文档 | MCP 只读工具与状态补充 |
| `docs/P2_6_006_ACCEPTANCE.md` | 文档 | 本验收报告 |

> 说明：为在无 Python 3.11 的本机运行 `mcp==2.3.0`，`mcp/.venv` 已用本机 **Python 3.13** 重建并
> `pip install -r mcp/requirements.txt`（`mcp==2.3.0`，`httpx2`/`pydantic` 等由其依赖带入）。`.venv` 已 `.gitignore`。

---

## 4. 工具规范（用途 / 参数 Schema / 边界 / 认证 / 组织隔离 / 店铺权限 / 统一错误 / 结构化返回 / 追踪 / 超时）

统一约束（全部工具）：
- **认证**：MCP `/mcp` 需 Bearer `MCP_TOKEN`；MCP→后端用服务端 `BIZ_API_TOKEN`。
- **组织隔离**：**无 org 参数**；org 由后端依服务端凭证实时解析，Agent 无法切换租户。
- **店铺权限**：仅传 `store_id`；后端强制属当前 org（跨租户 **403**、不存在 **404**）；平台调用绑定该店 `shop_id`。
- **统一错误**：`{ok:false, error:{code,message,http_status}}`；`code` 沿用后端（not_found/forbidden/… ），超时 `upstream_timeout`。
- **结构化返回**：`{ok,tool,request_id,source:"internal-business-api",mock?,data|error}`（JSON 文本内容块）。
- **追踪**：每调用生成 `request_id`→`X-Request-Id`→回填信封。
- **超时**：`BIZ_API_TIMEOUT`（默认 10s）→ `upstream_timeout`。
- **PII / secret**：不返回 token/secret/内部加密字段；订单买家 PII 默认 `masked=true`，无明文。

| 工具 | 用途 | 参数 Schema（边界） | 返回 data |
|---|---|---|---|
| `list_stores` | 当前租户店铺列表 | 无 | `{items:[Store],total}` |
| `list_products` | 商品列表 | `store_id`(≥1,必填)、`offset`(≥0,默认0)、`page_size`(1..100,默认20)、`item_status`(默认NORMAL)、`item_id`(≥1)、`keyword`(≤200) | `{items:[ProductSummary],page}` |
| `get_product` | 商品详情 | `store_id`(≥1)、`product_id`(≥1) | `ProductDetail` |
| `list_orders` | 订单列表 | `store_id`(≥1)、`time_range_field`、`time_from`/`time_to`(≥0，**≤15天**)、`page_size`(1..100)、`cursor`、`order_status` | `{items:[{order_sn,order_status}],page}` |
| `get_order` | 订单详情 | `store_id`(≥1)、`order_id`(1..64) | `OrderDetail`（`recipient_address.masked=true`） |
| `get_inventory` | 库存详情 | `store_id`(≥1)、`item_id`(≥1)、`model_id`(≥1,可选) | `InventoryItem` |

> 完整 schema（含 `minimum/maximum/default`）见 `docs/MCP_TOOLS.md §12.3`（由 `tools/list` 实测导出）。
> 实际 `list_products.page_size` schema：`{"type":"integer","minimum":1,"maximum":100,"default":20}`；
> 所有业务工具 schema 均**不含** `org/organization_id`（测试断言，`leak=[]`）。

---

## 5. 安全不变量（已实现 + 已测）

1. **禁止 MCP 直连 DB**：`biz_client.py` 仅 HTTP 调用后端 REST，无 SQLAlchemy/DB 依赖（mcp venv 无 DB 库）。
2. **不自成一套**：业务逻辑在后端 `CatalogQueryService`，MCP 仅转发与映射。
3. **组织隔离**：无 org 参数；上游 org 仅来自服务端凭证（测试：`no org/organization_id sent upstream`）。
4. **店铺权限**：跨租户 store → 403（真实集成实测 `forbidden/403`）；不存在 → 404。
5. **PII 默认脱敏**：`get_order.recipient_address.masked=true`，明文姓名/电话不出现在响应（实测）。
6. **不返回 token/secret**：`ACCESS_TOKEN` 明文未出现在任何 MCP 响应（实测）。
7. **无写工具 / 无绕过**：注册表仅 7 个工具（system_ping + 6 GET）；测试断言无 write/execute/sql/http 类。
8. **凭证**：`BIZ_API_TOKEN` 为服务端配置（不入库/不进 Agent 上下文/不打印）；`MCP_TOKEN` 运行时注入。

---

## 6. DSH 集成（复用 `dsh/mcp-bundle-example`）

- **连接方式**：配置型 bundle 插入 `@deepseek-ai/dsh-mcp-client`（`serverName: demo`, `transport: streamable-http`,
  `url: http://127.0.0.1:8000/mcp`, `headers.Authorization = Bearer ${MCP_TOKEN}`, `failOnStartupError: true`）。
  工具以 `mcp__demo__<tool>` 暴露（`system_ping` + 6 只读业务工具）。
- **DSH 侧配置**：见 `dsh/mcp-bundle-example/README.md` 与 `docs/MCP_TOOLS.md §12.7`。
- **健康检查**：`GET /health` → 200 `{"status":"ok","auth":"exempt"}`。
- **工具调用验证**：会话中出现 `mcp__demo__*`；`mcp__demo__system_ping` 返回 `version=0.2.0`；
  `mcp__demo__list_stores`/`list_products`/`get_order`/`get_inventory` 返回 `{ok:true,...,data}`。
- **认证失败处理**：缺/错 `MCP_TOKEN` → HTTP 401（`code=-32001`）；服务端无 `MCP_TOKEN` → 503；
  缺 `BIZ_API_TOKEN` → 业务工具 `{ok:false,error.code:"biz_api_not_configured"}`；后端不可达/超时 → `upstream_unavailable/upstream_timeout`。
- **商品/订单/库存演示步骤（MOCK）**：见 `docs/MCP_TOOLS.md §12.7(e)`。
- **状态**：DSH 协议栈（同款 SDK）已真实验证发现并调用工具；**共享 desktop GUI 会话未写入**（隔离 profile `p1e2e` 已达成，见 MCP_TOOLS §e2e）；
  商品/订单/库存演示基于 **Mock 平台客户端 + 种子数据 → MOCK / NOT VERIFIED（真实 Shopee）**。

---

## 7. 测试与验证结果（真实运行）

| # | 验证 | 命令 | 结果 |
|---|---|---|---|
| 1 | 协议 + 工具发现（system_ping + 6 业务工具） | `mcp\verify.ps1` → `tests/verify_mcp.py` | **9/9 PASS**（`tools/list`=7 工具） |
| 2 | DSH 同款 SDK（`@modelcontextprotocol/client` 2.2.0）连接/发现/调用 | `mcp\verify.ps1` [B]（`dsh_client_probe.cjs`） | **4/4 PASS**（发现 7 工具、调用 system_ping） |
| 3 | 只读业务工具契约（Fake 内部 API） | `.venv\Scripts\python tests\verify_biz_tools.py` | **19/19 PASS** |
| 4 | MCP→真实后端 REST→Service→Mock Adapter（真实多进程集成） | `mcp\verify_biz_live.ps1` → `tests/verify_biz_live.py` | **16/16 PASS** |
| 5 | API_SPEC ↔ 实际路由一致性（未回归） | `python scripts/ci/check_api_spec.py` | 见下（OK） |

**verify_biz_tools.py — 19/19（Fake 内部 API 契约）**：覆盖 list_stores/list_products/get_product/list_orders/
get_order/get_inventory 正常返回、分页 mock 上浮、403 forbidden、404 not_found、500、超时 `upstream_timeout`(504)、
每请求 `X-Request-Id`、**从不下发 org**、信封 `request_id` 与 `X-Request-Id` 一致、缺 `BIZ_API_TOKEN` fail-closed（不发起上游调用）、
7 工具注册、无 write/execute/sql/http、业务工具 schema 无 `org/organization_id`。

**verify_biz_live.py — 16/16（真实后端 + 真实 MCP Server，MCP Python SDK 驱动）**：
真实后端 health、MCP `/mcp` 缺 token 401、`tools/list`=7、`page_size` schema 边界 1..100、无 org 参数、
`list_stores`→店 101、`list_products`→[1,2]（mock=true）、`get_product`→T-Shirt、`list_orders`→[SN1,SN2]、
`get_order`→PII `masked=true` 且无明文、`get_inventory`→item_id 透传、`get_product 999`→404、
跨租户 store 201→403、无 `ACCESS_TOKEN` 泄露、信封含 `request_id`。

> 真实 Shopee / MySQL8 / Redis = **NOT VERIFIED**（本机无 Docker/凭证；集成用 Mock 平台客户端 + 内存 SQLite）。

---

## 8. 复现步骤

```powershell
# 0) 准备 mcp venv（首次）
cd E:\Project\crossborder-ai\mcp
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt   # mcp==2.3.0, uvicorn

# 1) 协议 + 业务契约（快，无需后端）
powershell -NoProfile -ExecutionPolicy Bypass -File .\verify.ps1
#   预期：SUMMARY 9/9（[A]）、SUMMARY 19/19（[C]）；DSH shell 内另见 DSH-PROBE 4/4

# 2) 真实集成（需 backend venv 已装 FastAPI 等）
powershell -NoProfile -ExecutionPolicy Bypass -File .\verify_biz_live.ps1
#   预期：LIVE SUMMARY 16/16

# 3) API 规范一致性
cd E:\Project\crossborder-ai
backend\.venv\Scripts\python.exe scripts\ci\check_api_spec.py
```

---

## 9. 风险与限制

1. **真实平台未验证**：Shopee 商品/订单/库存读取、限流/重试均基于 Mock；真实 = NOT VERIFIED。
2. **多身份透传未实现**：当前 MCP→后端使用**单一服务凭证**（固定 org/身份）；按 DSH 会话逐用户映射后端 JWT
   属后续工作（当前 Agent 无法切租户，符合安全要求，但不支持一部署多租户用户）。
3. **基础设施**：真实 MySQL8/Redis/Celery 未在本机运行，集成验证用 SQLite + Mock。
4. **venv 重建**：本机无 Python 3.11，`mcp/.venv` 以 Python 3.13 重建（`mcp==2.3.0` 支持 ≥3.10）；不影响契约。
5. **共享 desktop profile 未写入**：DSH GUI 端到端在隔离 profile `p1e2e` 达成（历史 P1-007）；本批未改共享 profile。

---

## 10. Phase 3 边界

- **未进入 Phase 3**：仅只读；无写工具、无审批写操作、无通用执行入口。写能力（`product.write`/`inventory.write` 等）保持 DISABLED/fail-closed。
