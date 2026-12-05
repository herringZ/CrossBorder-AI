# DSH demo MCP client bundle

配置型 bundle（无 Host/Client 入口文件），仅通过 `cordis.patch.yml` 插入
`@deepseek-ai/dsh-mcp-client` 一行，用于 T002 远程 MCP 验证的接入模板。

## 关键配置

| 字段 | 值 | 说明 |
|---|---|---|
| `serverName` | `demo` | 工具命名空间，工具名形如 `mcp__demo__<tool>` |
| `transport` | `streamable-http` | 远程 HTTP 传输；本地进程用 `stdio` |
| `url` | `http://127.0.0.1:8000/mcp` | 远程 MCP 端点，按 T002 实际地址替换 |
| `failOnStartupError` | `true` | 首次连接/工具同步失败时拒绝激活 |

## 用法

1. 把 `url` 改成 T002 `system_ping` 服务的真实地址；
2. 通过 **Plugins → Add plugin** 或 `plugin_manager install_bundle` 安装本目录；
3. 在会话中调用 `mcp__demo__system_ping` 验证。
