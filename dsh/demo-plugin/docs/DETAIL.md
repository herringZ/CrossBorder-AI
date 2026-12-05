# DSH demo plugin

最小 Host 插件，用于 T001 技术验证（`@deepseek-ai/dsh` 0.2.2-rc.5）。

## 功能

- 通过 `export function apply(ctx, config)` 激活；
- 通过 `ctx.tools.register(...)` 向 `ctx.tools` 注册一个模型可调用工具 `demo_echo`；
- 工具参数 `text: string`，返回 `demo_echo: <text>`。

## 使用

安装本 bundle 后，在任意会话中让模型调用 `demo_echo`，或直接观察插件列表中本插件已启用。

## 限制

- 仅用于验证注册机制，不含业务逻辑；
- `demo_echo` 为演示工具，不涉及真实数据。
