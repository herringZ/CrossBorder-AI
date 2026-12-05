# @local/dsh-demo-plugin

T001 最小可运行 Host 插件 Demo（目标版本 `@deepseek-ai/dsh` **0.2.2-rc.5**）。

它演示两件事：插件激活（`export function apply(ctx, config)`）与模型工具注册
（`ctx.tools.register(...)`，注册 `demo_echo`）。

## 目录结构

```
demo-plugin/
├─ package.json        # bundle 清单：dsh.bundle.patch 指向本包 patch
├─ cordis.patch.yml    # Loader patch：insert 一行 dsh-demo-plugin
├─ index.js            # Host 入口：apply() + ctx.tools.register()
├─ locale/en.json      # 插件列表标题/描述/详情（英文）
├─ locale/zh.json      # 插件列表标题/描述/详情（中文）
├─ docs/DETAIL.md      # 插件详情页文档
├─ icon.svg            # 插件图标
└─ test-apply.mjs      # 本地自检：mock ctx 上跑 apply 并执行工具
```

## 本地静态自检（无需安装、不改 profile）

```powershell
cd E:\Project\crossborder-ai\dsh\demo-plugin
node -e "JSON.parse(require('node:fs').readFileSync('package.json','utf8')); console.log('package.json OK')"
node --check index.js
node test-apply.mjs
```

## 安装到当前 profile 并验证（会改动 profile，需用户确认）

> 安装会写入 `C:\Users\Administrator\.dsh\profiles\desktop`（当前 profile），
> 影响该 profile 下所有会话。T001 交付未自动执行安装；以下为验证步骤。

方式 A — Web UI：**Plugins → Add plugin → 选择本目录 `E:\Project\crossborder-ai\dsh\demo-plugin`**。

方式 B — 通过 `plugin_manager` 工具：
`install_bundle`，`target = E:\Project\crossborder-ai\dsh\demo-plugin`。

安装后验证：

1. **Plugins** 列表出现 “DSH demo plugin / DSH 演示插件”，图标与详情页正常。
2. 新开或刷新会话，向模型发一句：“调用 demo_echo，text=ping”。
   预期工具结果：`demo_echo: ping`。
3. 若工具未出现：确认该 profile 已挂载 `@deepseek-ai/dsh-tools` 与
   `@deepseek-ai/dsh-tool-executor-native`（`dsh-base` 默认已挂载），并检查
   Loader 日志中该行是否 `failed`。

## 回滚

在 **Plugins** 中关闭/移除该 bundle，或在 profile 的 `cordis.patch.yml`
移除对应 override；配置文件路径：
`C:\Users\Administrator\.dsh\profiles\desktop\cordis.patch.yml`。
