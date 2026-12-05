# CrossBorder AI · Remote MCP Server（阶段 0 / T002）

最小 Remote MCP Server，实现测试工具 `system_ping`（返回服务状态与版本），用于验证：
服务启动、工具发现、工具调用、身份认证（Bearer 最小方案）、异常返回。

- 目标 DSH：`@deepseek-ai/dsh` 0.2.2-rc.5 + `@deepseek-ai/dsh-mcp-client`（`streamable-http`）
- 运行时：Python 3.11.6 + 官方 MCP Python SDK **`mcp==2.3.0`**
- 传输：MCP Streamable HTTP，端点 `/mcp`；健康检查 `/health`
- 工具文档：见 [`../docs/MCP_TOOLS.md`](../docs/MCP_TOOLS.md)

## 目录

```
mcp/
├─ server/
│  ├─ __init__.py
│  ├─ app.py        # MCPServer + system_ping + build_app()
│  └─ auth.py       # BearerAuthASGI：/mcp Bearer 校验 + /health
├─ tests/
│  ├─ verify_mcp.py        # 8 项本地端到端检查（HTTP + MCP 协议，Python SDK 客户端）
│  └─ dsh_client_probe.cjs # 用 DSH 同款 SDK @modelcontextprotocol/client 2.2.0 真实连接（4 项）
├─ requirements.txt # mcp==2.3.0, uvicorn
├─ run_server.ps1   # 前台启动
├─ verify.ps1       # 一键：启动->检查->关闭
└─ .gitignore
```

## 快速开始

```powershell
cd E:\Project\crossborder-ai\mcp
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

# 一键验证（不会写 DSH profile）：[A] Python 客户端 8 项 + [B] DSH 同款 SDK 4 项
pwsh -File .\verify.ps1
```

预期输出 `SUMMARY 8/8 checks passed`（[A]）与 `DSH-PROBE SUMMARY 4/4 checks passed`（[B]，需在 DSH shell 内运行以提供 `DSH_NODE_EXECUTABLE`）。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `MCP_HOST` | `127.0.0.1` | 监听地址 |
| `MCP_PORT` | `8000` | 监听端口 |
| `MCP_TOKEN` | 无（必需） | Bearer 认证令牌；未设置时 `/mcp` 返回 503（fail-closed） |
| `MCP_LOG_LEVEL` | `info` | uvicorn 日志级别 |

## 端点

| 方法/路径 | 认证 | 说明 |
|---|---|---|
| `GET /health` | 否 | 存活探测，返回 `{"status":"ok","auth":"exempt"}` |
| `POST/GET/DELETE /mcp` | Bearer | MCP Streamable HTTP 端点 |

## 工具

`system_ping(detail?: boolean=false)` → JSON 文本：`status/service/version/transport/server_time/uptime_seconds`（`detail=true` 追加 `runtime.*`）。详见 `docs/MCP_TOOLS.md`。

## DSH 接入

用配置型 bundle `dsh/mcp-bundle-example/` 插入 `@deepseek-ai/dsh-mcp-client` 连接本服务，
工具名为 `mcp__demo__system_ping`。步骤见 `docs/MCP_TOOLS.md` §6。

> 真实状态：本地服务/协议已真实验证（8/8）；**DSH 受控会话端到端已达成**（P1-007：隔离 profile `p1e2e` 内 Agent 真实发现并调用 `mcp__demo__system_ping`，见 `mcp/e2e/` 与 `docs/MCP_TOOLS.md §e2e`）。共享 `desktop` profile 未改动。

## 受控端到端验证（P1-007）

```powershell
pwsh -File mcp\e2e\install_e2e_profile.ps1   # 创建隔离 profile p1e2e（headless 模板副本）
pwsh -File mcp\e2e\run_e2e.ps1                # 一键 e2e：起 server -> Agent 调用 -> 校验 -> 关闭
pwsh -File mcp\e2e\rollback_e2e.ps1 -Force    # 回滚：删 p1e2e（保护 desktop）
```
