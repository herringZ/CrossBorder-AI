# @local/dsh-demo-mcp — 配置型 MCP 客户端 bundle 模板

T001 交付中的 MCP Client 接入示例（供 T002 复用）。目标是 `@deepseek-ai/dsh` **0.2.2-rc.5**。

- 形态：配置型 bundle，仅 `cordis.patch.yml`，无 Host/Client 入口文件。
- 作用：插入已安装的 `@deepseek-ai/dsh-mcp-client` 一行，连接一个远程 MCP server。
- 工具命名：`mcp__<serverName>__<tool>`（例：`mcp__demo__system_ping`）。

安装后（把 `url` 换成 T002 真实地址）：

```powershell
# 通过插件管理安装本目录（会写入当前 profile，需用户确认）
# plugin_manager -> install_bundle -> target = E:\Project\crossborder-ai\dsh\mcp-bundle-example
```

验证：会话中出现 `mcp__demo__*` 工具，调用 `mcp__demo__system_ping` 返回服务状态。
若首连失败且 `failOnStartupError: true`，该行激活失败，属预期保护行为。
