# CrossBorder AI · Remote MCP Server（P2.6-006 只读业务工具 + P2.7-001 用户级身份）

Remote MCP Server，提供健康工具 `system_ping`、**6 个只读业务工具**
（`list_stores` / `list_products` / `get_product` / `list_orders` / `get_order` / `get_inventory`）
与 **3 个 P2.8-06 同步工具**（`list_sync_tasks` / `get_sync_task` 只读查询 + `trigger_sync` 受控只读同步触发，
仅 products/orders/inventory，平台侧只读）。

- 目标 DSH：`@deepseek-ai/dsh` 0.2.2-rc.5 + `@deepseek-ai/dsh-mcp-client`（`streamable-http`）
- 运行时：官方 MCP Python SDK **`mcp==2.3.0`**（要求 Python ≥3.10；本机 venv 为 Python 3.13）
- 传输：MCP Streamable HTTP，端点 `/mcp`；健康检查 `/health`
- **身份（P2.7-001）**：客户端带**设备凭证**（`Authorization: Bearer <device_credential>`）；MCP 用
  `Device <credential>` 向后端 `POST /api/v1/identity/mcp/token` 换**短期用户 JWT**，再以 `Bearer <user JWT>`
  调业务 API。**工具无 org/user_id 参数**；org 由后端 SEC-1 依用户身份解析。无/失效/撤销凭证 -> fail-closed。
- 业务工具**经后端只读业务 REST API（`/api/v1/stores...`）调用**，复用业务 Service 层；
  **MCP 不直连数据库、也不重复实现业务逻辑**（详见 `docs/MCP_TOOLS.md` §12/§14）
- 工具文档：见 [`../docs/MCP_TOOLS.md`](../docs/MCP_TOOLS.md)

## 目录

```
mcp/
├─ server/
│  ├─ __init__.py
│  ├─ app.py          # MCPServer + system_ping + 注册 6 只读业务工具 + build_app()
│  ├─ auth.py         # McpAuthASGI：/mcp 设备凭证入口守卫（无匿名）+ /health
│  ├─ identity.py     # 设备凭证 -> 短期用户 JWT（缓存/提前刷新/fail-closed）
│  ├─ biz_client.py   # 内部业务 API 客户端（HTTP→后端 REST；追踪/超时/错误映射；无 DB）
│  └─ biz_tools.py    # 6 只读业务工具（ctx 取设备凭证→用户 JWT）+ 信封 + 内部标识 redaction
├─ tests/
│  ├─ verify_mcp.py            # 健康+协议检查（system_ping + 工具发现，Python SDK 客户端）
│  ├─ dsh_client_probe.cjs     # DSH 同款 SDK @modelcontextprotocol/client 真实连接
│  ├─ verify_identity_resolver.py # 身份解析器单测（缓存/刷新/fail-closed，10 项）
│  ├─ verify_biz_tools.py      # 6 只读业务工具契约测试（Fake 身份端点 + Fake 业务 API，23 项）
│  ├─ verify_sync_tools.py     # P2.8-06 同步工具契约测试（list/get/trigger + redaction/枚举/fail-closed，19 项）
│  ├─ verify_biz_live.py       # 真实集成：设备凭证 -> 真实后端 REST -> Service -> Mock Adapter（16 项）
│  ├─ verify_identity_live.py  # 真实多租户隔离：多设备/多 org/撤销/失效（19 项）
│  ├─ verify_identity_integration.py # TASK-06 端到端：成员实时校验/无权限拒绝/多组织/6 工具/同步查询+受控触发（33 项）
│  └─ support/serve_biz_backend.py  # 真实后端 harness（backend venv；种子 SQLite + MockShopeeClient + 设备）
├─ requirements.txt   # mcp==2.3.0, uvicorn（httpx2/pydantic 等由 mcp 依赖带入）
├─ run_server.ps1     # 前台启动
├─ verify.ps1         # 一键：启动->[A] 协议 + [C] 业务契约 ->关闭
├─ verify_biz_live.ps1      # 一键：真实后端 + MCP 的多进程集成验证
├─ verify_identity_live.ps1 # 一键：真实多租户隔离（多设备）验证
├─ verify_integration.ps1   # 一键：TASK-06 用户级身份端到端集成验证
└─ .gitignore
```

## 快速开始（本地协议 + 业务契约）

```powershell
cd E:\Project\crossborder-ai\mcp
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

# 一键：[A] Python 客户端（system_ping+工具发现）+ [C] 业务工具契约；若在 DSH shell 另跑 [B]
powershell -NoProfile -ExecutionPolicy Bypass -File .\verify.ps1
```

预期：`SUMMARY 9/9 checks passed`（[A]，含 6 业务工具发现）、`SUMMARY 23/23 checks passed`（[C]）；
在 DSH shell 内另有 `DSH-PROBE SUMMARY 4/4 checks passed`（[B]）。
真实集成：`verify_biz_live.ps1` → 16/16；`verify_identity_live.ps1` → 19/19；`verify_integration.ps1` → **33/33**；
`verify_identity_resolver.py` → 10/10；`verify_sync_tools.py` → **19/19**。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `MCP_HOST` | `127.0.0.1` | 监听地址 |
| `MCP_PORT` | `8000` | 监听端口 |
| `MCP_TOKEN` | （空，可选） | **仅本地协议测试**的静态 token；仅过入口，无法读取业务数据（业务工具仍需设备凭证） |
| `MCP_LOG_LEVEL` | `info` | uvicorn 日志级别 |
| `BIZ_API_BASE_URL` | `http://127.0.0.1:8001` | 后端基址（身份 `/api/v1/identity/mcp/token` + 业务 `/api/v1`） |
| `BIZ_API_TIMEOUT` | `10` | 业务 API 请求超时（秒） |
| `BIZ_IDENTITY_TIMEOUT` | 回退 `BIZ_API_TIMEOUT` | 身份换 token 超时（秒） |

> **不再使用**固定 `BIZ_API_TOKEN`（单一 org）。正式路径 = 每设备凭证换短期用户 JWT（P2.7-001）；Agent 无法传 org/凭证。

## 端点

| 方法/路径 | 认证 | 说明 |
|---|---|---|
| `GET /health` | 否 | 存活探测，返回 `{"status":"ok","auth":"exempt","identity":"device-credential"}` |
| `POST/GET/DELETE /mcp` | `Authorization: Bearer <device_credential>` | MCP Streamable HTTP 端点 |

## 工具

| 工具 | 说明 |
|---|---|
| `system_ping(detail?)` | 服务状态/版本（健康探测） |
| `list_stores()` | 当前登录用户活动组织的店铺列表 |
| `list_products(store_id, offset?, page_size?, item_status?, item_id?, keyword?)` | 商品列表 |
| `get_product(store_id, product_id)` | 商品详情 |
| `list_orders(store_id, time_range_field?, time_from?, time_to?, page_size?, cursor?, order_status?)` | 订单列表（≤15 天，PII 脱敏） |
| `get_order(store_id, order_id)` | 订单详情（PII 默认脱敏） |
| `get_inventory(store_id, item_id, model_id?)` | 库存详情 |
| `list_sync_tasks(store_id?, limit?)` | 当前用户组织的同步任务列表（只读，P2.8-06） |
| `get_sync_task(job_id)` | 同步任务详情（只读，P2.8-06） |
| `trigger_sync(store_id, resource, job_type?)` | 受控**只读**同步触发（仅 products/orders/inventory，P2.8-06） |

全部业务工具**只读**、**无 org/user_id 参数**；统一结构化信封 `{ok,tool,request_id,source,data|error}`；详见 `docs/MCP_TOOLS.md` §12/§14/§16 与 `docs/P2.8_DSH_INTEGRATION.md`。

## DSH 接入（P2.7 设备配对）

1. Web 登录生成一次性配对码（E1，TASK-05 Web）。
2. `pwsh -File dsh\pair-device.ps1 -PairingCode <码> -BackendUrl http://127.0.0.1:8001`（E2 换设备凭证，存本地）。
3. `$env:CROSSBORDER_DEVICE_CREDENTIAL = Get-Content -Raw "$env:USERPROFILE\.crossborder\device-credential"`。
4. 安装 `dsh/mcp-bundle-example/`（bundle 用 `!!js` 引用上面环境变量），工具名为 `mcp__demo__*`。
5. 健康检查：`pwsh -File dsh\health-check.ps1`。详见 `docs/MCP_TOOLS.md` §14 与 bundle README。

> 真实状态：本地服务/协议/业务契约已真实验证；**MCP→真实后端 REST→Service→Adapter 集成已真实验证
> （Mock 平台客户端 + SQLite）**；**多租户隔离（不同用户不同 org）/撤销/失效拒绝已真实验证（19/19）**；
> **真实 Shopee / MySQL8 / Redis = NOT VERIFIED**。DSH 受控会话 e2e 见 §e2e。

## 受控端到端验证（P1-007）

```powershell
powershell -File mcp\e2e\install_e2e_profile.ps1   # 创建隔离 profile p1e2e（headless 模板副本）
powershell -File mcp\e2e\run_e2e.ps1               # 一键 e2e：起 server -> Agent 调用 -> 校验 -> 关闭
powershell -File mcp\e2e\rollback_e2e.ps1 -Force   # 回滚：删 p1e2e（保护 desktop）
```
