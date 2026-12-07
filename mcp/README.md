# CrossBorder AI · Remote MCP Server（阶段 0 T002 + P2.6-006 只读业务工具）

Remote MCP Server，提供健康工具 `system_ping` 与 **6 个只读业务工具**
（`list_stores` / `list_products` / `get_product` / `list_orders` / `get_order` / `get_inventory`）。

- 目标 DSH：`@deepseek-ai/dsh` 0.2.2-rc.5 + `@deepseek-ai/dsh-mcp-client`（`streamable-http`）
- 运行时：官方 MCP Python SDK **`mcp==2.3.0`**（要求 Python ≥3.10；本机 venv 为 Python 3.13）
- 传输：MCP Streamable HTTP，端点 `/mcp`；健康检查 `/health`
- 业务工具**经后端只读业务 REST API（`/api/v1/stores...`）调用**，复用业务 Service 层；
  **MCP 不直连数据库、也不重复实现业务逻辑**（详见 `docs/MCP_TOOLS.md` §12）
- 工具文档：见 [`../docs/MCP_TOOLS.md`](../docs/MCP_TOOLS.md)

## 目录

```
mcp/
├─ server/
│  ├─ __init__.py
│  ├─ app.py          # MCPServer + system_ping + 注册 6 只读业务工具 + build_app()
│  ├─ auth.py         # BearerAuthASGI：/mcp Bearer 校验 + /health
│  ├─ biz_client.py   # 内部业务 API 客户端（HTTP→后端 REST；追踪/超时/错误映射；无 DB）
│  └─ biz_tools.py    # 6 个只读业务工具 + 统一结构化信封 {ok,tool,request_id,source,data|error}
├─ tests/
│  ├─ verify_mcp.py            # 健康+协议检查（system_ping + 工具发现，Python SDK 客户端）
│  ├─ dsh_client_probe.cjs     # DSH 同款 SDK @modelcontextprotocol/client 真实连接
│  ├─ verify_biz_tools.py      # 6 只读业务工具契约测试（Fake 内部 API，19 项）
│  ├─ verify_biz_live.py       # 真实集成：MCP → 真实后端 REST → Service → Mock Adapter（16 项）
│  └─ support/serve_biz_backend.py  # 真实后端 harness（backend venv；种子 SQLite + MockShopeeClient）
├─ requirements.txt   # mcp==2.3.0, uvicorn（httpx2/pydantic 等由 mcp 依赖带入）
├─ run_server.ps1     # 前台启动
├─ verify.ps1         # 一键：启动->[A] 协议 + [C] 业务契约 ->关闭
├─ verify_biz_live.ps1# 一键：真实后端 + MCP 的多进程集成验证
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

预期：`SUMMARY 9/9 checks passed`（[A]，含 6 业务工具发现）、`SUMMARY 19/19 checks passed`（[C]）；
在 DSH shell 内另有 `DSH-PROBE SUMMARY 4/4 checks passed`（[B]）。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `MCP_HOST` | `127.0.0.1` | 监听地址 |
| `MCP_PORT` | `8000` | 监听端口 |
| `MCP_TOKEN` | 无（必需） | Agent→MCP Bearer 认证；未设置时 `/mcp` 返回 503（fail-closed） |
| `MCP_LOG_LEVEL` | `info` | uvicorn 日志级别 |
| `BIZ_API_BASE_URL` | `http://127.0.0.1:8001` | 后端只读业务 REST API 基址（MCP→后端） |
| `BIZ_API_TOKEN` | 无 | **服务端**业务 API 凭证（后端 JWT，org 由后端据此解析）；缺失时业务工具 fail-closed |
| `BIZ_API_TIMEOUT` | `10` | 业务 API 请求超时（秒） |

> `BIZ_API_TOKEN` 是 MCP Server 的服务端凭证（不是 Agent 提供，也不含 Shopee token）；Agent 无法传 org 切换租户。

## 端点

| 方法/路径 | 认证 | 说明 |
|---|---|---|
| `GET /health` | 否 | 存活探测，返回 `{"status":"ok","auth":"exempt"}` |
| `POST/GET/DELETE /mcp` | Bearer | MCP Streamable HTTP 端点 |

## 工具

| 工具 | 说明 |
|---|---|
| `system_ping(detail?)` | 服务状态/版本（健康探测） |
| `list_stores()` | 当前认证租户店铺列表 |
| `list_products(store_id, offset?, page_size?, item_status?, item_id?, keyword?)` | 商品列表 |
| `get_product(store_id, product_id)` | 商品详情 |
| `list_orders(store_id, time_range_field?, time_from?, time_to?, page_size?, cursor?, order_status?)` | 订单列表（≤15 天，PII 脱敏） |
| `get_order(store_id, order_id)` | 订单详情（PII 默认脱敏） |
| `get_inventory(store_id, item_id, model_id?)` | 库存详情 |

全部业务工具**只读**；统一结构化信封 `{ok,tool,request_id,source,data|error}`；详见 `docs/MCP_TOOLS.md` §12。

## DSH 接入

用配置型 bundle `dsh/mcp-bundle-example/` 插入 `@deepseek-ai/dsh-mcp-client` 连接本服务，
工具名为 `mcp__demo__system_ping` 与 `mcp__demo__<biz_tool>`。DSH 配置 + 健康检查 + 认证失败处理 +
商品/订单/库存演示步骤见 `docs/MCP_TOOLS.md` §12.7，bundle 说明见 `dsh/mcp-bundle-example/README.md`。

> 真实状态：本地服务/协议/业务契约已真实验证；**MCP→真实后端 REST→Service→Adapter 集成已真实验证
> （Mock 平台客户端 + SQLite）**；**真实 Shopee / MySQL8 / Redis = NOT VERIFIED**。DSH 受控会话端到端见 §e2e。

## 受控端到端验证（P1-007）

```powershell
powershell -File mcp\e2e\install_e2e_profile.ps1   # 创建隔离 profile p1e2e（headless 模板副本）
powershell -File mcp\e2e\run_e2e.ps1               # 一键 e2e：起 server -> Agent 调用 -> 校验 -> 关闭
powershell -File mcp\e2e\rollback_e2e.ps1 -Force   # 回滚：删 p1e2e（保护 desktop）
```
